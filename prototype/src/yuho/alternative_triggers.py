"""Capture two expressly disjunctive tests governing one stated effect."""

import re
from dataclasses import dataclass

from .coordinated import valid_action, valid_condition
from .layout import MAX_RULE_CHARACTERS
from .modal import (
    complete_interrupted_test,
    effect_mode,
    ordinary_modal_action,
    simple_modal_actor,
)
from .rule_passage import Capture, Passage

_SUBJECT = r"(?:the|an?|any|every)(?:\s+[^\W\d_][\w’'‑-]*){1,5}"
_TRIGGER = r"(?:finds|decides|determines|concludes|rules|is\s+satisfied)"
_ALTERNATIVES = re.compile(
    rf"(?P<condition>(?P<lead>if(?:\s+(?P<finder>{_SUBJECT})\s+"
    rf"(?P<trigger>{_TRIGGER})(?:\s+(?P<lead_that>that))?)?)"
    r"\s*[—–:]\s*(?P<first_marker>\(a\))\s+(?P<first>[^,;:.!?]+?)\s*"
    r"(?P<disjunction>;\s*or)\s+(?P<second_marker>\(b\))\s+(?P<second>[^,;:.!?]+?)),"
    rf"\s*(?P<actor>{_SUBJECT})\s+(?P<modal>may|must|shall)"
    r"(?:,\s*(?P<interrupted>[^,;:.!?]+),)?\s+(?P<action>[^,;:.!?]+)\.",
    re.I,
)
_THAT = re.compile(r"that\s+", re.I)
_UNSAFE_ACTOR = re.compile(
    r"\b(?:if|when|where|not|no|is|are|was|were|be|has|have|"
    r"must|may|shall|can|will|would|should|provided|otherwise|unless)\b",
    re.I,
)
_CONNECTIVE = re.compile(r"\b(?:and|or|nor)\b", re.I)
_INCOMPLETE_END = re.compile(
    r"\b(?:against|under|within|from|into|after|before)\Z", re.I
)
_WORDS = re.compile(r"[\w\s’'‑()\-]+")
_NESTED_MARKER = re.compile(r"(?<!\S)\([a-z]+\)(?=\s|$)", re.I)
_DEADLINE = re.compile(
    r"within\s+(?:[1-9][0-9]*|one)\s+(?:hours?|days?|weeks?|months?|years?)"
    r"(?:\s+(?:after|before)\s+(?P<event>.+))?",
    re.I,
)
_RULING_ROUTE = re.compile(
    r"on\s+(?:the|an?)\s+(?:plea|application|request|motion|objection)"
    r"(?:\s+(?:as\s+(?:the|an?)\s+preliminary\s+(?:question|matter|issue)|"
    r"at\s+(?:the|an?|any)\s+(?:stage|hearing|start|end)"
    r"(?:\s+of\s+(?:the|an?)\s+(?:[\w’'‑-]+\s+){0,3}[\w’'‑-]+)?))?"
    r"\s+that\s+(?P<test>.+)",
    re.I,
)
_RECEIPT_EVENT = re.compile(
    r"(?:having\s+received|receiving|receipt\s+of|being\s+served\s+with|service\s+of)"
    r"\s+(?:(?:the|an?)\s+)?(?:notice|order|document|summons|decision)"
    r"(?:\s+of\s+(?:the|that)\s+[\w’'‑-]+)?",
    re.I,
)


@dataclass(frozen=True, slots=True)
class AlternativeTrigger:
    condition: Passage
    lead: Passage
    shared_trigger: bool
    alternatives: tuple[Passage, Passage]
    disjunction: Passage
    actor: Passage
    modal: Passage
    action: Passage
    interrupted: Passage | None


def _indent(text: str, start: int) -> str | None:
    """Return an own-line marker's indentation, or None for an inline marker."""
    prefix = text[text.rfind("\n", 0, start) + 1 : start]
    return prefix if not prefix.strip(" \t") else None


def _test(text: str) -> bool:
    return bool(
        _WORDS.fullmatch(text)
        and not _NESTED_MARKER.search(text)
        and not _INCOMPLETE_END.search(text)
        and valid_condition(text)
        and complete_interrupted_test(text)
    )


def _interruption(text: str) -> bool:
    if deadline := _DEADLINE.fullmatch(text):
        event = deadline["event"]
        return (
            event is None
            or _test(f"if {event}")
            or bool(_RECEIPT_EVENT.fullmatch(event))
        )
    return _test(text)


def match_alternative_trigger(passage: Passage) -> AlternativeTrigger | None:
    if len(passage.text) > MAX_RULE_CHARACTERS:
        return None
    match = _ALTERNATIVES.fullmatch(passage.text)
    if not match:
        return None
    first_indent = _indent(passage.text, match.start("first_marker"))
    if first_indent != _indent(passage.text, match.start("second_marker")):
        return None
    action_indent = _indent(passage.text, match.start("actor"))
    if (
        first_indent is not None
        and action_indent is not None
        and (
            not first_indent.startswith(action_indent)
            or action_indent == first_indent != ""
        )
    ):
        return None

    shared_trigger = match["finder"] is not None
    if any(
        _UNSAFE_ACTOR.search(match[group]) or not simple_modal_actor(match[group])
        for group in ("actor", "finder")
        if match[group]
    ):
        return None
    for group in ("first", "second"):
        predicate = " ".join(match[group].split())
        if (
            match["trigger"]
            and match["trigger"].casefold() == "rules"
            and match["lead_that"] is None
            and (route := _RULING_ROUTE.fullmatch(predicate))
        ):
            if _CONNECTIVE.search(predicate[: route.start("test")]) or not _test(
                f"if {route['test']}"
            ):
                return None
            continue
        that = _THAT.match(predicate)
        if bool(that) != (shared_trigger and match["lead_that"] is None):
            return None
        if that:
            predicate = predicate[that.end() :]
        if not _test(f"if {predicate}"):
            return None

    action = " ".join(match["action"].split())
    if (
        not _WORDS.fullmatch(action)
        or _NESTED_MARKER.search(action)
        or _CONNECTIVE.search(action)
        or _INCOMPLETE_END.search(action)
        or not valid_action(action)
        or not ordinary_modal_action(action)
        or effect_mode(match["actor"], match["modal"], action)
        not in {"permit", "require"}
    ):
        return None
    if match["interrupted"] is not None and not _interruption(
        " ".join(match["interrupted"].split())
    ):
        return None

    captured = Capture(passage, match)
    return AlternativeTrigger(
        condition=captured["condition"],
        lead=captured["lead"],
        shared_trigger=shared_trigger,
        alternatives=(captured["first"], captured["second"]),
        disjunction=captured["disjunction"],
        actor=captured["actor"],
        modal=captured["modal"],
        action=captured["action"],
        interrupted=captured["interrupted"]
        if match["interrupted"] is not None
        else None,
    )
