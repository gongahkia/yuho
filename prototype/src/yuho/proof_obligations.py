"""Distinguish a means of proof, the proposition to prove and its proponent."""

import re

from .modal import (
    MODAL_VERB,
    complete_clause_fragment,
    complete_finite_test,
    passive_effect_mode,
)
from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage

_LEAD = re.compile(
    r"^(?P<lead>(?P<trial>in\s+(?:(?:an?|any|the)\s+)?(?:trial|proceedings?|"
    r"hearing|prosecution)\b(?:\s+[^,;]+)?)|"
    r"(?:(?P<purpose>in\s+order\s+to|for\s+the\s+purposes?\s+of)|"
    r"(?P<trigger>if|when|where))\s+(?P<test>[^,;]+)),\s*",
    re.IGNORECASE,
)
_ASSIGNMENT = r"(?:(?:is|lies|rests|falls)\s+(?:on|upon|with)|is\s+borne\s+by)"
_BURDEN = re.compile(
    r"(?P<head>(?:the\s+)?(?:burden|onus)\s+of\s+(?:proving|establishing|showing))"
    rf"\s+(?P<fact>[^,;]+)\s+(?P<assignment>{_ASSIGNMENT})"
    r"\s+(?P<bearer>(?:the|an?|any|each|every|that|such)\s+[^,;]+\.)",
    re.IGNORECASE,
)
_PROOF = re.compile(
    r"(?P<object>(?:the|an?|any|each|every|such|that|this|no)\s+[^;]+?),?\s+"
    r"(?P<head>(?P<force>(?P<modal>may|must|shall)(?:\s+not)?)\s+"
    r"(?P<act>be\s+(?:proved|disproved|corroborated|contradicted)))"
    r"(?:\s+(?P<terms>(?P<relation>by|through|to\s+be)\s+[^,;]+\.)|\.)",
    re.IGNORECASE,
)
_UNFINISHED = re.compile(
    r"\b(?:an?|the|and|or|not|only|that|which|by|as|of|for|to|be|is|are|within)\.?$",
    re.IGNORECASE,
)
_ALTERNATIVES = re.compile(
    r"\s+(?P<first>(?:at|on|before|after|during|within)\s+[^,;]+),\s*"
    r"(?P<join>or)\s+(?P<second>(?:before|after|at|on|during|within)\s+[^,;]+)$",
    re.IGNORECASE,
)
_EVIDENTIARY_PURPOSE = re.compile(
    r"\b(?:testimony|witness|evidence|affidavit|admission|confession|corroborat\w*|"
    r"trial|proceedings?|prosecution|hearing|court|tribunal)\b",
    re.IGNORECASE,
)


def _evidence(subject: Passage) -> tuple[Detail, ...]:
    if pair := _ALTERNATIVES.search(subject.text):
        p = Capture(subject, pair)
        return (
            Detail("subject", subject.slice(0, pair.start())),
            Detail("circumstance", p["first"]),
            Detail("alternative", p["second"], p["join"]),
        )
    return (Detail("subject", subject),)


def proof_obligation(body: Passage) -> Proposition | None:
    if not body.text.endswith(".") or _UNFINISHED.search(body.text) or ";" in body.text:
        return None
    condition: tuple[Passage, ...] = ()
    context: tuple[Detail, ...] = ()
    claim = outcome = body
    if front := _LEAD.match(body.text):
        if _UNFINISHED.search(front["lead"]) or (
            front["trigger"] and not complete_finite_test(front["test"])
        ):
            return None
        lead = Capture(body, front)["lead"]
        claim = body.slice(front.end())
        if front["purpose"]:
            context = (Detail("purpose", lead),)
        else:
            context = (Detail("when" if front["trigger"] else "proceedings", lead),)
            condition = (lead,)
            outcome = claim
    if burden := _BURDEN.fullmatch(claim.text):
        if (
            MODAL_VERB.search(claim.text)
            or _UNFINISHED.search(burden["fact"])
            or re.search(rf"\b{_ASSIGNMENT}\b", burden["fact"], re.IGNORECASE)
            or re.search(
                r"\b(?:if|unless|except|provided|subject\s+to)\b",
                claim.text,
                re.IGNORECASE,
            )
        ):
            return None
        p = Capture(claim, burden)
        return Proposition(
            body,
            "state",
            condition,
            (outcome,),
            p["head"],
            (
                *context,
                Detail("fact to prove", p["fact"]),
                Detail("burden on", p["bearer"], p["assignment"]),
            ),
        )
    if not (proof := _PROOF.fullmatch(claim.text)):
        return None
    subject = proof["object"]
    if (
        MODAL_VERB.search(subject)
        or _UNFINISHED.search(subject)
        or not complete_clause_fragment(subject)
    ):
        return None
    mode = passive_effect_mode(
        subject,
        proof["force"],
        claim.text[proof.start("act") : -1],
        proof_context=bool(
            front
            and (
                _EVIDENTIARY_PURPOSE.search(front["lead"])
                or _EVIDENTIARY_PURPOSE.search(subject)
            )
        ),
    )
    if mode not in {"require", "permit", "prohibit"}:
        return None
    p = Capture(claim, proof)
    terms: tuple[Detail, ...] = ()
    if proof["terms"]:
        content = p["terms"]
        if MODAL_VERB.search(content.text) or re.search(
            r"\b(?:if|unless|except|subject\s+to|provided|or|and)\b",
            content.text,
            re.IGNORECASE,
        ):
            return None
        if proof["relation"].casefold().startswith("to"):
            if proof["modal"].casefold() == "may":
                return None
            terms = (Detail("required finding", content),)
        else:
            if not re.search(
                r"\b(?:evidence|testimony|affidavit|admission|certificate)\b",
                content.text,
                re.IGNORECASE,
            ):
                return None
            terms = (Detail("method", content),)
    elif not front or front["trigger"]:
        return None
    return Proposition(
        body,
        mode,
        condition,
        (outcome,),
        p["head"],
        (*context, *_evidence(p["object"]), *terms),
    )
