"""Preserve a procedural trigger and the limits on the responding actor separately."""

import re

from .modal import contains_subject_predicate, effect_mode, unresolved_active_may
from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage

_RESPONSE = re.compile(
    r"(?P<event>(?:if|where|when)\s+[^,;!?]+?),\s*(?P<result>"
    r"(?P<head>(?P<actor>(?:the|an?|each|any|every|its)\s+(?:[\w’'‑-]+\s+){0,5}"
    r"[\w’'‑-]+)\s+(?P<modal>may|must|shall))\s+"
    r"(?P<action>(?:return|send|file|serve|extend|post|record|deliver|submit|give|lodge)"
    r"\s+[^;!?]+))",
    re.IGNORECASE,
)
_SUSPENSION = re.compile(
    r"(?P<head>(?:the|an?|any)\s+(?:pending\s+)?(?:application|appeal|request|filing)"
    r"\s+does\s+not\s+(?:stay|suspend|extend|interrupt))\s+(?P<subject>[^,;]+)",
    re.IGNORECASE,
)
_LIMIT = re.compile(
    r"\b(?:within|before|after|at\s+expiry|extension|extend|deadline|by\s+the\s+end|"
    r"even\s+if|no\s+later\s+than)\b",
    re.IGNORECASE,
)
_EMBEDDED = re.compile(
    r"\b(?:asks?|says?|writ(?:es|ten)|states?|reports?|provides?|whether|unless|"
    r"except|other\s+than|provided\s+that|subject\s+to|only\s+if|despite)\b",
    re.IGNORECASE,
)
_REPORT = re.compile(
    r'\b(?:says?|states?|reports?|declares?|certifies|records?|alleges?)\s+(?:that\b|whether\b|["“])',
    re.IGNORECASE,
)


def procedural_window(body: Passage) -> Proposition | None:
    if match := _SUSPENSION.fullmatch(body.text):
        p = Capture(body, match)
        return Proposition(
            body, "state", (), (body,), p["head"], (Detail("unchanged", p["subject"]),)
        )
    if not (
        _LIMIT.search(body.text)
        and (match := _RESPONSE.fullmatch(body.text))
        and not contains_subject_predicate(match["actor"])
        and not _REPORT.search(match["event"])
        and not _EMBEDDED.search(match["result"])
    ):
        return None
    mode = effect_mode(match["actor"], match["modal"], match["action"])
    if mode not in ("permit", "require"):
        return None
    if mode == "permit" and unresolved_active_may(match["actor"], match["action"]):
        return None
    p = Capture(body, match)
    event = p["event"]
    # An exact quote may include the delimiting comma. The date before it
    # belongs to the event even if all its bytes appear on the response.
    guard = body.slice(0, match.end("event") + 1)
    return Proposition(
        body,
        mode,
        (guard,),
        (p["result"],),
        p["head"],
        (Detail("when", event), Detail("action", p["action"])),
    )
