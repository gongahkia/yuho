"""Keep exceptions and any express residual power on a particular prohibition."""

import re

from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage

_BAN = re.compile(
    r"(?P<head>(?:no\s+(?:one|person|individual)\s+(?:may|shall|must)|"
    r"(?:the|an?|any|every)\s+[^,;]+?\s+(?:shall|must)\s+not)\s+"
    r"(?:be\s+(?:compelled|tried|punished|convicted|sentenced|prosecuted|instituted|"
    r"commenced|brought|continued|disclosed|admitted)|suffer\s+greater\s+punishment))"
    r"\s+(?P<scope>[^;]+)",
    re.IGNORECASE,
)
_SPLIT = re.compile(r",\s*and\s+(?=no\s+(?:person|one|individual)\s+)", re.IGNORECASE)
_RESTRICTION = re.compile(
    r"(?:(?P<act>[^;]+?)\s+)?(?P<exception>(?:except\s+(?:where|if|with|by)|unless)\s+[^;]+)",
    re.IGNORECASE,
)
_RESIDUAL = re.compile(
    r"(?P<condition>unless\s+[^,;]+),\s*(?P<power>in\s+which\s+case\s+"
    r"[^,;]+?\s+may\s+be\s+compelled\s+[^;]+)",
    re.IGNORECASE,
)


def _ban(part: Passage) -> Proposition | None:
    if not (match := _BAN.fullmatch(part.text)):
        return None
    p = Capture(part, match)
    scope = p["scope"]
    details: tuple[Detail, ...] = (Detail("restricted", scope),)
    if exception := _RESTRICTION.fullmatch(scope.text):
        limits = Capture(scope, exception)
        unless = limits["exception"]
        children: tuple[Detail, ...] = ()
        if residual := _RESIDUAL.fullmatch(unless.text):
            text = Capture(unless, residual)
            unless = text["condition"]
            children = (Detail("permitted extent", text["power"]),)
        act = (Detail("restricted", limits["act"]),) if exception["act"] else ()
        details = (*act, Detail("exception", unless, children=children))
    return Proposition(part, "prohibit", (), (part,), p["head"], details)


def protections(body: Passage) -> tuple[Proposition, ...]:
    if boundary := _SPLIT.search(body.text):
        left = _ban(body.slice(0, boundary.start()))
        right = _ban(body.slice(boundary.end()))
        if (
            left
            and right
            and all(
                item.relation == "restricted"
                for item in (*left.details, *right.details)
            )
        ):
            return (left, right)
        return ()
    if re.search(r"\b(?:unless|except)\b", body.text, re.IGNORECASE) and (
        rule := _ban(body)
    ):
        return (rule,)
    return ()
