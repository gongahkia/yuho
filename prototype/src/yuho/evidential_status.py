"""Classify a qualified subject without promoting a reported finding."""

import re

from .modal import REPORT_VERB, complete_clause_fragment
from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage

_STATUS = re.compile(
    r"\b(?:is|are|shall\s+(?:not\s+)?be)\s+(?:(?:itself|themselves)\s+)?"
    r"(?:not\s+)?(?:(?:an?\s+)?(?:ir)?relevant(?:\s+facts?)?|"
    r"(?:in)?admissible(?:\s+(?:in|as)\s+evidence)?)\.$",
    re.IGNORECASE,
)
_NOUN = re.compile(
    r"(?:(?:an?|the|any|each|every|such|this|these)\s+[\w’'‑-]+|"
    r"(?:[^\W\d_]{2,}s|evidence)(?=\s+(?:of|in|from|on|under)\b|$))",
    re.IGNORECASE,
)
_PARTICIPLE = r"(?:[a-z]{3,}ed|taken|given|written|made|sworn|sent|kept|held|put|set|read|shown|found)"
_PREPOSITION = r"(?:by|in|under|at|before|to|from|on|with)"
_RELATIVE_END = re.compile(
    rf"\b(?:{_PREPOSITION}|for)\s+which\s+(?P<noun>[^;:?]+?)\s+(?:is|are|was|were)\s+{_PARTICIPLE}$",
    re.IGNORECASE,
)
_OTHER_CLAUSE = re.compile(
    rf'{REPORT_VERB}|[;:!?“”"]|\b(?:whether|if|unless|where|when|except|provided|'
    r"that|who|which|is|are|was|were|has|have|had|may|must|shall|does|do|did|"
    r"asks?|heard|said|thought|testifies|denies|decides?|rules?|asserts?|"
    r"considers?|concludes?|declares?)\b|"
    r"\b(?:stated|held|found|asked|reported|considered|concluded|ruled|declared|decided|"
    rf"believed|denied|testified)\b(?!\s+{_PREPOSITION}\b)|"
    r"\b[a-z]{3,}(?:ed|s)\s+(?:an?|the|this|these|any|every|each)\b",
    re.IGNORECASE,
)
_METHOD = re.compile(
    rf"\b(?P<verb>{_PARTICIPLE})\s+(?P<prep>{_PREPOSITION})\s+",
    re.IGNORECASE,
)
_JOIN = re.compile(
    rf",?\s+(?P<join>and|or)\s+(?P<prep>{_PREPOSITION})\s+",
    re.IGNORECASE,
)
_DESCRIPTION = re.compile(
    r",\s*(?P<words>[a-z]+ing\s+[^,;]+?)\s+(?P<join>and)$", re.IGNORECASE
)
_TOPIC = re.compile(
    r",?\s+(?P<topic>(?:(?P<both>in\s+(?:(?:each|either)\s+case|both\s+cases)),?\s+)?"
    r"(?:as\s+to|as\s+regards|in\s+(?:relation\s+to|respect\s+of)|"
    r"with\s+respect\s+to|concerning|relating\s+to)\s+\S)",
    re.IGNORECASE,
)


def _routes(subject: Passage) -> tuple[Detail, ...]:
    # Repeated prepositions identify the alternatives, even when names
    # within each phrase contain their own conjunctions.
    intact = (Detail("subject", subject),)
    joins = list(_JOIN.finditer(subject.text))
    if len(joins) != 1:
        return intact
    join = joins[0]
    methods = [
        m
        for m in _METHOD.finditer(subject.text, 0, join.start())
        if m["prep"].casefold() == join["prep"].casefold()
    ]
    if len(methods) != 1:
        return intact
    method = methods[0]
    noun = subject.slice(0, method.start())
    details = []
    cue = None
    if description := _DESCRIPTION.search(noun.text):
        p = Capture(noun, description)
        cue = p["join"]
        details.append(Detail("qualification", p["words"]))
        noun = noun.slice(0, description.start())
    if not _NOUN.match(noun.text) or re.search(
        r"\b(?:and|or|not|only|never|without)$", noun.text, re.IGNORECASE
    ):
        return intact
    first = subject.slice(method.start("prep"), join.start())
    last = subject.slice(join.start("prep"))
    limits: tuple[Detail, ...] = ()
    if (topic := _TOPIC.search(last.text)) and (
        topic["both"] or not _TOPIC.search(first.text)
    ):
        tail = last.slice(topic.start("topic"))
        last = last.slice(0, topic.start())
        if topic["both"]:
            limits = (Detail("applies to all", tail),)
        else:
            note = "Does this wording limit both routes or only the last?"
            limits = (Detail("possible qualification", tail, question=(tail, note)),)
    if not all(
        complete_clause_fragment(x.text) and len(x.text.split()) >= 2
        for x in (first, last)
    ):
        return intact
    children = (
        Detail("first route", first),
        Detail(join["join"].casefold(), last, Capture(subject, join)["join"]),
        *limits,
    )
    return (
        Detail("subject", noun),
        *details,
        Detail(
            "qualification", Capture(subject, method)["verb"], cue, children=children
        ),
    )


def evidential_status(body: Passage) -> Proposition | None:
    if not (status := _STATUS.search(body.text)):
        return None
    subject = body.slice(0, status.start())
    if subject.text.endswith(","):
        subject = subject.slice(0, -1)
    if not (head := _NOUN.match(subject.text)) or not complete_clause_fragment(
        subject.text
    ):
        return None
    # A local passive relative can finish a nominal description. Check
    # the rest of the subject for a competing or reporting predicate.
    text = _RELATIVE_END.sub(r" \g<noun>", subject.text[head.end() :])
    text = re.sub(
        r"\b(for|in|under|of|to)\s+that\s+", r"\1 ", text, flags=re.IGNORECASE
    )
    if _OTHER_CLAUSE.search(text):
        return None
    return Proposition(
        body, "state", (), (body,), body.slice(status.start(), -1), _routes(subject)
    )
