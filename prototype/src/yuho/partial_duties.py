"""Identify which duty a still-unresolved qualification can reach."""

import re
from dataclasses import dataclass
from typing import Literal

from .coordinated import valid_action
from .modal import EffectMode, complete_simple_test, effect_mode, simple_modal_actor
from .rule_passage import Capture, Passage

_ACTOR = r"(?:the|an?|any|every|each)(?:\s+[^\W\d_][\w’'‑-]*){1,10}?"
_MODAL = r"(?:must|shall)(?:\s+not)?|may"
_APPROVAL = r"with(?=\s+(?:[^\s,;.!?]+\s+){0,9}(?:approval|consent|permission|authori[sz]ation)\b)"
_QUALIFIER_CUE = rf"only\s+if|if|when|unless|subject\s+to|before|after|until|during|within|{_APPROVAL}"
AFTER_SENTENCE = re.compile(
    rf"\s*(?:(?:{_QUALIFIER_CUE})\b|{_ACTOR}\s+(?:{_MODAL})\b)",
    re.I,
)
PARTIAL_DUTY_CUE = re.compile(
    rf"(?:\band,|[.;])\s*(?:and\s+)?(?:{_QUALIFIER_CUE})\b"
    rf"|(?:\b(?:and|or)\s+|[.;]\s*)(?:{_ACTOR}\s+)?(?:{_MODAL})\b",
    re.I,
)
_FIRST = (
    r"(?:(?P<trigger>(?:if|where|when)\s+[^,;.!?]+),\s*)?"
    rf"(?P<first>(?P<actor>{_ACTOR})\s+(?P<modal>{_MODAL})\s+"
    r"(?P<action>[^,;.!?]+?))"
)
_SECOND = rf"(?P<second>(?:(?P<second_actor>{_ACTOR})\s+)?(?:{_MODAL})\s+(?P<second_action>[^,;.!?]+?))"
_QUALIFIER = rf"(?P<qualifier>(?:{_QUALIFIER_CUE})\b[^,;.!?]*)"
_LOCAL = re.compile(
    _FIRST
    + r"(?:\s+and,\s*|;\s*(?:and\s+)?|\.\s+)"
    + _QUALIFIER
    + r",\s*"
    + _SECOND
    + r"\.",
    re.I,
)
_INTERRUPTED = re.compile(
    _FIRST
    + r"(?:\s+and\s+|;\s*(?:and\s+)?|\.\s+)"
    + rf"(?P<second>(?:(?P<second_actor>{_ACTOR})\s+)?(?:{_MODAL}),\s*"
    + _QUALIFIER
    + r",\s*(?P<second_action>[^,;.!?]+))\.",
    re.I,
)
_LOCAL_CLIPPED = re.compile(
    _FIRST + r"(?:\s+and,\s*|;\s*(?:and\s+)?|\.\s+)" + _QUALIFIER, re.I
)
_TRAILING = re.compile(
    _FIRST + r"\s+(?P<join>and|or)\s+" + _SECOND + r"(?:,\s*|\s+)" + _QUALIFIER + r"\.",
    re.I,
)
_SEPARATE_TRAILING = re.compile(
    _FIRST + r"\.\s+" + _SECOND + r"(?:,\s*|\s+)" + _QUALIFIER + r"\.?",
    re.I,
)
_SCOPE_WORD = re.compile(
    rf"\b(?:if|when|where|unless|otherwise|except|only|subject\s+to|provided|"
    rf"despite|notwithstanding|must|shall|may|before|after|during|within|until|{_APPROVAL})\b",
    re.I,
)
_BACKWARD = re.compile(
    r"\b(?:both|each|all|either)\s+(?:duties|obligations|statements|paragraphs)\b|"
    r"\b(?:the\s+(?:first|earlier|preceding|above|foregoing|former)\s+"
    r"(?:duty|requirement|obligation|rule|paragraph)|these\s+(?:duties|requirements)|"
    r"this\s+(?:duty|requirement|obligation)|in\s+either\s+case)\b",
    re.I,
)
_MIXED = re.compile(r"\b(and|or)\b", re.I)
_CUE = re.compile(r"(?:only\s+if|subject\s+to|\w+)\b", re.I)
_INCOMPLETE = re.compile(
    r"(?:\b(?:the|a|an|any|of|to|by|under|and|or|that|is|are|was|were|has|have)\s*\Z)",
    re.I,
)


@dataclass(frozen=True, slots=True)
class PartialDuties:
    wording: Passage
    first: Passage
    trigger: Passage | None
    mode: EffectMode
    withheld: Passage
    qualifier: Passage
    second: Passage | None
    local: bool
    reason: str
    status: Literal["ambiguous", "unsupported"] = "ambiguous"
    connective: Passage | None = None


def match_partial_duties(passage: Passage) -> PartialDuties | None:
    if not PARTIAL_DUTY_CUE.search(passage.text):
        return None
    match = (
        _LOCAL.fullmatch(passage.text)
        or _INTERRUPTED.fullmatch(passage.text)
        or _TRAILING.fullmatch(passage.text)
        or _SEPARATE_TRAILING.fullmatch(passage.text)
    )
    if not match and not passage.text.endswith("."):
        match = _LOCAL_CLIPPED.fullmatch(passage.text)
    if not match:
        return None
    parts = Capture(passage, match)
    first, qualifier = parts["first"], parts["qualifier"]
    second = parts["second"] if match.re != _LOCAL_CLIPPED else None
    trigger = parts["trigger"] if match["trigger"] else None
    mode = effect_mode(match["actor"], match["modal"], match["action"])
    if (
        mode not in {"require", "prohibit", "permit"}
        or not simple_modal_actor(match["actor"])
        or not valid_action(match["action"])
        or _SCOPE_WORD.search(match["action"])
        or (trigger and not complete_simple_test(trigger.text.split(maxsplit=1)[1]))
    ):
        return None
    if second is not None and (
        (match["second_actor"] and not simple_modal_actor(match["second_actor"]))
        or not valid_action(match["second_action"])
        or _SCOPE_WORD.search(match["second_action"])
    ):
        return None
    if (
        second is not None
        and not match["second_actor"]
        and "." in passage.text[match.end("first") : match.start("qualifier")]
    ):
        return None
    if match.re == _TRAILING:
        if _BACKWARD.search(qualifier.text):
            return None
        return PartialDuties(
            passage,
            first,
            trigger,
            mode,
            passage,
            qualifier,
            second,
            False,
            "The final qualification could govern both statements or only the second.",
            connective=parts["join"],
        )

    # Explicit back-references can defeat local punctuation.
    if _BACKWARD.search(qualifier.text):
        return PartialDuties(
            passage,
            first,
            trigger,
            mode,
            passage,
            qualifier,
            second,
            False,
            "The qualification refers beyond its own statement. Which duties it changes remains unresolved.",
        )
    cue = _CUE.match(qualifier.text)
    assert cue is not None
    criterion = qualifier.text[cue.end() :].strip()
    joins = {m[0].lower() for m in _MIXED.finditer(criterion)}
    if second is None and (
        "." in passage.text[match.end("first") : match.start("qualifier")]
        or criterion
        and not _INCOMPLETE.search(criterion)
    ):
        return None
    incomplete = not criterion or _INCOMPLETE.search(criterion) is not None
    if second is not None and not incomplete and joins != {"and", "or"}:
        return None
    reason = (
        "The second statement's qualification is incomplete in this selection."
        if incomplete
        else "The second statement's qualification mixes 'and' and 'or'. Its grouping remains unresolved."
    )
    start = min(second.start, qualifier.start) if second else qualifier.start
    return PartialDuties(
        passage,
        first,
        trigger,
        mode,
        passage.slice(start - passage.start),
        qualifier,
        second,
        True,
        reason,
        status="unsupported" if incomplete else "ambiguous",
    )
