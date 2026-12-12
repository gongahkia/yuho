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
_BARE_CLASS = re.compile(
    rf"(?!{_ARTICLE}\b){_WORD}(?:\s+{_WORD}){{0,7}}(?:\s+(?P<complement>of\s+{_NOMINAL}))?",
    re.IGNORECASE,
)
_ALTERNATIVE = re.compile(r"\s+or\s+", re.IGNORECASE)
_FINAL_RELATIVE = re.compile(r"\s+(?=who(?:se)?[\s,])", re.IGNORECASE)
_CONTRAVENTION = re.compile(
    r"who(?:,\s+without\s+reasonable\s+excuse,)?\s+"
    r"(?:contravenes|breaches|fails\s+to\s+comply\s+with)\s+\S",
    re.IGNORECASE,
)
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
    wording: tuple[tuple[Passage, str], ...] = ()


def _trailing_relative(listing: Passage, shared_event: bool) -> InlineActors | None:
    """Locate a single relative after a coordinated subject without distributing it."""
    boundary = _FINAL_RELATIVE.search(listing.text)
    if not boundary:
        return None
    subject = listing.slice(0, boundary.start())
    relative = listing.slice(boundary.end())
    joins = tuple(_ALTERNATIVE.finditer(subject.text))
    if not 1 <= len(joins) <= 4:
        return None
    names = _ALTERNATIVE.split(subject.text)
    if not _ACTOR_CLASS.fullmatch(names[0]):
        return None
    if not all(
        _ACTOR_CLASS.fullmatch(name) or _BARE_CLASS.fullmatch(name)
        for name in names[1:]
    ):
        return None
    if _FINAL_RELATIVE.search(relative.text) or _WIDER_RELATIVE.search(relative.text):
        return None
    # A new determiner may start a separate noun phrase. Its presence alone
    # cannot establish that a trailing restriction stops at that boundary.
    renewed = any(_ACTOR_CLASS.fullmatch(name) for name in names[1:])
    if (
        not shared_event
        and not renewed
        and _CONTRAVENTION.match(relative.text)
        and not re.search(r"\bof\b", subject.text, re.IGNORECASE)
    ):
        return InlineActors((OffenceActor(relative, subject),))
    reason = "The final qualification applies to the last alternative. Its reach over earlier alternatives is unclear."
    wording = [(subject, "actor alternatives")]
    if _ACTOR_CLASS.fullmatch(names[-1]):
        earlier = subject.slice(0, joins[-1].start())
        last = subject.slice(joins[-1].start())
        wording = [
            (
                earlier,
                "earlier alternatives" if len(joins) > 1 else "first alternative",
            ),
            (last, "last alternative"),
        ]
        if (
            len(joins) == 2
            and (pair := _BARE_CLASS.fullmatch(names[1]))
            and pair["complement"]
        ):
            start = joins[0].end() + pair.start("complement")
            wording[:1] = [
                (earlier.slice(0, start), "first two alternatives"),
                (earlier.slice(start), "description after the pair"),
            ]
            reason = (
                "The final qualification applies to the last role. "
                "Does it extend beyond the last role? "
                "Does the description cover both earlier roles?"
            )
    wording.append((relative, "qualification in question"))
    return InlineActors(reason=reason, wording=tuple(wording))


def inline_actors(
    listing: Passage, verdict: Passage, *, shared_event: bool
) -> InlineActors | None:
    """Return the classes and the words that license separate paths."""
    if not _JOINT.search(verdict.text) and (
        trailing := _trailing_relative(listing, shared_event)
    ):
        return trailing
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
    if not shared_event and not (
        disjunctive
        and all(
            a.qualifier and _COMPLETE_RELATIVE.match(a.qualifier.text) for a in actors
        )
    ):
        return None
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
