"""Ground a bounded assessment inside a larger operative sentence."""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .alternative_triggers import _indent
from .ast import (
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
    Effect,
    EnrichedArtifact,
    Issue,
    Link,
    Node,
    containment,
)
from .citations import SECTION_CITATION, SUBSECTION_CITATION
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS, MAX_SCOPE_BLOCKS
from .modal import effect_mode
from .ownership import SourceRanges, contains, modifier_borrows, overlaps
from .rule_passage import Passage
from .source import Anchor, Source

_WORD = r"[^\W\d_][\w’'‑-]*"
_HOLDER = rf"(?:(?:the|an?|any)\s+(?:{_WORD}\s+){{0,3}}?{_WORD}|it|he|she|they)"
_RELATIVE = (
    rf"(?:\s+(?:before|to|by|in)\s+(?:which|whom)(?:\s+(?!that\b){_WORD}){{1,8}})?"
)
_STANDARD = r"(?:is\s+(?:satisfied|of\s+(?:the\s+)?opinion)|believes|finds|determines|has\s+(?:reasonable\s+)?(?:grounds|reason)\s+to\s+believe|proves)"
_SCALE = r"(?:,?\s*(?:on\s+(?:a|the)\s+balance\s+of\s+probabilities|beyond\s+(?:a\s+)?reasonable\s+doubt),?)?"
_DEFENCE = (
    r"it\s+is\s+a\s+defen[cs]e"
    r"(?:\s+in\s+(?:a|any)\s+prosecution\s+for\s+(?:a\s+)?(?:contravention|breach)\s+of\s+"
    rf"(?:{SUBSECTION_CITATION.pattern}|{SECTION_CITATION.pattern}))?"
)
_CHARGE = (
    r"(?:\s+charged\s+with\s+failing\s+to"
    r"(?:\s+(?!(?:to|and|or|if|unless|who|that|must|shall|may)\b)[\w()’'‑-]+){1,12})?"
)
_COURT = r"(?:\s+to\s+the\s+satisfaction\s+of\s+the\s+court)?"
_LEAD = re.compile(
    rf"\b(?:(?:if|where|when)\s+(?P<judgment>(?:it\s+appears\s+to\s+{_HOLDER}{_RELATIVE}|{_HOLDER}\s+{_STANDARD}){_SCALE})"
    rf"|(?P<defence>{_DEFENCE})\s+(?P<proof>for\s+{_HOLDER}{_CHARGE}\s+to\s+prove{_SCALE}{_COURT}))\s+that\b",
    re.IGNORECASE,
)
_PREDICATE = re.compile(
    r"\b(?:may|(?:must|shall)(?:\s+not)?|(?:is|are)\s+(?:not\s+)?(?:grounds?|admissible|available|permitted|entitled))\b",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"[^.!?]+(?:[.!?]|$)")
_MARK = re.compile(r"\(([a-z]+)\)(?=\s)", re.IGNORECASE)
_JOIN = re.compile(r";\s*(?:(and|or)\s*)?\Z", re.IGNORECASE)
_COMPLEMENT = re.compile(r",?\s+(and|or)\s+that\b\s*,?\s*", re.IGNORECASE)
_OTHER = re.compile(r",?\s+(and|or)\s+(?:if|where|when)\s+", re.IGNORECASE)
_PLAIN = re.compile(r"\s+(and|or)\s+", re.IGNORECASE)
_FINITE = re.compile(
    rf"{_HOLDER}\s+(?:is|are|was|were|has|have|had|will|would|can|could)\s+.+",
    re.IGNORECASE | re.DOTALL,
)
_EMBEDDED_QUESTION = re.compile(
    r"\b(?:ask|decide|determine|verify|ascertain|establish|check)\s*\Z", re.IGNORECASE
)
_FURTHER = re.compile(
    r"\b(?:unless|except|otherwise|provided|shall|may|must)\b", re.IGNORECASE
)
_QUOTED = re.compile(r"""["“”‘]|(?<!\w)'(?=\S)""")


@dataclass(frozen=True)
class Assessment[T]:
    sentence: T
    holder: T
    whole: T
    scope: T
    predicate: T
    parts: tuple[T, ...]
    join: str | None
    burden: bool
    other: T | None
    outer_join: str | None
    full_condition: T
    effect_region: T
    action: T
    mode: str
    prerequisite: T | None


def _parts(body: Passage, sentence: Passage) -> tuple[str | None, list[Passage]] | None:
    """Read lettered siblings or repeated complementizers at one level."""
    text = body.text
    marks = list(_MARK.finditer(text))
    if marks:
        if not (
            2 <= len(marks) <= MAX_SCOPE_BLOCKS
            and re.fullmatch(r"[—–:\s]*", text[: marks[0].start()])
        ):
            return None
        # A pasted nonbreaking space still occupies a column. Keep indices
        # in characters here and recover evidence from the original sentence.
        layout = re.sub(r"[^\S\r\n\t ]", " ", sentence.text)
        if (
            len(
                {
                    _indent(layout, body.start - sentence.start + m.start())
                    for m in marks
                }
            )
            != 1
        ):
            return None
        items, delimiters = [], []
        for i, mark in enumerate(marks):
            if mark[1].lower() != chr(ord("a") + i):
                return None
            end = len(text)
            if i + 1 < len(marks):
                delimiter = _JOIN.search(text, mark.end(), marks[i + 1].start())
                if not delimiter:
                    return None
                delimiters.append(delimiter[1].lower() if delimiter[1] else None)
                end = delimiter.start()
            items.append(body.slice(mark.end(), end))
        if (
            not delimiters[-1]
            or any(join not in (None, delimiters[-1]) for join in delimiters)
            or any(";" in p.text for p in items)
        ):
            return None
        if "," in items[-1].text:
            return None
        return delimiters[-1], items

    if ";" in text or re.search(r"[—–:]", text):
        return None
    joins = list(_COMPLEMENT.finditer(text))
    if not joins and "," not in text:
        # A bare coordination is separable only for two complete finite clauses.
        candidates = list(_PLAIN.finditer(text))
        if len(candidates) == 1:
            (candidate,) = candidates
            if _FINITE.fullmatch(text[: candidate.start()]) and _FINITE.fullmatch(
                text[candidate.end() :]
            ):
                joins = candidates
    if not joins:
        return None, [body]
    if len(joins) >= MAX_SCOPE_BLOCKS or any(
        j[1].lower() != joins[0][1].lower() for j in joins
    ):
        return None
    return joins[0][1].lower(), [
        body.slice(start, end)
        for start, end in zip(
            [0, *(j.end() for j in joins)],
            [*(j.start() for j in joins), len(text)],
            strict=True,
        )
    ]


_LABEL = re.compile(r"^[\s\ufeff—–]*(?:\(\d+[A-Z]?\)\s*)?")
_OPENING = re.compile(r"(?:if|when|where)\s+([^,;—–]+),\s*", re.IGNORECASE)
_OFFENCE = re.compile(
    r"\b(?:commits|is\s+guilty\s+of)\s+an?\s+offence\s*\Z", re.IGNORECASE
)
_EMBEDDED_ACTOR = re.compile(
    r"\b(?:no|who|that|which|unless|except|whether|where|when|if|under|despite|subject\s+to)\b",
    re.IGNORECASE,
)


def _consequence(
    passage: Passage, end: int, proof: bool
) -> tuple[Passage, Passage, Passage, str, Passage | None] | None:
    """Recover the matrix consequence and a separate, comma-delimited opening."""
    prefix = passage.slice(0, end)
    if prefix.text.endswith(","):
        prefix = prefix.slice(0, -1)
    label = _LABEL.match(prefix.text)
    assert label is not None
    prefix = prefix.slice(label.end())
    opening = _OPENING.match(prefix.text)
    prerequisite = prefix.slice(*opening.span(1)) if opening else None
    if opening:
        prefix = prefix.slice(opening.end())
    if not prefix.text:
        return None
    if proof:
        if not re.fullmatch(_DEFENCE, prefix.text, re.IGNORECASE):
            return None
        return (
            prefix,
            prefix,
            passage.slice(prefix.start - passage.start),
            "state",
            prerequisite,
        )
    # A relative power inside the subject is not the matrix consequence.
    offence = _OFFENCE.search(prefix.text)
    if offence:
        formula = prefix.slice(*offence.span())
        return formula, formula, prefix, "state", prerequisite
    predicates = list(_PREDICATE.finditer(prefix.text))
    if len(predicates) != 1:
        return None
    (verb,) = predicates
    actor = prefix.slice(0, verb.start())
    if not actor.text or _EMBEDDED_ACTOR.search(actor.text) or ";" in actor.text:
        return None
    predicate = prefix.slice(*verb.span())
    mode = "state"
    if verb[0].split()[0].lower() in {"may", "shall", "must"}:
        body = prefix.slice(verb.end()).text
        if not body or _EMBEDDED_QUESTION.search(body):
            return None
        resolved = effect_mode(actor.text, predicate.text, body)
        if resolved is None:
            return None
        mode = resolved
    return predicate, prefix, prefix, mode, prerequisite


def _assessments[T](
    wording: str, span: Callable[[Passage], T]
) -> Iterator[Assessment[T]]:
    if not _LEAD.search(wording):
        return
    for sentence in _SENTENCE.finditer(wording):
        text = sentence[0]
        if (
            len(text) > MAX_RULE_CHARACTERS
            or not text.endswith(".")
            or _QUOTED.search(text)
        ):
            continue
        passage = Passage(sentence.start(), text)
        for lead in _LEAD.finditer(text):
            proof = lead["proof"] is not None
            holder = passage.slice(*lead.span("proof" if proof else "judgment"))
            start = lead.start("proof") if proof else lead.start()
            full_start = start
            end = len(text) - 1
            other = outer = None
            if not proof:
                # An explicit sibling condition sets a boundary in either order.
                left = re.search(
                    r"\b(?:if|where|when)\s+([^,;]+?)\s*,?\s+(and|or)\s*\Z",
                    text[:start],
                    re.IGNORECASE,
                )
                right = _OTHER.search(text, lead.end(), end)
                if left and right:
                    continue
                if left:
                    full_start = left.start()
                    other = passage.slice(*left.span(1))
                    outer = left[2].lower()
                elif right:
                    end = right.start()
                    other = passage.slice(right.end(), len(text) - 1)
                    outer = right[1].lower()
            consequence = _consequence(passage, full_start, proof)
            if not consequence:
                continue
            predicate, action, effect_region, mode, prerequisite = consequence
            body = passage.slice(lead.end(), end)
            if body.text.startswith(","):
                body = body.slice(1)
            matched = _parts(body, passage)
            if not body.text or _FURTHER.search(body.text) or not matched:
                continue
            join, parts = matched
            if not all(p.text for p in parts):
                continue
            yield Assessment(
                span(passage),
                span(holder),
                span(passage.slice(holder.start - passage.start, end)),
                span(passage.slice(start, end + int(end == len(text) - 1))),
                span(predicate),
                tuple(map(span, parts)),
                join,
                proof,
                span(other) if other else None,
                outer,
                span(passage.slice(full_start)),
                span(effect_region),
                span(action),
                mode,
                span(prerequisite) if prerequisite else None,
            )


def has_assessment_wording(text: str) -> bool:
    return next(_assessments(text, lambda passage: passage), None) is not None


def standalone_defence(text: str) -> Assessment[Passage] | None:
    """Keep the entire proof with its holder and any stated decision maker."""
    claim = next(_assessments(text, lambda passage: passage), None)
    if (
        claim
        and claim.burden
        and not claim.prerequisite
        and claim.sentence.text.strip() == text.strip()
    ):
        return claim
    return None


def check_assessment_ownership(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> frozenset[str]:
    if not _LEAD.search(source.text):
        return frozenset()
    ranges = SourceRanges(source)
    nodes = {n.id: n for n in artifact.nodes}
    parents = {
        link.to: (node, role)
        for node in nodes.values()
        for role, link in containment(node)
    }
    verified: set[str] = set()
    for claim in _assessments(source.text, ranges.span):
        if not any(contains(span, claim.whole) for span in excluded):
            verified.update(_check(claim, ranges, nodes, parents))
    return frozenset(verified)


def _check(
    claim: Assessment[Anchor],
    ranges: SourceRanges,
    nodes: dict[str, Node],
    parents: dict[str, tuple[Node, str]],
) -> set[str]:
    covers = ranges.covers
    verified: set[str] = set()

    def complete_group(node: Node, *, consequence_burden: bool = False) -> bool:
        if not isinstance(node, (All, Any)) or node.kind != {
            "and": "all",
            "or": "any",
        }.get(claim.join or ""):
            return False
        if len(node.members) != len(claim.parts):
            return False
        # In the evidence-preserving grouped form the whole wording belongs
        # to the group. A distributed quotation alone cannot establish this.
        if not consequence_burden and not covers(node.anchors, claim.whole):
            return False
        seen = set()
        for edge in node.members:
            child = nodes[edge.to]
            if not isinstance(child, Atom) or not (
                consequence_burden or covers(child.anchors, claim.holder)
            ):
                return False
            evidence = child.anchors + edge.anchors
            hits = [
                i
                for i, part in enumerate(claim.parts)
                if any(overlaps(a, part) for a in evidence)
            ]
            if (
                len(hits) != 1
                or hits[0] in seen
                or not all(contains(claim.scope, a) for a in evidence)
            ):
                return False
            part = claim.parts[hits[0]]
            if not covers(child.anchors, part) or not covers(edge.anchors, part):
                return False
            seen.add(hits[0])
        return True

    def complete(edge: Link) -> bool:
        node = nodes[edge.to]
        return covers(edge.anchors, claim.whole) and (
            isinstance(node, Atom)
            and covers(node.anchors, claim.whole)
            and all(contains(claim.scope, a) for a in node.anchors)
            or complete_group(node)
        )

    def guarded(edge: Link) -> bool:
        node = nodes[edge.to]
        if not covers(edge.anchors, claim.whole):
            return False
        if claim.other is not None:
            if isinstance(node, Atom):
                return (
                    covers(node.anchors, claim.whole)
                    and covers(node.anchors, claim.other)
                    and all(contains(claim.full_condition, a) for a in node.anchors)
                    and any(
                        contains(a, claim.whole) and contains(a, claim.other)
                        for a in node.anchors
                    )
                )
            if (
                not isinstance(node, (All, Any))
                or node.kind != {"and": "all", "or": "any"}.get(claim.outer_join or "")
                or len(node.members) != 2
            ):
                return False
            return any(
                complete(own)
                and isinstance(sibling := nodes[other.to], Atom)
                and covers(sibling.anchors, claim.other)
                and covers(other.anchors, claim.other)
                and all(
                    not overlaps(a, claim.whole)
                    for a in sibling.anchors + other.anchors
                )
                for own, other in (node.members, tuple(reversed(node.members)))
            )
        if complete(edge):
            return True
        # A separate prerequisite can sit beside the assessment. A choice
        # here would let the attributed test be bypassed.
        return isinstance(node, All) and any(
            guarded(member)
            and all(
                not overlaps(a, claim.whole)
                for other in node.members
                if other != member
                for a in (*nodes[other.to].anchors, *other.anchors)
            )
            for member in node.members
        )

    def governing_rules(effect: Effect) -> Iterator[tuple[Conditional, str, str]]:
        current = effect.id
        while current in parents:
            parent, role = parents[current]
            if isinstance(parent, Conditional):
                yield parent, role, current
            current = parent.id

    def requires(edge: Link, part: Anchor) -> bool:
        node = nodes[edge.to]
        if isinstance(node, All):
            return any(requires(member, part) for member in node.members)
        return (
            isinstance(node, Atom)
            and covers(node.anchors, part)
            and covers(edge.anchors, part)
            and not any(overlaps(a, claim.whole) for a in node.anchors)
        )

    def local_group(node: Node, edge: Link) -> bool:
        # An outer node may cite the complete clause (including a numbered
        # heading), but a second sentence cannot stand in for the grouping.
        return all(
            a.source_id == claim.sentence.source_id
            and a.end <= claim.sentence.end
            and (
                a.start >= claim.sentence.start
                or (
                    claim.sentence.start - a.start <= 32
                    and re.fullmatch(
                        r"\s*\d+[A-Z]?\.\s*",
                        ranges.raw[a.start : claim.sentence.start].decode(),
                    )
                    is not None
                )
            )
            and any(
                overlaps(a, part)
                for part in (
                    claim.whole,
                    *((claim.prerequisite,) if claim.prerequisite else ()),
                    *((claim.other,) if claim.other else ()),
                )
            )
            for a in node.anchors + edge.anchors
        )

    def record_groups(edge: Link) -> None:
        # A partial guard may legitimately contain the assessed premise. Attest the
        # whole grouping only when every sibling has a role in the source.
        group = nodes[edge.to]
        if not isinstance(group, (All, Any)) or not local_group(group, edge):
            return
        if complete(edge):
            verified.add(group.id)
            return
        if len(group.members) != 2:
            return
        for own, other in (group.members, tuple(reversed(group.members))):
            sibling = nodes[other.to]
            part = claim.other if claim.other is not None else claim.prerequisite
            kind = claim.outer_join if claim.other is not None else "and"
            if (
                part is not None
                and group.kind == {"and": "all", "or": "any"}.get(kind or "")
                and isinstance(sibling, Atom)
                and all(contains(part, a) for a in sibling.anchors)
                and covers(sibling.anchors, part)
                and covers(other.anchors, part)
                and all(contains(part, a) for a in other.anchors)
                and local_group(nodes[own.to], own)
                and complete(own)
            ):
                verified.add(group.id)
                if isinstance(nodes[own.to], (All, Any)):
                    verified.add(own.to)
                return

    def supports(effect: Effect) -> bool:
        if effect.mode != claim.mode or not covers(effect.anchors, claim.action):
            return False
        if claim.burden and not claim.prerequisite and effect.id not in parents:
            return (
                len(effect.anchors) == 1
                and contains(claim.sentence, effect.anchors[0])
                and covers(effect.anchors, claim.whole)
            )
        if claim.prerequisite is not None and not any(
            role == "then" and requires(parent.condition, claim.prerequisite)
            for parent, role, _ in governing_rules(effect)
        ):
            return False
        if not all(contains(claim.effect_region, a) for a in effect.anchors):
            return False
        for parent, role, child in governing_rules(effect):
            if role != "then" or not covers(parent.then.anchors, claim.action):
                continue
            if child == effect.id and not all(
                contains(claim.effect_region, a) for a in parent.then.anchors
            ):
                continue
            if guarded(parent.condition):
                if child == effect.id:
                    record_groups(parent.condition)
                return True
            # Some state effects literally say whose proof establishes a defence.
            if (
                claim.burden
                and child == effect.id
                and effect.mode == "state"
                and covers(effect.anchors, claim.holder)
            ):
                full_proof = covers(effect.anchors, claim.whole)
                listed_proof = complete_group(
                    nodes[parent.condition.to], consequence_burden=True
                ) and all(
                    covers(parent.condition.anchors, part) for part in claim.parts
                )
                if listed_proof and local_group(
                    nodes[parent.condition.to], parent.condition
                ):
                    verified.add(parent.condition.to)
                return full_proof or listed_proof
        return False

    def cites_claim(edge: Link) -> bool:
        node = nodes[edge.to]
        # Broad condition links may describe an entire selection. A foreign
        # link pointing into the assessed words, or a leaf using them, borrows it.
        if any(contains(claim.whole, a) for a in edge.anchors):
            return True
        if isinstance(node, Atom):
            return any(overlaps(a, claim.whole) for a in node.anchors)
        return any(
            cites_claim(member)
            for role, member in containment(node)
            if role in {"operand", "member"}
        )

    def borrowed(effect: Effect) -> bool:
        return any(overlaps(a, claim.whole) for a in effect.anchors) or any(
            role in {"then", "otherwise"} and cites_claim(parent.condition)
            for parent, role, _ in governing_rules(effect)
        )

    effects = [n for n in nodes.values() if isinstance(n, Effect)]
    local = [effect for effect in effects if covers(effect.anchors, claim.predicate)]
    if not modifier_borrows(nodes, claim.whole) and not any(
        borrowed(effect) for effect in effects if effect not in local
    ):
        if local and all(supports(effect) for effect in local):
            return verified
        if not local and any(
            isinstance(n, Issue)
            and covers(n.anchors, claim.whole)
            and covers(n.anchors, claim.predicate)
            for n in nodes.values()
        ):
            return set()
    if claim.burden:
        evidence = tuple(
            sorted(
                (
                    a
                    for node in nodes.values()
                    if isinstance(node, (Atom, Effect))
                    for a in node.anchors
                ),
                key=lambda a: a.start,
            )
        )
        for part, role in (
            (claim.action, "the defence and its prosecution scope"),
            (
                claim.holder,
                "the person bearing proof, the charge and any stated standard or decision maker",
            ),
            *((fact, "the complete fact to be proved") for fact in claim.parts),
        ):
            if not covers(evidence, part):
                raise CompilerError(
                    Diagnostic(
                        "EVIDENCE_SCOPE",
                        f"The defence assessment must retain {role} at bytes [{part.start}, {part.end}).",
                        source_id=part.source_id,
                    )
                )
    raise CompilerError(
        Diagnostic(
            "EVIDENCE_SCOPE",
            f"The assessment at bytes [{claim.whole.start}, {claim.whole.end}) needs its holder, complete proposition and written connective on its governing condition or proof of the stated defence.",
            source_id=claim.whole.source_id,
        )
    )
