"""Bounded English modal clauses shared by recognition and source grounding."""

import re
from typing import Literal

from .citations import SECTION_CITATION, SUBSECTION_CITATION
from .coordinated import ACTIVE_OBJECT
from .layout import (
    MAX_RULE_CHARACTERS,
    MAX_SCOPE_BLOCKS,
    NUMBERED_SUBSECTION,
    SECTION_HEADING,
)

_COMPUTATION_EXCLUSION = re.compile(
    r"be\s+(?:reckoned|counted|included)\s+in\s+the\s+(?:computation|calculation)\b",
    re.IGNORECASE,
)
EVIDENTIARY_STATUS = (
    r"(?:admissible\s+(?:in|as)\s+evidence|(?:prima\s+facie\s+)?evidence)"
)
EVIDENTIARY_ACTION = (
    r"(?:produced|received|admitted|given|used)\s+"
    r"(?:in\s+evidence|as\s+evidence|in\s+proof(?=\s+of\b))"
)
EVIDENTIARY_EVENT = r"(?:production|filing|submission|tender)"
EVIDENTIARY_EVENT_CUE = re.compile(
    rf"\bon\s+(?:its\s+{EVIDENTIARY_EVENT}\b|(?:the\s+)?{EVIDENTIARY_EVENT}\s+of\b)",
    re.I,
)
_DECLARED_EVIDENTIARY_STATUS = re.compile(rf"be\s+{EVIDENTIARY_STATUS}\b", re.I)
LIABILITY_STATUS = (
    r"(?:(?:immune|exempt)\b|liable(?=\s+for\b)|subject\s+to(?=\s+"
    r"(?:(?:an?|any|civil|criminal|personal|or|and)\s+){0,5}liabilit(?:y|ies)\b))"
)
_LEGAL_STATUS = (
    rf"(?:{LIABILITY_STATUS}|entitled\s+to\s+\S|liable\s+to\s+\S|"
    r"guilty\s+of\s+\S|deemed\s+to\s+\S|deemed\s+\w+|"
    r"treated\s+as\s+\S|taken\s+to\s+be\s+\S)"
)
_DECLARED_STATUS = re.compile(rf"be\s+{_LEGAL_STATUS}", re.I)
_DECLARED_RIGHT = re.compile(r"have\s+(?:an?|the)\s+right\s+(?:to|of)\s+\S", re.I)
_FACTUAL_POSSIBILITY = re.compile(
    r"(?:have\s+been\s+\S|be\s+(?:mistaken|incorrect|unavailable|absent|present|"
    r"false|true|unaware|uncertain|incomplete|missing|wrong)\b)",
    re.I,
)
_NON_AGENTIVE_CAUSE = re.compile(
    r"\b(?:absence|accident|apparatus|breakage|damage|defect|device|equipment|error|"
    r"failure|fault|interruption|leak|malfunction|omission|outage|seal|sensor)\Z",
    re.I,
)
_CAUSAL_PREDICATE = re.compile(
    r"(?:affect|cause|delay|damage|distort|interrupt|obscure|prevent|result\s+in|trigger)\b",
    re.I,
)
_LEGAL_BEARER = re.compile(
    r"(?:(?:the|an?|each|every|any|no)\s+"
    r"(?:(?!(?:and|or|of|for|in|to|with|by|under)\b)[^\W\d_][\w’'‑-]*\s+){0,8})?"
    r"(?:administrator|advocate|agent|appellant|applicant|authority|board|chairperson|"
    r"clerk|commissioner|committee|complainant|constable|counsel|court|creditor|custodian|"
    r"defendant|director(?:[-‑]general)?|employee|employer|examiner|executor|guard|"
    r"holder|inspector|interpreter|judge|keeper|lessee|licen[cs]ee|"
    r"magistrate|manager|minister|occupant|offender|officer|operator|owner|party|"
    r"person|practitioner|president|prosecutor|registrar|representative|respondent|secretary|"
    r"supervisor|tenant|tribunal|trustee|typist|usher|warden|witness|accused)(?:\s+of\s+[^,;.!?]+)?",
    re.I,
)
_ABILITY_OR_ACCIDENT = re.compile(
    r"(?:believe|collapse|die|distinguish|faint|hear|mishear|misread|misunderstand|"
    r"overhear|overlook|remember|see|suffer)\b",
    re.I,
)
_OBSERVATIONAL_PREDICATE = re.compile(
    r"(?:distinguish|hear|mishear|misread|misunderstand|overhear|see)\b", re.I
)
_UNINTENTIONAL_OBSERVATION = re.compile(
    r"(?:mishear|misread|misunderstand|overhear|overlook|faint|collapse)\b"
    r"|have\s+been\s+\S",
    re.I,
)
_ADJUDICATOR = re.compile(r"\b(?:board|court|judge|magistrate|tribunal)\Z", re.I)
ORDER_ACTION = re.compile(
    r"(?:also\s+)?(?:admit|allow|appoint|award|bar|cancel|close|confiscate|"
    r"defer|detain|direct|discharge|dismiss|dispense\s+with|exclude|extend|"
    r"forfeit|grant|impose|issue|make|order|pay|postpone|refuse|release|"
    r"remove|require|revoke|return|stay|suspend|waive)\s+\S",
    re.IGNORECASE,
)
_RESTRICTED_OFFICE = re.compile(
    r"\s+[a-z]{3,}ing\s+(?:an?|the|any)\s+[\w’'‑-]+(?:\s+[\w’'‑-]+){0,4}$",
    re.IGNORECASE,
)
_PERFECT_MODAL = re.compile(
    r"have\s+(?:(?:already|previously)\s+)?"
    r"(?P<participle>[a-z]{2,}(?:ed|en)|(?:mis)?understood|known|seen|heard|taken|"
    r"done|lost|read|left|paid|found|made|kept|held|said|thought|given)\b",
    re.I,
)
_EVIDENTIARY_PASSIVE = re.compile(
    rf"be\s+(?:{EVIDENTIARY_STATUS}|{EVIDENTIARY_ACTION})\b", re.I
)
MODAL_VERB = re.compile(r"\b(?:must|shall|may)\b", re.IGNORECASE)
ACTOR_WORD = r"(?!(?:must|shall|may|who|whom|whose|from)\b)[^\W\d_][\w’'‑-]*"
WRITTEN_BEARER = (
    rf"(?:the|an?|each|every|any|no)\s+(?:{ACTOR_WORD}\s+){{0,8}}{ACTOR_WORD}"
)
REPORT_VERB = (
    r"\b(?:says?|states?|believes?|claims?|anticipates?|expects?|thinks?|reports?|"
    r"shows?|assumes?|suggests?|alleges?|understands?|finds?)\b"
)
_SETTING = re.compile(
    r"(?P<setting>(?:at|in|on|under|before|after|during|by|within|upon|until|"
    r"for|from|throughout|(?:no|not)\s+(?:later|earlier)\s+than)\s+[^\s,;.!?][^,;.!?]*),\s*",
    re.IGNORECASE,
)
_NESTED_SETTING = re.compile(
    rf"{REPORT_VERB}|\b(?:who|which|whether|that|if|where|when|unless|except|"
    r"must|shall|may|said|asked|denies|testifies|testified)\b",
    re.IGNORECASE,
)


_EVIDENCE_MEANS = re.compile(
    r"(?:(?:primary|secondary|direct|oral|documentary|electronic|expert|written)"
    r"(?:\s+or\s+(?:by\s+)?(?:primary|secondary|direct|oral|documentary|electronic|expert|written))?"
    r"\s+evidence|"
    r"(?:an?|the|any)\s+(?:(?:certified|authenticated|written|oral|electronic)\s+)?"
    r"(?:admission|affidavit|certificate|copy|declaration|evidence|original|statement|testimony)"
    r"(?:\s+(?:of|from|by)\s+[^,;:.!?]+)?)",
    re.IGNORECASE,
)
_PROOF_EMBEDDED = re.compile(
    rf"{REPORT_VERB}|\b(?:saying|said|asserts?|suggested|reported|stated|testified|"
    r"testifies|denies|contends?|declares?|asks?|requests?|"
    r"is|are|was|were|had|has|have|unless|if|except|provided|subject\s+to|whether\s+(?:an?|the|any)|"
    r"that\s+(?:the|an?|any|he|she|they|it))\b",
    re.IGNORECASE,
)
_PROOF_DESCRIPTION = re.compile(
    r"\b(?:as\s+(?:is|are)\s+)?(?:alleged|said|claimed|purported)\s+to\s+be\b",
    re.IGNORECASE,
)
_PROOF_ACTION = re.compile(
    r"be\s+(?:proved|disproved|corroborated|contradicted)\b", re.IGNORECASE
)
REQUEST_REPORT = re.compile(
    rf"{WRITTEN_BEARER}\s+(?:asks?\s+whether|(?:{REPORT_VERB}|doubts?|denies|"
    r"said|stated|reported|testified|testifies)(?:\s+that)?)\s+",
    re.IGNORECASE,
)
_FINITE_TRANSITIVE_TEST = re.compile(
    rf"(?P<subject>{WRITTEN_BEARER})\s+[a-z]{{2,}}(?<!s)s\s+{ACTIVE_OBJECT}.*",
    re.IGNORECASE,
)
_NEGATED_SUBJECT = re.compile(r"(?:no\s+|no[-‑]one\b|nobody\b)", re.IGNORECASE)
_QUANTIFIED_NO = re.compile(r"no\s+(?:more|less|fewer|later|earlier)\b", re.IGNORECASE)
_NEGATED_BODY = re.compile(r"not\b", re.IGNORECASE)
QUESTION_VERB = r"(?:determine|ascertain|establish|check|decide|verify|ask|consider|assess|find\s+out)"
EMBEDDED_QUESTION = re.compile(
    rf"\b(?P<verb>{QUESTION_VERB}\s+)(?P<cue>if)\b"
    r"(?P<question>\s+(?:(?:a|an|the|any)\s+)?[\w’'-]+(?:\s+[\w’'-]+){0,3}?\s+"
    r"(?:is|are|was|were|has|have|can|applies|exists|qualifies))\b",
    re.I,
)


type EffectMode = Literal["require", "prohibit", "permit", "state"]

EXPRESS_POWER = r"(?:has|have)\s+(?:(?:a|the)\s+)?(?:statutory\s+)?power\s+to"
EXPRESS_PERMISSION = r"(?:is|are)\s+(?:permitted|authori[sz]ed)\s+to"
_POWER = re.compile(EXPRESS_POWER, re.I)
_PERMISSION = re.compile(EXPRESS_PERMISSION, re.I)
_MECHANICAL_BEARER = re.compile(
    r"\b(?:apparatus|device|equipment|machine|motor|engine|software|system|"
    r"computer|printer|terminal)\Z",
    re.I,
)
_SUBJECT_PREDICATE = re.compile(
    r"\b(?:is|are|was|were|has|have|said|says?|states?|stated|reports?|reported|"
    r"records?|recorded|shows?|showed|found|finds?|concludes?|concluded)\b",
    re.IGNORECASE,
)
_PROCEDURAL_ACT = re.compile(
    r"(?:"
    r"(?:issue|execute|renew|revoke|recall)\s+(?:a|an|the|any)\s+"
    r"(?:(?:arrest|search)\s+warrant|summons|subpoena|injunction)"
    r"|(?:grant|refuse|deny|revoke)\s+(?:(?:the|an?)\s+)?"
    r"(?:bail|leave\s+to\s+appeal)"
    r"|(?:hear|determine|dismiss|allow|stay|withdraw|discontinue)\s+"
    r"(?:the|an?|any)\s+(?:appeal|prosecution|criminal\s+proceedings?|charge)"
    r"|(?:amend|vary|revoke|set\s+aside)\s+(?:the|an?|any)\s+"
    r"(?:court\s+order|sentence|conviction)"
    r")\b",
    re.IGNORECASE,
)


def fronted_setting(text: str) -> re.Match[str] | None:
    """Find a comma-delimited setting before the subject of the assertion."""
    match = _SETTING.match(text)
    if not match or _NESTED_SETTING.search(match["setting"]):
        return None
    return match


def embedded_proof_subject(subject: str) -> bool:
    return bool(_PROOF_EMBEDDED.search(_PROOF_DESCRIPTION.sub("", subject)))


def evidence_methods(means: str) -> bool:
    if _EVIDENCE_MEANS.fullmatch(means):
        return True
    methods = re.split(r"\s+or\s+by\s+", means, flags=re.IGNORECASE)
    return len(methods) == 2 and all(_EVIDENCE_MEANS.fullmatch(m) for m in methods)


def contains_subject_predicate(subject: str) -> bool:
    # The final word can itself name a document, such as “custody records”.
    return _SUBJECT_PREDICATE.search(subject.rsplit(maxsplit=1)[0]) is not None


def written_authority_mode(subject: str, force: str, action: str) -> EffectMode | None:
    """Find affirmative evidence of legal authority on a scoped active predicate."""
    if contains_subject_predicate(subject):
        return None
    if _PERMISSION.fullmatch(force) or (
        _POWER.fullmatch(force)
        and ("statutory" in force.casefold() or _PROCEDURAL_ACT.match(action))
    ):
        return None if _NEGATED_SUBJECT.match(subject) else "permit"
    if (
        not _PROCEDURAL_ACT.fullmatch(action)
        or _QUANTIFIED_NO.match(subject)
        or _MECHANICAL_BEARER.search(subject)
    ):
        return None
    if force == "may":
        return "prohibit" if _NEGATED_SUBJECT.match(subject) else "permit"
    if force == "may not" and not _NEGATED_SUBJECT.match(subject):
        return "prohibit"
    return None


COPULAR_DIRECTION = (
    r"(?:is|are)\s+(?:"
    r"(?:not\s+)?to|(?:required|bound)\s+to|"
    r"(?:not\s+)?(?:permitted|authori[sz]ed)\s+to|"
    r"forbidden\s+to|prohibited\s+from)"
)
PASSIVE_LEGAL_FORCE = rf"(?:(?:must|shall|may)(?:\s+not)?|{COPULAR_DIRECTION})"
_COPULAR_FORCE: dict[str, EffectMode] = {
    "to": "require",
    "required to": "require",
    "bound to": "require",
    "permitted to": "permit",
    "authorised to": "permit",
    "authorized to": "permit",
    "not permitted to": "prohibit",
    "not authorised to": "prohibit",
    "not authorized to": "prohibit",
    "not to": "prohibit",
    "forbidden to": "prohibit",
    "prohibited from": "prohibit",
}


def copular_mode(subject: str, force: str) -> EffectMode | None:
    """Classify an express instruction introduced by “is” or “are”."""
    auxiliary, _, wording = " ".join(force.casefold().split()).partition(" ")
    if auxiliary not in {"is", "are"} or not (mode := _COPULAR_FORCE.get(wording)):
        return None
    if _NEGATED_SUBJECT.match(subject):
        if _QUANTIFIED_NO.match(subject):
            return None
        return "prohibit" if mode == "permit" or wording == "to" else None
    return mode


def passive_effect_mode(
    subject: str, force: str, action: str, *, proof_context: bool = False
) -> EffectMode | None:
    """Classify a passive whose predicate is already identified by the caller."""
    force = " ".join(force.casefold().split())
    auxiliary, _, wording = force.partition(" ")
    if auxiliary in {"is", "are"}:
        copular = copular_mode(subject, force)
        required_auxiliary = "being" if wording.endswith(" from") else "be"
        action_auxiliary, _, predicate = action.partition(" ")
        if (
            not copular
            or action_auxiliary.casefold() != required_auxiliary
            or not predicate
            or MODAL_VERB.search(predicate)
        ):
            return None
        if copular == "require" and (
            _DECLARED_STATUS.match(action) or _DECLARED_EVIDENTIARY_STATUS.match(action)
        ):
            return "state"
        return copular
    if force == "may not":
        return (
            "prohibit"
            if effect_mode(subject, "may", action, proof_context=proof_context)
            == "permit"
            else None
        )
    return effect_mode(subject, force, action, proof_context=proof_context)


def factual_cause(subject: str, body: str) -> bool:
    return bool(
        not _NEGATED_SUBJECT.match(subject)
        and _NON_AGENTIVE_CAUSE.search(subject)
        and _CAUSAL_PREDICATE.match(body)
    )


def permission_bearer(subject: str) -> bool:
    # A participial restriction can narrow a named office without
    # transferring the power to the object of the participle.
    role = _RESTRICTED_OFFICE.sub("", subject)
    return bool(
        _LEGAL_BEARER.fullmatch(role)
        or re.fullmatch(r"[A-Z]", subject)
        or subject.casefold() in {"he", "she", "they"}
    )


def unresolved_active_may(subject: str, body: str) -> bool:
    if re.fullmatch(
        r"(?:the|an?)\s+(?:chair|panel|prosecution)", subject, re.IGNORECASE
    ) and ORDER_ACTION.match(body):
        return False
    return bool(
        not re.match(r"be\b", body, re.I)
        and (not permission_bearer(subject) or _ABILITY_OR_ACCIDENT.match(body))
    )


def possible_observation(subject: str, body: str) -> bool:
    return bool(
        factual_cause(subject, body)
        or not _ADJUDICATOR.search(subject)
        and _OBSERVATIONAL_PREDICATE.match(body)
    )


def scoped_may_observation(subject: str, body: str) -> bool:
    """Recognize a written possibility of an accident, error or prior event."""
    return bool(
        not _NEGATED_SUBJECT.match(subject)
        and not contains_subject_predicate(subject)
        and (factual_cause(subject, body) or _UNINTENTIONAL_OBSERVATION.match(body))
    )


def reported_bearer(subject: str) -> bool:
    # In "the notice says the clerk may ...", the clerk is the bearer
    # inside a report even without an explicit "that".
    report = REQUEST_REPORT.match(subject)
    if not report:
        return False
    inner = subject[report.end() :]
    return permission_bearer(inner) or bool(
        re.fullmatch(WRITTEN_BEARER, inner, re.IGNORECASE)
    )


def effect_mode(
    subject: str, verb: str, body: str, *, proof_context: bool = False
) -> EffectMode | None:
    modal = " ".join(verb.casefold().split())
    if body.rstrip(".").strip().casefold() in {"be", "have been", "have to", "not"}:
        return None
    if _NEGATED_BODY.match(body) or MODAL_VERB.search(body):
        return None
    if proof := _PROOF_ACTION.match(body):
        if embedded_proof_subject(subject):
            return None
        if modal == "may" and not proof_context:
            # The possibility of proving a claim does not grant permission.
            means = re.fullmatch(
                r"\s+by\s+(.+)",
                body[proof.end() :].rstrip("."),
                re.IGNORECASE | re.DOTALL,
            )
            if not means or not evidence_methods(means[1]):
                return None
    if reported_bearer(subject) or (
        modal == "may"
        and re.match(r"(?:apply|appeal)\s+to\b", body, re.IGNORECASE)
        and REQUEST_REPORT.match(subject)
    ):
        return "state"
    if modal == "must" and (perfect := _PERFECT_MODAL.match(body)):
        # A perfect infinitive can describe a past inference or a prerequisite.
        if perfect["participle"].casefold() == "misunderstood" or (
            _NON_AGENTIVE_CAUSE.search(subject)
            and re.fullmatch(r"have\s+been\s+[^,;]+\s+yesterday", body, re.IGNORECASE)
        ):
            return "state"
        return None
    # The admissibility recognizer checks the attachment before releasing a rule.
    if _EVIDENTIARY_PASSIVE.match(body) and EVIDENTIARY_EVENT_CUE.search(body):
        return None
    if modal in {"shall", "shall not", "may"} and (
        _DECLARED_STATUS.match(body) or _DECLARED_RIGHT.match(body)
    ):
        return "state"
    if modal == "may" and (
        _FACTUAL_POSSIBILITY.match(body) or factual_cause(subject, body)
    ):
        return "state"
    if modal == "may" and (perfect := _PERFECT_MODAL.match(body)):
        # A form like "have printed notices" could describe possession or a past act.
        return (
            "state"
            if perfect["participle"].casefold() in {"misunderstood", "understood"}
            else None
        )
    if re.match(r"never\b", body, re.I):
        return (
            "prohibit"
            if modal in {"shall", "must"}
            and not _NEGATED_SUBJECT.match(subject)
            and len(body.rstrip(".").split()) > 1
            else None
        )
    if _NEGATED_SUBJECT.match(subject):
        if modal not in {"shall", "may"} or _QUANTIFIED_NO.match(subject):
            return None
        return "prohibit"
    if modal in {"shall not", "must not"}:
        if re.match(r"only\b", body, re.I):
            return None
        return "require" if _COMPUTATION_EXCLUSION.match(body) else "prohibit"
    if modal == "shall" and _DECLARED_EVIDENTIARY_STATUS.match(body):
        return "state"
    if modal in {"must", "shall"}:
        return "require"
    return "permit" if modal == "may" else "state"


# A complete selection of independent modal sentences. Exclude references and
# coordination: either can make a consequence depend on a different clause.
_NOUN = r"(?:[A-Z]|(?i:nobody|no[-‑]one)|(?i:(?:a|an|the|no)(?:\s+(?!(?:must|may|shall|is|are)\b)[^\W\d_]+){1,4}))"
_OFFICE = r"(?:the|an?)\s+[^\W\d_]+(?:[‑-][^\W\d_]+)+"
SIMPLE_SUBJECT = re.compile(_NOUN)
_AUTHORIZATION_EXCEPTION = (
    r"(?P<exception>(?:unless|except)\s+"
    r"(?P<condition>with\s+(?:(?:the|a)\s+)?(?:prior\s+)?(?:written\s+)?"
    r"(?:consent|authori[sz]ation|approval|permission|leave)\s+"
    r"(?:of|from)\s+[^,;:.!?]+))"
)
COMPACT_MODAL_EXCEPTION = re.compile(
    rf"(?P<actor>{_NOUN})\s+(?P<modal>must\s+not|shall\s+not)\s+"
    rf"(?P<action>[^,;:.!?]+?)\s+{_AUTHORIZATION_EXCEPTION}\.",
    re.I,
)
_PASSIVE_ACTION = (
    rf"(?P<action>be\s+(?:instituted|brought|commenced|made|conducted|effected|published|"
    rf"disclosed|filed|released|destroyed|{EVIDENTIARY_ACTION})"
    r"(?:\s+(?:against|under|in)\s+[^,;:.!?]+?)?)"
)
PASSIVE_LEGAL_PREDICATE = (
    rf"(?:{EVIDENTIARY_ACTION}(?:\s+of\s+[^,;:.!?]+)?|instituted|brought|commenced|heard|"
    r"conducted|effected|published|disclosed|filed|released|destroyed|tendered|"
    r"produced|retained|served|dismissed|stayed|signed|recorded|copied|given|"
    r"entered|sent|delivered|opened|arrested|detained|searched|seized|examined|"
    r"questioned|admitted|issued|notified|transferred)"
    r"(?:\s+(?:against|by|for|from|in|into|on|to|under|with)\s+[^,;:.!?]+)?"
)
PASSIVE_LEGAL_ACTION = rf"(?:be|being)\s+{PASSIVE_LEGAL_PREDICATE}"
_PASSIVE_BAR = (
    r"(?P<actor>no\s+(?:[^\W\d_][\w’'‑-]*\s+){0,3}"
    r"(?:prosecution|proceedings?|action|arrest|search|entry|seizure|disclosure|"
    r"publication|application|interview|statement|transcript|record|document|exhibit|"
    r"communication|evidence)(?:\s+(?:for|against|under|of)\s+[^,;:.!?]+?)?)"
    r"\s+(?P<modal>may|shall)\s+" + _PASSIVE_ACTION
)
_NEGATIVE_PASSIVE = (
    r"(?P<actor>(?:the|an?|any|every)\s+[^,;:.!?]+?)\s+"
    rf"(?P<modal>must\s+not|shall\s+not)\s+{_PASSIVE_ACTION}"
)
PASSIVE_AUTHORIZATION_BAR = re.compile(
    rf"{_PASSIVE_BAR}\s+{_AUTHORIZATION_EXCEPTION}\.", re.I
)
NEGATIVE_PASSIVE_BAR = re.compile(
    r"(?P<actor>(?:the|an?|any|every)(?:\s+[^\W\d_][\w’'‑-]*){1,5})"
    rf"\s+(?P<modal>must\s+not|shall\s+not)\s+{_PASSIVE_ACTION}"
    rf"\s+{_AUTHORIZATION_EXCEPTION}\.",
    re.I,
)
_PASSIVE_EXCEPTION_TEST = r"(?P<exception>unless\s+(?P<condition>[^,;:.!?]+))\."
PASSIVE_TEST_BAR = re.compile(rf"{_PASSIVE_BAR}\s+{_PASSIVE_EXCEPTION_TEST}", re.I)
NEGATIVE_PASSIVE_TEST_BAR = re.compile(
    rf"{_NEGATIVE_PASSIVE}\s+{_PASSIVE_EXCEPTION_TEST}", re.I
)
PASSIVE_WITHOUT_BARS = tuple(
    re.compile(
        rf"{effect}\s+(?P<exception>without\s+(?P<condition>[^,;:.!?]+))\.",
        re.IGNORECASE,
    )
    for effect in (_PASSIVE_BAR, _NEGATIVE_PASSIVE)
)
_DELIVERY_OBJECT = (
    r"(?:(?:the|an?|any|reasonable|written|prior)\s+){0,3}"
    r"(?:copy|notice|certificate|record|statement|report|document)\b"
)
_SHARED_RECEIPT = re.compile(
    r"(?P<recipient>(?:the|an?|any)\s+(?:[\w’'‑-]+\s+){1,5}"
    r"(?:has|have)\s+been\s+(?:given|served\s+with|provided\s+with))\s+"
    rf"(?P<first>{_DELIVERY_OBJECT}[^,;:.!?]*?)\s+"
    r"(?P<join>together\s+with)\s+"
    rf"(?P<second>{_DELIVERY_OBJECT}[^,;:.!?]*)",
    re.I,
)
_SHARED_OBJECT_VERB = (
    r"(?:accept|acquire|carry|destroy|disclose|display|distribute|export|give|hold|"
    r"import|keep|manufacture|offer|possess|publish|receive|remove|retain|sell|"
    r"store|supply|transfer|transport)(?:\s+for\s+sale)?"
)
SHARED_OBJECT_PROHIBITION = re.compile(
    rf"(?P<actor>{_NOUN})\s+(?P<modal>must\s+not|shall\s+not)\s+"
    rf"(?P<action>{_SHARED_OBJECT_VERB}(?:,\s*{_SHARED_OBJECT_VERB}){{0,8}},?\s+"
    rf"or\s+{_SHARED_OBJECT_VERB}\s+(?P<object>(?:the|an?|any)\s+[^,;:.!?]+?))"
    r"\s+(?P<exception>unless\s+(?P<condition>[^,;:.!?]+))\.",
    re.I,
)
INTERRUPTED_MODAL = re.compile(
    rf"(?P<actor>{_NOUN}|{_OFFICE})[^\S\r\n]+(?P<modal>may|must|shall),\s*"
    r"(?P<condition>(?:if|when|where)\s+[^,;:.!?]+),\s*"
    r"(?P<action>[^,;:.!?]+)\.",
    re.I,
)
TRAILING_MODAL_CONDITION = re.compile(
    rf"(?P<actor>{_NOUN})[^\S\r\n]+(?P<modal>may|must|shall)\s+"
    r"(?P<action>[\w’'-]+\s+(?:the|an?|any|its)\s+[\w’'-]+)\s+"
    r"(?P<condition>if\s+[^,;:.!?]+)\.",
    re.I,
)
_DISCRETION = (
    r"(?:in|at)\s+(?:its|his|her|their|his\s+or\s+her|"
    r"(?P<possessor>[^,;:.!?]+?)[’']s)\s+(?:absolute\s+)?discretion"
)
EXPRESS_DISCRETION = re.compile(
    rf"(?P<actor>{_NOUN})[^\S\r\n]+may,\s*{_DISCRETION},\s*(?P<action>[^,;:.!?]+)\.",
    re.I,
)
TIMED_MODAL = re.compile(
    rf"(?P<actor>{_NOUN}|{_OFFICE})[^\S\r\n]+(?P<modal>may|must|shall),\s*"
    r"within\s+(?:[1-9][0-9]{0,4}|one|two|three|four|five|six|seven|eight|nine|ten)"
    r"\s+(?:hours?|days?|weeks?|months?|years?)\s+(?:after|of|from)"
    r"\s+(?P<event>[^,;:.!?]+),\s*(?P<action>[^,;:.!?]+)\.",
    re.I,
)
_NOMINAL_DEADLINE_EVENT = re.compile(
    r"(?:(?:the\s+)?"
    r"(?:date|time|receipt|service|publication|issue|making|filing|delivery|commencement|notification|expiry)"
    r"\s+of\s+|(?:its|his|her|their)\s+(?:making|receiving|issuing|serving|filing|publishing|delivering)\s+)\S",
    re.I,
)
DISCRETION_BEFORE_MODAL = re.compile(
    rf"(?P<actor>{_NOUN}),\s*{_DISCRETION},\s*may\s+(?P<action>[^,;:.!?]+)\.",
    re.I,
)
# A finite test can qualify the modal. A fragment such as "if any" can
# instead qualify a noun in the sentence and does not fit this form.
_TEST_SUBJECT = (
    r"(?:he\s+or\s+she|he|she|it|they|[A-Z]|"
    r"(?:an?|the|no)(?:\s+(?!(?:a|an|the|its|his|her|their|may|must|shall|is|are)\b)"
    r"[^\W\d_]+){1,4})"
)
_INTERRUPTED_TEST = re.compile(
    rf"(?:if|when|where)\s+{_TEST_SUBJECT}\s+"
    r"(?:(?:agrees|appears|arrives|begins|breaks|ceases|closes|"
    r"consents(?:\s+in\s+writing)?|departs|dies|ends|exists|expires|fails|lapses|"
    r"objects|occurs|opens|returns|succeeds)|(?:is|are|was|were|has|have|thinks|"
    r"approves?|carries\s+out|certifies|confirms?|delivers?|determines?|enters?|files?|finds?|"
    r"holds?|issues?|leaves?|makes?|notes?|produces?|receives?|records?|requests?|signs?|"
    r"submits?|tenders?)\s+\S(?:.*\S)?)",
    re.I,
)
_TEST_CONNECTIVE = re.compile(r"\b(?:and|or|nor)\b", re.I)
_INCOMPLETE_CLAUSE_END = re.compile(
    r"\b(?:against|at|been|being|from|in|into|of|on|under|within)\Z", re.I
)
_COPULAR_TEST = re.compile(r".+?\s+(?:is|are)\s+.+", re.I | re.S)
_CLIPPED_PREDICATE = re.compile(r"\b(?:is|are|was|were|has|have|does|do)\Z", re.I)
_OBJECT_RESTRICTION = re.compile(r"\bother\s+than\b", re.I)


def _has_uncited_parentheses(text: str) -> bool:
    plain = SECTION_CITATION.sub("", SUBSECTION_CITATION.sub("", text))
    return "(" in plain or ")" in plain


def complete_interrupted_test(text: str) -> bool:
    if not _INTERRUPTED_TEST.fullmatch(text) or not complete_clause_fragment(text):
        return False
    # The paired pronouns name a single officeholder.
    single_subject = re.sub(r"\bhe\s+or\s+she\b", "they", text, count=1, flags=re.I)
    return not _TEST_CONNECTIVE.search(single_subject)


def complete_clause_fragment(text: str) -> bool:
    return not (
        _INCOMPLETE_CLAUSE_END.search(text)
        or "/" in text
        or _has_uncited_parentheses(text)
    )


def complete_simple_test(text: str) -> bool:
    return (
        complete_clause_fragment(text)
        and not _CLIPPED_PREDICATE.search(text)
        and (
            _COPULAR_TEST.fullmatch(text) is not None
            or complete_interrupted_test(f"if {text}")
        )
    )


def complete_transitive_test(text: str) -> bool:
    match = _FINITE_TRANSITIVE_TEST.fullmatch(text)
    return bool(
        match
        and simple_modal_actor(match["subject"])
        and not contains_subject_predicate(match["subject"])
        and complete_clause_fragment(text)
        and not MODAL_VERB.search(text)
    )


def complete_finite_test(text: str) -> bool:
    return complete_simple_test(text) or complete_transitive_test(text)


def shared_receipt(text: str) -> re.Match[str] | None:
    match = _SHARED_RECEIPT.fullmatch(text)
    if match and all(
        complete_clause_fragment(match[key].strip())
        and not re.search(
            r"\b(?:and|or|nor|respectively|together\s+with)\b", match[key], re.I
        )
        for key in ("recipient", "first", "second")
    ):
        return match
    return None


def ordinary_modal_action(text: str) -> bool:
    # Liability, deemed status and passive custody need their own scope rules.
    return complete_clause_fragment(text) and not re.match(
        r"(?:be|stand\s+(?:convicted|liable))\b", text, re.I
    )


def simple_modal_actor(text: str) -> bool:
    return not re.search(r"\b(?:and|or|nor|who|which|that|only)\b", text, re.I)


def nominal_deadline_event(text: str) -> bool:
    return bool(
        _NOMINAL_DEADLINE_EVENT.match(text)
        and not re.search(r"\b(?:is|are|was|were|has|have|might|would)\b", text, re.I)
    )


_MODAL_SENTENCE = re.compile(
    rf"(?P<clause>(?:(?i:if)\s+(?P<test>[\w’'\-]+(?:[ \t\u00a0]+[\w’'\-]+){{0,9}}),\s*)?"
    rf"(?P<effect>(?P<subject>{_NOUN})\s+(?P<verb>(?i:(?:must|shall)\s+not|must|may|shall))\s+"
    r"(?P<body>[\w’'-]+(?:\s+[\w’'-]+)*)))\.(?=\s|$)"
)
_STATUS_SENTENCE = re.compile(
    rf"(?P<clause>(?P<effect>{_NOUN}\s+(?:is|are)\s+{_LEGAL_STATUS}[^.;:!?]*|"
    rf"(?:{_NOUN}|\w+ing\s+(?:the|an?|any)(?:\s+[^\W\d_]+){{1,4}})\s+"
    r"(?:is|constitutes|commits)\s+an?\s+offence))\.(?=\s|$)",
    re.I,
)
_DEPENDENT_WORD = re.compile(
    r"\b(?:and|or|nor|but|if|unless|except|subject|otherwise|when|where|before|after|"
    r"provided|only|conditional\s+(?:on|upon)|under|section|subsection|that|such|same|above|below|previous|"
    r"following|former|latter|accordingly|therefore|thereupon|consequently|"
    r"it|he|she|they|this|these|those)\b",
    re.I,
)


def bounded_claims(text: str) -> list[tuple[re.Match[str], EffectMode | None]]:
    """Recognize a complete sequence of independently checkable claims."""
    if len(text) > MAX_RULE_CHARACTERS:
        return []
    next_word = re.compile(r"\S")
    claims: list[tuple[re.Match[str], EffectMode | None]] = []
    pos = 0
    heading = SECTION_HEADING.match(text.lstrip())
    if heading:
        pos = len(text) - len(text.lstrip()) + heading.end()
    while first := next_word.search(text, pos):
        pos = first.start()
        if subsection := NUMBERED_SUBSECTION.match(text[pos:]):
            pos += subsection.end()
        if match := _MODAL_SENTENCE.match(text, pos):
            if (test := match["test"]) and _DEPENDENT_WORD.search(test):
                return []
            complete_test = test is not None and complete_finite_test(test)
            authority = None
            if complete_test:
                authority = written_authority_mode(
                    match["subject"], match["verb"].casefold(), match["body"]
                )
            mode = authority
            if not mode:
                mode = (
                    "state"
                    if test
                    and match["verb"].casefold() == "may"
                    and scoped_may_observation(match["subject"], match["body"])
                    else effect_mode(match["subject"], match["verb"], match["body"])
                )
            if (
                (test and not complete_test)
                or _OBJECT_RESTRICTION.search(match["effect"])
                or (
                    mode == "permit"
                    and not authority
                    and unresolved_active_may(match["subject"], match["body"])
                )
            ):
                # A bounded clause with unresolved scope must be withheld.
                mode = None
        elif match := _STATUS_SENTENCE.match(text, pos):
            mode = "state"
        else:
            return []
        if len(claims) >= MAX_SCOPE_BLOCKS or _DEPENDENT_WORD.search(match["effect"]):
            return []
        claims.append((match, mode))
        pos = match.end()
    return claims if not heading or len(claims) == 1 else []


def declared_state(text: str) -> bool:
    return _STATUS_SENTENCE.fullmatch(text.removesuffix(".") + ".") is not None
