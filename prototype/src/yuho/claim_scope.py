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
    Issue,
    Link,
    Node,
    Not,
    Qualified,
    Reference,
    SubjectTo,
    containment,
)
from .citations import (
    CONTEXT_CITATION,
    OTHER_PROVISION,
    REPORTING_VERB,
    exact_citation,
    inscription_literal,
)
from .coordinated import has_separate_action, valid_action, valid_condition
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS
from .modal import (
    ACTOR_WORD,
    EVIDENTIARY_EVENT_CUE,
    EXPRESS_PERMISSION,
    EXPRESS_POWER,
    MODAL_VERB,
    NEGATIVE_PASSIVE_BAR,
    NEGATIVE_PASSIVE_TEST_BAR,
    PASSIVE_AUTHORIZATION_BAR,
    PASSIVE_LEGAL_ACTION,
    PASSIVE_LEGAL_FORCE,
    PASSIVE_LEGAL_PREDICATE,
    PASSIVE_TEST_BAR,
    PASSIVE_WITHOUT_BARS,
    REQUEST_REPORT,
    WRITTEN_BEARER,
    EffectMode,
    bounded_claims,
    complete_clause_fragment,
    complete_finite_test,
    complete_simple_test,
    complete_transitive_test,
    contains_subject_predicate,
    copular_mode,
    effect_mode,
    ordinary_modal_action,
    passive_effect_mode,
    simple_modal_actor,
    unresolved_active_may,
    written_authority_mode,
)
from .numbered_scope import numbered_parts
from .ownership import SourceRanges, contains, overlaps
from .provision_parts import Detail, Proposition
from .quantity_wording import NUMBER_WORDING
from .rule_passage import Capture, Passage
from .source import Anchor, Source
from .temporal_scope import sentence_regions, temporal_frame

_WORD = r"[^\W\d_][\w’'‑-]*"
_BEARER = WRITTEN_BEARER
_PASSIVE_BEARER = rf"(?:{_BEARER}|(?:{ACTOR_WORD}\s+){{0,4}}{ACTOR_WORD}(?<=s))"
_FORCE = r"(?:(?:must|shall|may)(?:\s+not)?)"
_QUALIFIED_FORCE = rf"(?:{_FORCE}|{EXPRESS_PERMISSION}|{EXPRESS_POWER})"
_FORMAL_MODAL = re.compile(
    rf"(?P<actor>.+?)\s+(?P<force>{_QUALIFIED_FORCE})\s+(?P<action>.+)", re.I | re.S
)
_APPOINTED_BEARER = re.compile(
    rf"(?P<office>{_BEARER})\s+(?:appointed|charged|constituted|designated|established)\s+"
    r"(?:by|under|with|for)\s+[^,;.!?]+",
    re.I,
)
_BEARER_JOIN = re.compile(r",?\s+and\s+(?=(?:the|an?|each|every|any)\s)", re.I)
_DELEGATED_ACT = re.compile(
    r"(?:make|adopt|amend|issue|revoke)\s+(?:(?:the|such|any|a|an)\s+)?"
    r"(?:rules?|regulations?|by[ -]?laws?|practice\s+directions?)"
    r"(?:\s+(?:as|governing|prescribing|concerning|regulating|relating\s+to|"
    r"for|with\s+respect\s+to|to)\s+[^:;.!?—–]+)?",
    re.I,
)
_WRITTEN_AMOUNT = (
    rf"(?:{NUMBER_WORDING})(?:\s+(?:hundred|thousand|million)"
    rf"(?:\s+(?:and\s+)?(?:{NUMBER_WORDING}))?){{0,3}}\s+{_WORD}(?:\s+{_WORD})?"
)
_CONVICTION_LIABILITY = re.compile(
    rf"(?P<actor>{_BEARER})\s+(?P<force>(?:is|are)\s+liable\s+on\s+conviction\s+to)\s+"
    rf"(?P<action>a\s+fine(?:\s+(?:of|not\s+exceeding)\s+"
    rf"(?:(?:S?\$)?\d[\d,]*|{_WRITTEN_AMOUNT}))?)",
    re.I,
)
_INSCRIPTION_PLACEMENT = re.compile(r"(?:on|onto|in|at|above|below)\s+[^;:!?]+", re.I)
_OPERATIVE_MODAL = re.compile(
    rf"(?P<actor>{_BEARER})\s+(?P<force>{_QUALIFIED_FORCE})\s+(?P<action>[^,;:.!?]+)",
    re.I,
)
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
    rf"(?:{REPORTING_VERB}|recite|recites|find|finds|believe|believes|determine|determines|"
    r"presume|presumes|be\s+satisfied|be\s+of\s+the\s+opinion|"
    r"(?:is|are)\s+(?:prima\s+facie\s+)?evidence|"
    r"contains?\s+(?:a|the)\s+statement)"
)
_REPORT_COMPLEMENT = re.compile(
    rf"(?P<holder>{_BEARER})\s+(?:"
    rf"{_ATTRIBUTED_VERB}|(?:is|are)\s+satisfied|"
    rf"(?:has|have)\s+(?:said|stated|recorded|certified|found|determined|reported))"
    rf"(?:\s+that\s+(?P<content>.+)|\s*:?\s*(?P<quote>{_LITERAL.pattern}))",
    re.IGNORECASE,
)
_TEST_WORDING = rf"(?:{_LITERAL.pattern}|[^,;:.!?“”‘\"])+"
_PROTECTED_LEADING = re.compile(
    rf"(?P<cue>if|where|when|unless|subject\s+to)\s+"
    rf"(?P<condition>{_TEST_WORDING}),\s*(?P<effect>[^,;:.!?]+)",
    re.IGNORECASE,
)
_PROTECTED_TRAILING = re.compile(
    rf"(?P<effect>[^,;:.!?]+?)\s+(?P<cue>only\s+(?:if|when)|if|unless|subject\s+to)\s+"
    rf"(?P<condition>{_TEST_WORDING})",
    re.IGNORECASE,
)
_CONTEXTUAL_EFFECT = re.compile(
    r"(?P<context>(?:under|for\s+the\s+purposes?\s+of)\s+[^,;:.!?]+),\s*"
    r"(?P<effect>[^;:.!?]+)",
    re.IGNORECASE,
)
_CONTEXTUAL_TRIGGER = re.compile(
    r"(?P<cue>if|where|when)(?:\s*,\s*|\s+)"
    r"(?P<context>under\s+[^,;:.!?]+),\s*(?P<event>[^,;:.!?]+),\s*"
    r"(?P<effect>[^,;:.!?]+)",
    re.IGNORECASE,
)
_PASSIVE_AUTHORITY_TRIGGER = re.compile(
    rf"(?P<cue>if|where|when)\s+(?P<event>{_BEARER}\s+"
    r"(?:(?:is|are|was|were)|(?:has|have)\s+been)\s+(?:\w+(?:ed|en)|made|given))\s+"
    r"(?P<context>under\s+[^,;:.!?]+),\s*(?P<effect>[^,;:.!?]+)",
    re.IGNORECASE,
)
_PURPOSE_TREATMENT = re.compile(
    r"(?:the|an?|any|each|every)\s+[\w’'‑,\s-]+?\s+may\s+be\s+"
    r"(?:treated|regarded|admitted|received|used)\s+(?:as|in)\s+\S.+",
    re.IGNORECASE,
)
_PROVISION_DESIGNATOR = r"(?:section|subsection|article|regulation|rule|paragraph)"
_REFERENCE_TEST = re.compile(
    r"(?:the\s+(?:conditions?|requirements?|criteria)\s+(?:of|in|under)\s+"
    rf"(?P<criterion>{_PROVISION_DESIGNATOR}\s+.+?)\s+"
    r"(?:is|are|has\s+been|have\s+been)\s+(?:met|satisfied|fulfilled)"
    rf"|(?P<applicability>{_PROVISION_DESIGNATOR}\s+.+?)\s+applies)",
    re.IGNORECASE | re.DOTALL,
)
_QUOTED_END = str.maketrans({".": "_", "!": "_", "?": "_"})
# Stop at the first reporting verb. Its complement can itself report a duty.
_ATTRIBUTION = re.compile(
    rf"(?P<actor>(?:the|an?|each|every|any|no)\s+{ACTOR_WORD}(?:\s+{ACTOR_WORD}){{0,8}}?)"
    rf"\s+(?:(?P<force>{PASSIVE_LEGAL_FORCE})\s+)?"
    rf"(?:(?P<report>{_ATTRIBUTED_VERB})\s+(?:that|whether)\s+.+"
    r"|(?P<literal>contain|include|reproduce|set\s+out)\s+(?:the\s+)?(?:following\s+)?"
    r'(?:words|wording|text|statement)\s*[:—–]?\s*(?:“[^”]+”|‘[^’]+’|"[^"]+"))',
    re.IGNORECASE | re.DOTALL,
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
class OperativeIdentity:
    bearer: Passage
    force: Passage
    action: Passage
    mode: EffectMode


@dataclass(frozen=True, slots=True)
class WrittenClaim:
    sentence: Passage
    effect: Passage
    mode: EffectMode | None
    condition: Passage | None = None
    cue: Passage | None = None
    qualification: (
        Literal["exception", "necessary", "subject_to", "unresolved"] | None
    ) = None
    quote_condition: bool = False
    protected_condition: bool = False
    reference: Passage | None = None
    companion: bool = False
    citation_context: Passage | None = None
    identity: OperativeIdentity | None = None


def _formal_bearers(text: str) -> bool:
    for phrase in _BEARER_JOIN.split(text):
        phrase = phrase.rstrip(",").strip()
        description = _APPOINTED_BEARER.fullmatch(phrase)
        office = description["office"] if description else phrase
        if not (
            re.fullmatch(_BEARER, office, re.I)
            and simple_modal_actor(office)
            and not contains_subject_predicate(office)
        ):
            return False
    return bool(text)


def _inscription_action(action: str) -> bool:
    literal = inscription_literal(action)
    if not literal:
        return False
    start, end = literal
    tail = action[end:].strip()
    outside = action[:start] + " " + tail
    return not tail or bool(
        _INSCRIPTION_PLACEMENT.fullmatch(tail)
        and not MODAL_VERB.search(outside)
        and not _SCOPE_CUE.search(outside)
        and not _OPEN_END.search(outside)
        and not has_separate_action(outside)
    )


def _formal_identity(effect: Passage) -> OperativeIdentity | None:
    if match := _CONVICTION_LIABILITY.fullmatch(effect.text):
        if not _formal_bearers(match["actor"]) or _OPEN_END.search(match["action"]):
            return None
        parts = Capture(effect, match)
        return OperativeIdentity(
            parts["actor"], parts["force"], parts["action"], "state"
        )
    match = _FORMAL_MODAL.fullmatch(effect.text)
    if not match or not _formal_bearers(match["actor"]):
        return None
    action = " ".join(match["action"].split())
    inscription = _inscription_action(action)
    if not inscription and not (
        _DELEGATED_ACT.fullmatch(action)
        and not has_separate_action(action)
        and not _SCOPE_CUE.search(action)
        and not _OPEN_END.search(action)
    ):
        return None
    # A determiner and written office description identify the bearer. The
    # rulemaking predicate supplies the legal sense of the matrix modal. A
    # subordinate modal can describe the written subject matter of that power.
    force = " ".join(match["force"].casefold().split())
    parts = Capture(effect, match)
    if (
        inscription
        and force in {"may", "may not"}
        and unresolved_active_may(match["actor"], action)
    ):
        return None
    if force == "may not":
        mode: EffectMode | None = (
            None if match["actor"].casefold().startswith("no ") else "prohibit"
        )
    elif re.fullmatch(_FORCE, force):
        # Classify the modal using the identified action head. Embedded
        # content stays in the original action span for the evidence check.
        mode = effect_mode(match["actor"], force, action.split()[0])
    else:
        mode = written_authority_mode(match["actor"], force, action)
    return (
        OperativeIdentity(parts["actor"], parts["force"], parts["action"], mode)
        if mode
        else None
    )


def _reported_test(test: str) -> bool:
    match = _REPORT_COMPLEMENT.fullmatch(test)
    if not match or contains_subject_predicate(match["holder"]):
        return False
    if match["quote"] or _LITERAL.fullmatch(match["content"]):
        return True
    content = match["content"]
    return bool(
        not _LITERAL.search(content)
        and not _OPEN_END.search(content)
        and complete_clause_fragment(content)
        and (_finite_test_arm(content) or _OPERATIVE_MODAL.fullmatch(content))
    )


def _condition_reference(condition: Passage, connective: str) -> Passage | None:
    if connective == "subject to":
        reference = condition
    elif match := _REFERENCE_TEST.fullmatch(condition.text):
        reference = Capture(condition, match)[
            "criterion" if match["criterion"] else "applicability"
        ]
    else:
        return None
    if OTHER_PROVISION.fullmatch(reference.text):
        return reference
    if exact_citation(reference.text):
        return reference
    return None


def _operative_mode(effect: Passage) -> EffectMode | None:
    passive = _PLAIN_PASSIVE.fullmatch(effect.text)
    match = passive or _OPERATIVE_MODAL.fullmatch(effect.text)
    if not match:
        return None
    actor, force, action = match["actor"], match["force"], match["action"]
    force = " ".join(force.casefold().split())
    action = " ".join(action.split())
    if (
        contains_subject_predicate(actor)
        or not simple_modal_actor(actor)
        or _SCOPE_CUE.search(action)
        or not complete_clause_fragment(action)
    ):
        return None
    if passive:
        return passive_effect_mode(actor, force, action)
    if not (
        valid_action(action)
        and ordinary_modal_action(action)
        and not has_separate_action(action)
    ):
        return None
    if authority := written_authority_mode(actor, force, action):
        return authority
    if not re.fullmatch(_FORCE, force):
        return None
    if force in {"may", "may not"} and unresolved_active_may(actor, action):
        return None
    if force == "may not":
        return "prohibit" if effect_mode(actor, "may", action) == "permit" else None
    return effect_mode(actor, force, action)


def _protected_claim(sentence: Passage) -> WrittenClaim | None:
    body = sentence.slice(0, -1)
    for pattern in (_PROTECTED_LEADING, _PROTECTED_TRAILING):
        match = pattern.fullmatch(body.text)
        if not match:
            continue
        parts = Capture(body, match)
        condition, effect = parts["condition"], parts["effect"]
        connective = " ".join(match["cue"].casefold().split())
        reference = _condition_reference(condition, connective)
        if not reference and (
            connective == "subject to" or not _reported_test(condition.text)
        ):
            continue
        cue = body.slice(match.start("cue"), match.end("condition"))
        if not (
            _OPERATIVE_MODAL.fullmatch(effect.text)
            or _PLAIN_PASSIVE.fullmatch(effect.text)
        ):
            # Other assertion families, such as a relative clause introducing
            # an offence, retain their own matrix-predicate check.
            continue
        mode = _operative_mode(effect)
        qualification: (
            Literal["exception", "necessary", "subject_to", "unresolved"] | None
        )
        if (
            connective == "subject to"
            and mode is None
            and not OTHER_PROVISION.fullmatch(condition.text)
        ):
            continue
        if mode is None:
            qualification = "unresolved"
        elif connective == "unless":
            qualification = "exception"
        elif connective in {"only if", "only when"}:
            qualification = "necessary"
        elif connective == "subject to":
            qualification = "subject_to"
        else:
            qualification = None
        return WrittenClaim(
            sentence,
            effect,
            mode,
            condition,
            cue,
            qualification,
            quote_condition=True,
            protected_condition=True,
            reference=reference,
        )
    return None


def _contextual_claim(sentence: Passage) -> WrittenClaim | None:
    body = sentence.slice(0, -1)
    match = (
        _CONTEXTUAL_TRIGGER.fullmatch(body.text)
        or _PASSIVE_AUTHORITY_TRIGGER.fullmatch(body.text)
        or _CONTEXTUAL_EFFECT.fullmatch(body.text)
    )
    if not match:
        return None
    parts = Capture(body, match)
    context, effect = parts["context"], parts["effect"]
    if not (opening := CONTEXT_CITATION.fullmatch(context.text)):
        return None
    reference = _condition_reference(
        Capture(context, opening)["citation"], "subject to"
    )
    if not reference:
        return None
    identity = _formal_identity(effect)
    mode = identity.mode if identity else _operative_mode(effect)
    effect_text = " ".join(effect.text.split())
    if (
        mode is None
        and opening["role"].casefold().startswith("for")
        and (treatment := _PURPOSE_TREATMENT.fullmatch(effect_text))
        and not _SCOPE_CUE.search(effect_text)
        and len(re.findall(r"\b(?:may|must|shall)\b", treatment[0], re.I)) == 1
    ):
        # This is a permission to use the written subject in the stated way.
        # The syntax supplies no bearer for the passive permission.
        mode = "permit"
    if (
        mode is None
        and (frame := temporal_frame(effect, delimited=True))
        and (frame.mode in {"require", "prohibit"} and frame.effect == (effect,))
    ):
        mode = frame.mode
    if mode is None:
        # A recognized citation does not establish the force of its host clause.
        return None
    condition = cue = None
    if match.re in {_CONTEXTUAL_TRIGGER, _PASSIVE_AUTHORITY_TRIGGER}:
        event = parts["event"]
        if not complete_finite_test(" ".join(event.text.split())):
            return None
        extent = max(match.end("context"), match.end("event"))
        condition = body.slice(
            min(match.start("context"), match.start("event")), extent
        )
        cue = body.slice(0, extent)
    return WrittenClaim(
        sentence,
        effect,
        mode,
        condition,
        cue,
        quote_condition=condition is not None,
        protected_condition=True,
        reference=reference,
        citation_context=context,
        identity=identity,
    )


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
    return bool(
        _FINITE_ARM.search(arm)
        or _WRITTEN_CRITERION.fullmatch(arm)
        or _FINITE_AUTHORITY_TEST.fullmatch(arm)
        or complete_transitive_test(arm)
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


def evidentiary_use(sentence: Passage) -> Proposition | None:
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
    p = Capture(body, match)
    head = body.slice(
        match.start("subject"), match.end("status" if match["status"] else "action")
    )
    details = []
    if forum:
        details.append(Detail("setting", p["forum"]))
    if limit:
        details.append(Detail("evidential scope", p["limit"]))
    return Proposition(sentence, mode, (), (sentence,), head, tuple(details))


def _evidentiary_claim(sentence: Passage) -> WrittenClaim | None:
    if use := evidentiary_use(sentence):
        return WrittenClaim(sentence, sentence.slice(0, -1), use.mode)
    return None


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


def reporting_instruction(sentence: Passage) -> Proposition | None:
    """Keep the instruction to report separate from the words to report."""
    if not sentence.text.endswith(".") or re.search(r"[.!?]\s", sentence.text[:-1]):
        return None
    if not (match := _ATTRIBUTION.fullmatch(sentence.text)) or (
        not match["force"]
        or not match["report"]
        or not re.fullmatch(REPORTING_VERB, match["report"], re.IGNORECASE)
        or _SCOPE_CUE.search(sentence.text)
        or not (mode := copular_mode(match["actor"], match["force"]))
    ):
        return None
    if prefix := REQUEST_REPORT.match(match["actor"]):
        words = sentence.slice(prefix.end())
        if not re.fullmatch(_BEARER, match["actor"][prefix.end() :], re.IGNORECASE):
            return None
        return Proposition(
            sentence,
            "state",
            (),
            (sentence,),
            sentence.slice(0, prefix.end()),
            (Detail("reported words", words),),
        )
    if contains_subject_predicate(match["actor"]):
        return None
    end = match.end("report")
    return Proposition(
        sentence,
        mode,
        (),
        (sentence,),
        sentence.slice(0, end),
        (Detail("content", sentence.slice(end)),),
    )


def written_claim(sentence: Passage) -> WrittenClaim | None:
    """Establish a bounded assertion and the source wording that governs it."""
    body = sentence.slice(0, -1)
    if (identity := _formal_identity(body)) and inscription_literal(
        identity.action.text
    ):
        return WrittenClaim(sentence, body, identity.mode, identity=identity)
    if match := _ATTRIBUTION.fullmatch(body.text):
        if _SCOPE_CUE.search(body.text) and not match["literal"]:
            return None
        # The embedded modal describes content and does not classify the outer verb.
        action = match["report"] or match["literal"]
        copular = match["force"] and not MODAL_VERB.match(match["force"])
        mode: EffectMode | None
        if not match["force"] or REQUEST_REPORT.match(match["actor"]):
            mode = "state"
        elif contains_subject_predicate(match["actor"]):
            return None
        elif copular:
            mode = copular_mode(match["actor"], match["force"])
        else:
            mode = effect_mode(match["actor"], match["force"], action)
        # A reporting instruction or presumption includes the final stop
        # in the projected content. Keep that range within the effect.
        return (
            WrittenClaim(sentence, sentence if copular else body, mode)
            if mode
            else None
        )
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
    claim = (
        _contextual_claim(sentence)
        or _protected_claim(sentence)
        or _qualified_claim(sentence)
        or _evidentiary_claim(sentence)
        or _plain_passive_claim(sentence)
        or leading_claim(sentence)
    )
    if claim is None and identity:
        return WrittenClaim(sentence, body, identity.mode, identity=identity)
    return claim


def source_claims(source: Source) -> tuple[WrittenClaim, ...]:
    if len(source.text) > MAX_RULE_CHARACTERS:
        return ()
    text = source.text
    # A stop inside a complete quotation cannot close the governing sentence.
    masked = _LITERAL.sub(lambda part: part[0].translate(_QUOTED_END), text)
    sentences = tuple(
        Passage(region.start, text[region.start : region.start + len(region.text)])
        for region in sentence_regions(masked)
    )
    found = [written_claim(sentence) for sentence in sentences]
    result = tuple(claim for claim in found if claim is not None)
    if len(result) != len(sentences) and any(
        c.protected_condition or c.identity for c in result
    ):
        # A simple independent sentence beside a protected condition still
        # needs its own force and its own evidence.
        completed = []
        for sentence, claim in zip(sentences, found, strict=True):
            if claim is None:
                direct = bounded_claims(sentence.text)
                if len(direct) != 1 or direct[0][1] is None:
                    return result
                words, mode = direct[0]
                if "test" in words.re.groupindex and words["test"] is not None:
                    return result
                claim = WrittenClaim(
                    sentence, sentence.slice(0, -1), mode, companion=True
                )
            completed.append(claim)
        return tuple(completed)
    return result


def _holds_reference(
    anchor: Anchor, link: Link, nodes: dict[str, Node], ranges: SourceRanges
) -> bool:
    node = nodes[link.to]
    return (
        isinstance(node, Reference)
        and (node.resolution != "local" or bool(numbered_parts(ranges.source)[1]))
        and ranges.covers(node.anchors, anchor)
        and all(contains(anchor, a) for a in node.anchors)
    )


def _guard_reference(
    claim: WrittenClaim, guard: Atom, nodes: dict[str, Node], ranges: SourceRanges
) -> bool:
    if claim.reference is None:
        return True
    anchor = ranges.span(claim.reference)
    if claim.citation_context is not None:
        return _contextual_reference_complete(claim, guard, nodes, ranges)
    return any(
        ranges.covers(link.anchors, anchor)
        and _holds_reference(anchor, link, nodes, ranges)
        for link in guard.references
    )


def _citation_has_one_owner(
    owner: Atom | Effect, citation: Anchor, nodes: dict[str, Node], ranges: SourceRanges
) -> bool:
    return not any(
        other.id != owner.id
        and isinstance(other, (Atom, Effect))
        and any(
            _holds_reference(citation, link, nodes, ranges) for link in other.references
        )
        for other in nodes.values()
    )


def _contextual_reference_complete(
    claim: WrittenClaim,
    owner: Atom | Effect,
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> bool:
    assert claim.citation_context is not None and claim.reference is not None
    reference = ranges.span(claim.reference)
    context = ranges.span(claim.citation_context)
    return _citation_has_one_owner(owner, reference, nodes, ranges) and (
        ranges.covers(owner.anchors, context)
        or any(
            ranges.covers(link.anchors, context)
            and _holds_reference(reference, link, nodes, ranges)
            for link in owner.references
        )
    )


def _subject_to_effect(
    claim: WrittenClaim,
    effect: Effect,
    owner: Qualified,
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> bool:
    if not claim.reference or not claim.cue or len(owner.modifiers) != 1:
        return False
    (link,) = owner.modifiers
    modifier = nodes[link.to]
    reference = ranges.span(claim.reference)
    cue = ranges.span(claim.cue)
    connective = ranges.span(
        claim.cue.slice(0, claim.reference.start - claim.cue.start)
    )
    action = ranges.span(claim.effect)
    return (
        owner.target.to == effect.id
        and isinstance(modifier, SubjectTo)
        and ranges.covers(owner.target.anchors, action)
        and all(contains(action, a) for a in (*effect.anchors, *owner.target.anchors))
        and ranges.covers(effect.anchors, action)
        and ranges.covers(modifier.anchors, connective)
        and ranges.covers(link.anchors, connective)
        and all(
            contains(cue, a)
            for a in (*modifier.anchors, *link.anchors, *modifier.reference.anchors)
        )
        and _holds_reference(reference, modifier.reference, nodes, ranges)
        and (
            ranges.covers(modifier.reference.anchors, reference)
            or ranges.covers(modifier.reference.anchors, connective)
        )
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
    if claim.citation_context is not None and claim.condition is None:
        return (
            parent is None
            and ranges.covers(node.anchors, ranges.span(claim.effect))
            and _contextual_reference_complete(claim, node, nodes, ranges)
        )
    if claim.identity is not None and claim.condition is None:
        return parent is None and all(
            ranges.covers(node.anchors, ranges.span(part))
            for part in (
                claim.identity.bearer,
                claim.identity.force,
                claim.identity.action,
            )
        )
    if claim.qualification == "subject_to":
        return isinstance(parent, Qualified) and _subject_to_effect(
            claim, node, parent, nodes, ranges
        )
    if claim.qualification:
        return isinstance(parent, Qualified) and _matches_qualification(
            claim, node, parent, nodes, ranges
        )
    if (
        not claim.protected_condition
        and parent is None
        and ranges.covers(node.anchors, body)
    ):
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
    if claim.protected_condition:
        assert claim.cue is not None
        cue = ranges.span(claim.cue)
        connective = ranges.span(
            claim.cue.slice(0, claim.condition.start - claim.cue.start)
        )
        return (
            isinstance(guard, Atom)
            and ranges.covers(guard.anchors, condition)
            and all(
                contains(cue, a) for a in (*guard.anchors, *parent.condition.anchors)
            )
            and (
                ranges.covers(parent.condition.anchors, condition)
                or ranges.covers(parent.condition.anchors, connective)
            )
            and ranges.covers(node.anchors, effect)
            and ranges.covers(parent.then.anchors, effect)
            and all(contains(effect, a) for a in node.anchors)
            and all(
                contains(ranges.span(claim.sentence), a) for a in parent.then.anchors
            )
            and _guard_reference(claim, guard, nodes, ranges)
        )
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
        return _guard_reference(
            claim, guard, nodes, ranges
        ) and _matches_exception_atom(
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
        and (
            not isinstance(guard, Atom) or _guard_reference(claim, guard, nodes, ranges)
        )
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
    artifact: Artifact | EnrichedArtifact,
    source: Source,
    excluded: tuple[Anchor, ...],
    verified_sentences: frozenset[Passage] = frozenset(),
) -> frozenset[Passage]:
    claims = tuple(
        claim
        for claim in source_claims(source)
        if claim.sentence not in verified_sentences
        and (not claim.protected_condition or claim.qualification == "subject_to")
    )
    return _check_claims(artifact, source, excluded, claims)[0]


def check_protected_conditions(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> tuple[frozenset[Passage], frozenset[Anchor]]:
    claims = tuple(
        claim
        for claim in source_claims(source)
        if claim.protected_condition and claim.qualification != "subject_to"
    )
    return _check_claims(artifact, source, excluded, claims)


def _check_claims(
    artifact: Artifact | EnrichedArtifact,
    source: Source,
    excluded: tuple[Anchor, ...],
    claims: tuple[WrittenClaim, ...],
) -> tuple[frozenset[Passage], frozenset[Anchor]]:
    if not claims:
        return frozenset(), frozenset()
    ranges = SourceRanges(source)
    nodes = {node.id: node for node in artifact.nodes}
    owners = {link.to: node for node in nodes.values() for _, link in containment(node)}
    verified_qualifications: set[Passage] = set()
    protected_conditions: set[Anchor] = set()
    for claim in claims:
        extent = ranges.span(claim.sentence)
        if any(contains(span, extent) for span in excluded):
            continue
        intersects = (
            overlaps if claim.protected_condition or claim.identity else contains
        )
        affected = (
            node
            for node in nodes.values()
            if isinstance(node, Effect)
            and any(intersects(extent, span) for span in node.anchors)
        )
        matched = False
        for node in affected:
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
            if claim.protected_condition and claim.cue is not None:
                # The precise connector and the test have already been
                # checked together, including the test's owner.
                protected_conditions.add(ranges.span(claim.cue))
            matched = True
        if (
            (claim.protected_condition or claim.companion or claim.identity)
            and not matched
            and not any(
                isinstance(node, Issue) and ranges.covers(node.anchors, extent)
                for node in nodes.values()
            )
        ):
            raise CompilerError(
                Diagnostic(
                    "EVIDENCE_ASSERTION",
                    (
                        "The independent neighboring sentence"
                        if claim.companion
                        else "The source-verified legal assertion"
                        if claim.identity
                        else "The reported or cited condition"
                    )
                    + f" at bytes [{extent.start}, {extent.end}) "
                    "needs its operative rule or a withheld region.",
                    source_id=source.id,
                )
            )
    return frozenset(verified_qualifications), frozenset(protected_conditions)


def _required_evidence(claim: WrittenClaim, node: Effect) -> str:
    if claim.qualification == "unresolved" and node.mode == claim.mode:
        return "the unresolved governing qualification as a warning on the affected clause."
    if claim.protected_condition:
        if claim.citation_context:
            return "the written force and the purpose or authority citation on the clause it qualifies."
        return "the operative force and the complete reported or cited condition on its own rule."
    if claim.identity:
        return "the governing bearer, legal force, and complete operative action or liability."
    if claim.qualification:
        return "the written legal force and its governing qualification."
    return "the enclosing assertion, bearer, legal force, and governing limits."
