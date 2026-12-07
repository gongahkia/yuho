"""Recognize enclosing assertions before interpreting their contents."""

import re
from dataclasses import dataclass
from typing import Literal

from .ast import (
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
    Effect,
    EnrichedArtifact,
    ExceptionModifier,
    Node,
    Not,
    Qualified,
    containment,
)
from .coordinated import (
    ACTIVE_OBJECT,
    has_separate_action,
    valid_action,
    valid_condition,
)
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS
from .modal import (
    EVIDENTIARY_EVENT_CUE,
    EXPRESS_PERMISSION,
    EXPRESS_POWER,
    NEGATIVE_PASSIVE_BAR,
    NEGATIVE_PASSIVE_TEST_BAR,
    PASSIVE_AUTHORIZATION_BAR,
    PASSIVE_LEGAL_ACTION,
    PASSIVE_LEGAL_FORCE,
    PASSIVE_LEGAL_PREDICATE,
    PASSIVE_TEST_BAR,
    PASSIVE_WITHOUT_BARS,
    EffectMode,
    complete_clause_fragment,
    complete_simple_test,
    contains_subject_predicate,
    effect_mode,
    ordinary_modal_action,
    passive_effect_mode,
    simple_modal_actor,
    unresolved_active_may,
    written_authority_mode,
)
from .ownership import SourceRanges, contains
from .rule_passage import Capture, Passage
from .source import Anchor, Source
from .temporal_scope import sentence_regions

_WORD = r"[^\W\d_][\w’'‑-]*"
_ACTOR_WORD = rf"(?!(?:must|shall|may|who|whom|whose|from)\b){_WORD}"
_BEARER = rf"(?:the|an?|each|every|any|no)\s+(?:{_ACTOR_WORD}\s+){{0,8}}{_ACTOR_WORD}"
_PASSIVE_BEARER = rf"(?:{_BEARER}|(?:{_ACTOR_WORD}\s+){{0,4}}{_ACTOR_WORD}(?<=s))"
_FORCE = r"(?:(?:must|shall|may)(?:\s+not)?)"
_QUALIFIED_FORCE = rf"(?:{_FORCE}|{EXPRESS_PERMISSION}|{EXPRESS_POWER})"
_SCOPE_CUE = re.compile(
    r"\b(?:unless|except|otherwise|provided|if|where|when|subject\s+to|"
    r"only\s+if|despite|notwithstanding)\b",
    re.IGNORECASE,
)
_NESTED_QUALIFICATION = re.compile(
    r"\b(?:unless|except|if|where|when|provided\s+that|subject\s+to)\b", re.IGNORECASE
)
_LITERAL = re.compile(r'“[^”\r\n]+”|‘[^’\r\n]+’|"[^"\r\n]+"')
_ATTRIBUTED_VERB = (
    r"(?:say|says|state|states|specify|specifies|recite|recites|record|records|declare|declares|"
    r"certify|certifies|find|finds|believe|believes|determine|determines|"
    r"presume|presumes|be\s+satisfied|be\s+of\s+the\s+opinion|"
    r"(?:is|are)\s+(?:prima\s+facie\s+)?evidence|"
    r"contains?\s+(?:a|the)\s+statement)"
)
_ATTRIBUTION = re.compile(
    rf"(?P<actor>{_BEARER})\s+(?:(?P<force>{_FORCE})\s+)?"
    rf"(?:(?P<report>{_ATTRIBUTED_VERB})\s+(?:that|whether)\s+.+"
    r"|(?P<literal>contain|include|reproduce|set\s+out)\s+(?:the\s+)?(?:following\s+)?"
    r'(?:words|wording|text|statement)\s*[:—–]?\s*(?:“[^”]+”|‘[^’]+’|"[^"]+"))',
    re.IGNORECASE,
)
_RESTRICTED_BEARER = re.compile(
    rf"(?P<actor>{_BEARER}),\s*(?:other\s+than|excluding)\s+(?P<restriction>[^,;]+),"
    rf"\s*(?P<force>{_FORCE})\s+(?P<action>[^,;]+)",
    re.IGNORECASE,
)
_OFFENCE = re.compile(
    rf"(?P<condition>{_BEARER}\s+who\s+[^;:.!?]+?)\s+"
    r"(?P<effect>(?:commits|(?:is|shall\s+be)\s+guilty\s+of)\s+an?\s+offence)",
    re.IGNORECASE,
)
_EMBEDDED_PREDICATE = re.compile(r"\b(?:whether|shall|may|must)\b", re.IGNORECASE)
_LEADING_TEST = re.compile(
    r"(?P<cue>(?:if|where|when)\s+(?P<condition>[^,;:.!?]+)),\s*"
    rf"(?P<effect>(?P<actor>{_BEARER})\s+(?:(?:from\s+(?:whose|whom)|who|whose)\s+"
    rf"(?P<relative>[^,;:.!?]+?)\s+)?(?P<force>{_FORCE})\s+(?P<action>[^,;:.!?]+))",
    re.IGNORECASE,
)
_FINITE_ARM = re.compile(
    r"(?:\b(?:is|are|was|were|has|have|does|did|can)\s+\S|"
    r"\b(?:appears|applies|arrives|ceases|dies|escapes|expires|fails|"
    r"occurs|refuses|remains|returns)\b)",
    re.IGNORECASE,
)
_OPEN_END = re.compile(
    r"\b(?:and|or|nor|the|an?|of|to|by|at|with|without|if|is|are|was|were|has|have)$",
    re.IGNORECASE,
)
_QUALIFICATION_TAIL = (
    r"(?:,\s*|\s+)(?P<exception>(?P<join>unless|except|only\s+if|without)\s+"
    r"(?P<condition>[^,;:.!?]+))\."
)
_QUALIFIED_MODAL = re.compile(
    rf"(?P<effect>(?P<actor>{_BEARER})\s+(?P<force>{_QUALIFIED_FORCE})\s+(?P<action>[^,;:.!?]+?))"
    + _QUALIFICATION_TAIL,
    re.IGNORECASE,
)
_PASSIVE_PREDICATE = (
    rf"(?P<force>{PASSIVE_LEGAL_FORCE})\s+(?P<action>{PASSIVE_LEGAL_ACTION})"
)
_PASSIVE_OPENING = rf"(?P<actor>{_BEARER})\s+{_PASSIVE_PREDICATE}"
_QUALIFIED_PASSIVE_OPENING = rf"(?P<actor>{_PASSIVE_BEARER})\s+{_PASSIVE_PREDICATE}"
_QUALIFIED_PASSIVE = re.compile(
    rf"(?P<effect>{_QUALIFIED_PASSIVE_OPENING})" + _QUALIFICATION_TAIL,
    re.IGNORECASE,
)
_PLAIN_PASSIVE = re.compile(_PASSIVE_OPENING, re.IGNORECASE)
_PAST_PASSIVE = re.compile(
    rf"(?P<actor>{_BEARER})\s+(?:was|were|has\s+been|have\s+been)\s+"
    rf"{PASSIVE_LEGAL_PREDICATE}",
    re.IGNORECASE,
)
_LEGAL_PASSIVE_SCOPE = re.compile(
    r"\b(?:without|only|solely|unless|except)\b", re.IGNORECASE
)
_LEADING_EXCEPTION_CUE = (
    r"(?P<exception>(?P<join>unless|except)\s+(?P<condition>[^,;:.!?]+)),\s*"
)
_LEADING_PASSIVE_EXCEPTION = re.compile(
    _LEADING_EXCEPTION_CUE + rf"(?P<effect>{_QUALIFIED_PASSIVE_OPENING})\.",
    re.IGNORECASE,
)
_LEADING_EXCEPTION = re.compile(
    _LEADING_EXCEPTION_CUE
    + rf"(?P<effect>(?P<actor>{_BEARER})\s+(?P<force>{_QUALIFIED_FORCE})\s+(?P<action>[^,;:.!?]+))\.",
    re.IGNORECASE,
)
_CONSENT = (
    r"(?:(?:the|an?|prior|written|express)\s+){0,4}"
    r"(?:consent|approval|leave|authority|permission|authori[sz]ation)"
    r"(?:\s+in\s+writing)?\s+(?:of|from)\s+.+"
)
_ORDER = r"(?:an?|the)\s+(?:(?:written|express)\s+)?(?:order|warrant)\s+.+"
_AUTHORITY_TEST = re.compile(
    rf"(?:with\s+{_CONSENT}|(?:on|under)\s+{_ORDER})",
    re.IGNORECASE,
)
_BARE_AUTHORITY = re.compile(rf"(?:{_CONSENT}|{_ORDER})", re.IGNORECASE)
_NOMINAL_AUTHORITY = re.compile(
    rf"(?:of\s+|from\s+)?(?:(?:the|an?|any|his|her|their)\s+)?(?:{_WORD}\s+){{0,12}}{_WORD}",
    re.IGNORECASE,
)
_FINITE_AUTHORITY = re.compile(
    r"\b(?:is|are|was|were|has|have|does|do|acts?|consents?|approves?|gives?|"
    r"grants?|permits?|orders?|authori[sz]es?)\b",
    re.IGNORECASE,
)
_AUTHORITY_INTRODUCER = re.compile(r"(?:with|on|under)\s+", re.IGNORECASE)
_WRITTEN_CRITERION = re.compile(
    rf"{_BEARER}\s+(?:grants?|gives?|obtains?|bears?|contains?|permits?|forbids?|"
    r"authori[sz]es?|requires?)\s+\S.+",
    re.IGNORECASE,
)
_OVERRIDING_DIRECTION = re.compile(
    rf"{_BEARER}\s+(?:directs?|orders?)\s+otherwise", re.IGNORECASE
)
_PROOF_TEST = re.compile(
    r"it\s+is\s+(?:further\s+)?(?:proved|shown|established|demonstrated)\s+that\s+(.+)",
    re.IGNORECASE,
)
_FINITE_TRANSITIVE_TEST = re.compile(
    rf"(?P<subject>{_BEARER})\s+[a-z]{{2,}}(?<!s)s\s+{ACTIVE_OBJECT}.*",
    re.IGNORECASE,
)
_FINITE_AUTHORITY_TEST = re.compile(
    rf"{_BEARER}\s+{_FINITE_AUTHORITY.pattern}\s+\S.*", re.IGNORECASE
)
_TEST_CONNECTOR = re.compile(r"\s+(and|or)\s+", re.IGNORECASE)
_UNRESOLVED_TEST = re.compile(r"\b(?:but|nor|respectively|alternatively)\b", re.I)
_EVIDENCE_USE = re.compile(
    r"(?:(?P<forum>(?:in|at|on|for\s+the\s+purposes?\s+of)\s+[^,;:.!?]+),\s*)?"
    r"(?P<subject>(?:(?:the|an?|any|all|every|such|no)\s+[^,;:.!?]+?|"
    r"(?:certified\s+|written\s+|oral\s+)?(?:statements|documents|records|copies|certificates)))\s+"
    r"(?:(?:is|are|shall\s+be|is\s+not|are\s+not|shall\s+not\s+be)\s+"
    r"(?P<status>admissible|inadmissible|(?:prima\s+facie\s+)?(?:conclusive\s+)?evidence)"
    rf"|(?P<force>{PASSIVE_LEGAL_FORCE})\s+(?P<action>(?:be|being)\s+"
    r"(?:given|received|admitted|used|produced|tendered)"
    r"(?:\s+by\s+(?:the|an?)\s+(?:court|tribunal|judge|magistrate))?"
    r"\s+(?:in|as)\s+(?:(?:prima\s+facie|conclusive)\s+)?(?:evidence|proof)))"
    r"(?:\s+(?P<limit>[^,;:.!?]+))?",
    re.IGNORECASE,
)
_PROCEEDING = re.compile(
    r"(?:in|at|on)\s+(?:(?:an?|any|the|all|such|criminal|civil)\s+)*"
    r"(?:proceedings?|prosecutions?|trials?|hearings?|appeals?)\b"
    r"|for\s+the\s+purposes?\s+of\s+(?:this|section|subsection)\b",
    re.IGNORECASE,
)
_USE_LIMIT = re.compile(
    r"(?:only\s+|solely\s+)?(?:in|at|on|of|for|to|as|against|that|without)\s+\S",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class WrittenClaim:
    sentence: Passage
    effect: Passage
    mode: EffectMode
    condition: Passage | None = None
    cue: Passage | None = None
    qualification: Literal["exception", "necessary", "unresolved"] | None = None
    quote_condition: bool = False


def _bounded_quoted_test(test: str) -> bool:
    """Check the boundary of a proof or finite compound test without splitting its meaning."""
    proof = _PROOF_TEST.fullmatch(test)
    words = proof[1] if proof else test
    parts = _TEST_CONNECTOR.split(words)
    connectors = {word.casefold() for word in parts[1::2]}
    return (
        bool(proof or connectors)
        and len(connectors) <= 1
        and not _UNRESOLVED_TEST.search(words)
        and not _SCOPE_CUE.search(words)
        and not _EMBEDDED_PREDICATE.search(words)
        and all(
            complete_clause_fragment(arm)
            and not _OPEN_END.search(arm)
            and _finite_test_arm(arm)
            for arm in parts[::2]
        )
    )


def _finite_test_arm(arm: str) -> bool:
    if (
        _FINITE_ARM.search(arm)
        or _WRITTEN_CRITERION.fullmatch(arm)
        or _FINITE_AUTHORITY_TEST.fullmatch(arm)
    ):
        return True
    transitive = _FINITE_TRANSITIVE_TEST.fullmatch(arm)
    return bool(
        transitive
        and simple_modal_actor(transitive["subject"])
        and not contains_subject_predicate(transitive["subject"])
    )


def _qualified_claim(sentence: Passage) -> WrittenClaim | None:
    """Identify the operative force before deciding whether its test can be displayed."""
    patterns = (
        PASSIVE_AUTHORIZATION_BAR,
        NEGATIVE_PASSIVE_BAR,
        PASSIVE_TEST_BAR,
        NEGATIVE_PASSIVE_TEST_BAR,
        *PASSIVE_WITHOUT_BARS,
        _QUALIFIED_PASSIVE,
        _LEADING_PASSIVE_EXCEPTION,
        _QUALIFIED_MODAL,
        _LEADING_EXCEPTION,
    )
    for pattern in patterns:
        if match := pattern.fullmatch(sentence.text):
            break
    else:
        return None
    parts = Capture(sentence, match)
    actor, action = match["actor"], " ".join(match["action"].split())
    passive = "modal" in match.re.groupindex or match.re in (
        _QUALIFIED_PASSIVE,
        _LEADING_PASSIVE_EXCEPTION,
    )
    if "force" in match.re.groupindex:
        if not passive and not (
            valid_action(action)
            and ordinary_modal_action(action)
            and not has_separate_action(action)
            and not _SCOPE_CUE.search(action)
        ):
            return None
        join = " ".join(match["join"].casefold().split())
        force = match["force"]
        effect = parts["effect"]
    else:
        if _SCOPE_CUE.search(action):
            return None
        join = parts["exception"].text.split()[0].casefold()
        force = match["modal"]
        effect = sentence.slice(0, match.end("action"))
    force = " ".join(force.casefold().split())
    written_authority = (
        None if passive else written_authority_mode(actor, force, action)
    )
    if not passive and not written_authority and force == "may not":
        # A negative grant only supplies a bar when the corresponding action
        # could be a grant of legal authority.
        if effect_mode(actor, "may", action) != "permit" or unresolved_active_may(
            actor, action
        ):
            return None
        force = "must not"
    if passive and (
        _SCOPE_CUE.search(action)
        or _LEGAL_PASSIVE_SCOPE.search(action)
        or contains_subject_predicate(actor)
    ):
        return None
    mode = (
        passive_effect_mode(actor, force, action)
        if passive
        else written_authority
        or (effect_mode(actor, force, action) if re.fullmatch(_FORCE, force) else None)
    )
    if (
        not mode
        or not simple_modal_actor(actor)
        or (
            mode == "permit"
            and not written_authority
            and unresolved_active_may(actor, action)
        )
        or not complete_clause_fragment(action)
        or _LITERAL.search(sentence.text)
    ):
        return None
    condition, cue = parts["condition"], parts["exception"]
    test = " ".join(condition.text.split())
    authority = _AUTHORITY_TEST.fullmatch(test)
    overriding = bool(
        passive and join == "unless" and _OVERRIDING_DIRECTION.fullmatch(test)
    )
    if join == "without":
        if mode != "prohibit":
            return None
        authority = _BARE_AUTHORITY.fullmatch(test)
        # A clear choice of authorizers or instruments can stay in one atom.
        alternatives = re.split(r"\s+or\s+", test, flags=re.IGNORECASE)[1:]
        if any(
            not _BARE_AUTHORITY.fullmatch(part)
            and not (
                _NOMINAL_AUTHORITY.fullmatch(part)
                and not _FINITE_AUTHORITY.search(part)
            )
            for part in alternatives
        ):
            return None
    qualification: Literal["exception", "necessary"] = (
        "necessary" if join == "only if" else "exception"
    )
    if (
        (overriding or valid_condition("if " + test))
        and complete_clause_fragment(test)
        and (
            authority
            or overriding
            or join not in {"except", "without"}
            and (complete_simple_test(test) or _WRITTEN_CRITERION.fullmatch(test))
        )
        and not _OPEN_END.search(test)
        and not re.search(
            r"\b(?:and|nor|but)\b" if join == "without" else r"\b(?:and|or|nor|but)\b",
            test,
            re.IGNORECASE,
        )
        and (overriding or not _SCOPE_CUE.search(test))
    ):
        return WrittenClaim(sentence, effect, mode, condition, cue, qualification)
    if join in {"unless", "only if"} and _bounded_quoted_test(test):
        return WrittenClaim(
            sentence, effect, mode, condition, cue, qualification, quote_condition=True
        )
    # The outer predicate can be verified while the scope of a nested test is
    # still open. For ordinary active clauses, require a written nested cue.
    if join in {"unless", "except", "only if"} and (
        passive or _NESTED_QUALIFICATION.search(test) or _TEST_CONNECTOR.search(test)
    ):
        return WrittenClaim(sentence, effect, mode, condition, cue, "unresolved")
    return None


def _evidentiary_claim(sentence: Passage) -> WrittenClaim | None:
    """Keep the proceeding and proof purpose with a bounded evidentiary use."""
    body = sentence.slice(0, -1)
    if not (match := _EVIDENCE_USE.fullmatch(body.text)):
        return None
    forum, limit, subject = match["forum"], match["limit"], match["subject"]
    if (
        not (forum or limit)
        or (forum and not _PROCEEDING.match(forum))
        or (limit and not _USE_LIMIT.match(limit))
        or _SCOPE_CUE.search(body.text)
        or EVIDENTIARY_EVENT_CUE.search(body.text)
        or _LITERAL.search(body.text)
        or _EMBEDDED_PREDICATE.search(subject)
        or re.search(r"\b(?:is|are|shall|may|must)\b", limit or "", re.IGNORECASE)
        or not simple_modal_actor(subject)
        or not complete_clause_fragment(body.text)
    ):
        return None
    mode: EffectMode
    if match["status"]:
        if re.match(r"no\b", subject, re.IGNORECASE):
            return None
        mode = "state"
    else:
        resolved = passive_effect_mode(
            subject, match["force"], " ".join(match["action"].split())
        )
        if resolved is None:
            return None
        mode = resolved
    return WrittenClaim(sentence, body, mode)


def _plain_passive_claim(sentence: Passage) -> WrittenClaim | None:
    body = sentence.slice(0, -1)
    if (
        _SCOPE_CUE.search(body.text)
        or _LEGAL_PASSIVE_SCOPE.search(body.text)
        or _LITERAL.search(body.text)
        or EVIDENTIARY_EVENT_CUE.search(body.text)
        or not complete_clause_fragment(body.text)
    ):
        return None
    if (match := _PLAIN_PASSIVE.fullmatch(body.text)) and re.match(
        r"is\b|are\b", match["force"], re.IGNORECASE
    ):
        mode = passive_effect_mode(
            match["actor"], match["force"], " ".join(match["action"].split())
        )
    elif match := _PAST_PASSIVE.fullmatch(body.text):
        mode = "state"
    else:
        return None
    if not mode or not simple_modal_actor(match["actor"]):
        return None
    return WrittenClaim(sentence, body, mode)


def leading_claim(sentence: Passage) -> WrittenClaim | None:
    """Read a complete conditional before attempting to divide its test."""
    body = sentence.slice(0, -1)
    if not (match := _LEADING_TEST.fullmatch(body.text)):
        return None
    parts = Capture(body, match)
    test, action = parts["condition"], parts["action"]
    if (
        not re.search(r"\b(?:and|or)\b", test.text, re.IGNORECASE)
        or _SCOPE_CUE.search(test.text + " " + action.text)
        or _LITERAL.search(body.text)
        or _OPEN_END.search(action.text)
        or not all(
            _FINITE_ARM.search(arm) and not _OPEN_END.search(arm)
            for arm in re.split(r"\s+(?:and|or)\s+", test.text, flags=re.IGNORECASE)
        )
    ):
        return None
    # Wider qualified actors have their own recognizers. The relative here
    # refers back to the already stated test without introducing another modal.
    relative = match["relative"]
    if relative and (
        _SCOPE_CUE.search(relative)
        or re.search(r"\b(?:shall|may|must)\b", relative, re.IGNORECASE)
        or not re.search(r"\b(?:that|such)\s+\w+\b", relative, re.IGNORECASE)
    ):
        return None
    mode = effect_mode(match["actor"], match["force"], action.text)
    if mode == "permit" and unresolved_active_may(match["actor"], action.text):
        return None
    return (
        WrittenClaim(sentence, parts["effect"], mode, test, parts["cue"])
        if mode in {"require", "permit", "prohibit"}
        else None
    )


def written_claim(sentence: Passage) -> WrittenClaim | None:
    """Establish a bounded assertion and the source wording that governs it."""
    body = sentence.slice(0, -1)
    if match := _ATTRIBUTION.fullmatch(body.text):
        if _SCOPE_CUE.search(body.text) and not match["literal"]:
            return None
        # The embedded modal describes content and does not classify the outer verb.
        action = match["report"] or match["literal"]
        mode = (
            effect_mode(match["actor"], match["force"], action)
            if match["force"]
            else "state"
        )
        return WrittenClaim(sentence, body, mode) if mode else None
    if match := _RESTRICTED_BEARER.fullmatch(body.text):
        mode = effect_mode(match["actor"], match["force"], match["action"])
        if mode and not _SCOPE_CUE.search(match["restriction"] + " " + match["action"]):
            return WrittenClaim(sentence, body, mode)
    if match := _OFFENCE.fullmatch(body.text):
        condition = Capture(body, match)["condition"]
        if not any(
            pattern.search(condition.text)
            for pattern in (_SCOPE_CUE, _LITERAL, _EMBEDDED_PREDICATE)
        ):
            return WrittenClaim(
                sentence, Capture(body, match)["effect"], "state", condition, condition
            )
    return (
        _qualified_claim(sentence)
        or _evidentiary_claim(sentence)
        or _plain_passive_claim(sentence)
        or leading_claim(sentence)
    )


def source_claims(source: Source) -> tuple[WrittenClaim, ...]:
    if len(source.text) > MAX_RULE_CHARACTERS:
        return ()
    return tuple(
        claim
        for sentence in sentence_regions(source.text)
        if (claim := written_claim(sentence))
    )


def _complete_effect(
    node: Effect,
    claim: WrittenClaim,
    parent: Node | None,
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> bool:
    body = ranges.span(claim.sentence.slice(0, -1))
    if node.mode != claim.mode:
        return False
    if claim.qualification:
        return isinstance(parent, Qualified) and _matches_qualification(
            claim, node, parent, nodes, ranges
        )
    if parent is None and ranges.covers(node.anchors, body):
        return True  # The entire proposition, including its subject, is quoted.
    if (
        not claim.condition
        or not isinstance(parent, Conditional)
        or parent.otherwise
        or parent.then.to != node.id
    ):
        return False
    guard = nodes[parent.condition.to]
    effect, condition = ranges.span(claim.effect), ranges.span(claim.condition)
    grouped = isinstance(guard, (All, Any))
    if not grouped and not (
        isinstance(guard, Atom)
        and ranges.covers(guard.anchors, condition)
        and ranges.covers(parent.condition.anchors, condition)
    ):
        return False
    extent = ranges.span(claim.sentence)
    return (
        ranges.covers(node.anchors, effect)
        and ranges.covers(parent.then.anchors, effect)
        and all(
            contains(extent, a)
            for a in (*guard.anchors, *parent.condition.anchors, *parent.then.anchors)
        )
    )


def _matches_qualification(
    claim: WrittenClaim,
    effect: Effect,
    owner: Qualified,
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> bool:
    if not claim.condition or not claim.cue:
        return False
    if claim.qualification == "unresolved":
        return False
    if owner.target.to != effect.id or len(owner.modifiers) != 1:
        return False
    (link,) = owner.modifiers
    modifier = nodes[link.to]
    if not isinstance(modifier, ExceptionModifier) or modifier.target.to != effect.id:
        return False
    clause = ranges.span(claim.effect)
    cue = ranges.span(claim.cue)
    test = ranges.span(claim.condition)
    connective = ranges.span(
        claim.cue.slice(0, claim.condition.start - claim.cue.start)
    )
    extent = ranges.span(claim.sentence)
    guard = nodes[modifier.condition.to]
    if not (
        ranges.covers(effect.anchors, clause)
        and ranges.covers(owner.target.anchors, clause)
        and all(contains(clause, a) for a in (*effect.anchors, *owner.target.anchors))
        and ranges.covers(modifier.target.anchors, connective)
        and all(
            contains(extent, a)
            for a in (*modifier.target.anchors, *modifier.condition.anchors)
        )
        and ranges.covers(modifier.anchors, cue)
        and ranges.covers(link.anchors, cue)
    ):
        return False
    if claim.qualification == "exception" and isinstance(guard, Atom):
        return _matches_exception_atom(
            claim.condition, cue, connective, modifier, guard, ranges
        )
    if claim.quote_condition and claim.qualification == "exception":
        return False
    if not ranges.covers(modifier.condition.anchors, test):
        return False
    if claim.qualification == "necessary":
        if not isinstance(guard, Not) or not (
            ranges.covers(guard.operand.anchors, test)
            and all(contains(test, a) for a in guard.operand.anchors)
        ):
            return False
        guard = nodes[guard.operand.to]
    elif isinstance(guard, Not):
        # The old explicit copular form cites the negation on the operand link
        # and the remaining words on the atom.
        atom = nodes[guard.operand.to]
        if not (
            isinstance(atom, Atom)
            and len(guard.operand.anchors) == 1
            and contains(test, negation := guard.operand.anchors[0])
            and ranges.source.recover_text(negation).casefold() == "not"
            and all(
                contains(test, a)
                and (a.end <= negation.start or a.start >= negation.end)
                for a in atom.anchors
            )
            and ranges.covers(
                tuple(sorted((*atom.anchors, negation), key=lambda a: a.start)), test
            )
        ):
            return False
        return all(contains(cue, a) for a in guard.anchors) and ranges.covers(
            guard.anchors, test
        )
    if claim.quote_condition and not isinstance(guard, Atom):
        return False
    return (
        isinstance(guard, (Atom, All, Any))
        and ranges.covers(guard.anchors, test)
        and all(contains(cue, a) for a in guard.anchors)
    )


def _matches_exception_atom(
    condition: Passage,
    cue: Anchor,
    connective: Anchor,
    modifier: ExceptionModifier,
    atom: Atom,
    ranges: SourceRanges,
) -> bool:
    test = ranges.span(condition)
    link = modifier.condition.anchors
    if ranges.covers(atom.anchors, test) and ranges.covers(link, test):
        return all(contains(cue, a) for a in atom.anchors)

    # The local link may supply an authority phrase's introducer. The node
    # still has to show the complete authority, including its qualifications.
    if ranges.source.recover_text(connective).casefold() == "without":
        return (
            ranges.covers(atom.anchors, test)
            and all(contains(test, a) for a in atom.anchors)
            and all(contains(cue, a) for a in link)
            and ranges.covers(link, connective)
        )
    prefix = _AUTHORITY_INTRODUCER.match(condition.text)
    if not prefix or not _AUTHORITY_TEST.fullmatch(" ".join(condition.text.split())):
        return False
    introducer = ranges.span(condition.slice(0, prefix.end()))
    authority = ranges.span(condition.slice(prefix.end()))
    return (
        all(contains(cue, a) for a in link)
        and ranges.covers(link, introducer)
        and all(contains(test, a) for a in atom.anchors)
        and ranges.covers(atom.anchors, authority)
    )


def check_claim_scope(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> frozenset[Passage]:
    claims = source_claims(source)
    if not claims:
        return frozenset()
    ranges = SourceRanges(source)
    nodes = {node.id: node for node in artifact.nodes}
    owners = {link.to: node for node in nodes.values() for _, link in containment(node)}
    verified_qualifications: set[Passage] = set()
    for claim in claims:
        extent = ranges.span(claim.sentence)
        if any(contains(span, extent) for span in excluded):
            continue
        for node in nodes.values():
            if not isinstance(node, Effect) or not any(
                contains(extent, span) for span in node.anchors
            ):
                continue
            if not all(contains(extent, span) for span in node.anchors) or (
                not _complete_effect(node, claim, owners.get(node.id), nodes, ranges)
            ):
                raise CompilerError(
                    Diagnostic(
                        "EVIDENCE_ASSERTION",
                        f"An effect in bytes [{extent.start}, {extent.end}) must preserve "
                        + _required_evidence(claim, node),
                        node_id=node.id,
                        source_id=source.id,
                    )
                )
            if claim.qualification:
                verified_qualifications.add(claim.sentence)
    return frozenset(verified_qualifications)


def _required_evidence(claim: WrittenClaim, node: Effect) -> str:
    if claim.qualification == "unresolved" and node.mode == claim.mode:
        return "the unresolved governing qualification as a warning on the affected clause."
    if claim.qualification:
        return "the written legal force and its governing qualification."
    return "the enclosing assertion, bearer, legal force, and governing limits."
