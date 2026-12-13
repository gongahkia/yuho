"""Keep each explicitly coordinated direction with its own bearer and force."""

import re

from .coordinated import valid_action
from .modal import (
    WRITTEN_BEARER,
    complete_finite_test,
    effect_mode,
    ordinary_modal_action,
)
from .procedural_steps import procedural_actor, single_bearer
from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage
from .temporal_scope import action_allows_trailing_time, timing_phrase

_LEAD = re.compile(
    r"(?P<guard>(?:if|when|where|once)\s+(?P<test>[^,;.!?]+)),\s*",
    re.IGNORECASE,
)
_JOIN = re.compile(r"\s+(?P<join>and|or)\s+", re.IGNORECASE)
_DIRECTION = re.compile(
    rf"(?P<head>(?:(?P<actor>{WRITTEN_BEARER})\s+)?"
    r"(?P<force>(?:must|shall)(?:\s+not)?|may|need\s+not|cannot))\s+"
    r"(?P<action>[^,;.!?]+?)\.?",
    re.IGNORECASE,
)
_TIME = re.compile(
    r"\s+(?P<limit>(?:until|before|after|during|within|(?:no|not)\s+later\s+than)\s+[^,;.!?]+\.?)$",
    re.IGNORECASE,
)
_NESTED = re.compile(
    r'[“”"]|\b(?:who|which|whether|that|if|when|where|until|unless|except|'
    r"provided|but|respectively|subject\s+to|shall|must|may|need\s+not|cannot)\b",
    re.IGNORECASE,
)


def _direction(
    part: Passage, inherited: Passage | None = None, join: Passage | None = None
) -> tuple[Passage, Detail] | None:
    if not (match := _DIRECTION.fullmatch(part.text)):
        return None
    p = Capture(part, match)
    actor = p["actor"] if match["actor"] else inherited
    if actor is None:
        return None
    details = [] if match["actor"] else [Detail("actor", actor)]
    act = part.slice(match.start("action"))
    main = act
    if join and (end := _TIME.search(act.text)):
        wording = Capture(act, end)["limit"]
        phrase = wording.slice(0, -1) if wording.text.endswith(".") else wording
        if not (timing := timing_phrase(phrase)):
            return None
        main = act.slice(0, end.start())
        if action_allows_trailing_time(main.text, timing):
            details.append(Detail("action", main))
            details.append(
                Detail(
                    timing.relation.replace("_", " "),
                    wording,
                    question=(
                        (join, wording),
                        "Does this time limit also govern the first clause?",
                    ),
                )
            )
        else:
            details.append(
                Detail(
                    "action",
                    act,
                    question=(act, "Which action does the time limit qualify?"),
                )
            )
    else:
        details.append(Detail("action", act))
    subject, action = actor.text, " ".join(main.text.removesuffix(".").split())
    force = " ".join(match["force"].casefold().split())
    if (
        _NESTED.search(action)
        or not single_bearer(subject)
        or (
            force == "may"
            and not (procedural_actor(subject, force, action) and valid_action(action))
        )
        or (
            force in {"need not", "cannot"}
            and re.match(r"no\b", subject, re.IGNORECASE)
        )
        or not ordinary_modal_action(action)
        or re.match(r"(?:have|not|never)\b", action, re.IGNORECASE)
    ):
        return None
    question = None
    if force == "cannot":
        relation = "stated limit"
        question = (p["force"], "Is this a prohibition or a statement of inability?")
    elif force == "need not":
        relation = "no duty"
    else:
        mode = effect_mode(subject, force, action)
        if mode not in {"permit", "require", "prohibit"}:
            return None
        relation = {
            "permit": "permission",
            "require": "duty",
            "prohibit": "prohibition",
        }[mode]
    return actor, Detail(
        relation, p["head"], children=tuple(details), question=question
    )


def coordinated_directions(sentence: Passage) -> Proposition | None:
    """A joint quotation can be neutral even though its two parts are not."""
    parts = list(_JOIN.finditer(sentence.text))
    if len(parts) != 1:
        return None
    (split,) = parts
    join = Capture(sentence, split)["join"]
    start = 0
    guards: tuple[Passage, ...] = ()
    if lead := _LEAD.match(sentence.text):
        if not complete_finite_test(lead["test"]):
            return None
        guards = (Capture(sentence, lead)["guard"],)
        start = lead.end()
    if not (first := _direction(sentence.slice(start, split.start()))):
        return None
    actor, left = first
    if not (second := _direction(sentence.slice(split.end()), actor, join)):
        return None
    _, right = second
    if right.relation == left.relation:
        return None
    return Proposition(
        sentence,
        "state",
        guards,
        (sentence.slice(start),),
        join,
        (*(Detail("when", g) for g in guards), left, right),
        directions=(left.wording, right.wording),
    )
