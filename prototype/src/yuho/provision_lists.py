"""Scope and evidence for explicitly coordinated lettered alternatives."""

import re
from dataclasses import dataclass

from .layout import MAX_SCOPE_BLOCKS
from .provision_parts import Detail
from .rule_passage import Capture, Passage


@dataclass(frozen=True, slots=True)
class Enumeration:
    lead: Passage
    items: tuple[Passage, ...]
    connective: Passage
    markers: tuple[Passage, ...]


LIST_OPENING = re.compile(r"[—–:]\s*\(a\)\s+")
_NEXT = re.compile(
    r";\s*(?:(?P<join>and|or)\s+)?\((?P<letter>[b-z])\)\s+", re.IGNORECASE
)
_FINAL_QUALIFIER = re.compile(
    r"(?<=,)\s*(?:unless|except|if|when|where|provided\s+that|subject\s+to)\s+.+",
    re.IGNORECASE | re.DOTALL,
)
_LIST_SCOPE = (
    (
        re.compile(
            r"\b(?:materially|substantially|knowingly|wilfully|intentionally|recklessly)\s+"
            r"[a-z]+(?:ed|ing|s)(?:\s+to)?,?\s+or\s+[a-z]+(?:ed|ing|s)\b",
            re.IGNORECASE,
        ),
        "Does the opening adverb qualify both actions?",
    ),
    (
        re.compile(
            r"\b(?:the|an?)\s+[\w-]+\s+or\s+such\s+other\s+[\w-]+\s+as\s+"
            r"(?:is|may\s+be)\s+(?:named|specified|designated)\b",
            re.IGNORECASE,
        ),
        "Must the first role also be named or specified?",
    ),
)


def _scope_question(
    part: Passage, earlier: tuple[Passage, ...]
) -> tuple[Passage | tuple[Passage, ...], str] | None:
    for pattern, question in _LIST_SCOPE:
        if match := pattern.search(part.text):
            return part.slice(*match.span()), question
    if re.match(
        r"(?:aids|abets|assists)\b.*\bsuch\b", part.text, re.IGNORECASE | re.DOTALL
    ):
        mental = tuple(
            item.slice(*m.span())
            for item in earlier
            if (
                m := re.match(
                    r"(?:knowingly|intentionally|wilfully|recklessly)\b",
                    item.text,
                    re.IGNORECASE,
                )
            )
        )
        if mental:
            return (
                *mental,
                part,
            ), "Does the same mental requirement apply to this participation?"
    return None


def enumeration(body: Passage) -> Enumeration | None:
    opening = LIST_OPENING.search(body.text)
    if not opening:
        return None
    more = list(_NEXT.finditer(body.text, opening.end()))
    if not more or len(more) >= MAX_SCOPE_BLOCKS or not more[-1]["join"]:
        return None
    join = more[-1]["join"]
    if any(
        m["letter"] != chr(ord("b") + i)
        or m["join"]
        and m["join"].casefold() != join.casefold()
        for i, m in enumerate(more)
    ):
        return None
    items = tuple(
        body.slice(a.end(), b.start() if b else None)
        for a, b in zip([opening, *more], [*more, None], strict=True)
    )
    if any(
        not item.text or ";" in item.text or LIST_OPENING.search(item.text)
        for item in items
    ):
        return None
    markers = tuple(
        body.slice(m.start() + m[0].rindex("("), m.end()) for m in [opening, *more]
    )
    return Enumeration(
        body.slice(0, opening.start()), items, Capture(body, more[-1])["join"], markers
    )


def list_details(part: Passage, role: str) -> tuple[Detail, ...]:
    if not (listing := enumeration(part)):
        return (Detail(role, part),)
    if ending := _FINAL_QUALIFIER.search(listing.items[-1].text):
        qualifier = listing.items[-1].slice(*ending.span())
        return (
            Detail(
                role,
                part,
                question=(
                    qualifier,
                    "Does this qualification govern the whole list or only the last item?",
                ),
            ),
        )
    join = listing.connective
    kind = "All of the following" if join.text.casefold() == "and" else "Alternatives"
    head = listing.lead if listing.lead.text else join
    label = (
        kind
        if not listing.lead.text or listing.lead.text.casefold() == "if"
        else f"{kind} · {listing.lead.text}"
    )
    return (
        Detail(
            role,
            head,
            join,
            label=label,
            children=tuple(
                Detail(
                    label.text, item, label, _scope_question(item, listing.items[:i])
                )
                for i, (item, label) in enumerate(
                    zip(listing.items, listing.markers, strict=True)
                )
            ),
        ),
    )
