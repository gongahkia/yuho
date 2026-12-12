"""Court permission, service of an order and expressly additional recovery methods."""

import re

from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage

_ORDER = re.compile(
    r"(?P<application>(?:on|upon)\s+(?:an?|the)\s+(?:application|request)\s+[^,;]+),\s*"
    r"(?P<result>(?P<head>(?:the|a)\s+(?:court|judge|tribunal|magistrate)"
    r"(?:\s+or\s+(?:a|the)\s+(?:judge|magistrate))?\s+may\s+order)\s+"
    r"(?P<terms>that\s+[^;]+?)\s+(?P<purpose>for\s+(?:any\s+of\s+)?the\s+purposes?\s+of\s+[^;]+))",
    re.IGNORECASE,
)
_SERVICE = re.compile(
    r"(?P<grant>(?P<head>(?P<order>(?:an|the|any)\s+order\s+(?:under|made\s+under)\s+[^,;]+?)\s+"
    r"may\s+be\s+made)\s+(?P<manner>[^;]+?)),\s*"
    r"(?P<connector>and\s+(?P<service>(?P<duty>(?:must|shall)\s+be\s+served\s+on\s+[^,;]+?)\s+"
    r"(?P<time>(?:at\s+least\s+)?[\w-]+\s+(?:clear\s+)?(?:days?|weeks?|hours?)\s+"
    r"(?:before|after)\s+[^;]+?)\s+(?P<exception>unless\s+[^;]+?\s+otherwise\s+directs?\.)))",
    re.IGNORECASE,
)
_RECOVERY = re.compile(
    r"(?P<event>in\s+the\s+event\s+of\s+[^,;]+?\s+being\s+subjected\s+to\s+[^,;]+),\s*"
    r"(?P<outcome>(?P<head>(?:the|that|such)\s+(?:[\w-]+\s+){1,5}may),\s*"
    r"(?P<other>in\s+addition\s+to\s+[^,;]+),\s*"
    r"(?P<method>be\s+recovered\s+by\s+[^,;]+?)\s+"
    r"(?P<first>of\s+[^,;]+),\s*(?P<or>or)\s+(?P<second>of\s+[^;]+))",
    re.IGNORECASE,
)


def order_effects(body: Passage) -> tuple[Proposition, ...]:
    if match := _ORDER.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "permit",
                (p["application"],),
                (p["result"],),
                p["head"],
                (
                    Detail("on application", p["application"]),
                    Detail("terms", p["terms"]),
                    Detail("purpose", p["purpose"]),
                ),
            ),
        )
    if match := _SERVICE.fullmatch(body.text):
        p = Capture(body, match)
        question = (
            (p["duty"], p["time"], p["exception"]),
            "Can a direction dispense with service or change only its timing?",
        )
        return (
            Proposition(
                body,
                "permit",
                (),
                (p["grant"],),
                p["head"],
                (Detail("procedure", p["manner"]),),
            ),
            Proposition(
                body,
                "require",
                (),
                (p["order"], p["service"]),
                p["duty"],
                (
                    Detail("order", p["order"]),
                    Detail("time limit", p["time"]),
                    Detail("exception", p["exception"], question=question),
                ),
                follows=("service of order", p["connector"]),
            ),
        )
    if match := _RECOVERY.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "permit",
                (p["event"],),
                (p["outcome"],),
                p["head"],
                (
                    Detail("when", p["event"]),
                    Detail("other methods", p["other"]),
                    Detail(
                        "method",
                        p["method"],
                        children=(
                            Detail("applies to", p["first"]),
                            Detail("alternative", p["second"], p["or"]),
                        ),
                    ),
                ),
            ),
        )
    return ()
