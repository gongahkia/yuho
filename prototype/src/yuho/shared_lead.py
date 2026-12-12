"""Bind a shared actor to each independently worded modal in a list."""

import re

from .modal import (
    REPORT_VERB,
    contains_subject_predicate,
    effect_mode,
    permission_bearer,
    simple_modal_actor,
    unresolved_active_may,
)
from .provision_lists import Enumeration, list_details
from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage

_PREFIX = re.compile(
    r"(?:(?P<purpose>for\s+the\s+purposes?\s+of\s+[^,;]+)|"
    r"(?P<condition>(?:if|when|where|whenever)\s+[^;]+)),\s*(?P<actor>[^,;]+)",
    re.IGNORECASE,
)
_ACTION = re.compile(
    r"(?P<verb>must(?:\s+not)?|shall(?:\s+not)?|may)\s+(?P<act>[^;]+)",
    re.IGNORECASE,
)
_LIMIT = re.compile(
    r"\b(?:provided\s+that|unless|except|subject\s+to|only\s+if|whether)\b",
    re.IGNORECASE,
)
_DECISION_AFTER_LIST = re.compile(
    r",\s*(?P<result>(?P<head>(?:a|the|an)\s+(?:[\w-]+\s+){0,4}"
    r"(?:court|judge|tribunal|magistrate|commissioner|officer|registrar|authority)\s+may),\s*"
    r"(?P<test>if\s+[^,;]+),\s*(?P<action>(?:order|direct|require|permit|grant|refuse|"
    r"exclude|vary|revoke|authorise|allow)\s+[^;]+))$",
    re.IGNORECASE,
)


def decision_after_list(body: Passage, listing: Enumeration) -> Proposition | None:
    """Keep the post-list assessment with the decision it controls."""
    tail = listing.items[-1]
    if not (
        re.match(r"(?:if|where|when)\s+", listing.lead.text, re.IGNORECASE)
        and (match := _DECISION_AFTER_LIST.search(tail.text))
        and match.start()
    ):
        return None
    p = Capture(tail, match)
    comma = tail.start - body.start + match.start()
    guard = body.slice(0, comma + 1)
    terms = list_details(body.slice(0, comma), "when")
    if not terms[0].children or _LIMIT.search(guard.text):
        return None
    return Proposition(
        body,
        "permit",
        (guard,),
        (p["result"],),
        p["head"],
        (*terms, Detail("decision test", p["test"]), Detail("action", p["action"])),
    )


def shared_actor(body: Passage, listing: Enumeration) -> tuple[Proposition, ...]:
    """An 'and' list can combine different legal forces under one heading."""
    actor = header = lead = listing.lead
    condition: tuple[Passage, ...] = ()
    context: tuple[Detail, ...] = ()
    if prefix := _PREFIX.fullmatch(lead.text):
        p = Capture(lead, prefix)
        actor = p["actor"]
        if prefix["condition"]:
            header = actor
            condition = (p["condition"],)
            context = (Detail("when", p["condition"]),)
        else:
            context = (Detail("purpose", p["purpose"]),)
    if (
        not permission_bearer(actor.text)
        or not simple_modal_actor(actor.text)
        or contains_subject_predicate(actor.text)
        or re.search(REPORT_VERB, actor.text, re.IGNORECASE)
    ):
        return ()
    # An actor repeated in the condition can be located by the list opener.
    extended = body.slice(
        header.start - body.start, listing.markers[0].start - body.start
    )
    rules = []
    for item, marker in zip(listing.items, listing.markers, strict=True):
        if not (action := _ACTION.fullmatch(item.text)) or _LIMIT.search(item.text):
            return ()
        mode = effect_mode(actor.text, action["verb"], action["act"])
        if mode not in ("permit", "require", "prohibit") or (
            mode == "permit" and unresolved_active_may(actor.text, action["act"])
        ):
            return ()
        rules.append(
            Proposition(
                body,
                mode,
                condition,
                (header, item),
                item,
                (Detail("who", actor, marker), *context),
                shared_force=(extended, item),
            )
        )
    return tuple(rules)
