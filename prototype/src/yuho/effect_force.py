"""Check the force of a single assertion even when its neighbours are unresolved."""

import re

from .ast import Effect, Mode
from .citations import REPORTING_VERB
from .coordinated_directions import coordinated_directions
from .declaration_scope import declaration
from .diagnostics import CompilerError, Diagnostic
from .guarded_steps import copular_step
from .layout import MAX_RULE_CHARACTERS
from .modal import (
    LIABILITY_STATUS,
    MODAL_VERB,
    PASSIVE_LEGAL_ACTION,
    REPORT_VERB,
    REQUEST_REPORT,
    WRITTEN_BEARER,
    complete_finite_test,
    effect_mode,
    fronted_setting,
    passive_effect_mode,
)
from .procedural_steps import procedural_actor
from .rule_passage import Passage
from .source import Source

_STATUS = re.compile(
    r"\bshall\s+(?:not\s+)?be\s+(?:guilty\s+of|liable\s+(?:on|upon|to)|"
    rf"{LIABILITY_STATUS}|deemed|taken\s+to|treated\s+as|entitled\s+to|(?:in)?admissible)\b",
    re.IGNORECASE,
)
_INDICATIVE = re.compile(
    r"\b(?:(?:is|are|constitutes?)\s+(?:not\s+)?(?:an?\s+|the\s+)?"
    rf"(?:offence|defence|{LIABILITY_STATUS}|liable|guilty|deemed|treated|entitled|"
    r"available|unavailable|immaterial|relevant|irrelevant|punishable|(?:in)?admissible|"
    r"(?:conclusive\s+|prima\s+facie\s+)?(?:proof|evidence)|committed)|"
    r"(?:commits?|constitutes?)\s+(?:an?|the)\s+(?:\w+\s+)?offence|"
    r"(?:does|do)\s+not\s+(?:apply|extend)|"
    r"(?:remains?|becomes?)\s+(?:valid|applicable|effective|payable))\b",
    re.IGNORECASE,
)
_FORCE = re.compile(r"\b(?:must|shall|may)(?:\s+not)?\b", re.IGNORECASE)
_OTHER_FORCE = re.compile(
    r"\b(?:cannot|need\s+not|(?:is|are)\s+(?:not\s+)?(?:to\s+be|forbidden|"
    r"permitted|authori[sz]ed|required|bound|prohibited|obliged|lawful|unlawful)|"
    r"(?:has|have)\s+(?:(?:the|a)\s+)?(?:power|right|duty))\b",
    re.IGNORECASE,
)
_POSSIBLE_INSTRUCTION = re.compile(
    r"\b(?:(?:is|are|has|have)\s+(?:[\w-]+\s+){0,4}to|"
    r"at\s+liberty|obligation|duty|power|discretion|entitlement|right|"
    r"mandatory|necessary|compulsory|allowed|permissible|unlawful|"
    r"directs?|requires?|permits?|prohibits?|forbids?|authori[sz]es?|"
    r"orders|enjoins?|empowers?|need|ought|can|could|should|will|would)\b",
    re.IGNORECASE,
)
_RELATION = re.compile(
    rf"(?:{WRITTEN_BEARER}|it)\s+(?:(?:does|do|did)\s+not\s+[\w-]+|"
    r"[a-z]{2,}s\s+(?:as|no)\s+\S)",
    re.IGNORECASE,
)
_NO_REQUIREMENT = re.compile(
    rf"(?=no\s){WRITTEN_BEARER}\s+(?:is|are)\s+required\.?",
    re.IGNORECASE,
)
_INTRODUCED = re.compile(
    rf"{REPORT_VERB}|\b(?:that|whether|if|when|where|unless|said|asked|denies|"
    r"testifies|testified|decides?|orders?|believed|considered)\b",
    re.IGNORECASE,
)
_REPORT = re.compile(rf"(?P<verb>{REPORTING_VERB})\s+that\s+", re.IGNORECASE)
_RELIEF = re.compile(
    rf"\b(?:and|or|but)\s+(?:{WRITTEN_BEARER}\s+)?need\s+not\s+\w",
    re.IGNORECASE,
)
_PASSIVE = re.compile(
    rf"(?:{PASSIVE_LEGAL_ACTION}|be\s+(?:adjourned|granted|made|ordered|paid))\b",
    re.IGNORECASE,
)


def _force(text: str) -> Mode | None:
    if coordinated_directions(Passage(0, text)):
        return "state"
    if not (verb := _FORCE.search(text)):
        sentence = Passage(0, text.removesuffix(".") + ".")
        if step := copular_step(sentence) or declaration(sentence):
            return step.mode
        if _NO_REQUIREMENT.fullmatch(text):
            return "state"
        if _OTHER_FORCE.search(text):
            return None
        if _INDICATIVE.search(text):
            return "state"
        # Only a complete indicative clause can refute an unsupported
        # direction. Missing modal words alone prove nothing.
        if (
            re.match(r"(?:the|an?|any|each|every|it)\s+", text, re.IGNORECASE)
            and not _POSSIBLE_INSTRUCTION.search(text)
            and (complete_finite_test(text.removesuffix(".")) or _RELATION.match(text))
        ):
            return "state"
        return None
    # A declaration and liability on conviction can share a complete
    # quotation. Neither “shall” instructs the offender to do something.
    if not MODAL_VERB.search(_STATUS.sub("", text)):
        return "state"
    subject = text[: verb.start()].strip()
    action = text[verb.end() :].strip().rstrip(".")
    if not subject or not action or action.startswith(","):
        return None
    if setting := fronted_setting(subject):
        subject = subject[setting.end() :]
        if not subject:
            return None
    if REQUEST_REPORT.match(subject):
        return "state"
    if _INTRODUCED.search(subject) or _OTHER_FORCE.search(subject):
        return None
    force = verb[0].casefold()
    if report := _REPORT.match(action):
        action = report["verb"]
    elif (
        (relief := _RELIEF.search(action))
        and not _INTRODUCED.search(action, 0, relief.start())
        and not re.search(r'[“”‘’"]', action)
    ):
        # The second clause rules out a single operative force even if
        # the first “may” could express mere possibility.
        return "state"
    if (
        MODAL_VERB.search(action)
        or force == "may"
        and re.match(r"be\s+(?:treated|deemed|taken)\b", action, re.IGNORECASE)
    ):
        return None
    if _PASSIVE.match(action):
        return passive_effect_mode(subject, force, action)
    if force == "may not":
        return None
    mode = effect_mode(subject, force, action)
    if mode == "permit" and (
        not procedural_actor(subject, force, action)
        or re.match(r"be\b", action, re.IGNORECASE)
    ):
        return None
    return mode


def check_effect_force(source: Source, node: Effect) -> None:
    """A mismatch can refute a proposed effect, never establish its scope."""
    raw = source.original_bytes()
    start = end = node.anchors[0].start
    for anchor in node.anchors:
        if anchor.start < end or raw[end : anchor.start].decode().strip():
            return
        end = anchor.end
    text = raw[start:end].decode()
    if len(text) > MAX_RULE_CHARACTERS:
        return
    if (mode := _force(" ".join(text.split()))) and mode != node.mode:
        raise CompilerError(
            Diagnostic(
                "EVIDENCE_SCOPE",
                f"The legal force of “{text}” at bytes [{start}, {end}) must remain {mode}.",
                node_id=node.id,
                source_id=source.id,
            )
        )
