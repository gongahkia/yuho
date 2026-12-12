"""Ground the shared event and locally qualified actors of an offence."""

import re
from dataclasses import dataclass

from .ast import All, Artifact, Atom, Conditional, Effect, EnrichedArtifact, Issue, Node
from .diagnostics import CompilerError, Diagnostic
from .inline_actors import InlineActors, OffenceActor, inline_actors
from .layout import MAX_RULE_CHARACTERS
from .ownership import SourceRanges, contains
from .record_scope import record_body
from .rule_passage import Capture, Passage
from .sentencing_scope import (
    PENALTY_INTERACTION_UNRESOLVED,
    PenaltyInteraction,
    _AMOUNT,
    _BOUND,
    _CONVICTION,
    _SENTENCE,
    _covers_only,
    _offence_history,
    _read_sanctions,
    sentencing_clauses,
)
from .source import Anchor, Source

_OPENING = re.compile(
    r"(?P<event>(?:if|where|when)\s+[^;:.!?—–]+?)\s*[—–:]\s*(?=\((?:a|i)\))", re.I
)
_ITEM = re.compile(r"\(([a-z]+)\)\s*", re.I)
_NEXT = re.compile(r";\s*(?:(and|or)\s+)?(?=\([a-z]+\))", re.I)
_ACTOR = r"(?:an?|any|the|each|every|both)\s+"
_LOCAL = re.compile(
    rf"(?P<case>(?:in\s+the\s+case\s+of|if|where|when|for)\s+[^;:.!?—–]+?)"
    rf"\s*(?:[—–:,]\s*)(?P<actor>{_ACTOR}[^;:.!?—–]+)",
    re.I,
)
_PERSON = re.compile(rf"{_ACTOR}[^;:.!?—–]+", re.I)
_TIME_START = r"(?:after|before|during|until|while)"
_LOCAL_AFTER = re.compile(
    rf"(?P<actor>{_ACTOR}[^;,—–]+,)\s*(?P<case>(?:if|when|where|{_TIME_START})\s+[^;]+)",
    re.I,
)
_RELATIVE_START = r"(?:who|whose)"
_RELATIVE = re.compile(
    rf"(?P<actor>{_ACTOR}[^;,—–]+?)\s+(?P<case>{_RELATIVE_START}\s+[^;]+)", re.I
)
_PARALLEL_RELATIVE = re.compile(rf"\s+and\s+(?={_RELATIVE_START}\s)", re.I)
_PARALLEL_TIME = re.compile(rf"\s+and\s+(?={_TIME_START}\s)", re.I)
_LOCAL_CHOICE = re.compile(r"\bor\b", re.I)
_COORDINATED = re.compile(r"\b(?:and|or)\b", re.I)
_DISTRIBUTIVE = re.compile(r"\beach\b", re.I)
_MODIFIER = re.compile(
    r"\b(?:unless|except|provided\s+that|despite|subject\s+to|jointly)\b", re.I
)
_DECLARATION = (
    r"(?:(?:shall\s+(?:each\s+)?be|is|are)\s+(?:each\s+)?"
    r"(?:guilty\s+of|taken\s+to\s+have\s+committed)|commits?)\s+an?\s+offence\b"
)
_OFFENCE = re.compile(rf"\s+(?P<verdict>{_DECLARATION})", re.I)
_INLINE_OFFENCE = re.compile(
    rf"\b(?P<verdict>(?:(?:each|severally|jointly)\s+)?(?:{_DECLARATION}"
    r"|shall\s+(?:jointly|severally)\s+be\s+guilty\s+of\s+an?\s+offence)"
    r"(?:\s+(?:jointly|severally))?)",
    re.I,
)
_INLINE_FRONT = re.compile(r"(?P<event>(?:if|where|when)\s+[^,;:.!?—–]+),\s+", re.I)
_INLINE_AFTER = re.compile(
    r",?\s+(?P<only>only\s+)?(?P<event>(?:if|where|when|by(?=\s+\w+ing\b))\s+[^;:.!?—–]+)",
    re.I,
)
_INLINE_CONDUCT = re.compile(r"(?:by\s+|(?:if|where|when)\s+they\s+)", re.I)
_LEADING_DISTRIBUTION = re.compile(r"(?:each|severally)\s+", re.I)
_INLINE_PENALTY = re.compile(r",?\s+and\s+(?=(?:is|are|shall|must)\s+)", re.I)
_JOINT_TRIGGER = re.compile(r"\b(?:jointly|together|in\s+concert)\b", re.I)
_ADDITIONAL_NAMED_PENALTY = re.compile(
    r"\s+and\s+also\s+to\s+an?\s+(?:[^\W\d_][\w’'-]*\s+){0,3}penalty$", re.I
)
_ROSTER_INTRO = r"(?P<each>each\s+of\s+)?the\s+following(?:\s+persons)?"
_DECLARED_LIST = re.compile(
    rf"(?:(?P<front>(?:if|where|when)\s+[^;:.!?—–]+?),\s*)?"
    rf"{_ROSTER_INTRO}\s+(?P<verdict>{_DECLARATION})"
    r"(?:\s+(?P<after>(?:if|where|when)\s+[^;:.!?—–]+?))?\s*[—–:]\s*(?=\((?:a|i)\))",
    re.I,
)
_DISTRIBUTED_ROSTER = r"(?:each|any|either)\s+of\s+the\s+following(?:\s+persons)?"
_CONDUCT_LIST = re.compile(
    rf"(?:(?P<impersonal>it\s+is\s+an?\s+offence)\s+for\s+{_DISTRIBUTED_ROSTER}\s+to"
    rf"|{_DISTRIBUTED_ROSTER}\s+(?P<verdict>commits?\s+an?\s+offence)\s+by)"
    r"\s+(?P<event>[^;:.!?—–]+?)\s*[—–:]\s*(?=\((?:a|i)\))",
    re.I,
)
_PENALTY_JOIN = re.compile(r"\s*(?:,\s*)?and\s+", re.I)
_SAME_OFFENCE = r"(?:that|the|this)\s+offence"
_CONVICTED_PERSON = re.compile(
    rf"(?P<bearer>(?:a|any|the)\s+person\s+(?P<test>convicted\s+of\s+{_SAME_OFFENCE}))\s+",
    re.I,
)
_AFTER_CONVICTION = re.compile(
    rf"(?P<test>(?:on|upon)\s+conviction\s+(?:of|for)\s+{_SAME_OFFENCE})\s*,?\s*"
    r"(?P<bearer>the\s+offender|a\s+person|the\s+person)\s+",
    re.I,
)
_MAY_FINE = re.compile(r"may\s+be\s+fined\s+", re.I)
_FINE_AMOUNT = re.compile(rf"{_BOUND}\s+{_AMOUNT}", re.I)
ROSTER_UNRESOLVED = "The connection between the shared offence condition and the listed actors is unresolved."
PENALTY_UNRESOLVED = "The shared penalty is unresolved."
_NECESSARY_CONDITION = "The text states a necessary condition for these actors’ liability and leaves sufficiency open."
_NECESSARY_JOINT_CONDUCT = "The text makes joint conduct a necessary condition for liability and leaves sufficiency open."


@dataclass(frozen=True, slots=True)
class RosterPenalty:
    qualifiers: tuple[Passage, ...]
    sanction: Passage


@dataclass(frozen=True, slots=True)
class OffenceRoster:
    wording: Passage
    event: Passage | None
    actors: tuple[OffenceActor, ...]
    verdict: Passage
    basis: tuple[Passage, ...] = ()
    force: Passage | None = None
    conviction: Passage | None = None
    conviction_subject: Passage | None = None
    force_parts: tuple[Passage, ...] = ()
    penalties: tuple[RosterPenalty, ...] = ()
    interaction: PenaltyInteraction | None = None
    withheld_penalty: Passage | None = None

    @property
    def events(self) -> tuple[Passage, ...]:
        if self.event is None:
            return ()
        if (
            self.basis
            and self.event.start > self.verdict.start
            and not _JOINT_TRIGGER.search(self.event.text)
            and (prefix := _INLINE_CONDUCT.match(self.event.text))
        ):
            return self.event, self.event.slice(prefix.end())
        return (self.event,)

    @property
    def excerpts(self) -> tuple[Passage, ...]:
        parts = [*self.events[:1], self.verdict]
        for actor in self.actors:
            parts.extend(actor.terms)
        if self.force and self.conviction:
            parts.extend((self.force, self.conviction))
        for penalty in self.penalties:
            parts.extend((*penalty.qualifiers, penalty.sanction))
        if self.interaction:
            parts.append(self.interaction.connector)
        if self.withheld_penalty:
            parts.append(self.withheld_penalty)
        return tuple(dict.fromkeys(parts))


@dataclass(frozen=True, slots=True)
class RosterOpening:
    body: Passage
    event: Passage | None
    listing: Passage
    verdict: Passage
    tail: Passage | None
    later_sentence: bool
    distributive: bool
    inline: InlineActors | None = None

    def withheld_wording(self) -> tuple[tuple[Passage, str], ...]:
        if not self.inline or not self.inline.reason:
            return ()
        parts = list(self.inline.wording or ((self.listing, "subject wording"),))
        parts.append((self.verdict, "offence wording"))
        if self.event:
            parts.append((self.event, "condition or conduct"))
        if self.tail:
            parts.append((self.tail, "following wording"))
        return tuple(parts)


def roster_opening(source: Source) -> RosterOpening | None:
    if len(source.text) > MAX_RULE_CHARACTERS:
        return None
    body = record_body(source.text)
    if marker := re.match(r"^\(\d+[A-Z]?\)\r?\n", body.text):
        body = body.slice(marker.end())
    terminal = body.text.endswith(".")
    last = len(body.text) - int(terminal)
    boundary = list(re.finditer(r"[.!?](?=\s)", body.text[:last]))
    if len(boundary) > 1 or (boundary and boundary[0][0] != "."):
        return None
    stop = boundary[0].start() if boundary else last
    if not terminal:
        return _inline_opening(body, stop, last, bool(boundary))
    if conduct := _CONDUCT_LIST.match(body.text):
        parts = Capture(body, conduct)
        event = parts["event"]
        listing = body.slice(conduct.end(), stop)
        verdict = parts["impersonal" if conduct["impersonal"] else "verdict"]
        after = stop + 1
        distributive = True
    elif (declared := _DECLARED_LIST.match(body.text)) and bool(
        declared["front"]
    ) != bool(declared["after"]):
        parts = Capture(body, declared)
        event = parts["front" if declared["front"] else "after"]
        listing = body.slice(declared.end(), stop)
        verdict = parts["verdict"]
        after = stop + 1
        distributive = bool(declared["each"] or _DISTRIBUTIVE.search(verdict.text))
    else:
        opening = _OPENING.match(body.text)
        end = _OFFENCE.search(body.text, opening.end(), stop) if opening else None
        if not opening or not end or (boundary and body.slice(end.end(), stop).text):
            return _inline_opening(body, stop, last, bool(boundary))
        event = Capture(body, opening)["event"]
        listing = body.slice(opening.end(), end.start())
        verdict = Capture(body, end)["verdict"]
        after = stop + 1 if boundary else end.end()
        distributive = bool(_DISTRIBUTIVE.search(verdict.text))
    if not (separator := _NEXT.search(listing.text)):
        return None
    first = listing.slice(0, separator.start())
    marker = _ITEM.match(first.text)
    if not marker:
        return None
    first_actor = first.slice(marker.end())
    if not (_LOCAL.fullmatch(first_actor.text) or _PERSON.fullmatch(first_actor.text)):
        return None
    tail = body.slice(after, -1) if after < last else None
    return RosterOpening(
        body, event, listing, verdict, tail, bool(boundary), distributive
    )


def _inline_opening(
    body: Passage, stop: int, last: int, later_sentence: bool
) -> RosterOpening | None:
    front = _INLINE_FRONT.match(body.text)
    subject_start = front.end() if front else 0
    matches = tuple(_INLINE_OFFENCE.finditer(body.text, subject_start, stop))
    if not matches:
        return None
    (verdict, *embedded) = matches
    if embedded:
        return None
    listing = body.slice(subject_start, verdict.start())
    declared = Capture(body, verdict)["verdict"]
    event = None
    necessary = False
    after = stop + 1 if later_sentence else verdict.end()
    if front:
        event = Capture(body, front)["event"]
        if later_sentence and body.slice(verdict.end(), stop).text:
            return None
    else:
        join = _INLINE_PENALTY.search(body.text, verdict.end(), stop)
        event_end = join.start() if join else stop
        test = _INLINE_AFTER.fullmatch(body.text, verdict.end(), event_end)
        if test:
            event = Capture(body, test)["event"]
            if test["only"]:
                necessary = True
                event = body.slice(test.start("only"), event_end)
        elif event_end != verdict.end():
            return None
        if not later_sentence:
            after = event_end
        elif join:
            return None
    tail = body.slice(after, last) if after < last else None
    actors = inline_actors(listing, declared, shared_event=event is not None)
    if not actors:
        return None
    if tail and not event and len(actors.actors) < 2:
        # Keep the complete qualified bearer with the existing sentencing analysis.
        return None
    if necessary and event:
        reason = (
            _NECESSARY_JOINT_CONDUCT
            if _JOINT_TRIGGER.search(event.text)
            else _NECESSARY_CONDITION
        )
        actors = InlineActors(reason=reason)
    return RosterOpening(
        body, event, listing, declared, tail, later_sentence, True, actors
    )


def offence_roster(source: Source) -> OffenceRoster | None:
    if not (candidate := roster_opening(source)):
        return None
    if candidate.event and _MODIFIER.search(candidate.event.text):
        return None
    if candidate.inline:
        if not candidate.inline.actors:
            return None
        if not candidate.event and any(
            a.qualifier and _MODIFIER.search(a.qualifier.text)
            for a in candidate.inline.actors
        ):
            return None
        return _roster_penalties(
            candidate, candidate.inline.actors, candidate.inline.basis
        )
    actors = _numbered_actors(candidate)
    return _roster_penalties(candidate, actors) if actors else None


def _numbered_actors(candidate: RosterOpening) -> tuple[OffenceActor, ...]:
    listing = candidate.listing
    actors = []
    separators = tuple(_NEXT.finditer(listing.text))
    joins = {separator[1].lower() for separator in separators if separator[1]}
    if "and" in joins and ("or" in joins or not candidate.distributive):
        return ()
    starts = (0, *(separator.end() for separator in separators))
    ends = (
        *(separator.start() for separator in separators),
        len(listing.text.rstrip(", ")),
    )
    roman = ("i", "ii", "iii", "iv", "v", "vi")
    if not 2 <= len(starts) <= len(roman):
        return ()
    for index, (start, end) in enumerate(zip(starts, ends, strict=True)):
        item = listing.slice(start, end)
        marker = _ITEM.match(item.text)
        expected = (
            roman[index]
            if listing.text.lower().startswith("(i)")
            else chr(ord("a") + index)
        )
        if not marker or marker[1].lower() != expected:
            return ()
        wording = item.slice(marker.end())
        if _MODIFIER.search(wording.text):
            return ()
        local = _LOCAL.fullmatch(wording.text) or _LOCAL_AFTER.fullmatch(wording.text)
        if not local and (relative := _RELATIVE.fullmatch(wording.text)):
            if not _COORDINATED.search(relative["actor"]):
                local = relative
        if local:
            parts = Capture(wording, local)
            actors.append(OffenceActor(parts["case"], parts["actor"]))
        elif _PERSON.fullmatch(wording.text):
            actors.append(OffenceActor(None, wording))
        else:
            return ()
    return tuple(actors)


def _roster_penalties(
    candidate: RosterOpening,
    actors: tuple[OffenceActor, ...],
    basis: tuple[Passage, ...] = (),
) -> OffenceRoster | None:
    roster = OffenceRoster(
        candidate.body, candidate.event, actors, candidate.verdict, basis
    )
    if not (rest := candidate.tail):
        return roster
    conviction_subject = None
    if candidate.later_sentence:
        adjacent = _CONVICTED_PERSON.match(rest.text) or _AFTER_CONVICTION.match(
            rest.text
        )
        if not adjacent:
            return None
        proof = Capture(rest, adjacent)
        trigger, conviction_subject = proof["test"], proof["bearer"]
        tail = rest.slice(adjacent.end())
    else:
        if not (join := _PENALTY_JOIN.match(rest.text)):
            return None
        trigger = None
        tail = rest.slice(join.end())
    head = _SENTENCE.match(tail.text)
    discretionary = False
    if head and head["liability"]:
        force = Capture(tail, head)["force"]
        sanctions = tail.slice(head.end())
    elif trigger and (permission := _MAY_FINE.match(tail.text)):
        force, sanctions = tail.slice(0, permission.end()), tail.slice(permission.end())
        if not _FINE_AMOUNT.fullmatch(sanctions.text):
            return None
        discretionary = True
    else:
        return None
    if trigger is None:
        if not (conviction := re.search(_CONVICTION, force.text, re.I)):
            return None
        trigger = force.slice(*conviction.span())
    history = _offence_history(sanctions)
    if history:
        tiers, interaction = history
        penalties = tuple(
            RosterPenalty(local, sanction)
            for tier in tiers
            for local, sanction in tier.branches
        )
    else:
        interaction = None
        penalties = (
            (RosterPenalty((), sanctions),)
            if discretionary
            or _read_sanctions(sanctions)
            or (
                candidate.inline
                and (added := _ADDITIONAL_NAMED_PENALTY.search(sanctions.text))
                and _read_sanctions(sanctions.slice(0, added.start()))
            )
            else ()
        )
    return OffenceRoster(
        roster.wording,
        roster.event,
        roster.actors,
        roster.verdict,
        basis,
        force=force,
        conviction=trigger,
        conviction_subject=conviction_subject,
        force_parts=_force_parts(force, trigger),
        penalties=penalties,
        interaction=interaction,
        withheld_penalty=None if penalties else tail,
    )


def _force_parts(force: Passage, conviction: Passage) -> tuple[Passage, ...]:
    connector = re.search(r"\s+to$", force.text, re.I)
    predicate = force.slice(0, connector.start()) if connector else force
    if force.start <= conviction.start < force.start + len(force.text):
        start = conviction.start - force.start
        return tuple(
            part
            for part in (
                predicate.slice(0, start),
                predicate.slice(start + len(conviction.text)),
            )
            if part.text
        )
    return (predicate,)


def _guard_matches(
    rule: Conditional,
    terms: tuple[Passage, ...],
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> bool:
    guard = nodes[rule.condition.to]
    if not _covers_only(
        ranges, rule.condition.anchors, terms, terms
    ) or not _covers_only(ranges, guard.anchors, terms, terms):
        return False
    if isinstance(guard, Atom):
        return True
    if not isinstance(guard, All):
        return False
    remaining = set(terms)
    for link in guard.members:
        member = nodes[link.to]
        owned = tuple(
            term
            for term in terms
            if any(contains(ranges.span(term), anchor) for anchor in link.anchors)
        )
        if not owned or not remaining.issuperset(owned) or not isinstance(member, Atom):
            return False
        if not (
            _covers_only(ranges, link.anchors, owned, owned)
            and _covers_only(ranges, member.anchors, owned, owned)
        ):
            return False
        remaining.difference_update(owned)
    return not remaining


def _matching_rule(
    roots: list[Node],
    roster: OffenceRoster,
    actor: OffenceActor,
    penalty: RosterPenalty | None,
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> Conditional | None:
    locals_by_form: tuple[tuple[Passage, ...], ...] = ((),)
    if case := actor.qualifier:
        locals_by_form = ((case,),)
        if parallel := _parallel_qualification(case):
            locals_by_form = (*locals_by_form, parallel)
    if penalty:
        assert roster.force and roster.conviction
        common_events = ((), *((event,) for event in roster.events))
        conviction_forms: tuple[Passage, ...] = (roster.conviction,)
        if (
            subject := roster.conviction_subject
        ) and subject.start < roster.conviction.start:
            conviction_forms = (*conviction_forms, subject)
        premises = tuple(
            (*common, *local, conviction, *penalty.qualifiers)
            for common in common_events
            for local in locals_by_form
            for conviction in conviction_forms
        )
        consequence = penalty.sanction
        required = (*roster.force_parts, consequence)
        allowed = _penalty_evidence(roster, consequence)
    else:
        premises = (
            tuple(
                (event, *local) for event in roster.events for local in locals_by_form
            )
            if roster.event
            else locals_by_form
        )
        consequence = roster.verdict
        required = allowed = (consequence,)
        if roster.basis and (prefix := _LEADING_DISTRIBUTION.match(consequence.text)):
            consequence = consequence.slice(prefix.end())
            required = (consequence,)
    actor_forms: tuple[Passage, ...] = (actor.actor,)
    if actor.actor.text.endswith(","):
        actor_forms = (*actor_forms, actor.actor.slice(0, -1))
    allowed = (*allowed, actor.actor)
    extent = ranges.span(roster.wording)
    owner = ranges.span(actor_forms[-1])
    matches = [
        root
        for root in roots
        if isinstance(root, Conditional)
        and root.otherwise is None
        and all(contains(extent, anchor) for anchor in root.anchors)
        and isinstance(outcome := nodes[root.then.to], Effect)
        and outcome.mode == "state"
        and _covers_only(ranges, outcome.anchors, required, allowed)
        and _covers_only(ranges, root.then.anchors, (consequence,), allowed)
        and any(
            any(
                _guard_matches(root, (*premise, actor_form), nodes, ranges)
                for actor_form in actor_forms
            )
            or (
                ranges.covers(outcome.anchors, owner)
                and _guard_matches(root, premise, nodes, ranges)
            )
            for premise in premises
        )
    ]
    return matches[0] if len(matches) == 1 else None


def _parallel_qualification(case: Passage) -> tuple[Passage, ...]:
    if _LOCAL_CHOICE.search(case.text):
        return ()
    if re.match(rf"{_RELATIVE_START}\s", case.text, re.I):
        joins = tuple(_PARALLEL_RELATIVE.finditer(case.text))
    elif re.match(rf"{_TIME_START}\s", case.text, re.I):
        joins = tuple(_PARALLEL_TIME.finditer(case.text))
    else:
        return ()
    if not joins:
        return ()
    starts = (0, *(join.end() for join in joins))
    ends = (*(join.start() for join in joins), len(case.text))
    return tuple(
        case.slice(start, end) for start, end in zip(starts, ends, strict=True)
    )


def _penalty_evidence(roster: OffenceRoster, sanction: Passage) -> tuple[Passage, ...]:
    assert roster.force
    body = roster.wording
    start = sanction.start - body.start
    end = start + len(sanction.text)
    if body.text[end : end + 1] == ".":
        end += 1
    if connector := re.search(r"\bto\s+$", body.text[:start], re.I):
        start = connector.start()
    allowed: tuple[Passage, ...] = (roster.force, body.slice(start, end))
    force_start = roster.force.start - body.start
    force_end = force_start + len(roster.force.text)
    sanction_start = sanction.start - body.start
    if not body.text[force_end:sanction_start].strip():
        allowed = (*allowed, body.slice(force_start, end))
        if subject := roster.conviction_subject:
            subject_start = subject.start - body.start
            subject_end = subject_start + len(subject.text)
            if (
                roster.conviction
                and roster.conviction.start < subject.start
                and not body.text[subject_end:force_start].strip()
            ):
                allowed = (*allowed, body.slice(subject_start, end))
    return allowed


@dataclass(frozen=True, slots=True)
class ActorPath:
    offence: Conditional
    penalties: tuple[Conditional, ...]


def _paths(
    roster: OffenceRoster,
    roots: list[Node],
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> tuple[tuple[ActorPath, ...], Issue | None]:
    paths = []
    for actor in roster.actors:
        offence = _matching_rule(roots, roster, actor, None, nodes, ranges)
        if offence is None:
            return (), None
        roots.remove(offence)
        penalties = []
        for penalty in roster.penalties:
            rule = _matching_rule(roots, roster, actor, penalty, nodes, ranges)
            if rule is None:
                return (), None
            roots.remove(rule)
            penalties.append(rule)
        paths.append(ActorPath(offence, tuple(penalties)))

    if roster.interaction or roster.withheld_penalty:
        note = (
            roster.interaction.connector
            if roster.interaction
            else roster.withheld_penalty
        )
        assert note is not None
        reason = (
            PENALTY_INTERACTION_UNRESOLVED if roster.interaction else PENALTY_UNRESOLVED
        )
        if len(roots) != 1 or not (
            isinstance(issue := roots[0], Issue)
            and issue.anchors == (ranges.span(note),)
            and issue.status == "ambiguous"
            and issue.reason == reason
        ):
            return (), None
        return tuple(paths), issue
    return (tuple(paths), None) if not roots else ((), None)


def retain_qualified_roster(artifact: Artifact, source: Source) -> Artifact:
    """An unsplit subject preserves the wording without resolving its attachment."""
    if len(artifact.nodes) != 3 or len(artifact.roots) != 1:
        return artifact
    nodes = {node.id: node for node in artifact.nodes}
    root = nodes[artifact.roots[0]]
    if not (
        isinstance(root, Conditional)
        and not root.otherwise
        and isinstance(guard := nodes[root.condition.to], Atom)
        and isinstance(effect := nodes[root.then.to], Effect)
        and effect.mode == "state"
        and (opening := roster_opening(source))
        and not opening.event
        and not opening.tail
        and opening.inline
        and opening.inline.wording
        and opening.inline.reason
    ):
        return artifact
    ranges = SourceRanges(source)
    expected = (ranges.span(opening.listing),)
    conclusion = opening.body.slice(opening.verdict.start - opening.body.start)
    if (
        root.anchors != (ranges.span(opening.body),)
        or root.then.anchors != effect.anchors
        or effect.anchors
        not in ((ranges.span(opening.verdict),), (ranges.span(conclusion),))
    ):
        return artifact
    for anchors in (guard.anchors, root.condition.anchors):
        if anchors != expected:
            for words, role in opening.inline.wording:
                span = ranges.span(words)
                if not ranges.covers(anchors, span):
                    raise CompilerError(
                        Diagnostic(
                            "EVIDENCE_SCOPE",
                            f"The offence condition must retain the complete {role} at bytes [{span.start}, {span.end}).",
                            node_id=root.id,
                            source_id=source.id,
                        )
                    )
            return artifact
    issue = Issue(
        id=root.id,
        kind="issue",
        status="ambiguous",
        reason=opening.inline.reason,
        anchors=root.anchors,
    )
    return artifact.model_copy(update={"nodes": (issue,), "status": "ambiguous"})


def check_offence_roster(
    artifact: Artifact | EnrichedArtifact, source: Source, examples: tuple[Anchor, ...]
) -> frozenset[str] | None:
    if examples or not (candidate := roster_opening(source)):
        return None
    nodes = {n.id: n for n in artifact.nodes}
    roots = [nodes[key] for key in artifact.roots]
    ranges = SourceRanges(source)
    if (
        len(roots) == 1
        and isinstance(root := roots[0], (Effect, Issue))
        and (isinstance(root, Issue) or root.mode == "state")
        and ranges.covers(root.anchors, ranges.span(candidate.body))
    ):
        return frozenset()
    if (
        not candidate.event
        and candidate.tail
        and any(isinstance(root, Effect) for root in roots)
        and sentencing_clauses(source)
    ):
        # A replay may still quote the whole offence above a structured sanction.
        return None
    message = (
        candidate.inline.reason if candidate.inline else None
    ) or ROSTER_UNRESOLVED
    if roster := offence_roster(source):
        if paths := _paths(roster, roots.copy(), nodes, ranges)[0]:
            return frozenset(
                rule.condition.to
                for path in paths
                for rule in (path.offence, *path.penalties)
                if isinstance(nodes[rule.condition.to], All)
            )
        message = _scope_failure(roster, roots, nodes, ranges)
    elif candidate.inline and candidate.inline.wording:
        for part, role in candidate.inline.wording:
            span = ranges.span(part)
            if not ranges.covers(
                tuple(a for root in roots for a in root.anchors), span
            ):
                message = f"Keep the complete {role} at bytes [{span.start}, {span.end}). {message}"
                break
    raise CompilerError(
        Diagnostic(
            "EVIDENCE_SCOPE",
            message,
            source_id=source.id,
        )
    )


def _scope_failure(
    roster: OffenceRoster,
    roots: list[Node],
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> str:
    for actor in roster.actors:
        label = " ".join(actor.actor.text.rstrip(",").split())
        if len(label) > 96:
            label = label[:93].rsplit(" ", 1)[0] + "…"
        if not _matching_rule(roots, roster, actor, None, nodes, ranges):
            if not roster.event:
                return f"Keep the complete qualifying conduct with “{label}” on its offence path, including any excuse and alternatives."
            return f"Verify the common offence condition and each actor’s local qualification on its own branch. The offence path for “{label}” is missing, duplicated or out of scope."
        for penalty in roster.penalties:
            if not _matching_rule(roots, roster, actor, penalty, nodes, ranges):
                return f"Verify each actor’s local qualification and conviction for that offence. The penalty path for “{label}” is missing, duplicated or out of scope."
    return "The offence roster has an extra rule or omits a warning about the shared penalty."


def offence_roster_paths(
    artifact: Artifact | EnrichedArtifact, source: Source
) -> tuple[OffenceRoster, tuple[ActorPath, ...], Issue | None] | None:
    if not (roster := offence_roster(source)):
        return None
    nodes = {node.id: node for node in artifact.nodes}
    paths, issue = _paths(
        roster, [nodes[key] for key in artifact.roots], nodes, SourceRanges(source)
    )
    return (roster, paths, issue) if paths else None
