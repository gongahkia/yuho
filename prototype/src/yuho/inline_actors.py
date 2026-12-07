"""Read independently governed actor classes from an inline subject."""

import re
from dataclasses import dataclass

from .rule_passage import Passage

_ARTICLE = r"(?:an?|the|any|each|every)"
_WORD = (
    r"(?!(?:and|or|of|if|when|where|unless|except|who|whom|whose|which|that|"
    r"must|shall|may|is|are|was|were|has|have|had|does|do|did|not|"
    r"both|either|jointly|together|severally|to|for|with)\b)[^\W\d_][\w’'‑-]*"
)
_NOMINAL = rf"{_ARTICLE}(?:\s+{_WORD}){{1,8}}"
_ACTOR_CLASS = re.compile(rf"{_NOMINAL}(?:\s+of\s+{_NOMINAL}){{0,2}}", re.I)
_JOIN = re.compile(rf"(?P<comma>,)?\s+(?P<join>and|or)\s+(?={_ARTICLE}\b)", re.I)
_INTRO = re.compile(r"(?:each\s+of|either|both)\s+", re.I)
_LOCAL = re.compile(r"\s+(?=(?:who|whose|which|that)\s)", re.I)
_LOCAL_QUANTIFIER = re.compile(r"(?:an?|any|every|each)\b", re.I)
_INDEFINITE_SINGULAR = re.compile(r"an?\b", re.I)
_SINGULAR_RELATIVE = re.compile(r"(?:who|which|that)\s+(?:is|was|has|does)\b", re.I)
_FINITE = r"(?:is|are|was|were|has|have|does|did|can|could|must|may|[a-z]+(?:ed|s))"
_COMPLETE_RELATIVE = re.compile(
    rf"(?:(?:who|which|that)\s+(?:[a-z]+ly\s+){{0,2}}{_FINITE}"
    rf"|whose\s+{_WORD}(?:\s+{_WORD}){{0,5}}?\s+{_FINITE})\b",
    re.I,
)
_WIDER_RELATIVE = re.compile(
    r"\b(?:both|each\s+other|one\s+another|respectively|together|"
    r"(?:who|which|that)\s+(?:are|were|have|do)\b)\b",
    re.I,
)
_UNRESOLVED_LOCAL = re.compile(
    r"[,;:\"“”]|\b(?:unless|except|otherwise|subject\s+to)\b", re.I
)
_DISTRIBUTIVE = re.compile(r"\b(?:each|severally)\b", re.I)
_JOINT = re.compile(r"\b(?:jointly|together|in\s+concert)\b", re.I)
JOINT_ACTORS = "The offence wording expressly ties these actors to joint liability."
UNRESOLVED_ATTACHMENT = (
    "The wording does not establish which actor class the qualification governs."
)
UNRESOLVED_DISTRIBUTION = (
    "The wording does not establish whether the actor classes are liable independently."
)


@dataclass(frozen=True, slots=True)
class OffenceActor:
    qualifier: Passage | None
    actor: Passage

    @property
    def terms(self) -> tuple[Passage, ...]:
        if not self.qualifier:
            return (self.actor,)
        if self.qualifier.start < self.actor.start:
            return (self.qualifier, self.actor)
        return (self.actor, self.qualifier)


@dataclass(frozen=True, slots=True)
class InlineActors:
    actors: tuple[OffenceActor, ...] = ()
    basis: tuple[Passage, ...] = ()
    reason: str | None = None


def inline_actors(listing: Passage, verdict: Passage) -> InlineActors | None:
    """Return the classes and the words that license separate paths."""
    intro = _INTRO.match(listing.text)
    subject = listing.slice(intro.end()) if intro else listing
    if not 1 <= len(joins := tuple(_JOIN.finditer(subject.text))) <= 4:
        return None
    starts = (0, *(join.end() for join in joins))
    ends = (*(join.start() for join in joins), len(subject.text))
    actors: list[OffenceActor] = []
    unclear = False
    for start, end in zip(starts, ends, strict=True):
        limb = subject.slice(start, end)
        local = _LOCAL.search(limb.text)
        noun = limb.slice(0, local.start()) if local else limb
        qualifier = limb.slice(local.end()) if local else None
        # A comma before a relative clause can attach it to the coordination.
        if not _ACTOR_CLASS.fullmatch(noun.text.rstrip(",")):
            return None
        if noun.text.endswith(",") or (
            qualifier and _UNRESOLVED_LOCAL.search(qualifier.text)
        ):
            unclear = True
        actors.append(OffenceActor(qualifier, noun))

    if _JOINT.search(verdict.text):
        return InlineActors(reason=JOINT_ACTORS)
    conjunctions = {join["join"].lower() for join in joins}
    if len(conjunctions) != 1:
        return InlineActors(reason=UNRESOLVED_DISTRIBUTION)
    disjunctive = conjunctions == {"or"}
    lead = " ".join(intro[0].lower().split()) if intro else ""
    if (lead == "either" and not disjunctive) or (lead == "both" and disjunctive):
        return InlineActors(reason=UNRESOLVED_DISTRIBUTION)
    distribution = _DISTRIBUTIVE.search(verdict.text)
    if not disjunctive and not (lead == "each of" or distribution):
        return InlineActors(reason=UNRESOLVED_DISTRIBUTION)

    for index, actor in enumerate(actors):
        if not (case := actor.qualifier):
            continue
        if _WIDER_RELATIVE.search(case.text):
            unclear = True
        elif index < len(joins):
            # A singular first actor cannot alone supply a pair's written “each”.
            pair = len(joins) == 1 and (
                lead == "either"
                or (distribution and _INDEFINITE_SINGULAR.match(actor.actor.text))
            )
            unclear |= not (
                (bool(joins[index]["comma"]) or pair)
                and _COMPLETE_RELATIVE.match(case.text)
            )
        else:
            unclear |= not (
                _LOCAL_QUANTIFIER.match(actor.actor.text)
                or (not disjunctive and _SINGULAR_RELATIVE.match(case.text))
            )
    if unclear:
        return InlineActors(reason=UNRESOLVED_ATTACHMENT)
    basis = tuple(subject.slice(*join.span("join")) for join in joins)
    if intro:
        basis = (listing.slice(0, intro.end()), *basis)
    if distribution:
        basis = (*basis, verdict.slice(*distribution.span()))
    return InlineActors(tuple(actors), basis)
