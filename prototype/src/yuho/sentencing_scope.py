"""Source-derived roles in a complete, bounded sentencing clause."""

import re
from dataclasses import dataclass
from typing import Literal

from .ast import (
    All,
    Artifact,
    Atom,
    Conditional,
    Effect,
    EnrichedArtifact,
    Issue,
    Node,
    SanctionGroup,
    SanctionGroupMode,
)
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS
from .modal import MODAL_VERB, WRITTEN_BEARER
from .ownership import SourceRanges, contains, overlaps
from .quantity_wording import DURATION_UNIT_WORDING, NUMBER_WORDING
from .record_scope import record_body
from .rule_passage import Capture, Passage
from .source import Anchor, Source
from .temporal_scope import sentence_regions

_CONVICTION = r"on\s+conviction"
_LIABILITY = (
    rf"(?:(?:is|are)\s+liable(?:\s+{_CONVICTION})?"
    rf"|shall\s+(?:(?:{_CONVICTION}|also)\s+)?be\s+liable(?:\s+{_CONVICTION})?)\s+to"
)
_SENTENCE = re.compile(
    rf"(?P<force>(?P<liability>{_LIABILITY})"
    rf"|(?:shall|must)\s+(?:{_CONVICTION}\s+)?be\s+punished\s+with)\s+",
    re.I,
)
_FRONTED = re.compile(
    rf"(?P<event>{_CONVICTION}|(?:if|where|when)\s+[^,;]+?\s+"
    r"(?:is|are|has\s+been|have\s+been)\s+convicted\b[^,;]*),\s*(?P<person>.+)",
    re.I | re.S,
)
_RESTRICTED = re.compile(
    r"\s+(?=(?:who|which|that|convicted\s+of|guilty\s+of)\b)", re.I
)
_PERSON = re.compile(WRITTEN_BEARER, re.I)
_CONVICTED = re.compile(
    r"(?:(?:who|that)\s+(?:is|has\s+been)\s+)?convicted\s+of\b", re.I
)
_NEGATED_BEARER = re.compile(r"\b(?:no|not|never)\b", re.I)
_UNSETTLED = re.compile(
    r"\b(?:unless|except|provided\s+that|subject\s+to|"
    r"despite|notwithstanding|otherwise|whether|if|where|when)\b",
    re.I,
)
_AMOUNT = rf"(?:S?\$(?:{NUMBER_WORDING})|(?:{NUMBER_WORDING})\s+[^\W\d_]+)"
_TERM = rf"(?:{NUMBER_WORDING})\s+(?:{DURATION_UNIT_WORDING})"
_CAP = r"(?:not\s+exceeding|not\s+more\s+than|no\s+more\s+than|up\s+to)"
_MINIMUM = r"(?:not\s+less\s+than|at\s+least|no\s+less\s+than)"
_BOUND = rf"(?:of|{_CAP}|{_MINIMUM}|(?:(?:which|that)\s+)?may\s+extend\s+to)"
_TERM_RANGE = rf"(?:of\s+)?{_MINIMUM}\s+{_TERM}\s+and\s+{_CAP}\s+{_TERM}"
_DAILY = (
    r"for\s+(?:each|every)\s+day(?:\s+or\s+part\s+(?:(?:of\s+)?a\s+day|thereof))?"
    r"\s+(?:during\s+which|that|on\s+which)\s+the\s+offence\s+continues"
    r"(?:\s+after\s+conviction)?"
)
_SANCTION = re.compile(
    rf"(?:(?P<fine>(?:a\s+)?(?:(?:further|additional)\s+)?fine)"
    rf"(?:\s+{_BOUND}\s+{_AMOUNT})?(?:\s+{_DAILY})?"
    r"|(?:imprisonment|jail)"
    rf"(?:\s+for\s+(?:life|(?:a\s+term\s+)?(?:{_TERM_RANGE}|{_BOUND}\s+{_TERM}|{_TERM})))?)\b",
    re.I,
)
_JOIN = re.compile(r",?\s+(?P<choice>or|and)\s+(?:(?:to|with)\s+)?", re.I)
_BOTH = re.compile(r",?\s+or\s+(?:(?:to|with)\s+)?both", re.I)


@dataclass(frozen=True, slots=True)
class SentencingClause:
    sentence: Passage
    wording: Passage
    bearer: Passage
    restriction: Passage | None
    conviction: Passage
    force: Passage
    consequence: Passage
    mode: Literal["state", "require"]
    sanctions: tuple[Passage, ...]
    choice: SanctionGroupMode | None

    @property
    def premise(self) -> tuple[Passage, ...]:
        bearer = self.wording.slice(
            self.bearer.start - self.wording.start,
            (
                self.restriction.start + len(self.restriction.text) - self.wording.start
                if self.restriction
                else self.bearer.start + len(self.bearer.text) - self.wording.start
            ),
        )
        if bearer.start <= self.conviction.start < bearer.start + len(bearer.text):
            return (bearer,)
        return (
            (self.conviction, bearer)
            if self.conviction.start < bearer.start
            else (bearer, self.conviction)
        )

    @property
    def sanction_scope(self) -> Passage:
        if self.mode == "state":
            return self.consequence
        return self.wording.slice(self.sanctions[0].start - self.wording.start)


def _read_sanctions(
    passage: Passage,
) -> tuple[tuple[Passage, ...], SanctionGroupMode | None] | None:
    first = _SANCTION.match(passage.text)
    if not first:
        return None
    if first.end() == len(passage.text):
        return (passage,), None
    join = _JOIN.match(passage.text, first.end())
    second = _SANCTION.match(passage.text, join.end()) if join else None
    if not join or not second or bool(first["fine"]) == bool(second["fine"]):
        return None
    tail = passage.text[second.end() :]
    choice: SanctionGroupMode
    if join["choice"].casefold() == "and":
        if tail:
            return None
        choice = "all_of"
    elif not tail:
        choice = "one_of"
    elif _BOTH.fullmatch(tail):
        choice = "one_or_more"
    else:
        return None
    return (passage.slice(*first.span()), passage.slice(*second.span())), choice


def _sentencing_clause(wording: Passage) -> SentencingClause | None:
    body = wording.slice(0, -1) if wording.text.endswith(".") else wording
    matches = list(_SENTENCE.finditer(body.text))
    if len(matches) != 1:
        return None
    (head,) = matches
    prefix = body.slice(0, head.start())
    # The fronted event and the class before the force are separate roles.
    event = None
    person = prefix
    if front := _FRONTED.fullmatch(prefix.text):
        event = Capture(prefix, front)["event"]
        person = Capture(prefix, front)["person"]
    if _UNSETTLED.search(person.text) or MODAL_VERB.search(person.text):
        return None
    boundary = _RESTRICTED.search(person.text)
    bearer = person.slice(0, boundary.start()) if boundary else person
    restriction = person.slice(boundary.end()) if boundary else None
    if not _PERSON.fullmatch(bearer.text) or _NEGATED_BEARER.search(bearer.text):
        return None
    force = Capture(body, head)["force"]
    if explicit := re.search(_CONVICTION, force.text, re.I):
        if event:
            return None
        event = force.slice(*explicit.span())
    if event is None and restriction and _CONVICTED.match(restriction.text):
        event = restriction
    if event is None:
        return None
    choice = _read_sanctions(body.slice(head.end()))
    if choice is None:
        return None
    return SentencingClause(
        wording,
        body,
        bearer,
        restriction,
        event,
        force,
        body.slice(head.start()),
        "state" if head["liability"] else "require",
        *choice,
    )


def sentencing_clauses(source: Source) -> tuple[SentencingClause, ...]:
    """Read independent sentencing statements with no unaccounted sentence."""
    if len(source.text) > MAX_RULE_CHARACTERS:
        return ()
    regions = sentence_regions(source.text)
    if not regions:
        body = record_body(source.text)
        if re.search(r"[.!?](?=\s|$)", body.text):
            return ()
        regions = (body,)
    clauses = []
    for region in regions:
        if not (clause := _sentencing_clause(region)):
            return ()
        clauses.append(clause)
    return tuple(clauses)


def sanction_liability_lead(text: str) -> bool:
    return re.fullmatch(rf"{_LIABILITY}\s+", text, re.I) is not None


def _covers_only(
    ranges: SourceRanges,
    anchors: tuple[Anchor, ...],
    required: tuple[Passage, ...],
    allowed: tuple[Passage, ...],
) -> bool:
    limits = tuple(ranges.span(part) for part in allowed)
    ordered = tuple(sorted(anchors, key=lambda anchor: anchor.start))
    return all(
        any(contains(limit, anchor) for limit in limits) for anchor in ordered
    ) and all(ranges.covers(ordered, ranges.span(part)) for part in required)


def _matches_rule(
    root: Node, clause: SentencingClause, nodes: dict[str, Node], ranges: SourceRanges
) -> bool:
    body = ranges.span(clause.wording)
    if isinstance(root, Issue):
        return ranges.covers(root.anchors, body)
    extent = ranges.span(clause.sentence)
    if not all(contains(extent, anchor) for anchor in root.anchors):
        return False
    if isinstance(root, Effect):
        return root.mode == clause.mode and ranges.covers(root.anchors, body)
    if not isinstance(root, Conditional) or root.otherwise is not None:
        return False
    guard = nodes[root.condition.to]
    premise = clause.premise
    if isinstance(guard, Atom):
        backed = _covers_only(ranges, guard.anchors, premise, premise)
    elif isinstance(guard, All) and len(guard.members) == len(premise):
        backed = all(
            isinstance(node := nodes[link.to], Atom)
            and _covers_only(ranges, node.anchors, (part,), (part,))
            and _covers_only(ranges, link.anchors, (part,), (part,))
            for link, part in zip(guard.members, premise, strict=True)
        )
    else:
        return False
    if not backed or not _covers_only(ranges, root.condition.anchors, premise, premise):
        return False

    effect = nodes[root.then.to]
    sanction_scope = clause.sanction_scope
    if isinstance(effect, SanctionGroup):
        return (
            effect.mode == clause.choice
            and len(effect.members) == len(clause.sanctions)
            and effect.anchors == (ranges.span(sanction_scope),)
            and _covers_only(
                ranges, root.then.anchors, (sanction_scope,), (clause.consequence,)
            )
            and all(
                isinstance(member := nodes[link.to], Effect)
                and member.mode == clause.mode
                and member.anchors == link.anchors == (ranges.span(part),)
                for link, part in zip(effect.members, clause.sanctions, strict=True)
            )
        )
    if not isinstance(effect, Effect) or effect.mode != clause.mode:
        return False
    # Recognize the established split-quote form on either side of the conviction cue.
    required: tuple[Passage, ...] = (clause.consequence,)
    if contains(ranges.span(clause.force), ranges.span(clause.conviction)):
        start = clause.conviction.start - clause.consequence.start
        required = (
            clause.consequence.slice(0, start),
            clause.consequence.slice(start + len(clause.conviction.text)),
        )
    allowed = (clause.consequence,)
    return _covers_only(ranges, effect.anchors, required, allowed) and _covers_only(
        ranges, root.then.anchors, required, allowed
    )


def check_sentencing_scope(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> tuple[SentencingClause, ...]:
    clauses = sentencing_clauses(source)
    if not clauses:
        return ()
    ranges = SourceRanges(source)
    nodes = {node.id: node for node in artifact.nodes}
    roots = tuple(nodes[key] for key in artifact.roots)
    verified = []
    for clause in clauses:
        extent = ranges.span(clause.wording)
        if any(overlaps(extent, part) for part in excluded):
            continue
        # Check both occurrence and ownership. Equal fine wording can occur
        # under a different conviction or be duplicated under the same one.
        overlapping = [
            root
            for root in roots
            if any(overlaps(extent, anchor) for anchor in root.anchors)
        ]
        if len(overlapping) != 1 or not _matches_rule(
            overlapping[0], clause, nodes, ranges
        ):
            root = overlapping[0] if len(overlapping) == 1 else None
            raise CompilerError(
                Diagnostic(
                    "EVIDENCE_ASSERTION"
                    if isinstance(root, Effect) and root.mode != clause.mode
                    else "EVIDENCE_SCOPE",
                    f"The sentencing clause at bytes [{extent.start}, {extent.end}) needs its written bearer, "
                    "conviction condition, and complete sanction and limits with their stated force and relationship.",
                    source_id=source.id,
                    node_id=root.id if root else None,
                )
            )
        verified.append(clause)
    return tuple(verified)
