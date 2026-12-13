"""Offence declarations with a shared actor and a separate conviction liability."""

import re

from .provision_lists import enumeration, list_details
from .provision_parts import Dependency, Detail, Proposition
from .rule_passage import Capture, Passage

_JOINED = re.compile(
    r"(?P<actor>.+?)\s+(?P<verdict>(?:shall\s+be|is|are)\s+guilty\s+of\s+an\s+offence|commits?\s+an\s+offence)"
    r"\s*,?\s+and\s+(?P<liability>(?:shall\s+be|is|are)\s+liable)\s+"
    r"(?P<conviction>(?:on|upon)\s+conviction)\s+(?P<terms>to\s+(?:a\s+fine|imprisonment)\b.+)",
    re.IGNORECASE | re.DOTALL,
)
_PRECEDING = re.compile(
    r"(?P<permission>[^,;.!?]+?\s+may\s+be\s+(?:lodged|filed|submitted|made|delivered)\s+[^;.!?]+?),"
    r"\s+but\s+(?P<offence>if\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_EVENT = re.compile(
    r"(?P<event>(?:if|where|when)\s+[^,;]+?(?:(?=,)|\b(?:that|this|such)\s+(?:section|subsection|provision|requirement)))"
    r",?\s+(?P<who>(?:the|a|an|each|any|every)\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_FORBIDDEN = re.compile(
    r"\b(?:must|shall|may|says?|states?|reports?|provides?|whether|unless|except|"
    r"provided\s+that|subject\s+to|notwithstanding)\b|[;:]",
    re.IGNORECASE,
)
_TWO_CLASSES = re.compile(
    r"(?P<entity>(?:the|an?|any)\s+(?:[\w-]+\s+){0,3}[\w-]+)\s+"
    r"(?P<and>and)\s+(?P<other>(?:each|every)\s+.+?\s+who\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_RELATIVE = re.compile(
    r"(?:the|an?|any|every|each)\s+(?:[\w-]+\s+){1,6}who\s+.+",
    re.IGNORECASE | re.DOTALL,
)
_LIABILITY_LIMIT = re.compile(
    r"\b(?:if|unless|except|provided\s+that|continuing|for\s+a\s+(?:first|second)|shall|may|must)\b|[;:]",
    re.IGNORECASE,
)
_TARIFF = re.compile(
    r"(?P<permission>(?:the|an?|that|such|each|every|any)\s+[^,;]+?\s+is\s+entitled)"
    r"\s+(?P<action>to\s+recover\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_PUNISHABLE = re.compile(
    r"(?P<head>(?:such|that|the)\s+(?:provision|law|section)\s+implies)\s+"
    r"(?P<effect>that\s+the\s+offence\s+(?:shall\s+be|is)\s+punishable)\s+"
    r"(?P<conviction>(?:on|upon)\s+conviction)\s+"
    r"(?P<limit>by\s+a\s+penalty\s+not\s+exceeding\s+"
    r"(?P<except>\(except\s+[^()]+\))\s+the\s+penalty\s+[^;]+)",
    re.IGNORECASE,
)
_EACH = re.compile(
    r"each\s+of\s+the\s+following(?:\s+(?:persons|classes))?(?:\s+who\s+[^;:]+)?",
    re.IGNORECASE,
)
_LEVELS = (tuple("abcdefgh"), ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii"))
_MARK = re.compile(r"(?:^|;)\s*(?:and\s+)?(\(([a-z]+)\))\s+", re.IGNORECASE)
_DEADLINE = re.compile(
    r"\bwithin\s+the\s+(?:time|period)\s+(?:prescribed|specified|stated|provided)"
    r"\s+(?:by|in|under)\s+subsection\s*\((\d+[a-z]?)\)",
    re.IGNORECASE,
)
_DECLARATION = re.compile(
    r"(?P<actor>(?:any|an?|every|each|the)\s+(?P<role>[\w-]+)\s+who\s+[^;]+?)\s+"
    r"(?P<verdict>(?:(?:shall\s+be|is)\s+guilty\s+of|commits)\s+an\s+offence\.)",
    re.IGNORECASE,
)
_CONVICTED = re.compile(
    r"(?P<trigger>(?:on|upon)\s+conviction\s+of\s+(?:that|this|the)\s+offence),\s*"
    r"(?P<result>(?P<head>the\s+(?P<role>[\w-]+)\s+(?:is|shall\s+be)\s+liable)\s+"
    r"(?P<terms>to\s+(?:a\s+fine|imprisonment|disqualification)\s+[^;]+))",
    re.IGNORECASE,
)
_BASE = re.compile(
    r"(?P<actor>(?:an?|any|every|each|the)\s+(?:[\w-]+\s+){1,5}who\s+[^,;]+?)\s+"
    r"(?P<outcome>(?P<head>(?:is|shall\s+be)\s+liable)\s+"
    r"(?P<conviction>(?:on|upon)\s+conviction)\s+"
    r"(?P<terms>to\s+(?:a\s+fine|imprisonment|disqualification)\s+[^;]+))",
    re.IGNORECASE,
)


def base_liability(body: Passage) -> Proposition | None:
    """Keep the qualified offender and conviction independent of later measures."""
    if (
        not body.text.endswith(".")
        or re.search(r"[.!?](?:\s|$)", body.text[:-1])
        or not (match := _BASE.fullmatch(body.text))
        or _FORBIDDEN.search(match["actor"])
        or _LIABILITY_LIMIT.search(match["terms"])
    ):
        return None
    p = Capture(body, match)
    return Proposition(
        body,
        "state",
        (p["actor"],),
        (p["outcome"],),
        p["head"],
        (
            Detail("who", p["actor"]),
            Detail("only on conviction", p["conviction"]),
            Detail("sanction", p["terms"]),
        ),
    )


def adjacent_penalty(first: Passage, second: Passage) -> tuple[Proposition, ...]:
    """A new sentence needs its own conviction trigger and matching bearer."""
    if not (
        (offence := _DECLARATION.fullmatch(first.text))
        and (sentence := _CONVICTED.fullmatch(second.text))
        and second.text.endswith(".")
        and not any(re.search(r"[.!?](?:\s|$)", p.text[:-1]) for p in (first, second))
        and offence["role"].casefold() == sentence["role"].casefold()
        and not _FORBIDDEN.search(offence["actor"])
        and not _LIABILITY_LIMIT.search(sentence["terms"])
    ):
        return ()
    a = Capture(first, offence)
    b = Capture(second, sentence)
    return (
        Proposition(
            first,
            "state",
            (a["actor"],),
            (a["verdict"],),
            a["verdict"],
            (Detail("who", a["actor"]),),
        ),
        Proposition(
            second,
            "state",
            (b["trigger"],),
            (b["result"],),
            b["head"],
            (Detail("sanction", b["terms"]),),
            conviction=b["trigger"],
        ),
    )


def implied_penalty(
    sentence: Passage, body: Passage, guard: Passage
) -> Proposition | None:
    if not (match := _PUNISHABLE.fullmatch(body.text)):
        return None
    parts = Capture(body, match)
    return Proposition(
        sentence,
        "state",
        (guard,),
        (body,),
        parts["head"],
        (
            Detail("when", guard),
            Detail(
                "effect",
                parts["effect"],
                children=(
                    Detail("only on conviction", parts["conviction"]),
                    Detail(
                        "ceiling",
                        parts["limit"],
                        children=(Detail("exception", parts["except"]),),
                    ),
                ),
            ),
        ),
    )


def _classes(listing: Passage, depth: int = 0) -> tuple[Detail, ...]:
    """Only an express distributive heading licenses these separate paths."""
    level = _LEVELS[depth]
    marks = [m for m in _MARK.finditer(listing.text) if m[2] in level]
    if (
        len(marks) < 2
        or marks[0].start()
        or tuple(m[2] for m in marks) != level[: len(marks)]
    ):
        return ()
    children = []
    for mark, end in zip(
        marks, [*(m.start() for m in marks[1:]), len(listing.text)], strict=True
    ):
        marker = listing.slice(*mark.span(1))
        words = listing.slice(mark.end(), end)
        nested: tuple[Detail, ...] = ()
        if ":" in words.text:
            cut = words.text.index(":")
            if depth or not _EACH.fullmatch(words.slice(0, cut).text):
                return ()
            nested = _classes(words.slice(cut + 1), depth + 1)
            if not nested:
                return ()
            words = words.slice(0, cut)
        if _FORBIDDEN.search(words.text) or not re.match(
            r"(?:an?|the|any|each|every)\s+", words.text, re.IGNORECASE
        ):
            return ()
        children.append(Detail(marker.text, words, marker, children=nested))
    return tuple(children)


def recovery(sentence: Passage, body: Passage, guard: Passage) -> Proposition | None:
    if match := _TARIFF.fullmatch(body.text):
        words = Capture(body, match)
        return Proposition(
            sentence,
            "state",
            (guard,),
            (body,),
            words["permission"],
            (Detail("when", guard), Detail("right of recovery", words["action"])),
        )
    return None


def _bearers(actor: Passage) -> tuple[Detail, ...]:
    if match := _TWO_CLASSES.fullmatch(actor.text):
        words = Capture(actor, match)
        return (
            Detail("first class", words["entity"]),
            Detail("also", words["other"], words["and"]),
        )
    return (Detail("who", actor),)


def _conduct(actor: Passage) -> tuple[Detail, ...]:
    if not actor.text.endswith(","):
        return ()
    part = actor.slice(0, -1)
    if (
        not (listing := enumeration(part))
        or not re.fullmatch(
            r"(?:the|an?|any|each|every)\s+(?:[\w‑'-]+\s+){1,8}who",
            listing.lead.text,
            re.IGNORECASE,
        )
        or any(_FORBIDDEN.search(i.text) for i in (listing.lead, *listing.items))
    ):
        return ()
    return list_details(part, "who and conduct")


def conviction_pair(sentence: Passage) -> tuple[Proposition, ...]:
    """The relative clause belongs to the offender, even when a penalty reuses it."""
    if not re.search(r"\b(?:on|upon)\s+conviction\b", sentence.text, re.IGNORECASE):
        return ()
    body = sentence
    earlier: tuple[Proposition, ...] = ()
    if preceding := _PRECEDING.fullmatch(sentence.text):
        words = Capture(sentence, preceding)
        permission = words["permission"]
        modal = re.search(r"\bmay\s+be\b", permission.text, re.IGNORECASE)
        assert modal
        if _FORBIDDEN.search(permission.text[: modal.start()]):
            return ()
        earlier = (
            Proposition(
                permission,
                "permit",
                (),
                (permission,),
                permission.slice(0, modal.end()),
                (Detail("permitted action", permission.slice(modal.end())),),
            ),
        )
        body = words["offence"]
    if not (match := _JOINED.fullmatch(body.text)):
        return ()
    parts = Capture(body, match)
    opening = parts["actor"]
    verdict = parts["verdict"]
    conduct = _conduct(opening)
    condition: tuple[Passage, ...] = ()
    reference = None
    if front := _EVENT.fullmatch(opening.text):
        words = Capture(opening, front)
        actor = words["who"]
        condition = (words["event"],)
        if deadline := _DEADLINE.search(words["event"].text):
            reference = Dependency(
                deadline[1].upper(),
                "uses deadline",
                words["event"].slice(*deadline.span()),
                "time limit",
            )
        trigger = condition
        offence = body.slice(actor.start - body.start, match.end("verdict"))
    elif (conduct or _RELATIVE.fullmatch(opening.text)) and not earlier:
        actor = opening
        trigger = (actor,)
        offence = verdict
    else:
        return ()
    terms = penalty = parts["terms"]
    liability = parts["liability"]
    conviction = parts["conviction"]
    credited: tuple[Passage, ...] = (offence,)
    bearers = conduct or _bearers(actor)
    if _EACH.fullmatch(actor.text):
        if ":" not in terms.text:
            return ()
        stop = terms.text.index(":")
        if not (roles := _classes(terms.slice(stop + 1))):
            return ()
        penalty = terms.slice(0, stop)
        credited = (offence, terms.slice(stop))
        bearers = (Detail("who", actor, children=roles),)
    if (not conduct and _FORBIDDEN.search(actor.text)) or _LIABILITY_LIMIT.search(
        penalty.text
    ):
        return ()
    shared: tuple[Passage, ...] = ()
    if verdict.text.lower().startswith("shall ") and liability.text.lower().startswith(
        "shall "
    ):
        # The same modal is written twice. A continuous subject + first modal
        # can support the second predicate, only with the same complete terms.
        shared = (
            body.slice(
                actor.start - body.start, verdict.start - body.start + len("shall")
            ),
            liability.slice(len("shall")),
            terms,
        )
    return (
        *earlier,
        Proposition(
            sentence,
            "state",
            trigger,
            credited,
            verdict,
            (*(Detail("when", c) for c in condition), *bearers),
            reference=reference,
        ),
        Proposition(
            sentence,
            "state",
            (*condition, conviction),
            (actor, liability, terms),
            liability,
            (Detail("sanction", penalty),),
            conviction=conviction,
            shared_force=shared,
        ),
    )
