"""Capture one document action followed by an express list of its contents."""

import re
from dataclasses import dataclass
from itertools import pairwise

from .citations import SECTION_CITATION, SUBSECTION_CITATION
from .coordinated import (
    restricted_power,
    restriction_span,
    valid_action,
    valid_condition,
)
from .layout import MAX_RULE_CHARACTERS
from .modal import MODAL_VERB, complete_interrupted_test, simple_modal_actor
from .rule_passage import Capture, Passage

_WORD = r"[^\W\d_][\w’'‑-]*"
_ACTOR = rf"(?:the|an?|any|every)(?:\s+{_WORD}){{1,5}}"
_DOCUMENT = rf"(?:the|an?|its)\s+(?:{_WORD}\s+){{0,3}}(?:declaration|certificate|notice|statement|report|affidavit|record|form|application)"
_LIST = re.compile(
    r"(?P<actor>[^,;:.!?—–]+?)\s+(?P<modal>must|may|shall)\s+"
    rf"(?P<action>(?:sign|file|submit)\s+(?P<document>{_DOCUMENT})"
    r"\s+(?:stating|specifying|setting\s+out|containing))\s*"
    r"(?P<content_list>[—–:]\s*(?P<first_marker>\(a\))\s+"
    r"(?P<first>[^;:.!?—–]+?)\s*;\s*and\s+(?P<second_marker>\(b\))\s+"
    r"(?P<second>[^;:.!?—–]+?))\.",
    re.I,
)
_PLAIN_ACTOR = re.compile(_ACTOR, re.I)
_PROPOSITION = re.compile(r"that\s+(?P<statement>.+)", re.I)
_REPORTED_MODAL = re.compile(
    rf"(?P<actor>he|she|it|they|{_ACTOR})\s+(?:must|may|shall)"
    r"(?:\s+not)?\s+(?P<body>.+)",
    re.I,
)
_NOMINAL_CONTENT = re.compile(rf"(?:the|an?|its)(?:\s+{_WORD}){{1,25}}", re.I)
_CONTENT_HEAD = re.compile(
    r"addresses?|amounts?|copies|copy|dates?|description|details|duration|grounds|"
    r"identit(?:y|ies)|information|locations?|names?|numbers?|particulars|periods?|places?|"
    r"reasons?|times?",
    re.I,
)
_CONTENTS_PREPOSITIONS = {"about", "for", "from", "in", "of", "on", "to", "under"}
_FINITE_OR_SCOPE = re.compile(
    r"\b(?:is|are|was|were|has|have|does|do|will|can|could|should|would|"
    r"if|when|where|unless|except|otherwise|provided|despite|notwithstanding|"
    r"subject\s+to|and|or|nor|but)\b",
    re.I,
)
_UNFINISHED = re.compile(
    r"\b(?:the|an?|its|of|for|from|under|into|against|within|between|in|"
    r"on|at|to|with|by|after|before|that|which|whether)\Z",
    re.I,
)
_CONTENT_CHARACTERS = re.compile(r"[\w\s’'‑-]+")


@dataclass(frozen=True, slots=True)
class DocumentContents:
    actor: Passage
    restriction: Passage | None
    modal: Passage
    action: Passage
    document: Passage
    contents: tuple[Passage, Passage]
    content_list: Passage


def _marker_indent(text: str, start: int) -> str | None:
    prefix = text[text.rfind("\n", 0, start) + 1 : start]
    return prefix if not prefix.strip(" \t") else None


def _content(text: str) -> bool:
    # Citation punctuation is internal to the cited path. A separate comma
    # could close the list item or introduce a qualifier on the whole duty.
    wording = SECTION_CITATION.sub(
        "citation", SUBSECTION_CITATION.sub("citation", text)
    )
    wording = " ".join(wording.split())
    if not _CONTENT_CHARACTERS.fullmatch(wording) or _UNFINISHED.search(wording):
        return False
    if proposition := _PROPOSITION.fullmatch(wording):
        statement = proposition["statement"]
        if report := _REPORTED_MODAL.fullmatch(statement):
            return (
                simple_modal_actor(report["actor"])
                and not _FINITE_OR_SCOPE.search(report["actor"])
                and valid_action(report["body"])
            )
        test = f"if {statement}"
        return complete_interrupted_test(test) and valid_condition(test)
    if (
        not _NOMINAL_CONTENT.fullmatch(wording)
        or MODAL_VERB.search(wording)
        or _FINITE_OR_SCOPE.search(wording)
    ):
        return False
    words = wording.casefold().split()
    if any(
        right in {"a", "an", "the", "its"} and left not in _CONTENTS_PREPOSITIONS
        for left, right in pairwise(words)
    ):
        return False
    head = next(
        (
            word
            for word, following in pairwise(words)
            if following in _CONTENTS_PREPOSITIONS
        ),
        words[-1],
    )
    return _CONTENT_HEAD.fullmatch(head) is not None


def match_document_contents(passage: Passage) -> DocumentContents | None:
    if len(passage.text) > MAX_RULE_CHARACTERS:
        return None
    match = _LIST.fullmatch(passage.text)
    if not match or _marker_indent(
        passage.text, match.start("first_marker")
    ) != _marker_indent(passage.text, match.start("second_marker")):
        return None

    captured = Capture(passage, match)
    actor = captured["actor"]
    restriction = None
    power = passage.slice(actor.start - passage.start, match.end("modal"))
    if relative := restricted_power(power.text):
        span = restriction_span(relative)
        assert span is not None
        actor = power.slice(0, span[0])
        restriction = power.slice(*span)
    elif (
        not _PLAIN_ACTOR.fullmatch(actor.text)
        or not simple_modal_actor(actor.text)
        or MODAL_VERB.search(actor.text)
        or _FINITE_OR_SCOPE.search(actor.text)
    ):
        return None

    document = captured["document"]
    if MODAL_VERB.search(document.text) or _FINITE_OR_SCOPE.search(document.text):
        return None
    first, second = captured["first"], captured["second"]
    if not (_content(first.text) and _content(second.text)):
        return None
    return DocumentContents(
        actor=actor,
        restriction=restriction,
        modal=captured["modal"],
        action=captured["action"],
        document=document,
        contents=(first, second),
        content_list=captured["content_list"],
    )
