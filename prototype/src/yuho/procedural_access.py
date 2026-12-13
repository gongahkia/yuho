"""Identify inspection terms and the duties that follow a request for records."""

import re
from dataclasses import replace
from itertools import pairwise

from .provision_parts import Detail, Proposition, Provision
from .rule_passage import Capture, Passage

_SUBJECT = r"(?:the|an?|each|any|every)\s+(?:[\w’'‑-]+\s+){1,10}?"
_CLOSE = re.compile(
    rf"(?P<head>{_SUBJECT}may\s+close)\s+"
    r"(?P<what>(?:the|a|any)\s+[^;]+?)\s+(?P<time>for\s+[^;]+?\s+not\s+exceeding\s+[^;]+)",
    re.IGNORECASE,
)
_ACCESS = re.compile(
    rf"(?P<head>{_SUBJECT}(?:must|shall)\s+be\s+open\s+to\s+(?:the\s+)?inspection)\s+"
    r"(?P<free>of\s+[^,;]+?\s+(?:without\s+charge|free\s+of\s+charge))\s+"
    r"(?P<and>and)\s+(?P<paid>of\s+[^,;]+?\s+on\s+payment\s+[^;]+)",
    re.IGNORECASE,
)
_REQUEST = re.compile(
    rf"(?P<request>(?P<ask>{_SUBJECT}may\s+request)\s+"
    r"(?P<copy>[^;]+?\s+(?:a\s+)?copy\s+of\s+[^;]+?))\s+and\s+"
    rf"(?P<response>(?P<send>{_SUBJECT}(?:must|shall)\s+cause\s+(?:any|the|each|a)\s+"
    r"copy\s+so\s+requested[^;]*?\s+to\s+be\s+(?:sent|supplied|delivered)\s+[^;]+?)\s+"
    r"(?P<time>within\s+[^;]+?)(?:\s+(?P<starts>commencing\s+on\s+[^;]+))?)",
    re.IGNORECASE,
)
_RESTRICTION = re.compile(
    r"(?P<request>[^;]+?),\s*(?P<limit>but\s+only\s+[^;]+?),\s*(?P<fee>on\s+payment\s+[^;]+)",
    re.IGNORECASE,
)


def _copy_terms(copy: Passage) -> tuple[Detail, ...]:
    if match := _RESTRICTION.fullmatch(copy.text):
        parts = Capture(copy, match)
        return (
            Detail("requested copy", parts["request"]),
            Detail("limited to", parts["limit"]),
            Detail("payment", parts["fee"]),
        )
    return (Detail("requested copy", copy),)


def access_claims(body: Passage) -> tuple[Proposition, ...]:
    if match := _CLOSE.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "permit",
                (),
                (body,),
                p["head"],
                (Detail("closure", p["what"]), Detail("time limit", p["time"])),
            ),
        )
    if match := _ACCESS.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "require",
                (),
                (body,),
                p["head"],
                (
                    Detail("free access", p["free"]),
                    Detail("paid access", p["paid"], p["and"]),
                ),
            ),
        )
    if not (match := _REQUEST.fullmatch(body.text)):
        return ()
    p = Capture(body, match)
    if re.search(
        r"\b(?:may|must|shall|unless|except)\b", p["copy"].text, re.IGNORECASE
    ):
        return ()
    start = (Detail("starts", p["starts"]),) if match["starts"] else ()
    return (
        Proposition(
            body, "permit", (), (p["request"],), p["ask"], _copy_terms(p["copy"])
        ),
        Proposition(
            body,
            "require",
            (),
            (p["response"],),
            p["send"],
            (Detail("time limit", p["time"], children=start),),
            follows=("on such a request", p["send"]),
        ),
    )


def closure_question(rules: list[Provision]) -> tuple[Provision, ...]:
    """A closure power alone does not say what happens to inspection rights."""
    for index, (a, b) in enumerate(pairwise(rules)):
        if not (
            isinstance(a, Proposition)
            and isinstance(b, Proposition)
            and a.details
            and b.details
            and a.details[0].relation == "closure"
            and b.details[0].relation == "free access"
        ):
            continue
        obj, *rest = a.details
        name = " ".join(obj.wording.text.lower().split()[:2])
        if " ".join(b.predicate.text.lower().split()[:2]) == name and not re.search(
            r"\b(?:closed?|closure|despite|subject\s+to)\b",
            b.sentence.text,
            re.IGNORECASE,
        ):
            note = (
                (a.predicate, obj.wording, b.predicate),
                "Does the inspection duty continue during this closure?",
            )
            rules[index] = replace(a, details=(replace(obj, question=note), *rest))
    return tuple(rules)
