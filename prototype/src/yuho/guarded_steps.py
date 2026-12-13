"""Scope of a conditional order, including the exception to that order."""

import re

from .coordinated import ACTIVE_OBJECT, valid_action
from .modal import (
    COPULAR_DIRECTION,
    MODAL_VERB,
    ORDER_ACTION,
    REPORT_VERB,
    WRITTEN_BEARER,
    EffectMode,
    complete_clause_fragment,
    complete_finite_test,
    contains_subject_predicate,
    copular_mode,
    ordinary_modal_action,
    permission_bearer,
    unresolved_active_may,
)
from .procedural_steps import single_bearer
from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage
from .temporal_scope import temporal_frame

_EXCEPTION = re.compile(r"^(?P<limit>unless\s+(?P<test>[^,;]+)),\s*", re.IGNORECASE)
_INITIAL = re.compile(
    r"^(?P<guard>(?:if|where|when|once)\s+(?P<test>[^,;]+)),\s*", re.IGNORECASE
)
_DIRECTION = re.compile(
    rf"(?P<head>(?P<actor>{WRITTEN_BEARER})\s+"
    rf"(?P<force>(?P<relief>(?:is|are)\s+not\s+required\s+to)|{COPULAR_DIRECTION}))"
    rf"\s+(?P<act>[a-z]+\s+{ACTIVE_OBJECT}[^,;:.!?]*\.?)",
    re.IGNORECASE,
)
_FINAL = re.compile(
    r"\s+(?P<guard>if\s+(?P<assessment>satisfied\s+that\s+)?(?P<test>[^,;.]+)|"
    r"(?:on|upon)\s+(?:the\s+)?conviction\s+of\s+(?P<case>[^,;.]+))\.$",
    re.IGNORECASE,
)
_PASSIVE = re.compile(
    r"be\s+(?:awarded|cancelled|confiscated|discharged|dismissed|forfeited|"
    r"imposed|issued|made|ordered|paid|released|removed|revoked|suspended)"
    r"(?:\s+(?:by|to|for|from|against)\s+.+)?",
    re.IGNORECASE,
)
_OPEN = re.compile(
    r"\b(?:a|an|the|by|for|of|to|that|and|or|is|are|were|was|be|would|otherwise|not)$",
    re.IGNORECASE,
)
_CONVICTION = re.compile(
    r"(?:(?:when|where|if|once)\s+(?:the|an?|any|each|every)\s+"
    rf"(?:(?!(?:is|are|that|who|an?|the|no|whether|or|and)\b|{REPORT_VERB})[\w-]+\s+){{1,5}}"
    r"(?:is|are)\s+convicted\s+of|(?:on|upon)\s+(?:the\s+)?conviction\s+of)\s+(?!no\b)",
    re.IGNORECASE,
)
_REPEATED = re.compile(
    r"(?:if|where|when)\s+the\s+(?P<who>[\w-]+)\s+has\s+(?:previously\s+)?"
    r"been\s+convicted\s+of\s+(?:that|the\s+same)\s+offence\b",
    re.IGNORECASE,
)


def _complete(test: str) -> bool:
    if (
        _OPEN.search(test)
        or not complete_clause_fragment(test)
        or re.search(
            r"\b(?:if|unless|provided|except|only\s+when)\b", test, re.IGNORECASE
        )
        or MODAL_VERB.search(test)
    ):
        return False
    if re.fullmatch(
        r"[^,;]+?\s+(?:would|will)\s+(?:otherwise\s+)?[\w-]+\s+\S.+",
        test,
        re.IGNORECASE,
    ):
        return True
    return not re.search(
        r"\botherwise\b", test, re.IGNORECASE
    ) and complete_finite_test(test)


def copular_step(body: Passage) -> Proposition | None:
    """An instruction can use “is to” in place of a modal verb."""
    clause = body
    guard: tuple[Passage, ...] = ()
    if initial := _INITIAL.match(body.text):
        if not _complete(initial["test"]):
            return None
        guard = (Capture(body, initial)["guard"],)
        clause = body.slice(initial.end())
    if not (match := _DIRECTION.fullmatch(clause.text)):
        return None
    subject = match["actor"]
    force = " ".join(match["force"].casefold().split())
    act = " ".join(match["act"].removesuffix(".").split())
    if (
        not single_bearer(subject)
        or not ordinary_modal_action(act)
        or not valid_action(act)
    ):
        return None
    mode: EffectMode | None
    if match["relief"]:
        if re.match(r"no\s+", subject, re.IGNORECASE):
            return None
        mode = "state"
    else:
        mode = copular_mode(subject, force)
        if not mode:
            return None
        # A purpose can start “the aim is to ...”, a prediction “is bound to ...”.
        if force.partition(" ")[2] in {
            "to",
            "not to",
            "bound to",
        } and unresolved_active_may(subject, act):
            return None
    p = Capture(clause, match)
    return Proposition(
        body,
        mode,
        guard,
        (clause,),
        p["head"],
        (
            *(Detail("when", part) for part in guard),
            Detail("no duty" if match["relief"] else "action", p["act"]),
        ),
    )


def _preceding_conviction(prior: Proposition | None) -> Passage | None:
    if prior and not (prior.conviction or prior.follows) and len(prior.condition) == 1:
        event = prior.condition[0]
        if _CONVICTION.match(event.text):
            return event
    return None


def _additional(
    prior: Proposition | None, guard: Passage, actor: Passage, also: Passage
) -> tuple[str, Passage] | None:
    if (
        prior
        and prior.mode == "require"
        and (first := _preceding_conviction(prior))
        and (repeat := _REPEATED.match(guard.text))
        and re.search(
            rf"\b{re.escape(repeat['who'])}\s+is\s+convicted\b",
            first.text,
            re.IGNORECASE,
        )
        and re.fullmatch(
            rf"{re.escape(actor.text)}\s+(?:shall|must)",
            prior.predicate.text,
            re.IGNORECASE,
        )
    ):
        return "additional order", also
    return None


def _action_detail(
    prior: Proposition | None, action: Passage, guard: Passage
) -> Detail:
    # A definite noun can refer back to a convicted person without expressly
    # repeating the conviction condition. Keep both readings available.
    if (
        (earlier := _preceding_conviction(prior))
        and not re.search(r"\bconvict(?:ed|ion)\b", guard.text, re.IGNORECASE)
        and (
            person := re.search(
                r"\b(?:conviction\s+of|if|where|when|once)\s+(?:an?|the)\s+"
                r"(?P<who>[\w-]+)(?=\s+(?:for|of|is\s+convicted)\b|[.]?$)",
                earlier.text,
                re.IGNORECASE,
            )
        )
        and (
            mention := re.search(
                rf"\bthe\s+{re.escape(person['who'])}\b", action.text, re.IGNORECASE
            )
        )
    ):
        return Detail(
            "action",
            action,
            question=(
                (earlier, action.slice(*mention.span())),
                "Does this order also depend on the earlier conviction?",
            ),
        )
    return Detail("action", action)


def guarded_step(body: Passage, prior: Proposition | None) -> Proposition | None:
    """A condition on the order must be outside the act or fact being decided."""
    if not body.text.endswith(".") or re.search(r"[.;!?]", body.text[:-1]):
        return None
    main = outcome = body
    limits: tuple[Detail, ...] = ()
    if lead := _EXCEPTION.match(body.text):
        if not _complete(lead["test"]):
            return None
        limits = (Detail("exception", Capture(body, lead)["limit"]),)
        main = body.slice(lead.end())
    tail = _FINAL.search(main.text)
    if tail:
        if tail["case"]:
            if _OPEN.search(tail["case"]) or not complete_clause_fragment(tail["case"]):
                return None
        elif not _complete(tail["test"]):
            return None
        guard = main.slice(tail.start("guard"))
        main = main.slice(0, tail.start())
        outcome = body.slice(0, main.start + len(main.text) - body.start)
    elif (
        not limits and (front := _INITIAL.match(body.text)) and _complete(front["test"])
    ):
        guard = Capture(body, front)["guard"]
        main = outcome = body.slice(front.end())
    else:
        return None
    frame = temporal_frame(main, delimited=True)
    if (
        not frame
        or frame.trigger
        or frame.timing
        or frame.copular
        or frame.mode == "state"
        or not (actor := frame.actor)
        or not (action := frame.action)
        or contains_subject_predicate(actor.text)
        or re.search(REPORT_VERB, actor.text, re.IGNORECASE)
    ):
        return None
    passive = _PASSIVE.fullmatch(action.text)
    if tail:
        if re.search(
            r"\b(?:who|which|that|whether|and|or|only|as|even)\b|\bto\s+(?!(?:the|an?)\b)",
            action.text,
            re.IGNORECASE,
        ):
            return None
    else:
        action = main.slice(action.start - main.start)
    role = "on conviction" if _CONVICTION.match(guard.text) else "when"
    assessment = tail and tail["assessment"]
    if assessment:
        role = "assessment"
    details = (*limits, Detail(role, guard))
    heading = main.slice(actor.start - main.start, action.start - main.start)
    follows = None
    if passive:
        if assessment:
            return None
        heading = main.slice(actor.start - main.start, len(main.text.rstrip(".")))
    elif permission_bearer(actor.text) and ORDER_ACTION.match(action.text):
        if also := re.match(r"also\s+", action.text, re.IGNORECASE):
            cue = action.slice(0, also.end())
            if frame.mode == "require":
                follows = _additional(prior, guard, actor, cue)
            heading = main.slice(
                actor.start - main.start, action.start + also.end() - main.start
            )
            action = action.slice(also.end())
        details = (*details, _action_detail(prior, action, guard))
    elif frame.mode == "prohibit" and re.match(
        r"exceed\s+", action.text, re.IGNORECASE
    ):
        details = (*details, Detail("ceiling", action))
    else:
        return None
    return Proposition(
        body, frame.mode, (guard,), (outcome,), heading, details, follows=follows
    )
