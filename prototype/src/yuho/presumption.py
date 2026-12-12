"""A presumption, a bar on another presumption and limits on the evidence offered."""

import re

from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage

_AUTHORITY = (
    r"(?:a|the|any)\s+(?:(?:[\w-]+)\s+){0,3}(?:court|tribunal|judge|magistrate)"
)
_CONTRAST = re.compile(
    rf"(?P<allowed>(?P<power>{_AUTHORITY}\s+may\s+presume)\s+(?P<fact>that\s+[^;]+));\s*"
    rf"(?P<but>but)\s+(?P<barred>(?P<ban>{_AUTHORITY}\s+(?:is\s+not\s+to|must\s+not|"
    r"shall\s+not)\s+make\s+(?:a|any)\s+presumption)\s+(?P<scope>(?:as\s+to|about|of)\s+[^;]+))",
    re.IGNORECASE,
)
_SCOPE = re.compile(
    r"(?P<when>(?:whenever|when|where|if)\s+[^,;]+?\s+(?:is|has\s+been)\s+proved),\s*"
    r"(?P<outcome>(?P<proof>(?:all|any)\s+matters\s+may\s+be\s+proved)\s+"
    r"(?P<either>either)\s+(?P<first>in\s+order\s+to\s+[^;]+?),\s*(?P<or>or)\s+"
    r"(?P<second>in\s+order\s+to\s+[^;]+?),\s*"
    r"(?P<limit>which\s+(?:might|could)\s+have\s+been\s+proved\s+if\s+[^;]+))",
    re.IGNORECASE,
)
_REBUTTAL = re.compile(
    r"(?:(?P<context>in\s+(?:any\s+)?proceedings\s+[^,;]+),\s*)?"
    r"(?P<rule>(?:an?|the|any)\s+[^,;]+?\s+is\s+presumed)\s+"
    r"(?P<fact>(?:that|to)\s+[^;]+?)\s+"
    r"(?P<unless>unless\s+(?:an?|the|any|that)\s+[^,;]+?\s+proves\s+"
    r"(?:on\s+(?:the|a)\s+balance\s+of\s+probabilities\s+)?that\s+[^;]+)",
    re.IGNORECASE,
)
_USE = re.compile(
    rf"(?P<use>(?:{_AUTHORITY}|(?:the|an?|any)\s+(?:assessor|party|examiner))\s+may\s+use\s+"
    r"(?:this|that|such|the)\s+presumption)\s+(?P<limit>only\s+(?:to|for|in)\s+[^;]+)",
    re.IGNORECASE,
)
_CORRESPONDENCE = re.compile(
    r"(?P<that>that)\s+(?P<item>(?:a|the|any)\s+(?:[\w-]+\s+){0,2}"
    r"(?:copy|message|document|record|entry|transcript)\b[^,;]*?)\s+"
    r"(?P<comparison>corresponds\s+(?:with|to)\s+[^;]+)",
    re.IGNORECASE,
)


def _presumed_fact(fact: Passage) -> tuple[Detail, ...]:
    if match := _CORRESPONDENCE.fullmatch(fact.text):
        p = Capture(fact, match)
        return (
            Detail("item in question", p["item"], p["that"]),
            Detail("permitted inference", p["comparison"]),
        )
    return (Detail("may presume", fact),)


def presumptions(body: Passage) -> tuple[Proposition, ...]:
    if match := _CONTRAST.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "permit",
                (),
                (p["allowed"],),
                p["power"],
                _presumed_fact(p["fact"]),
            ),
            Proposition(
                body,
                "prohibit",
                (),
                (p["barred"],),
                p["ban"],
                (Detail("excluded subject", p["scope"]),),
                follows=("but", p["but"]),
            ),
        )
    if match := _SCOPE.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "permit",
                (p["when"],),
                (p["outcome"],),
                p["proof"],
                (
                    Detail("when", p["when"]),
                    Detail("purpose", p["first"], p["either"]),
                    Detail("alternative purpose", p["second"], p["or"]),
                    Detail("hypothetical limit", p["limit"]),
                ),
            ),
        )
    if match := _REBUTTAL.fullmatch(body.text):
        p = Capture(body, match)
        scope = (Detail("in", p["context"]),) if match["context"] else ()
        return (
            Proposition(
                body,
                "state",
                (),
                (body,),
                p["rule"],
                (
                    *scope,
                    Detail("presumed fact", p["fact"]),
                    Detail("rebuttal", p["unless"]),
                ),
            ),
        )
    if match := _USE.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "permit",
                (),
                (body,),
                p["use"],
                (Detail("purpose limit", p["limit"]),),
            ),
        )
    return ()
