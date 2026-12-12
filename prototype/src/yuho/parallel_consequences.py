"""Separate a list of liabilities from the terms inside one penalty branch."""

import re

from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage

_UNAVAILABLE = re.compile(
    r"(?:(?P<subject>subject\s+to\s+subsection\s*\(\d+[a-z]?\)),\s*)?"
    r"(?P<amount>(?:any|the|each|every)\s+[^,;]+?)\s+"
    r"(?P<ban>(?:is|are)\s+not\s+payable\s+(?:as|to|by)\s+[^;]+)",
    re.IGNORECASE,
)
_PAYMENT = re.compile(
    r"(?P<ban>no\s+(?:[\w-]+\s+){1,5}is\s+payable)\s+"
    r"(?P<to>to\s+[^;]+?)\s+(?P<except>except\s+[^;]+)",
    re.IGNORECASE,
)
_LIABILITY = re.compile(
    r"(?P<head>(?:shall\s+also\s+be|shall\s+be|is\s+also|is)\s+liable\s+to\s+"
    r"[^,;]+?)\s+(?P<amount>for\s+[^;]+?)\s+(?P<limit>to\s+the\s+extent\s+[^;]+?)"
    r"\s+and\s+(?P<recovery>(?:such|that|the)\s+(?:amount|sum)\s+may\s+be\s+recovered\s+by\s+[^;]+)",
    re.IGNORECASE,
)
_OFFENCE = re.compile(
    r"(?P<verdict>shall(?:,\s*without\s+prejudice\s+to\s+[^,;]+,)?\s+"
    r"be\s+guilty\s+of\s+an\s+offence)\s+and\s+"
    r"(?P<force>shall\s+be\s+liable)\s+(?P<trigger>(?:on|upon)\s+conviction)\s+"
    r"(?P<penalty>to\s+(?:a\s+fine|imprisonment)\s+[^;]+)",
    re.IGNORECASE,
)
_CONTRIBUTION = re.compile(
    r"(?P<event>(?:if|where)\s+[^,;]+?\s+(?:is|has\s+been)\s+recovered\s+from\s+[^,;]+),\s*"
    r"(?P<outcome>(?P<head>(?:he\s+or\s+she|that\s+person|the\s+\w+)\s+"
    r"may\s+recover\s+contribution)\s+(?P<against>(?:against|from)\s+[^;]+))",
    re.IGNORECASE,
)
_NO_TRANSFER = re.compile(
    r"(?P<head>no\s+liability\s+[^,;]+?\s+extends\s+or\s+passes),\s*"
    r"(?P<death>on\s+the\s+death\s+of\s+[^;]+?)\s+"
    r"(?P<estate>nor\s+is\s+the\s+estate\s+[^;]+)",
    re.IGNORECASE,
)
_INCLUDES = re.compile(
    r'(?P<head>in\s+this\s+(?:section|part|act),\s*[“"][^“”"]+[”"]\s+includes)\s+(?P<items>[^;]+)',
    re.IGNORECASE,
)
_QUALIFIED = re.compile(
    r"(?:any|every|each|the|an?)\s+(?:[\w’'‑-]+\s+){1,12}who\s+[^;]+",
    re.IGNORECASE,
)
_OTHER = re.compile(
    r"\b(?:unless|if|except|provided|shall|may|must|continuing|jointly|subsequent)\b",
    re.IGNORECASE,
)


def parallel_liabilities(
    body: Passage, lead: Passage, items: tuple[Passage, ...]
) -> tuple[Proposition, ...]:
    if not (
        len(items) == 2
        and _QUALIFIED.fullmatch(lead.text)
        and not _OTHER.search(lead.text)
        and (first := _OFFENCE.fullmatch(items[0].text))
        and not _OTHER.search(first["penalty"])
        and (second := _LIABILITY.fullmatch(items[1].text))
    ):
        return ()
    a = Capture(items[0], first)
    b = Capture(items[1], second)
    actor = Detail("who", lead)
    return (
        Proposition(body, "state", (lead,), (a["verdict"],), a["verdict"], (actor,)),
        Proposition(
            body,
            "state",
            (a["trigger"],),
            (lead, a["force"], a["penalty"]),
            a["force"],
            (Detail("sanction", a["penalty"]),),
            conviction=a["trigger"],
        ),
        Proposition(
            body,
            "state",
            (lead,),
            (items[1],),
            b["head"],
            (
                actor,
                Detail("amount", b["amount"]),
                Detail("limit", b["limit"]),
                Detail("recovery", b["recovery"]),
            ),
        ),
    )


def related_consequence(body: Passage) -> Proposition | None:
    if (match := _UNAVAILABLE.fullmatch(body.text)) and not re.search(
        r"\b(?:that|says?|states?|claims?|reports?|declares?|whether|may|shall|must)\b",
        match["amount"],
        re.IGNORECASE,
    ):
        p = Capture(body, match)
        scope = (Detail("subject to", p["subject"]),) if match["subject"] else ()
        return Proposition(
            body,
            "prohibit",
            (),
            (body,),
            p["ban"],
            (Detail("amounts", p["amount"]), *scope),
        )
    if match := _PAYMENT.fullmatch(body.text):
        p = Capture(body, match)
        return Proposition(
            body,
            "prohibit",
            (),
            (body,),
            p["ban"],
            (Detail("recipient", p["to"]), Detail("exception", p["except"])),
        )
    if match := _CONTRIBUTION.fullmatch(body.text):
        p = Capture(body, match)
        return Proposition(
            body,
            "permit",
            (p["event"],),
            (p["outcome"],),
            p["head"],
            (Detail("when", p["event"]), Detail("other party", p["against"])),
        )
    if match := _NO_TRANSFER.fullmatch(body.text):
        p = Capture(body, match)
        return Proposition(
            body,
            "state",
            (),
            (body,),
            p["head"],
            (Detail("death", p["death"]), Detail("estate", p["estate"])),
        )
    if match := _INCLUDES.fullmatch(body.text):
        p = Capture(body, match)
        return Proposition(
            body, "state", (), (body,), p["head"], (Detail("includes", p["items"]),)
        )
    return None
