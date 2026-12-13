"""Read the trigger, bearer and deadline of each individual procedural step."""

import re

from .coordinated import ACTIVE_OBJECT, valid_action
from .modal import (
    REPORT_VERB,
    WRITTEN_BEARER,
    bounded_claims,
    contains_subject_predicate,
    effect_mode,
    ordinary_modal_action,
    permission_bearer,
    simple_modal_actor,
    unresolved_active_may,
)
from .provision_parts import Dependency, Detail, Proposition
from .quantity_wording import DURATION_UNIT_WORDING, NUMBER_WORDING
from .rule_passage import Capture, Passage

_FRAME = re.compile(
    r"(?P<prefix>(?:(?:if|when|where|after)\s+|(?:at|in)\s+(?:the\s+|an?\s+)?"
    r"(?:trial|hearing|prosecution|proceedings?)\b)[^;]+),\s*(?P<rest>[^,;]+)",
    re.IGNORECASE,
)
_TIME = re.compile(
    r"(?P<prefix>(?:by(?=\s+(?:noon|midnight|the\s+(?:end|expiry|close)\s+of)\b)|"
    r"on\s+(?:receiving|receipt\s+of)|in\s+(?:fixing|determining))"
    r"\s+[^,;]+)\s+(?P<rest>(?:the|a|an)\s+[^,;]+)",
    re.IGNORECASE,
)
_LAWFUL = re.compile(
    r"(?P<head>it\s+is\s+lawful\s+for\s+"
    r"(?P<actor>(?:an?|the|any)\s+[\w‑'’-]+(?:\s+[\w‑'’-]+){0,4}))"
    r"\s+(?P<action>to\s+[^;]+)",
    re.IGNORECASE,
)
_MODAL = re.compile(
    r"(?P<head>(?P<actor>[^,;]+?)\s+(?P<verb>(?:must|shall)(?:\s+not)?|may))"
    r"(?:,\s*(?P<insert>(?:for\s+the\s+purposes?\s+of|on\s+(?:the\s+)?application\s+of|"
    r"if|with\s+the\s+(?:consent|leave|approval)\s+of)\s+[^,;]+),)?"
    r"\s+(?P<action>(?:allow|demand|send|deliver|lodge|serve|submit|file|give|provide|"
    r"fix|set|grant|refuse|order|direct|require|issue|hold|release|make|take|record|state|"
    r"inspect|enter|use|break|post|return|apply|appeal|determine|adjourn|admit|disprove|"
    r"prove|identify|notify|withdraw|retain)\s+[^;]+)",
    re.IGNORECASE,
)
_RESTRICTED = re.compile(
    r"\b(?:unless|except|subject\s+to|provided\s+that|may|must|shall|only\s+if)\b",
    re.IGNORECASE,
)
_LOCAL = re.compile(r"\bsubsection\s*\((\d+[a-z]?)\)", re.IGNORECASE)
_DEADLINE = re.compile(
    rf"\s+(?P<time>(?:within|at\s+least)\s+(?:{NUMBER_WORDING})\s+"
    rf"(?:(?:working|clear|business)\s+)?(?:{DURATION_UNIT_WORDING})"
    r"(?:\s+(?:of|from|after|before|following)\s+[^;]+|\.))$",
    re.IGNORECASE,
)
_OTHER_MEANS = re.compile(
    r"(?P<first>[^;]+?)\s+(?P<or>or)\s+(?P<other>use\s+(?:any\s+)?other\s+reasonable\s+means\s+[^;]+)",
    re.IGNORECASE,
)


def _acts(action: Passage, force: str) -> tuple[Detail, ...]:
    if match := _OTHER_MEANS.fullmatch(action.text):
        p = Capture(action, match)
        question = (
            (p["first"], p["other"]),
            "Does the reasonableness test for other means also apply to the first option?",
        )
        return (
            Detail("action", p["first"]),
            Detail("alternative", p["other"], p["or"], question),
        )
    if force == "prohibit" and (
        end := re.search(r"\s+(?=until\s+)", action.text, re.IGNORECASE)
    ):
        return (
            Detail("restricted", action.slice(0, end.start())),
            Detail("until", action.slice(end.end())),
        )
    if (
        re.match(
            r"(?:lodge|submit|file|serve|deliver|send|make|notify)\b",
            action.text,
            re.IGNORECASE,
        )
        and (deadline := _DEADLINE.search(action.text))
        and not re.search(
            r"\b(?:and|or)\b", action.text[: deadline.start()], re.IGNORECASE
        )
    ):
        return (
            Detail("action", action.slice(0, deadline.start())),
            Detail("deadline", Capture(action, deadline)["time"]),
        )
    return (Detail("action", action),)


def _reference(words: Passage) -> Dependency | None:
    if len(matches := list(_LOCAL.finditer(words.text))) != 1:
        return None
    ref = matches[0]
    return Dependency(ref[1].upper(), "refers to", words.slice(*ref.span()))


def procedural_actor(subject: str, verb: str, action: str) -> bool:
    bearer = re.split(r"\s+who\s+", subject, maxsplit=1, flags=re.IGNORECASE)[0]
    if (
        not simple_modal_actor(bearer)
        or contains_subject_predicate(bearer)
        or re.search(REPORT_VERB, subject, re.IGNORECASE)
    ):
        return False
    if re.fullmatch(
        r"no\s+(?:inspection|hearing|entry|visit|search|order|trial|prosecution)",
        bearer,
        re.IGNORECASE,
    ):
        return verb.casefold() == "may" and bool(
            re.match(r"take\s+place\s+", action, re.IGNORECASE)
        )
    if permission_bearer(bearer):
        return verb.casefold() != "may" or not unresolved_active_may(bearer, action)
    return bool(
        re.fullmatch(
            r"(?:the|an?)\s+(?:(?:[\w-]+)\s+){0,3}(?:panel|chair|prosecution)",
            bearer,
            re.IGNORECASE,
        )
    )


def _single_bearer(actor: str) -> bool:
    return bool(
        re.fullmatch(WRITTEN_BEARER, actor, re.IGNORECASE)
        and not re.search(r"\s(?:the|an?|any|every|each|no)\s", actor, re.IGNORECASE)
        and not contains_subject_predicate(actor)
        and not re.search(REPORT_VERB, actor, re.IGNORECASE)
    )


def simple_action(body: Passage) -> Proposition | None:
    """An explicit modal and a transitive verb can identify an unfamiliar action."""
    claims = bounded_claims(body.text)
    if len(claims) != 1:
        return None
    claim, mode = claims[0]
    if (
        mode not in ("require", "prohibit", "permit")
        or claim["test"]
        or not _single_bearer(claim["subject"])
    ):
        return None
    act = " ".join(claim["body"].split())
    if (
        not re.match(rf"[a-z]+\s+{ACTIVE_OBJECT}", act, re.IGNORECASE)
        or not ordinary_modal_action(act)
        or not valid_action(act)
    ):
        return None
    return Proposition(
        body,
        mode,
        (),
        (body,),
        body.slice(0, claim.end("verb")),
        (Detail("action", body.slice(claim.start("body"))),),
    )


def procedural_step(body: Passage) -> Proposition | None:
    if not body.text.endswith(".") or re.search(r"[.!?](?:\s|$)", body.text[:-1]):
        return None
    predicate = re.search(r"\s+(?:must|shall|may)\b", body.text, re.IGNORECASE)
    start = body.slice(0, predicate.start()) if predicate else body
    condition: tuple[Passage, ...] = ()
    context: list[Detail] = []
    reference = None
    outcome = clause = body
    if front := _FRAME.fullmatch(start.text) or _TIME.fullmatch(start.text):
        prefix = Capture(start, front)["prefix"]
        first = prefix.text.split()[0].casefold()
        role = {
            "after": "after",
            "by": "deadline",
            "on": "on receipt",
            "in": "in",
            "at": "at",
        }.get(first, "when")
        context.append(Detail(role, prefix))
        clause = body.slice(front.start("rest"))
        if first != "by":
            condition = (prefix,)
            outcome = clause
        reference = _reference(prefix)
    if condition and (lawful := _LAWFUL.fullmatch(clause.text)):
        if not permission_bearer(lawful["actor"]):
            return None
        p = Capture(clause, lawful)
        return Proposition(
            body,
            "permit",
            condition,
            (outcome,),
            p["head"],
            (*context, Detail("action", p["action"])),
            reference=reference,
        )
    if not (claim := _MODAL.fullmatch(clause.text)) or _RESTRICTED.search(
        claim["action"]
    ):
        return None
    # A directly stated duty can name a role outside the permission vocabulary.
    if not procedural_actor(claim["actor"], claim["verb"], claim["action"]) and (
        claim["verb"].casefold() == "may"
        or not _single_bearer(claim["actor"])
        or not bounded_claims(body.text)
    ):
        return None
    mode = effect_mode(claim["actor"], claim["verb"], claim["action"])
    if mode not in ("require", "permit", "prohibit"):
        return None
    p = Capture(clause, claim)
    if claim["insert"]:
        insert = p["insert"]
        kind = {
            "for": "purpose",
            "on": "on application",
            "with": "approval",
            "if": "condition",
        }[insert.text.split()[0].casefold()]
        context.append(Detail(kind, insert))
        reference = _reference(insert) or reference
    return Proposition(
        body,
        mode,
        condition,
        (outcome,),
        p["head"],
        (*context, *_acts(p["action"], mode)),
        reference=reference,
    )
