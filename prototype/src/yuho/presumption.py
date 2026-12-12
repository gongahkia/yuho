"""A presumption, a bar on another presumption and limits on the evidence offered."""

import re

from .modal import MODAL_VERB
from .provision_parts import Detail, Proposition
from .rule_passage import Capture, Passage

_AUTHORITY = (
    r"(?:a|the|any)\s+(?:(?:[\w-]+)\s+){0,3}(?:court|tribunal|judge|magistrate)"
)
_CONTRAST = re.compile(
    rf"(?P<allowed>(?P<power>{_AUTHORITY}\s+may\s+presume)\s+(?P<fact>that\s+[^;]+));\s*"
    rf"(?P<but>but)\s+(?P<barred>(?P<ban>{_AUTHORITY}\s+(?:is\s+not\s+to|must\s+not|"
    r"shall\s+not)\s+make\s+(?:a|any)\s+presumption)\s+(?P<scope>(?:as\s+to|about|of)\s+[^;]+))",
    re.IGNORECASE,
)
_SCOPE = re.compile(
    r"(?P<when>(?:whenever|when|where|if)\s+[^,;]+?\s+(?:is|has\s+been)\s+proved),\s*"
    r"(?P<outcome>(?P<proof>(?:all|any)\s+matters\s+may\s+be\s+proved)\s+"
    r"(?P<either>either)\s+(?P<first>in\s+order\s+to\s+[^;]+?),\s*(?P<or>or)\s+"
    r"(?P<second>in\s+order\s+to\s+[^;]+?),\s*"
    r"(?P<limit>which\s+(?:might|could)\s+have\s+been\s+proved\s+if\s+[^;]+))",
    re.IGNORECASE,
)
_REBUTTAL = re.compile(
    r"(?:(?P<context>in\s+(?:any\s+)?proceedings\s+[^,;]+),\s*)?"
    r"(?P<rule>(?:an?|the|any)\s+[^,;]+?\s+is\s+presumed)\s+"
    r"(?P<fact>(?:that|to)\s+[^;]+?)\s+"
    r"(?P<unless>unless\s+(?:an?|the|any|that)\s+[^,;]+?\s+proves\s+"
    r"(?:on\s+(?:the|a)\s+balance\s+of\s+probabilities\s+)?that\s+[^;]+)",
    re.IGNORECASE,
)
_USE = re.compile(
    rf"(?P<use>(?:{_AUTHORITY}|(?:the|an?|any)\s+(?:assessor|party|examiner))\s+may\s+use\s+"
    r"(?:this|that|such|the)\s+presumption)\s+(?P<limit>only\s+(?:to|for|in)\s+[^;]+)",
    re.IGNORECASE,
)
_CORRESPONDENCE = re.compile(
    r"(?P<that>that)\s+(?P<item>(?:a|the|any)\s+(?:[\w-]+\s+){0,2}"
    r"(?:copy|message|document|record|entry|transcript)\b[^,;]*?)\s+"
    r"(?P<comparison>corresponds\s+(?:with|to)\s+[^;]+)",
    re.IGNORECASE,
)
_DOCUMENT = re.compile(
    r"(?P<that>that)\s+(?P<item>(?:a|an|the|each|every|any)\s+"
    r"(?:[\w-]+\s+){0,3}(?:copy|certificate|document|instrument|record|entry)\s+"
    r"purporting\s+to\s+[^;]+?),\s+(?P<fact>(?:is|was|has\s+been)\s+so\s+[^,;]+)",
    re.IGNORECASE,
)
_OFFICIALS = re.compile(
    r"\b(?:by|before)\s+(?P<list>(?P<names>(?:(?!\b(?:by|before)\b)[^,;])+?"
    r"\s+(?:or|and)\s+[^;]+?)\s+of\s+[^,;]+)$",
    re.IGNORECASE,
)
_EXCLUSION = re.compile(
    r"(?P<head>[^,;]+?\s+(?:is\s+not|are\s+not|shall\s+not\s+be)\s+(?:relevant|admissible))\s+"
    r"(?P<exceptions>unless\s+[^;]+)",
    re.IGNORECASE,
)
_ALTERNATIVE = re.compile(r",\s*(?P<or>or)\s+(?=unless\b)", re.IGNORECASE)
_DOCUMENT_REFERENCE = re.compile(r"\ba\s+document\s+produced\b", re.IGNORECASE)


def document_inference(words: Passage) -> tuple[Detail, ...]:
    """The document's description is distinct from the fact presumed about it."""
    if not (match := _DOCUMENT.fullmatch(words.text)):
        return ()
    p = Capture(words, match)
    item = p["item"]
    question = None
    if officials := _OFFICIALS.search(item.text):
        names = Capture(item, officials)["list"]
        if not re.search(r"\b(?:by|before|of)\b", officials["names"], re.IGNORECASE):
            question = (
                names,
                "Does the final description extend beyond the last authority? If so, to whom?",
            )
    return (
        Detail("document described", item, p["that"], question),
        Detail("fact presumed", p["fact"]),
    )


def _exceptions(head: Passage, words: Passage) -> tuple[Detail, ...]:
    alternatives = list(_ALTERNATIVE.finditer(words.text))
    if (
        len(alternatives) != 1
        or len(re.findall(r"\bunless\b", words.text, re.IGNORECASE)) != 2
    ):
        return (Detail("exception wording", words),)
    boundary = alternatives[0]
    second = words.slice(boundary.end())
    question = None
    if re.search(r"\bcontents\s+of\s+a\s+document\b", head.text, re.IGNORECASE) and (
        reference := _DOCUMENT_REFERENCE.search(second.text)
    ):
        question = (
            (head, second.slice(*reference.span())),
            "Must this be the same document whose contents are in issue?",
        )
    return (
        Detail("exception", words.slice(0, boundary.start())),
        Detail(
            "alternative exception", second, Capture(words, boundary)["or"], question
        ),
    )


def _presumed_fact(fact: Passage) -> tuple[Detail, ...]:
    if match := _CORRESPONDENCE.fullmatch(fact.text):
        p = Capture(fact, match)
        return (
            Detail("item in question", p["item"], p["that"]),
            Detail("permitted inference", p["comparison"]),
        )
    return (Detail("may presume", fact),)


_PRESUMED_ATTRIBUTE = re.compile(
    rf"(?P<head>{_AUTHORITY}\s+(?:is\s+to|shall|must)\s+presume)\s+"
    r"(?P<fact>the\s+[\w‑-]+(?:\s+[\w‑-]+)?)\s+"
    r"(?P<items>of\s+(?P<determiner>each|every|any|the|an?)\s+[^;]+?)"
    r"(?:,\s*(?P<condition>(?:if|when|unless|provided\s+that)\s+[^;]+))?",
    re.IGNORECASE,
)


def _attribute(body: Passage, match: re.Match[str]) -> Proposition:
    """Distinguish the presumed property from the objects it concerns."""
    p = Capture(body, match)
    items = p["items"]
    pattern = rf",?\s+(?P<join>and|or)\s+(?=of\s+{match['determiner']}\s+)"
    divisions = list(re.finditer(pattern, items.text, re.IGNORECASE))
    objects: tuple[Passage, ...] = (items,)
    if len(divisions) == 1:
        boundary = divisions[0]
        objects = (items.slice(0, boundary.start()), items.slice(boundary.end()))
    named = re.match(
        r"(?:if|when|unless|provided\s+that)\s+the\s+(former|latter)\b",
        match["condition"] or "",
        re.IGNORECASE,
    )
    target = 0 if named and named[1].casefold() == "former" else len(objects) - 1
    details = [Detail("fact presumed", p["fact"])]
    for index, part in enumerate(objects):
        limits: tuple[Detail, ...] = ()
        if match["condition"] and index == target:
            condition = p["condition"]
            question = None
            if len(objects) > 1 and not named:
                question = (
                    (*objects, condition),
                    "Does this condition extend to the first group as well?",
                )
            role = (
                "exception"
                if condition.text.casefold().startswith("unless")
                else "condition"
            )
            limits = (Detail(role, condition, question=question),)
        if index:
            join = Capture(items, divisions[0])["join"]
            details.append(Detail(join.text.casefold(), part, join, children=limits))
        else:
            details.append(Detail("about", part, children=limits))
    return Proposition(body, "require", (), (body,), p["head"], tuple(details))


def presumptions(body: Passage) -> tuple[Proposition, ...]:
    if (match := _PRESUMED_ATTRIBUTE.fullmatch(body.text)) and not MODAL_VERB.search(
        body.text, match.end("head")
    ):
        return (_attribute(body, match),)
    if match := _EXCLUSION.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "state",
                (),
                (body,),
                p["head"],
                _exceptions(p["head"], p["exceptions"]),
            ),
        )
    if match := _CONTRAST.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "permit",
                (),
                (p["allowed"],),
                p["power"],
                _presumed_fact(p["fact"]),
            ),
            Proposition(
                body,
                "prohibit",
                (),
                (p["barred"],),
                p["ban"],
                (Detail("excluded subject", p["scope"]),),
                follows=("but", p["but"]),
            ),
        )
    if match := _SCOPE.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "permit",
                (p["when"],),
                (p["outcome"],),
                p["proof"],
                (
                    Detail("when", p["when"]),
                    Detail("purpose", p["first"], p["either"]),
                    Detail("alternative purpose", p["second"], p["or"]),
                    Detail("hypothetical limit", p["limit"]),
                ),
            ),
        )
    if match := _REBUTTAL.fullmatch(body.text):
        p = Capture(body, match)
        scope = (Detail("in", p["context"]),) if match["context"] else ()
        return (
            Proposition(
                body,
                "state",
                (),
                (body,),
                p["rule"],
                (
                    *scope,
                    Detail("presumed fact", p["fact"]),
                    Detail("rebuttal", p["unless"]),
                ),
            ),
        )
    if match := _USE.fullmatch(body.text):
        p = Capture(body, match)
        return (
            Proposition(
                body,
                "permit",
                (),
                (body,),
                p["use"],
                (Detail("purpose limit", p["limit"]),),
            ),
        )
    return ()
