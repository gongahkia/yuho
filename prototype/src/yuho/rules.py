import re
from dataclasses import dataclass, field

from .extract import (
    PROPOSAL_VERSION,
    Evidence,
    ExtractionProposal,
    Kind,
    ProposedLink,
    ProposedNode,
    Role,
    Selection,
)

MAX_RULE_CHARACTERS = 2048

# This baseline treats accepted clause text as opaque. It only extracts the
# relationships in these templates and abstains on unfamiliar scope markers.
_SCOPE = re.compile(
    r"\b(and|or|nor|not|but|if|unless|except|otherwise|provided|subject|only|who|which|"
    r"that|where|when|until|after|before|without|despite|however|must|may|shall|either|neither)\b",
    re.I,
)
_PLAIN = re.compile(r"[\w][\w \t'’\-]*")
_EFFECT = re.compile(r"(.+?)\s+(must\s+not|must|may)\s+(.+)", re.I)
_DEFINITION = re.compile(
    r'("[^"\r\n]+"|“[^”\r\n]+”)\s+(means|includes|excludes)\s+(.+)', re.I
)
_SUBJECT_TO = re.compile(r"(subject\s+to\s+(section\s+[0-9]+[A-Z]?)),\s*(.+)", re.I)
_IF = re.compile(r"(if\s+([^,]+)),\s*(.+)", re.I)
_UNLESS = re.compile(r"(.+?)\s+(unless\s+(.+))", re.I)
_CONNECTOR = re.compile(r"\s+(and|or)\s+", re.I)
_COPULA = re.compile(r"(.+?)\s+(is|are)\s+(.+)", re.I)
_NEGATED = re.compile(r"(.+?\s+(?:is|are))\s+(not\s+(.+))", re.I)
_SIMPLE_CLAUSE = re.compile(r"(?:a|an|the)\s+[\w-]+\s+[\w-]+", re.I)
_AMBIGUOUS = re.compile(
    r"\b(?:and|or)\b[^.]*\b(?:who|which|that)\b|\bmay\s+not\b", re.I
)
_QUALIFYING_PHRASE = re.compile(
    r"\b(in\s+case|in\s+the\s+event|on\s+condition|as\s+long\s+as)\b", re.I
)


def _plain(text: str) -> bool:
    return bool(
        _PLAIN.fullmatch(text)
        and not _SCOPE.search(text)
        and not _QUALIFYING_PHRASE.search(text)
    )


@dataclass(slots=True)
class _Draft:
    nodes: list[ProposedNode] = field(default_factory=list)
    links: list[ProposedLink] = field(default_factory=list)

    def node(
        self,
        kind: Kind,
        text: str,
        *,
        value: str | None = None,
        reason: str | None = None,
        excerpts: tuple[str, ...] = (),
        term: str = "",
        meaning: str = "",
    ) -> str:
        key = f"p{len(self.nodes) + 1}"
        self.nodes.append(
            ProposedNode(
                id=key,
                kind=kind,
                evidence=_evidence(*(excerpts or (text,))),
                value=value,
                reason=reason,
                term=_evidence(term) if term else (),
                meaning=_evidence(meaning) if meaning else (),
            )
        )
        return key

    def link(self, owner: str, role: Role, to: str, *text: str) -> None:
        self.links.append(
            ProposedLink(owner=owner, role=role, to=to, evidence=_evidence(*text))
        )

    def proposal(self, selection: Selection, root: str) -> ExtractionProposal:
        return ExtractionProposal(
            schema_version=PROPOSAL_VERSION,
            source_sha256=selection.source.sha256,
            roots=(root,),
            nodes=tuple(self.nodes),
            links=tuple(self.links),
        )


def _evidence(*phrases: str) -> tuple[Evidence, ...]:
    return tuple(Evidence(segment="s0", excerpt=phrase) for phrase in phrases)


def _effect(draft: _Draft, text: str) -> str | None:
    parts = _EFFECT.fullmatch(text)
    if parts is None or not (_plain(parts[1]) and _plain(parts[3])):
        return None
    mode = {"must": "require", "must not": "prohibit", "may": "permit"}[
        " ".join(parts[2].lower().split())
    ]
    return draft.node("effect", text, value=mode)


def _test(draft: _Draft, text: str, *, compound: bool = True) -> str | None:
    parts = _CONNECTOR.split(text)
    if (
        compound
        and 3 <= len(parts) <= 7
        and len({part.lower() for part in parts[1::2]}) == 1
    ):
        if all(_COPULA.fullmatch(part) for part in parts[::2]):
            group = draft.node("all" if parts[1].lower() == "and" else "any", text)
            for part in parts[::2]:
                child = _test(draft, part, compound=False)
                if child is None:
                    return None
                draft.link(group, "member", child, part)
            return group
    negated = _NEGATED.fullmatch(text)
    if negated and _plain(negated[1]) and _plain(negated[3]):
        root = draft.node("not", text)
        atom = draft.node("atom", text, excerpts=(negated[1], negated[3]))
        draft.link(root, "operand", atom, negated[2])
        return root
    if _plain(text) and (_COPULA.fullmatch(text) or _SIMPLE_CLAUSE.fullmatch(text)):
        return draft.node("atom", text)
    return None


def _statement(draft: _Draft, text: str) -> str | None:
    definition = _DEFINITION.fullmatch(text)
    if definition and _plain(definition[1][1:-1]) and _plain(definition[3]):
        return draft.node(
            "definition",
            text,
            value=definition[2].lower(),
            term=definition[1],
            meaning=definition[3],
        )

    conditional = _IF.fullmatch(text)
    if conditional:
        condition, effect = (
            _test(draft, conditional[2].strip()),
            _effect(draft, conditional[3]),
        )
        if condition and effect:
            root = draft.node("conditional", text)
            draft.link(root, "when", condition, conditional[1])
            draft.link(root, "then", effect, conditional[1], conditional[3])
            return root
        return None

    exception = _UNLESS.fullmatch(text)
    if exception:
        effect, test = _effect(draft, exception[1]), _test(draft, exception[3])
        if effect and test:
            root = draft.node("qualified", text)
            modifier = draft.node("exception", exception[2])
            draft.link(root, "qualifies", effect, exception[1])
            draft.link(root, "modifier", modifier, exception[2])
            draft.link(modifier, "exception_when", test, exception[2])
            draft.link(modifier, "exception_to", effect, exception[2], exception[1])
            return root
        return None

    qualification = _SUBJECT_TO.fullmatch(text)
    if qualification:
        effect = _effect(draft, qualification[3])
        if effect:
            root = draft.node("qualified", text)
            modifier = draft.node("subject_to", qualification[1])
            reference = draft.node(
                "reference", qualification[2], value="outside_selection"
            )
            draft.link(root, "qualifies", effect, qualification[3])
            draft.link(root, "modifier", modifier, qualification[1])
            draft.link(modifier, "subject_to", reference, qualification[1])
            return root
        return None
    return _effect(draft, text)


class RulesExtractor:
    def propose(self, selection: Selection) -> ExtractionProposal:
        original = selection.source.text
        text = original.strip().removesuffix(".")
        draft = _Draft()
        within_limit = len(text) <= MAX_RULE_CHARACTERS
        root = _statement(draft, text) if within_limit else None
        if root is not None:
            proposal = draft.proposal(selection, root)
            evidence = (
                item
                for row in proposal.nodes
                for item in (*row.evidence, *row.term, *row.meaning)
            )
            link_evidence = (item for row in proposal.links for item in row.evidence)
            if all(
                original.find(item.excerpt) == original.rfind(item.excerpt)
                for item in (*evidence, *link_evidence)
            ):
                return proposal
            status, reason = (
                "ambiguous",
                "A supporting phrase repeats in the selection.",
            )
        elif within_limit and (
            _AMBIGUOUS.search(text)
            or len({part.lower() for part in _CONNECTOR.split(text)[1::2]}) > 1
        ):
            status, reason = (
                "ambiguous",
                "The deterministic rules cannot resolve the scope of this wording.",
            )
        else:
            status, reason = (
                "unsupported",
                "The selection falls outside the deterministic extraction patterns.",
            )
        draft = _Draft()
        root = draft.node("issue", original, value=status, reason=reason)
        return draft.proposal(selection, root)
