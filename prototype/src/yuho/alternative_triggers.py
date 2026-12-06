"""Capture two expressly disjunctive tests governing one stated effect."""

import re
from dataclasses import dataclass

from .citations import SECTION_CITATION, SUBSECTION_CITATION
from .coordinated import valid_action, valid_condition
from .layout import MAX_RULE_CHARACTERS, MAX_SCOPE_BLOCKS
from .modal import (
    EffectMode,
    complete_clause_fragment,
    complete_interrupted_test,
    declared_state,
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
_MODAL_EFFECT = (
    rf"(?P<effect>(?P<actor>{_SUBJECT})\s+(?P<modal>(?:(?:must|shall)\s+not|may|must|shall))"
    r"\s+(?P<action>[^,;:.!?]+?))"
)
_TRAILING_EFFECT = _MODAL_EFFECT + r"\s+"
_CLOSED_TESTS = re.compile(
    r"(?:(?P<common>(?:while|when|where)\s+[^,;:.!?]+),\s*)?"
    + _TRAILING_EFFECT
    + r"(?P<condition>if\s+either\s*(?:[—–:]\s*)?"
    r"(?P<first_marker>\(a\))\s+(?P<first>[^,;:.!?\r\n]+?)\s*"
    r";?\s+or\s+(?P<second_marker>\(b\))\s+(?P<second>[^,;:.!?\r\n]+))\.",
    re.I,
)
_WHILE = re.compile(r"(?P<test>.+?)\s+(?P<local>while\s+.+)", re.I)
_LOCAL_CONJUNCTION = re.compile(r"(?P<test>.+?)\s+(?P<local>and\s+.+)", re.I)
_INDEFINITE_EVENT = re.compile(r"an?\s+[^\W\d_]+\s+[^\W\d_]{2,}s", re.I)
_MIXED_TESTS = re.compile(
    _TRAILING_EFFECT
    + r"(?P<condition>if\s+(?P<first>[^,;:.!?]+?)\s+(?P<join>and|or)\s+"
    r"(?P<second>[^,;:.!?]+?)\s+(?P<last_join>and|or)\s+(?P<last>[^,;:.!?]+))\.",
    re.I,
)
_OPENING_TEST = r"(?:if|when|where)\s+"
_MARKED_EITHER = (
    r"and\s+either\b(?:\s+of\s+the\s+following"
    r"(?:\s+(?:conditions|circumstances|grounds))?\s+"
    r"(?:applies|exists|is\s+(?:met|satisfied))\b)?"
)
_QUALIFIED_CHOICE = (
    rf"(?P<condition>(?P<common>{_OPENING_TEST}[^,;:.!?—–]+?)"
    rf"(?P<opening>\s+{_MARKED_EITHER}\s*(?:[—–:]\s*)?|\s*[—–:]\s*)"
    r"(?P<choices>[^,.:!?]+))"
)
_EFFECT_BEFORE_CHOICES = re.compile(
    rf"(?P<effect>[^,;:.!?]+?)\s+{_QUALIFIED_CHOICE}\.", re.I
)
_EFFECT_AFTER_CHOICES = re.compile(
    rf"{_QUALIFIED_CHOICE},\s+(?P<effect>[^,;:.!?]+)\.", re.I
)
_BASIS_LEAD = re.compile(
    rf"(?P<criterion>{_OPENING_TEST}(?:the|an?|such|this|that)\s+"
    r"(?:[\w’'‑-]+\s+){1,10}(?:is|are)\s+"
    r"(?:justified|warranted|necessary|appropriate))\s+"
    r"(?:in\s+view\s+of|on\s+the\s+basis\s+of|by\s+reason\s+of|having\s+regard\s+to)"
    r"(?:\s+either(?:\s+of\s+the\s+following(?:\s+grounds)?)?)?",
    re.I,
)
_QUALIFIED_EFFECT = re.compile(_MODAL_EFFECT, re.I)
_JUDGMENT_LEAD = re.compile(
    rf"(?P<cue>if|where|when)\s+(?P<holder>{_SUBJECT}|it|he|she|they)\s+"
    r"(?P<standard>is\s+satisfied|believes|has\s+(?:reasonable\s+)?"
    r"(?:reason|grounds)\s+to\s+believe|is\s+of\s+(?:the\s+)?opinion)"
    r"\b(?:,\s*on\s+the\s+application\s+of\s+(?:the|an?)\s+[\w’'‑-]+,?)?"
    r"\s*(?P<that>\bthat\b)?\s*",
    re.IGNORECASE,
)
_JUDGMENT_LAST = re.compile(
    r"(?P<effect>[^,;:.!?]+?)\s+(?P<test>(?:if|where|when)\s+[^.!?]+)\.", re.IGNORECASE
)
_JUDGMENT_FIRST = re.compile(
    r"(?P<test>(?:if|where|when)\s+[^.!?]+),\s*(?P<effect>[^,;:.!?]+)\.", re.IGNORECASE
)
_FURTHER_SCOPE = re.compile(
    r"\b(?:must|shall|may|unless|except|otherwise|provided|subject\s+to|"
    r"before|after|within|until|if|when|where|while)\b",
    re.IGNORECASE,
)
_FINITE = re.compile(
    r"\S\s+(?:is|are|was|were|has|have|had|would|could|can)\s+\S", re.IGNORECASE
)
_SHARED_ACTION_OBJECT = re.compile(
    r"(?P<first>[a-z]+)\s+or\s+(?P<second>[a-z]+)\s+"
    r"(?P<object>(?:the|an?|any|its|such)\s+.+)",
    re.I,
)
_DEFENCE_EFFECT = re.compile(
    r"(?:it\s+is\s+a\s+defen[cs]e|(?:a\s+person|the\s+accused)\s+has\s+a\s+defen[cs]e)",
    re.I,
)
_LABELLED_CHOICE = re.compile(r"(?<!\S)\(([a-z])\)[^\S\r\n]+", re.I)
_QUOTED_WORDING = re.compile(r"""["“”‘]|(?<!\w)'(?=\S)""")
_SHARED_WORDS = re.compile(
    r"\b(?:if|where|when|unless|only|whether|except|otherwise|may|must|shall)\b", re.I
)
_INFLECTED_TRANSITIVE_TEST = re.compile(
    rf"(?P<actor>{_SUBJECT})\s+[a-z]+(?:s|ed)\s+"
    r"(?:the|an?|any|its|such|his|her|their)\s+\S.*",
    re.I,
)
_CONTINUING_TEST = re.compile(
    rf"(?P<actor>{_SUBJECT})\s+(?:remains?|continues?\s+to\s+be)\s+"
    r"(?:in\s+(?:effect|force|operation)|effective|operative|pending|valid)",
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
    choice_wording: Passage | None = None
    criterion: Passage | None = None


@dataclass(frozen=True, slots=True)
class UnresolvedTrailingChoice:
    wording: Passage
    condition: Passage
    reason: str = "The wording uses both 'and' and 'or' without establishing which tests form an alternative."


@dataclass(frozen=True, slots=True)
class JudgmentClause:
    wording: Passage
    condition: Passage
    effect: tuple[Passage, ...]
    mode: EffectMode
    interruption: Passage | None = None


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


def _qualified_mode(effect: str) -> EffectMode | None:
    if declared_state(effect) or _DEFENCE_EFFECT.fullmatch(effect):
        return "state"
    match = _QUALIFIED_EFFECT.fullmatch(effect)
    if (
        match is None
        or not simple_modal_actor(match["actor"])
        or _UNSAFE_ACTOR.search(match["actor"])
    ):
        return None
    action = SUBSECTION_CITATION.sub(
        "citation", SECTION_CITATION.sub("citation", match["action"])
    )
    actions: tuple[str, ...] = (action,)
    if _CONNECTIVE.search(action):
        shared = _SHARED_ACTION_OBJECT.fullmatch(action)
        if shared is None or _CONNECTIVE.search(shared["object"]):
            return None
        actions = tuple(
            f"{shared[name]} {shared['object']}" for name in ("first", "second")
        )
    if not all(valid_action(part) and ordinary_modal_action(part) for part in actions):
        return None
    modes = {effect_mode(match["actor"], match["modal"], part) for part in actions}
    if len(modes) == 1:
        (mode,) = modes
        return mode if mode in {"require", "permit", "prohibit", "state"} else None
    return None


def _qualified_test(text: str) -> bool:
    if _marked_event(text):
        return True
    # The marked choice supplies the test's role. Require a written bearer
    # with a direct object or a clear continuing state.
    return bool(
        (
            test := _INFLECTED_TRANSITIVE_TEST.fullmatch(text)
            or _CONTINUING_TEST.fullmatch(text)
        )
        and simple_modal_actor(test["actor"])
        and not _UNSAFE_ACTOR.search(test["actor"])
        and not _CONNECTIVE.search(text)
        and not _SHARED_WORDS.search(text)
        and valid_condition("if " + text)
        and complete_clause_fragment(text)
    )


def _qualified_members(source: Passage, choices: Passage) -> tuple[Passage, ...]:
    markers = list(_LABELLED_CHOICE.finditer(choices.text))
    if not markers:
        join = list(re.finditer(r"\bor\b", choices.text, re.I))
        if len(join) != 1 or ";" in choices.text:
            return ()
        (connector,) = join
        inline = choices.slice(0, connector.start()), choices.slice(connector.end())
        # A final unbracketed time or condition might govern the entire choice.
        if any(
            re.search(r"\b(?:if|unless|while|within|before|after)\b", part.text, re.I)
            for part in inline
        ):
            return ()
        return inline
    if markers[0].start() != 0 or not 2 <= len(markers) <= MAX_SCOPE_BLOCKS:
        return ()
    offset = choices.start - source.start
    indent = _indent(source.text, offset + markers[0].start())
    members = []
    for index, marker in enumerate(markers):
        if (
            marker[1].lower() != chr(ord("a") + index)
            or _indent(source.text, offset + marker.start()) != indent
        ):
            return ()
        item = choices.slice(
            marker.end(),
            markers[index + 1].start() if index + 1 < len(markers) else None,
        )
        if index + 1 < len(markers):
            separator = r";\s*or\Z" if index + 2 == len(markers) else r";\Z"
            if not (join_end := re.search(separator, item.text, re.I)):
                return ()
            item = item.slice(0, join_end.start())
        if ";" in item.text:
            return ()
        members.append(item)
    return tuple(members)


def _judgment_member(text: str, listed: bool, shared_that: bool) -> bool:
    if not shared_that:
        if not listed or not (that := _THAT.match(text)):
            return False
        text = text[that.end() :]
    if listed and (inner := re.match(r"if\s+([^,;]+),\s*", text, re.IGNORECASE)):
        # This inner hypothetical ends inside the same labelled ground.
        if not _FINITE.search(inner[1]) or _FURTHER_SCOPE.search(inner[1]):
            return False
        text = text[inner.end() :]
    return (
        bool(_FINITE.search(text) or _qualified_test(text))
        and complete_clause_fragment(text)
        and not _FURTHER_SCOPE.search(text)
        and not re.search(
            r"\b(?:and|or|that|is|are|was|were|has|have|would|could|can)\Z",
            text,
            re.IGNORECASE,
        )
        and (listed or not re.search(r"[,;:—–]|\([a-z]\)", text, re.IGNORECASE))
    )


def match_judgment(
    passage: Passage,
) -> JudgmentClause | UnresolvedTrailingChoice | None:
    """Retain the holder, standard and its whole complement in one test."""
    if len(passage.text) > MAX_RULE_CHARACTERS or _QUOTED_WORDING.search(passage.text):
        return None
    match = _JUDGMENT_LAST.fullmatch(passage.text) or _JUDGMENT_FIRST.fullmatch(
        passage.text
    )
    if match:
        parts = Capture(passage, match)
        condition, effect = parts["test"], parts["effect"]
        lead = _JUDGMENT_LEAD.match(condition.text)
        mode = _qualified_mode(effect.text) if lead else None
        if lead and mode and simple_modal_actor(lead["holder"]):
            body = condition.slice(lead.end())
            listed = re.match(r"[—–:]\s*", body.text)
            if listed:
                members = _qualified_members(passage, body.slice(listed.end()))
            else:
                members = (body,) if lead["that"] else ()
            if members and all(
                _judgment_member(member.text, bool(listed), bool(lead["that"]))
                for member in members
            ):
                return JudgmentClause(passage, condition, (effect,), mode)
            return UnresolvedTrailingChoice(
                passage,
                condition,
                "The decision-maker's assessment or the limits of its condition are unresolved.",
            )
    # An interrupted effect has non-contiguous evidence. Keep the independent
    # interruption on the action while preserving the assessment as one test.
    if _JUDGMENT_LEAD.match(passage.text) and (
        parsed := match_alternative_trigger(passage)
    ):
        return JudgmentClause(
            passage,
            parsed.condition,
            (parsed.actor, parsed.modal, parsed.action),
            "permit" if parsed.modal.text.lower() == "may" else "require",
            parsed.interrupted,
        )
    return None


def match_qualified_alternatives(
    passage: Passage,
) -> TrailingAlternatives | UnresolvedTrailingChoice | None:
    """Capture an explicit shared condition or evaluative lead over alternatives."""
    if len(passage.text) > MAX_RULE_CHARACTERS or _QUOTED_WORDING.search(passage.text):
        return None
    match = _EFFECT_BEFORE_CHOICES.fullmatch(
        passage.text
    ) or _EFFECT_AFTER_CHOICES.fullmatch(passage.text)
    if match is None or (mode := _qualified_mode(match["effect"])) is None:
        return None
    parts = Capture(passage, match)
    common = parts["common"]
    basis = _BASIS_LEAD.fullmatch(common.text)
    if not basis and (
        "either" not in match["opening"].casefold()
        or not _qualified_test(common.text.split(maxsplit=1)[1])
    ):
        return None
    unresolved = UnresolvedTrailingChoice(
        passage,
        parts["condition"],
        "The wording does not establish the alternatives or which qualifications go with each one.",
    )
    if basis and _SHARED_WORDS.search(common.text.split(maxsplit=1)[1]):
        return unresolved
    options = []
    choices = parts["choices"]
    labelled = _LABELLED_CHOICE.match(choices.text) is not None
    for part in _qualified_members(passage, choices):
        predicate, local = part, None
        # A nominal basis keeps its written description, including any
        # temporal limit, together in its own branch.
        if not basis and (
            suffix := _WHILE.fullmatch(part.text)
            or (labelled and _LOCAL_CONJUNCTION.fullmatch(part.text))
        ):
            member = Capture(part, suffix)
            predicate, local = member["test"], member["local"]
        if (
            not predicate.text
            or not complete_clause_fragment(predicate.text)
            or (basis and _SHARED_WORDS.search(predicate.text))
            or (
                not basis
                and (
                    not _qualified_test(predicate.text)
                    or local is not None
                    and not _qualified_test(local.text.split(maxsplit=1)[1])
                )
            )
        ):
            return unresolved
        options.append((predicate, local))
    if len(options) < 2:
        return unresolved
    return TrailingAlternatives(
        passage,
        parts["effect"],
        mode,
        parts["condition"],
        common,
        tuple(options),
        parts["choices"],
        common.slice(*basis.span("criterion")) if basis else None,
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
