"""Identify the evidence, its permitted inference and the reach of the inference."""

import re

from .evidential_status import evidential_status
from .modal import MODAL_VERB, REPORT_VERB, contains_subject_predicate
from .proof_obligations import proof_obligation
from .provision_lists import Enumeration
from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage

_SCOPE = re.compile(
    r"(?:for\s+(?:the\s+)?purposes?\s+of|in\s+(?:(?:the|an?|any)\s+)?"
    r"(?:inquiry|trial|appeal|hearing|proceedings?|prosecution))\b",
    re.IGNORECASE,
)
_CONTEXT = re.compile(r"(?P<scope>[^,;]+),\s*(?P<claim>[^;]+)", re.IGNORECASE)
_PROOF = re.compile(
    r"(?P<subject>(?:an?|the|such|each|every|any|that|this)\s+[^,;]+?)\s+"
    r"(?P<copula>is|are|shall\s+be)"
    r"(?:,\s*(?P<test>in\s+the\s+absence\s+of\s+[^,;]+),)?\s+"
    r"(?P<relation>(?:not\s+)?(?:(?:(?:prima\s+facie|conclusive|sufficient|"
    r"insufficient|corroborative)\s+)?(?:proof|evidence)(?:\s+of|(?=\s+that\b))|"
    r"(?:sufficient|insufficient)\s+to\s+(?:establish|prove|show)|"
    r"(?:in)?capable\s+of\s+(?:proving|establishing|corroborating|contradicting)))"
    r"\s+(?P<object>[^;]+)",
    re.IGNORECASE,
)
_EMBEDDED = re.compile(
    rf"{REPORT_VERB}|\b(?:whether|if|when|where|whereby|unless|asks?|asked|denies|denied|"
    r"alleged|said|must|may|shall|asserts?|contends?|testifies|provided\s+that)\b|"
    r"\b(?:that|which|who)(?!\s+(?:is|was|has|had|bears|appears|purports)\b)",
    re.IGNORECASE,
)
_NOMINAL = r"(?:an?|the|any)\s+[\w’'‑-]+"
_FINAL_DESCRIPTION = re.compile(
    rf"\b{_NOMINAL}\s+or\s+{_NOMINAL}\s+"
    r"(?:on|in|with|under|from|at)\s+[^,;.]+(?=\.?$)",
    re.IGNORECASE,
)
_INFERENCE = re.compile(
    r"(?P<head>(?:an?|the|any)\s+(?:[\w-]+\s+){0,3}"
    r"(?:court|tribunal|judge|magistrate|prosecution|accused|defence|party)\s+"
    r"(?:must|shall)\s+(?P<negative>not\s+)?(?:infer|conclude|prove|show|establish))"
    r"(?:\s+(?P<basis>(?:from|by|on|independently\s+of|without)\s+[^,;]+?))?"
    r"\s+(?P<fact>that\s+[^;]+)",
    re.IGNORECASE,
)
_EXTENT = re.compile(
    r"(?P<head>(?:(?:the|such)\s+)?(?:evidence|proof|notice|information|particulars)\s+"
    r"(?:is\s+to|are\s+to|must|shall)\s+be\s+(?:given|provided|produced|admitted|disclosed))"
    r"\s+(?P<extent>(?:of\s+)?(?:so\s+much|only\s+so\s+much|such\s+part)\s+[^;]+?)"
    r"\s+(?P<assessment>as\s+(?:an?|the|any)\s+[^,;]+?\s+"
    r"(?:considers?|determines?|directs?|requires?|thinks?|deems?)\s+[^;]+)",
    re.IGNORECASE,
)


def _proof(
    sentence: Passage,
    claim: Passage,
    scope: Passage | None = None,
    shared: tuple[Passage, ...] = (),
) -> Proposition | None:
    # A second modal can be reported content or a new operative rule.
    # It needs the enclosing-assertion check, not a single fact edge.
    if not (match := _PROOF.fullmatch(claim.text)) or MODAL_VERB.search(
        match["object"]
    ):
        return None
    subject = match["subject"]
    noun = re.split(
        r"\s+(?:that|which|who)\b", subject, maxsplit=1, flags=re.IGNORECASE
    )[0]
    if _EMBEDDED.search(subject) or contains_subject_predicate(noun):
        return None
    p = Capture(claim, match)
    details = [Detail("scope", scope)] if scope else []
    details.append(Detail("subject", p["subject"]))
    condition: tuple[Passage, ...] = ()
    outcome: tuple[Passage, ...]
    if match["test"]:
        if shared:
            return None
        # A test inserted between the verb and its complement leaves a
        # discontinuous conclusion. The proceedings still delimit the claim.
        condition = (p["test"],)
        details.append(Detail("condition", p["test"]))
        outcome = (
            sentence.slice(0, claim.start - sentence.start + match.end("copula")),
            claim.slice(match.start("relation")),
        )
        head = p["relation"]
    else:
        head = claim.slice(match.start("copula"), match.end("relation"))
        if scope and not shared:
            condition = (scope,)
        outcome = shared or (claim,)
    role = (
        "evidence"
        if re.search(r"corroborating|contradicting", head.text, re.IGNORECASE)
        else "fact"
    )
    fact = p["object"]
    question = None
    if description := _FINAL_DESCRIPTION.search(fact.text):
        question = (
            fact.slice(*description.span()),
            "Does the closing description apply to both alternatives or only the last?",
        )
    details.append(Detail(role, fact, p["copula"] if match["test"] else None, question))
    return Proposition(sentence, "state", condition, outcome, head, tuple(details))


def evidence_rules(
    body: Passage, listing: Enumeration | None
) -> tuple[Proposition, ...]:
    if not listing and (
        obligation := proof_obligation(body) or evidential_status(body)
    ):
        return (obligation,)
    if _SCOPE.match(body.text):
        if listing and listing.connective.text.casefold() == "and":
            # Only distribute a scope across independently predicated limbs.
            if re.search(
                rf"{REPORT_VERB}|\b(?:whether|asks?|asked)\b",
                listing.lead.text,
                re.IGNORECASE,
            ):
                return ()
            lead = body.slice(0, listing.markers[0].start - body.start)
            rules = []
            for marker, item in zip(listing.markers, listing.items, strict=True):
                branch = body.slice(
                    marker.start - body.start, item.start + len(item.text) - body.start
                )
                rule = _proof(body, item, listing.lead, (lead, branch))
                if not rule:
                    return ()
                rules.append(rule)
            return tuple(rules)
        if context := _CONTEXT.fullmatch(body.text):
            p = Capture(body, context)
            if claim := _proof(body, p["claim"], p["scope"]):
                return (claim,)
        return ()
    if claim := _proof(body, body):
        return (claim,)
    if not (match := _INFERENCE.fullmatch(body.text)) or MODAL_VERB.search(
        match["fact"]
    ):
        return ()
    p = Capture(body, match)
    details = [Detail("basis", p["basis"])] if match["basis"] else []
    return (
        Proposition(
            body,
            "prohibit" if match["negative"] else "require",
            (),
            (body,),
            p["head"],
            (*details, Detail("fact", p["fact"])),
        ),
    )


def evidence_extent(
    sentence: Passage, outcome: Passage, guard: Passage
) -> Proposition | None:
    if not (match := _EXTENT.fullmatch(outcome.text)) or MODAL_VERB.search(
        match["assessment"]
    ):
        return None
    p = Capture(outcome, match)
    return Proposition(
        sentence,
        "require",
        (guard,),
        (outcome,),
        p["head"],
        (
            Detail("when", guard),
            Detail("extent", p["extent"]),
            Detail("assessment", p["assessment"]),
        ),
    )
