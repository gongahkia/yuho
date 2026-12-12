"""Distinguish a right to show a fact and a controlled power to permit evidence."""

import re

from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage

_SHOW = re.compile(
    r"(?P<permission>(?:a|the|either|any)\s+party\s+(?:to|in)\s+"
    r"(?:[\w-]+\s+){0,8}(?:actions?|suits?|proceedings?|case|hearing|trial|appeal)\s+"
    r"may\s+(?:show|prove|establish|demonstrate))\s+(?P<that>that)\s+"
    r"(?P<object>(?:an?|any|the)\s+[^;]+?)\s+(?P<first>which\s+[^;]+?),\s*"
    r"(?P<second>and\s+which\s+[^,;]+),\s*"
    r"(?P<claim>(?:was|is|has\s+been)\s+[^;]+?)\s+(?P<or>or)\s+"
    r"(?P<other>(?:was|is|has\s+been)\s+[^;]+)",
    re.IGNORECASE,
)
_CONTROL = re.compile(
    r"(?P<rule>(?P<ban>no\s+(?:one|person)\s+is\s+permitted)\s+"
    r"(?P<acts>to\s+[^;]+?),\s*(?P<except>except\s+with\s+the\s+"
    r"(?P<instrument>permission|consent|approval)\s+of\s+(?P<authority>the\s+[^,;]+))),\s*"
    r"(?P<relative>who)\s+(?P<permission>(?P<power>may\s+(?:give|grant)\s+or\s+"
    r"withhold\s+(?:such|that|the)\s+(?P=instrument)\b[^,;]*),\s*"
    r"(?P<control>subject(?:,\s*however,)?\s+to\s+[^;]+))",
    re.IGNORECASE,
)


def evidentiary_permission(body: Passage) -> tuple[Proposition, ...]:
    if match := _SHOW.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "permit",
                (),
                (body,),
                p["permission"],
                (
                    Detail(
                        "about",
                        p["object"],
                        p["that"],
                        children=(
                            Detail("requires", p["first"]),
                            Detail("also requires", p["second"]),
                        ),
                    ),
                    Detail("possible showing", p["claim"]),
                    Detail("alternative", p["other"], p["or"]),
                ),
            ),
        )
    if not (match := _CONTROL.fullmatch(body.text)) or re.search(
        r"\b(?:or|and|unless|except|whether)\b", match["authority"], re.IGNORECASE
    ):
        return ()
    p = Capture(body, match)
    acts = p["acts"]
    restricted: tuple[Detail, ...] = (Detail("restricted", acts),)
    if split := re.fullmatch(
        r"(?P<first>to\s+[^,;]+),\s*(?P<or>or)\s+(?P<next>to\s+[^,;]+)",
        acts.text,
        re.IGNORECASE,
    ):
        words = Capture(acts, split)
        restricted = (
            Detail("restricted", words["first"]),
            Detail("also restricted", words["next"], words["or"]),
        )
    return (
        Proposition(
            body,
            "prohibit",
            (),
            (p["rule"],),
            p["ban"],
            (*restricted, Detail("exception", p["except"])),
        ),
        Proposition(
            body,
            "permit",
            (),
            (p["authority"], p["permission"]),
            p["power"],
            (
                Detail("who", p["authority"], p["relative"]),
                Detail("limit", p["control"]),
            ),
            follows=(
                "decision on permission",
                body.slice(match.start("except"), match.end("power")),
            ),
        ),
    )
