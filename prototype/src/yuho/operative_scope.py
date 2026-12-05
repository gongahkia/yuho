"""Source divisions that identify the owner of an operative constraint."""

import re
from dataclasses import dataclass

from . import coordinated
from .layout import MAX_SCOPE_BLOCKS
from .modal import complete_clause_fragment, complete_simple_test, simple_modal_actor
from .rule_passage import Capture, Passage

# Cheap preflight for inspecting saved artifacts at render time.
OPERATIVE_CUE = re.compile(r"\band,\s*unless\b|\bmay,\s*with\b", re.I)
_ACTOR = r"(?:the|an?|any|every|each)(?:\s+[^\W\d_][\w’'‑-]*){1,12}?"
_DUTIES = re.compile(
    r"(?P<trigger>(?:if|when|where)\s+[^,;:.!?]+),\s*"
    rf"(?P<first>(?P<actor>{_ACTOR})\s+(?:must|shall)\s+(?P<action>[^,;:.!?]+?))"
    r"\s+and,\s*(?P<proviso>unless\s+(?P<criterion>[^,;:.!?]+)),\s*"
    rf"(?:(?P<second_actor>{_ACTOR})\s+)?"
    r"(?P<second>(?:must|shall)\s+(?P<next_action>[^,;:.!?]+))\.",
    re.I,
)
_NESTED_SCOPE = re.compile(
    r"\b(?:if|unless|except|only|where|provided|otherwise|subject\s+to|"
    r"despite|notwithstanding|must|shall|may)\b",
    re.I,
)
_OTHER_ACTION = re.compile(r"\b(?:and|or|nor)\b", re.I)
_POWER_HEAD = re.compile(
    rf"(?P<grant>{_ACTOR}\s+may),\s*"
    r"(?P<approval>with\s+(?:(?:the\s+)?(?:prior\s+)?(?:written\s+)?"
    r"(?:approval|consent|authorisation|authorization)\s+of\s+[^,;:.!?]+|"
    r"[^,;:.!?]+[’']s\s+(?:approval|consent|authorisation|authorization))),?\s+"
    r"(?P<instrument>by\s+(?:(?:the|an?)\s+)?(?:written\s+)?"
    r"(?:order|notice|direction|warrant|regulations?|rules?)\b[^,;:.!?\r\n—–]*)"
    r"\s*[—–:]",
    re.I,
)
_PARAGRAPH = re.compile(r"(?m)^([ \t]*)\(([a-z])\)([^\S\r\n]+)")
_OPTION_END = re.compile(r";\s*(?P<choice>or)?\Z", re.I)
_LIMITS = re.compile(
    r"(?P<option>[^;.!?]+?),\s*\r?\n(?P<indent>[ \t]*)"
    r"(?P<limits>(?:(?:in\s+(?:(?:either|each|every)\s+case|both\s+cases)|for\s+all\s+options),\s*)?"
    r"(?:within|in|at|during|for|on)\s+[^;.!?]+)\.",
    re.I,
)
_EXPRESS_COMMON = re.compile(
    r"(?:in\s+(?:(?:either|each|every)\s+case|both\s+cases)|for\s+all\s+options),", re.I
)
_SPECIFICATION = re.compile(
    r"\bas\s+may\s+be\s+(?:specified|designated|prescribed)\b", re.I
)
_QUALIFIED_ACTION = re.compile(r"\A[a-z]+\s+or\s+(?=\w+\s+)", re.I)
_PREPOSITIONAL_ACTION = re.compile(r"(?:inquire|look)\s+into\s+\S", re.I)


@dataclass(frozen=True, slots=True)
class SplitDuties:
    wording: Passage
    trigger: Passage
    actor: Passage
    first: Passage
    proviso: Passage
    criterion: Passage
    second: Passage
    inherits_actor: bool


@dataclass(frozen=True, slots=True)
class LimitedPower:
    wording: Passage
    grant: Passage
    approval: Passage
    instrument: Passage
    options: tuple[Passage, ...]
    choice: Passage
    limits: Passage | None

    @property
    def evidence(self) -> tuple[Passage, ...]:
        return (
            self.grant,
            self.approval,
            self.instrument,
            *self.options[:-1],
            self.choice,
            self.options[-1],
            *((self.limits,) if self.limits else ()),
        )


def split_duties(passage: Passage) -> SplitDuties | None:
    match = _DUTIES.fullmatch(passage.text)
    if (
        match is None
        or not simple_modal_actor(match["actor"])
        or match["second_actor"] is not None
        and match["second_actor"].casefold() != match["actor"].casefold()
    ):
        return None
    # The independently repeated modal and the comma-delimited exception are
    # the boundaries. An inherited actor contributes only its noun phrase.
    if not complete_simple_test(match["trigger"].split(maxsplit=1)[1]):
        return None
    if not (
        complete_simple_test(match["criterion"])
        or re.fullmatch(r"satisfied\s+that\s+\S.+", match["criterion"], re.I)
    ):
        return None
    for part in ("trigger", "action", "criterion", "next_action"):
        text = match[part].split(maxsplit=1)[1] if part == "trigger" else match[part]
        if _NESTED_SCOPE.search(text) or not complete_clause_fragment(text):
            return None
    if _OTHER_ACTION.search(match["action"]) or any(
        re.match(r"(?:not|be)\b", match[part], re.I)
        or not (
            coordinated.valid_action(match[part])
            or _PREPOSITIONAL_ACTION.match(match[part])
        )
        for part in ("action", "next_action")
    ):
        return None
    parts = Capture(passage, match)
    if match["second_actor"]:
        local = passage.slice(match.start("second_actor"), match.end("second"))
    else:
        local = parts["second"]
    return SplitDuties(
        passage,
        parts["trigger"],
        parts["actor"],
        parts["first"],
        parts["proviso"],
        parts["criterion"],
        local,
        match["second_actor"] is None,
    )


def limited_power(passage: Passage) -> LimitedPower | None:
    if "\n" not in passage.text:
        return None
    marks = list(_PARAGRAPH.finditer(passage.text))
    if not 2 <= len(marks) <= MAX_SCOPE_BLOCKS:
        return None
    indent = marks[0][1]
    if any(m[1] != indent or m[2] != chr(ord("a") + i) for i, m in enumerate(marks)):
        return None
    opening = passage.slice(0, marks[0].start())
    head = _POWER_HEAD.fullmatch(opening.text)
    if head is None or not simple_modal_actor(head["grant"]):
        return None
    parts = Capture(opening, head)
    items = [
        passage.slice(mark.end(), marks[i + 1].start() if i + 1 < len(marks) else None)
        for i, mark in enumerate(marks)
    ]
    limits = None
    final = items[-1]
    if closing := _LIMITS.fullmatch(final.text):
        tail = Capture(final, closing)
        tail_indent = closing["indent"]
        if not (
            len(tail_indent) < len(indent)
            and indent.startswith(tail_indent)
            # A tab separates the paragraph labels from the wording of a
            # statutory table. A new line outside that column closes the table.
            or tail_indent == indent
            and all(m[3].startswith("\t") for m in marks)
            or _EXPRESS_COMMON.match(tail["limits"].text)
        ):
            return None
        limits = tail["limits"]
        items[-1] = tail["option"]
    elif final.text.endswith(".") and "," not in final.text:
        items[-1] = final.slice(0, -1)
    else:
        return None
    choice = None
    for index, item in enumerate(items[:-1]):
        end = _OPTION_END.search(item.text)
        if end is None or bool(end["choice"]) != (index == len(items) - 2):
            return None
        if end["choice"]:
            choice = item.slice(*end.span("choice"))
        items[index] = item.slice(0, end.start())
    if choice is None or any(
        not item.text
        or "\n" in item.text
        or ";" in item.text
        or not complete_clause_fragment(item.text)
        or _NESTED_SCOPE.search(_SPECIFICATION.sub("", item.text))
        or not coordinated.valid_action(
            _QUALIFIED_ACTION.sub(
                "", _SPECIFICATION.split(item.text, maxsplit=1)[0], count=1
            )
        )
        for item in items
    ):
        return None
    if limits and _NESTED_SCOPE.search(_SPECIFICATION.sub("", limits.text)):
        return None
    return LimitedPower(
        passage,
        parts["grant"],
        parts["approval"],
        parts["instrument"],
        tuple(items),
        choice,
        limits,
    )
