"""Capture two expressly disjunctive tests governing one stated effect."""

import re
from dataclasses import dataclass

from .coordinated import valid_action, valid_condition
from .layout import MAX_RULE_CHARACTERS
from .modal import (
    EffectMode,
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
_TRAILING_EFFECT = (
    rf"(?P<effect>(?P<actor>{_SUBJECT})\s+(?P<modal>(?:(?:must|shall)\s+not|may|must|shall))"
    r"\s+(?P<action>[^,;:.!?]+?))\s+"
)
_CLOSED_TESTS = re.compile(
    r"(?:(?P<common>(?:while|when|where)\s+[^,;:.!?]+),\s*)?"
    + _TRAILING_EFFECT
    + r"(?P<condition>if\s+either\s*(?:[—–:]\s*)?"
    r"(?P<first_marker>\(a\))\s+(?P<first>[^,;:.!?\r\n]+?)\s*"
    r";?\s+or\s+(?P<second_marker>\(b\))\s+(?P<second>[^,;:.!?\r\n]+))\.",
    re.I,
)
_WHILE = re.compile(r"(?P<test>.+?)\s+(?P<local>while\s+.+)", re.I)
_INDEFINITE_EVENT = re.compile(r"an?\s+[^\W\d_]+\s+[^\W\d_]{2,}s", re.I)
_MIXED_TESTS = re.compile(
    _TRAILING_EFFECT
    + r"(?P<condition>if\s+(?P<first>[^,;:.!?]+?)\s+(?P<join>and|or)\s+"
    r"(?P<second>[^,;:.!?]+?)\s+(?P<last_join>and|or)\s+(?P<last>[^,;:.!?]+))\.",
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


@dataclass(frozen=True, slots=True)
class TrailingAlternatives:
    wording: Passage
    effect: Passage
    mode: EffectMode
    condition: Passage
    common: Passage | None
    options: tuple[tuple[Passage, Passage | None], ...]


@dataclass(frozen=True, slots=True)
class UnresolvedTrailingChoice:
    wording: Passage
    condition: Passage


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


def _trailing_mode(match: re.Match[str]) -> EffectMode | None:
    if (
        not simple_modal_actor(match["actor"])
        or _UNSAFE_ACTOR.search(match["actor"])
        or not valid_action(match["action"])
        or not ordinary_modal_action(match["action"])
        or _CONNECTIVE.search(match["action"])
    ):
        return None
    mode = effect_mode(match["actor"], match["modal"], match["action"])
    return mode if mode in {"require", "permit", "prohibit"} else None


def _marked_event(text: str) -> bool:
    # An explicit predicate slot can take an unfamiliar inflected event with
    # a simple indefinite singular subject.
    return _test("if " + text) or bool(
        _INDEFINITE_EVENT.fullmatch(text) and valid_condition("if " + text)
    )


def match_mixed_trailing_tests(passage: Passage) -> UnresolvedTrailingChoice | None:
    if (
        (match := _MIXED_TESTS.fullmatch(passage.text))
        and match["join"].casefold() != match["last_join"].casefold()
        and _trailing_mode(match) is not None
        and all(
            not _CONNECTIVE.search(match[part]) and _marked_event(match[part])
            for part in ("first", "second", "last")
        )
    ):
        return UnresolvedTrailingChoice(passage, Capture(passage, match)["condition"])
    return None


def match_trailing_alternatives(passage: Passage) -> TrailingAlternatives | None:
    match = _CLOSED_TESTS.fullmatch(passage.text)
    if (
        not match
        or (mode := _trailing_mode(match)) is None
        or _indent(passage.text, match.start("first_marker"))
        != _indent(passage.text, match.start("second_marker"))
    ):
        return None
    parts = Capture(passage, match)
    common = parts["common"] if match["common"] else None
    if common and not _test("if " + common.text.split(maxsplit=1)[1]):
        return None
    options: list[tuple[Passage, Passage | None]] = []
    for label in ("first", "second"):
        test, local = parts[label], None
        if condition := _WHILE.fullmatch(test.text):
            member = Capture(test, condition)
            test, local = member["test"], member["local"]
        if not _marked_event(test.text) or (
            local is not None and not _test("if " + local.text.split(maxsplit=1)[1])
        ):
            return None
        options.append((test, local))
    if common is None and not any(local for _, local in options):
        return None
    return TrailingAlternatives(
        passage, parts["effect"], mode, parts["condition"], common, tuple(options)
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
