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
_LIABILITY_PREDICATE = (
    rf"(?:(?:is|are)\s+liable(?:\s+{_CONVICTION})?"
    rf"|shall\s+(?:(?:{_CONVICTION}|also|each)\s+)?be\s+liable(?:\s+{_CONVICTION})?)"
)
_LIABILITY = rf"{_LIABILITY_PREDICATE}\s+to"
_PUNISHMENT = rf"(?:shall|must)\s+(?:{_CONVICTION}\s+)?be\s+punished"
_BRANCH_OPENING = r"(?=\s*[:—–]|[,\s]+(?:for|on)\s+(?:a\s+|the\s+)?first\b|[,\s]+in\s+the\s+case\s+of\b)"
_SENTENCE = re.compile(
    rf"(?P<force>(?P<liability>{_LIABILITY}|{_LIABILITY_PREDICATE}{_BRANCH_OPENING})"
    rf"|{_PUNISHMENT}(?:\s+with|{_BRANCH_OPENING}))(?:\s+|(?=[:,—–]))",
    re.I,
)
_OFFENCE_DECLARATION = re.compile(
    r"\s+(?P<predicate>commits?\s+an?\s+offence|(?:is|are|shall\s+be)\s+guilty\s+of\s+an?\s+offence)"
    r"\s*[,;]?\s+and\s*$",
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
_REDUCED_RESTRICTION = re.compile(
    r"\s+(?=(?:contravening|breaching|failing\s+to\s+comply\s+with)\b)", re.I
)
_PERSON = re.compile(WRITTEN_BEARER, re.I)
_LISTED_CLASS = re.compile(r"[;:—–]|(?:^|\s)\([a-z]\)(?=\s)", re.I)
_LISTED_ACTOR = re.compile(r"(?:who|which|that)\b[^;\r\n]*[—–:]\s*\(a\)", re.I)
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
_BOUND = (
    rf"(?:of(?:\s+{_CAP})?|{_CAP}|{_MINIMUM}|(?:(?:which|that)\s+)?may\s+extend\s+to)"
)
_TERM_RANGE = rf"(?:of\s+)?{_MINIMUM}\s+{_TERM}\s+and\s+{_CAP}\s+{_TERM}"
_FINE_RANGE = rf"(?:of\s+)?{_MINIMUM}\s+{_AMOUNT}\s+and\s+{_CAP}\s+{_AMOUNT}"
_DAY = r"for\s+(?:each|every)\s+day(?:\s+or\s+part\s+(?:(?:of\s+)?a\s+day|thereof))?"
_CONTINUING_KIND = (
    r"(?:offence|breach|default|failure(?:\s+to\s+comply)?|contravention)"
)
_CONTINUING_CONDUCT = rf"the\s+{_CONTINUING_KIND}\s+continues"
_CONTINUATION = (
    r"(?:during\s+which|that|on\s+which)\s+"
    rf"(?:{_CONTINUING_CONDUCT}(?:\s+after\s+conviction)?|"
    r"the\s+(?:notice|order|requirement)\s+is\s+not\s+complied\s+with)"
)
_DAILY = rf"{_DAY}\s+(?P<continuation>{_CONTINUATION})"
_SANCTION = re.compile(
    rf"(?:(?P<fine>(?:an?\s+)?(?:(?:further|additional)\s+)?fine)"
    rf"(?:\s+(?:{_FINE_RANGE}|{_BOUND}\s+{_AMOUNT}))?(?:\s+{_DAILY})?"
    r"|(?:imprisonment|jail)"
    rf"(?:\s+for\s+(?:life|(?:a\s+term\s+)?(?:{_TERM_RANGE}|{_BOUND}\s+{_TERM}|{_TERM})))?)\b",
    re.I,
)
_JOIN = re.compile(r",?\s+(?P<choice>or|and)\s+(?:(?:to|with)\s+)?", re.I)
_BOTH = re.compile(r",?\s+or\s+(?:(?:to|with)\s+)?both", re.I)
_CONTINUING_CASE = (
    rf"(?:in\s+the\s+case\s+of\s+a\s+continuing\s+{_CONTINUING_KIND}|"
    r"(?:if|where)\s+the\s+offence\s+is\s+a\s+continuing\s+offence|"
    rf"(?:if|where|while)\s+{_CONTINUING_CONDUCT}(?:\s+after\s+conviction)?)"
)
_SUPPLEMENT = re.compile(
    r"[,;]?\s+and\s*,?\s*"
    r"(?P<wording>(?:shall\s*,\s*)?"
    rf"(?:(?P<condition>{_CONTINUING_CASE})\s*,?\s*)?"
    r"(?:(?:shall|is|are)\s+)?(?:also\s+)?(?:be\s+)?(?:liable\s+)?to\s+"
    r"(?P<fine>(?:an?\s+)?(?:further|additional)\s+fine\b.*))$",
    re.I | re.S,
)
_PENALTY_LIST = re.compile(
    r"(?:the\s+following\s+(?:penalties|punishments|sanctions)\s*)?[:—–]\s*"
    r"\((?P<first>a|1|i)\)\s*",
    re.I,
)
_NEXT_PENALTY = re.compile(
    r"(?:[;,]\s*(?:(?P<punctuated>and|or)\b\s*)?|\s+(?P<plain>and|or)\s+)"
    r"\((?P<second>b|2|ii)\)\s*",
    re.I,
)
_SECOND_LABEL = {"a": "b", "1": "2", "i": "ii"}
_TO = re.compile(r"to\s+", re.I)
_CONNECTOR = re.compile(r"(?:to|with)\s+", re.I)
_FIRST = r"(?:(?:a\s+|the\s+)?first)"
_LATER = r"(?:(?:a\s+|the\s+)?second(?:\s+or\s+(?:a\s+|any\s+)?subsequent)?|(?:a\s+|any\s+)?subsequent)"
_TIER_CASE = r"(?:for\s+|in\s+the\s+case\s+of\s+)"
_TIER = re.compile(
    rf"(?P<trigger>(?:{_TIER_CASE}(?:(?P<first>{_FIRST})|{_LATER})\s+offence"
    rf"|(?:on\s+|{_TIER_CASE})(?:(?P<first_conviction>{_FIRST})|{_LATER})\s+conviction"
    r"|(?:if|where)\s+(?:the\s+(?:person|offender|accused|employer)|it)\s+is\s+a\s+repeat\s+offender))"
    r"(?:\s*,\s*|\s+(?=to\b|with\b|(?:an?\s+)?fine\b|imprisonment\b|jail\b)|$)",
    re.I,
)
_TIER_SPLIT = re.compile(
    r"(?:;\s*(?:(?:and|or)\b[,\s]*)?|[,\s]+(?:and|or)\b[,\s]+)", re.I
)
_TIER_ADDITION = re.compile(
    rf"[,;]?\s+and\s*,?\s*(?=(?:{_CONTINUING_CASE}\s*,?\s*)?"
    r"(?:to\s+)?(?:an?\s+)?(?:further|additional)\s+fine\b)",
    re.I,
)
_LISTED_FINE = re.compile(
    rf"(?:(?P<condition>{_CONTINUING_CASE})\s*,?\s*)?"
    rf"(?:to\s+)?(?P<fine>(?:an?\s+)?(?:further|additional)\s+fine\s+{_BOUND}\s+{_AMOUNT}\s+"
    rf"{_DAY}(?:\s+of\s+continued\s+(?P<activity>[\w’'-]+(?:[^\S\r\n]+[\w’'-]+){{0,3}}?))?"
    r"(?:\s+(?:after|following)\s+conviction)?"
    rf"(?:\s+(?P<continuation>{_CONTINUATION}))?"
    r"(?:,?[^\S\r\n]+until\s+(?P<endpoint>[^,;:.!?()\r\n]+))?)",
    re.I,
)
_WIDER_ENDPOINT = re.compile(
    r"\b(?:and|or|both|either|each|penalties|paragraphs?|subsections?|otherwise)\b",
    re.I,
)
_PENALTY_JOIN = re.compile(
    r"(?:[,;]?\s*(?P<connector>and)\s*,?|(?P<semicolon>;))\s*(?:\((?:b|2|ii)\))?",
    re.I,
)
_RELATION_EVIDENCE = re.compile(r"(?:[,;]\s*)?and(?:\s*,)?|[,;]", re.I)
_ADDED_PENALTY = re.compile(r"(?:an?\s+)?(?:further|additional)\b", re.I)
PENALTY_INTERACTION_UNRESOLVED = (
    "How the general and repeat penalties combine is unresolved."
)


@dataclass(frozen=True, slots=True)
class ContinuingFine:
    wording: Passage
    condition: Passage | None
    fine: Passage

    @property
    def premise(self) -> tuple[Passage, ...]:
        return (self.condition,) if self.condition else ()


@dataclass(frozen=True, slots=True)
class PenaltyList:
    base: Passage
    supplement: ContinuingFine
    conjunction: str


@dataclass(frozen=True, slots=True)
class OffenceTier:
    wording: Passage
    trigger: Passage | None
    sanction: Passage
    supplement: ContinuingFine | None

    @property
    def branches(self) -> tuple[tuple[tuple[Passage, ...], Passage], ...]:
        history = (self.trigger,) if self.trigger else ()
        primary = (history, self.sanction)
        if not self.supplement:
            return (primary,)
        return (
            primary,
            ((*history, *self.supplement.premise), self.supplement.fine),
        )


@dataclass(frozen=True, slots=True)
class PenaltyInteraction:
    gap: Passage
    connector: Passage


@dataclass(frozen=True, slots=True)
class SentencingClause:
    sentence: Passage
    wording: Passage
    bearer: Passage
    restriction: Passage | None
    offence: Passage | None
    conviction: Passage | None
    force: Passage
    consequence: Passage
    mode: Literal["state", "require"]
    sanctions: tuple[Passage, ...]
    choice: SanctionGroupMode | None
    supplement: ContinuingFine | None
    base_limb: Passage | None = None
    tiers: tuple[OffenceTier, ...] = ()
    interaction: PenaltyInteraction | None = None

    @property
    def qualified_bearer(self) -> Passage:
        return self.wording.slice(
            self.bearer.start - self.wording.start,
            (
                self.restriction.start + len(self.restriction.text) - self.wording.start
                if self.restriction
                else self.bearer.start + len(self.bearer.text) - self.wording.start
            ),
        )

    @property
    def premise(self) -> tuple[Passage, ...]:
        bearer = self.qualified_bearer
        if (
            self.conviction is None
            or bearer.start <= self.conviction.start < bearer.start + len(bearer.text)
        ):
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
        return self.consequence.slice(self.sanctions[0].start - self.consequence.start)


def _numbered_penalty_limbs(passage: Passage) -> tuple[Passage, Passage, str] | None:
    first = _PENALTY_LIST.match(passage.text)
    if not first:
        return None
    second = _NEXT_PENALTY.search(passage.text, first.end())
    if not second or second["second"].lower() != _SECOND_LABEL[first["first"].lower()]:
        return None
    return (
        passage.slice(first.end(), second.start()),
        passage.slice(second.end()),
        (second["punctuated"] or second["plain"] or "").lower(),
    )


def _read_penalty_list(passage: Passage) -> PenaltyList | None:
    if not (limbs := _numbered_penalty_limbs(passage)):
        return None
    base, limb, conjunction = limbs
    if connector := _TO.match(base.text):
        base = base.slice(connector.end())
    if (
        not (penalty := _SANCTION.match(base.text))
        or penalty["continuation"]
        or re.match(r"(?:an?\s+)?(?:further|additional)\s+fine\b", base.text, re.I)
    ):
        return None
    supplement = _read_daily_fine(limb)
    return PenaltyList(base, supplement, conjunction) if supplement else None


def _read_daily_fine(limb: Passage) -> ContinuingFine | None:
    fine = _LISTED_FINE.fullmatch(limb.text)
    if not fine or not (fine["condition"] or fine["continuation"] or fine["activity"]):
        return None
    if any(
        _UNSETTLED.search(phrase)
        or _WIDER_ENDPOINT.search(phrase)
        or MODAL_VERB.search(phrase)
        for phrase in (fine["activity"], fine["endpoint"])
        if phrase
    ):
        return None
    parts = Capture(limb, fine)
    gate = next(
        (parts[key] for key in ("condition", "continuation") if fine[key]), None
    )
    return ContinuingFine(limb, gate, parts["fine"])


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


def _offence_limbs(passage: Passage) -> tuple[Passage, Passage] | None:
    if limbs := _numbered_penalty_limbs(passage):
        first, second, _ = limbs
        if _TIER.match(second.text):
            return first, second
        return None
    if passage.text.startswith(","):
        passage = passage.slice(1)
    for join in _TIER_SPLIT.finditer(passage.text):
        second = passage.slice(join.end())
        if _TIER.match(second.text):
            return passage.slice(0, join.start()), second
    return None


def _read_offence_tiers(
    limbs: tuple[Passage, Passage], *, unqualified_base: bool = False
) -> tuple[OffenceTier, ...]:
    tiers = []
    for first, limb in zip((True, False), limbs, strict=True):
        marker = _TIER.match(limb.text)
        if first and unqualified_base:
            if marker:
                return ()
        elif not marker or first != bool(marker["first"] or marker["first_conviction"]):
            return ()
        tail = limb.slice(marker.end()) if marker else limb
        if connector := _CONNECTOR.match(tail.text):
            tail = tail.slice(connector.end())
        supplement = None
        if addition := _TIER_ADDITION.search(tail.text):
            if first and unqualified_base:
                return ()
            supplement = _read_daily_fine(tail.slice(addition.end()))
            if supplement is None:
                return ()
            tail = tail.slice(0, addition.start())
        if not _read_sanctions(tail) or (
            first and unqualified_base and _ADDED_PENALTY.match(tail.text)
        ):
            return ()
        tiers.append(
            OffenceTier(
                limb,
                Capture(limb, marker)["trigger"] if marker else None,
                tail,
                supplement,
            )
        )
    return tuple(tiers)


def _offence_history(
    tail: Passage,
) -> tuple[tuple[OffenceTier, ...], PenaltyInteraction | None] | None:
    limbs = _offence_limbs(tail)
    if not limbs:
        return None
    tiers = _read_offence_tiers(limbs)
    interaction = None
    if not tiers:
        first, repeat = limbs
        gap = tail.slice(
            first.start + len(first.text) - tail.start, repeat.start - tail.start
        )
        if (join := _PENALTY_JOIN.fullmatch(gap.text)) and (
            tiers := _read_offence_tiers(limbs, unqualified_base=True)
        ):
            if not _ADDED_PENALTY.match(tiers[-1].sanction.text):
                connector = Capture(gap, join)[
                    "connector" if join["connector"] else "semicolon"
                ]
                interaction = PenaltyInteraction(gap, connector)
    return tiers, interaction


def _sentencing_clause(wording: Passage) -> SentencingClause | None:
    body = wording.slice(0, -1) if wording.text.endswith(".") else wording
    supplement = None
    base = body
    head_start = _SENTENCE.search(body.text)
    history = _offence_history(body.slice(head_start.end())) if head_start else None
    tiers, interaction = history or ((), None)
    if history and not tiers:
        return None
    if not tiers and (suffix := _SUPPLEMENT.search(body.text)):
        parts = Capture(body, suffix)
        fine = parts["fine"]
        if not (daily := _SANCTION.fullmatch(fine.text)) or not daily["continuation"]:
            return None
        condition = (
            parts["condition"]
            if suffix["condition"]
            else Capture(fine, daily)["continuation"]
        )
        supplement = ContinuingFine(parts["wording"], condition, fine)
        base = body.slice(0, suffix.start())
    matches = list(_SENTENCE.finditer(base.text))
    if len(matches) != 1:
        return None
    (head,) = matches
    if supplement and not head["liability"]:
        return None
    prefix = base.slice(0, head.start())
    # The fronted event and the class before the force are separate roles.
    event = None
    person = prefix
    if front := _FRONTED.fullmatch(prefix.text):
        event = Capture(prefix, front)["event"]
        person = Capture(prefix, front)["person"]
    offence = None
    if declaration := _OFFENCE_DECLARATION.search(person.text):
        if event:
            return None
        offence = person.slice(0, declaration.end("predicate"))
        person = person.slice(0, declaration.start("predicate"))
    if _UNSETTLED.search(person.text) or MODAL_VERB.search(person.text):
        return None
    boundary = _RESTRICTED.search(person.text)
    if offence is not None and not boundary:
        boundary = _REDUCED_RESTRICTION.search(person.text)
    bearer = person.slice(0, boundary.start()) if boundary else person
    restriction = person.slice(boundary.end()) if boundary else None
    if not _PERSON.fullmatch(bearer.text) or _NEGATED_BEARER.search(bearer.text):
        return None
    if offence is not None:
        if restriction is None:
            return None
        if _LISTED_CLASS.search(person.text) and not (
            interaction
            and _LISTED_ACTOR.match(restriction.text)
            and person.text.endswith(",")
        ):
            return None
    force = Capture(base, head)["force"]
    if explicit := re.search(_CONVICTION, force.text, re.I):
        if event:
            return None
        event = force.slice(*explicit.span())
    if event is None and restriction and _CONVICTED.match(restriction.text):
        event = restriction
    if event is None and not (
        tiers
        and all(
            tier.trigger and re.match(r"on\b", tier.trigger.text, re.I)
            for tier in tiers
        )
    ):
        return None
    if tiers:
        return SentencingClause(
            wording,
            body,
            bearer,
            restriction,
            offence,
            event,
            force,
            body.slice(head.start()),
            "state" if head["liability"] else "require",
            (),
            None,
            None,
            tiers=tiers,
            interaction=interaction,
        )
    sanctions = base.slice(head.end())
    listed = _read_penalty_list(sanctions)
    if listed:
        if supplement or not head["liability"] or listed.conjunction != "and":
            return None
        sanctions, supplement = listed.base, listed.supplement
    choice = _read_sanctions(sanctions)
    if choice is None:
        return None
    consequence_end = sanctions.start + len(sanctions.text) - base.start
    return SentencingClause(
        wording,
        body,
        bearer,
        restriction,
        offence,
        event,
        force,
        base.slice(head.start(), consequence_end),
        "state" if head["liability"] else "require",
        *choice,
        supplement,
        sanctions if listed else None,
    )


def _sentencing_regions(source: Source) -> tuple[Passage, ...]:
    if len(source.text) > MAX_RULE_CHARACTERS:
        return ()
    regions = sentence_regions(source.text)
    if not regions:
        body = record_body(source.text)
        if re.search(r"[.!?](?=\s|$)", body.text):
            return ()
        return (body,)
    return regions


def sentencing_clauses(source: Source) -> tuple[SentencingClause, ...]:
    """Read independent sentencing statements with no unaccounted sentence."""
    clauses = []
    for region in _sentencing_regions(source):
        if not (clause := _sentencing_clause(region)):
            return ()
        clauses.append(clause)
    return tuple(clauses)


def sanction_liability_lead(text: str) -> bool:
    matched = re.match(rf"{_LIABILITY}(?:\s+|(?=[:—–]))", text, re.I)
    if matched and matched.end() == len(text):
        return True
    if not matched:
        matched = re.match(rf"{_LIABILITY_PREDICATE}\s*(?=[:—–])", text, re.I)
    if not matched or not (list_head := _PENALTY_LIST.match(text, matched.end())):
        return False
    return (
        list_head.end() == len(text) or _TO.fullmatch(text, list_head.end()) is not None
    )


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


def _matches_premise(
    rule: Conditional,
    premise: tuple[Passage, ...],
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> bool:
    guard = nodes[rule.condition.to]
    if isinstance(guard, Atom):
        backed = _covers_only(ranges, guard.anchors, premise, premise)
    elif isinstance(guard, All):
        if not _covers_only(ranges, guard.anchors, premise, premise):
            return False
        terms = premise
        for link in guard.members:
            node = nodes[link.to]
            last = max(span.end for span in link.anchors)
            size = sum(ranges.span(term).end <= last for term in terms)
            part, terms = terms[:size], terms[size:]
            if (
                not part
                or not isinstance(node, Atom)
                or not (
                    _covers_only(ranges, node.anchors, part, part)
                    and _covers_only(ranges, link.anchors, part, part)
                )
            ):
                return False
        backed = not terms
    else:
        return False
    return backed and _covers_only(ranges, rule.condition.anchors, premise, premise)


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
    effect = nodes[root.then.to]
    quoted_whole = (
        clause.supplement is None
        and isinstance(effect, Effect)
        and effect.mode == clause.mode
        and _covers_only(ranges, effect.anchors, (clause.wording,), (clause.sentence,))
    )
    premise = clause.premise
    # A complete quoted consequence can carry the bearer. The actual
    # conviction, rather than this bearer's conduct, must still govern it.
    if (
        quoted_whole
        and clause.conviction
        and _covers_only(
            ranges, root.condition.anchors, (clause.conviction,), (clause.conviction,)
        )
    ):
        premise = (clause.conviction,)
    if not _matches_premise(root, premise, nodes, ranges):
        return False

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
    conviction = clause.conviction
    embedded = conviction is not None and contains(
        ranges.span(clause.force), ranges.span(conviction)
    )
    if clause.supplement:
        # The preposition connects the complete predicate to the sanction list.
        sanctions = clause.consequence.slice(
            clause.sanctions[0].start - clause.consequence.start
        )
        required = (*_sentencing_predicate(clause), sanctions)
    elif embedded and conviction:
        start = conviction.start - clause.consequence.start
        required = (
            clause.consequence.slice(0, start),
            clause.consequence.slice(start + len(conviction.text)),
        )
    allowed = (
        clause.consequence
        if clause.supplement
        else clause.sentence.slice(clause.consequence.start - clause.sentence.start),
    )
    return (
        quoted_whole
        or _covers_only(
            ranges, _sanction_evidence(effect, clause, ranges), required, allowed
        )
    ) and _covers_only(ranges, root.then.anchors, required, allowed)


def _sanction_evidence(
    effect: Effect, clause: SentencingClause, ranges: SourceRanges
) -> tuple[Anchor, ...]:
    # For a split sanction, the full bearer may also be quoted on the effect.
    if clause.supplement is None:
        return effect.anchors
    bearer = ranges.span(clause.qualified_bearer)
    return tuple(anchor for anchor in effect.anchors if anchor != bearer)


def _matches_supplement(
    root: Node, clause: SentencingClause, nodes: dict[str, Node], ranges: SourceRanges
) -> bool:
    supplement = clause.supplement
    if (
        not supplement
        or not isinstance(root, Conditional)
        or root.otherwise is not None
    ):
        return False
    if not all(
        contains(ranges.span(clause.sentence), anchor) for anchor in root.anchors
    ):
        return False
    effect = nodes[root.then.to]
    required = (supplement.fine,)
    allowed = (
        clause.force,
        clause.sentence.slice(supplement.wording.start - clause.sentence.start),
    )
    return (
        isinstance(effect, Effect)
        and effect.mode == clause.mode
        and _matches_premise(
            root, (*clause.premise, *supplement.premise), nodes, ranges
        )
        and _covers_only(
            ranges, _sanction_evidence(effect, clause, ranges), required, allowed
        )
        and _covers_only(ranges, root.then.anchors, required, allowed)
    )


def _sentencing_predicate(clause: SentencingClause) -> tuple[Passage, ...]:
    force = clause.force
    if connector := re.search(r"\s+(?:to|with)$", force.text, re.I):
        force = force.slice(0, connector.start())
    conviction = clause.conviction
    if conviction and force.start <= conviction.start < force.start + len(force.text):
        start = conviction.start - force.start
        return tuple(
            part
            for part in (
                force.slice(0, start),
                force.slice(start + len(conviction.text)),
            )
            if part.text
        )
    return (force,)


def _matches_tier_branch(
    root: Node,
    clause: SentencingClause,
    premise: tuple[Passage, ...],
    sanction: Passage,
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> bool:
    if not isinstance(root, Conditional) or root.otherwise is not None:
        return False
    if not all(contains(ranges.span(clause.sentence), a) for a in root.anchors):
        return False
    if clause.interaction and any(
        overlaps(ranges.span(clause.interaction.gap), a) for a in root.anchors
    ):
        return False
    effect = nodes[root.then.to]
    if not isinstance(effect, Effect) or effect.mode != clause.mode:
        return False
    # Allow a split quotation of force and sanction, and a full bearer repeated on the effect.
    bearer = ranges.span(clause.qualified_bearer)
    evidence = tuple(anchor for anchor in effect.anchors if anchor != bearer)
    before = sanction.start - clause.wording.start
    connector = re.search(r"\b(?:to|with)\s+$", clause.wording.text[:before], re.I)
    full_sanction = (
        clause.wording.slice(connector.start(), before + len(sanction.text))
        if connector
        else sanction
    )
    allowed = (clause.force, full_sanction)
    return (
        _matches_premise(root, premise, nodes, ranges)
        and _covers_only(
            ranges, evidence, (*_sentencing_predicate(clause), sanction), allowed
        )
        and _covers_only(ranges, root.then.anchors, (sanction,), allowed)
    )


def _interaction_issue(
    roots: list[Node], interaction: PenaltyInteraction, ranges: SourceRanges
) -> Issue | None:
    issues = [root for root in roots if isinstance(root, Issue)]
    if (
        len(issues) != 1
        or issues[0].status != "ambiguous"
        or len(issues[0].anchors) != 1
    ):
        return None
    (anchor,) = issues[0].anchors
    if contains(ranges.span(interaction.gap), anchor) and _RELATION_EVIDENCE.fullmatch(
        ranges.raw[anchor.start : anchor.end].decode()
    ):
        return issues[0]
    return None


def _matches_roots(
    roots: list[Node],
    clause: SentencingClause,
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> bool:
    if len(roots) == 1:
        (root,) = roots
        return (
            (clause.offence is None and clause.supplement is None and not clause.tiers)
            or isinstance(root, (Issue, Effect))
        ) and _matches_rule(root, clause, nodes, ranges)
    if offence := clause.offence:
        allowed_offence = (offence,)
        if (
            clause.interaction
            and record_body(ranges.source.text).start == offence.start
        ):
            # A numbered provision can quote its opening marker with the offence.
            allowed_offence = (
                Passage(0, ranges.source.text[: offence.start + len(offence.text)]),
            )
        declarations = [
            node
            for node in roots
            if isinstance(node, Effect)
            and node.mode == "state"
            and _covers_only(ranges, node.anchors, (offence,), allowed_offence)
        ]
        if len(declarations) != 1:
            return False
        roots = [root for root in roots if root.id != declarations[0].id]
    if clause.tiers:
        if clause.interaction:
            if not (note := _interaction_issue(roots, clause.interaction, ranges)):
                return False
            roots = [root for root in roots if root.id != note.id]
        branches = tuple(branch for tier in clause.tiers for branch in tier.branches)
        return len(roots) == len(branches) and all(
            sum(
                _matches_tier_branch(
                    root, clause, (*clause.premise, *local), sanction, nodes, ranges
                )
                for root in roots
            )
            == 1
            for local, sanction in branches
        )
    if clause.supplement:
        supplemental = [
            root for root in roots if _matches_supplement(root, clause, nodes, ranges)
        ]
        if len(supplemental) != 1:
            return False
        roots = [root for root in roots if root.id != supplemental[0].id]
    return (
        len(roots) == 1
        and isinstance(roots[0], Conditional)
        and _matches_rule(roots[0], clause, nodes, ranges)
    )


def penalty_interaction_notes(
    artifact: Artifact | EnrichedArtifact, source: Source
) -> dict[str, tuple[str, ...]]:
    clauses = [clause for clause in sentencing_clauses(source) if clause.interaction]
    if not clauses:
        return {}
    ranges = SourceRanges(source)
    nodes = {node.id: node for node in artifact.nodes}
    notes = {}
    for clause in clauses:
        extent = ranges.span(clause.sentence)
        roots = [
            nodes[key]
            for key in artifact.roots
            if any(overlaps(extent, a) for a in nodes[key].anchors)
        ]
        assert clause.interaction is not None
        if (
            note := _interaction_issue(roots, clause.interaction, ranges)
        ) and _matches_roots(roots, clause, nodes, ranges):
            notes[note.id] = tuple(
                root.then.to for root in roots if isinstance(root, Conditional)
            )
    return notes


def _tier_scope_message(
    clause: SentencingClause,
    roots: list[Node],
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> str:
    if clause.interaction and not _interaction_issue(roots, clause.interaction, ranges):
        note = ranges.span(clause.interaction.connector)
        return f"{PENALTY_INTERACTION_UNRESOLVED} Cite the connector at bytes [{note.start}, {note.end}) as ambiguous, or quote or withhold the clause as a whole."
    conviction = (clause.conviction,) if clause.conviction else ()
    # Use the same source-derived evidence repairs for diagnosis, even when the pair failed as a whole.
    candidates = []
    for root in roots:
        changes = (
            _interaction_evidence(root, clause, nodes, ranges)
            if clause.interaction and isinstance(root, Conditional)
            else {}
        )
        candidates.append(
            (changes.get(root.id, root), nodes | changes if changes else nodes)
        )
    for tier in clause.tiers:
        for local, sanction in tier.branches:
            matched = sum(
                _matches_tier_branch(
                    root, clause, (*clause.premise, *local), sanction, proof, ranges
                )
                or _matches_tier_branch(
                    root, clause, (*conviction, *local), sanction, proof, ranges
                )
                for root, proof in candidates
            )
            if matched == 1:
                continue
            extent = ranges.span(sanction)
            conditions = (
                " and ".join(f"‘{part.text}’" for part in local)
                if local
                else "the shared conviction condition"
            )
            return (
                f"The penalty at bytes [{extent.start}, {extent.end}) belongs under {conditions}. "
                "Keep that condition and the complete penalty on the same branch."
            )
    return "Show each written offence declaration and offence-history penalty once, with its bearer and owning condition."


def _interaction_evidence(
    rule: Conditional,
    clause: SentencingClause,
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> dict[str, Node]:
    """Supply evidence of inherited scope without introducing a new guard or penalty."""
    updates: dict[str, Node] = {}
    effect = nodes[rule.then.to]
    force = ranges.span(clause.force)
    if isinstance(effect, Effect) and all(
        a.source_id == force.source_id and force.end <= a.start for a in effect.anchors
    ):
        updates[effect.id] = effect.model_copy(
            update={"anchors": (force, *effect.anchors)}
        )
    guard = nodes[rule.condition.to]
    if isinstance(guard, All):
        anchors = tuple(a for member in guard.members for a in member.anchors)
        if anchors != guard.anchors and set(
            (*guard.anchors, *rule.condition.anchors)
        ) <= set(anchors):
            updates[guard.id] = guard.model_copy(update={"anchors": anchors})
            updates[rule.id] = rule.model_copy(
                update={
                    "condition": rule.condition.model_copy(update={"anchors": anchors})
                }
            )
    return updates


def bind_sentencing_bearers(artifact: Artifact, source: Source) -> Artifact:
    """Restore a shared bearer only after the quoted events identify both scopes."""
    clauses = tuple(
        clause
        for clause in sentencing_clauses(source)
        if clause.offence or clause.supplement or clause.tiers
    )
    if not clauses:
        return artifact
    ranges = SourceRanges(source)
    nodes = {node.id: node for node in artifact.nodes}
    changed = False
    for clause in clauses:
        extent = ranges.span(clause.sentence)
        roots = [
            nodes[key]
            for key in artifact.roots
            if any(overlaps(extent, anchor) for anchor in nodes[key].anchors)
        ]
        pending: dict[str, Node] = {}
        conviction = (clause.conviction,) if clause.conviction else ()
        local_premises: list[tuple[Passage, ...]] = [()]
        if clause.supplement:
            local_premises.append(clause.supplement.premise)
        if clause.tiers:
            local_premises = [
                local for tier in clause.tiers for local, _ in tier.branches
            ]
        for rule in roots:
            if not isinstance(rule, Conditional):
                continue
            additions = (
                _interaction_evidence(rule, clause, nodes, ranges)
                if clause.interaction
                else {}
            )
            pending.update(additions)
            evidence_nodes = nodes | additions if additions else nodes
            adjusted = evidence_nodes[rule.id]
            assert isinstance(adjusted, Conditional)
            rule = adjusted
            guard = evidence_nodes[rule.condition.to]
            if (
                not isinstance(guard, (Atom, All))
                or guard.anchors != rule.condition.anchors
            ):
                continue
            local = next(
                (
                    group
                    for group in local_premises
                    if _matches_premise(
                        rule, (*conviction, *group), evidence_nodes, ranges
                    )
                    or (
                        clause.interaction
                        and clause.conviction
                        and re.fullmatch(_CONVICTION, clause.conviction.text, re.I)
                        and group
                        and re.search(r"\bconviction$", group[0].text, re.I)
                        and _matches_premise(rule, group, evidence_nodes, ranges)
                    )
                ),
                None,
            )
            if local is None:
                continue
            anchors = tuple(ranges.span(part) for part in (*clause.premise, *local))
            if anchors == guard.anchors:
                continue
            if isinstance(guard, All):
                common, *remaining = guard.members
                common_atom = evidence_nodes[common.to]
                if not isinstance(common_atom, Atom):
                    continue
                latest = max(anchor.end for anchor in common.anchors)
                common_anchors = {ranges.span(part) for part in clause.premise}
                class_anchors = tuple(
                    anchor
                    for anchor in anchors
                    if anchor in common_anchors or anchor.end <= latest
                )
                pending[common_atom.id] = common_atom.model_copy(
                    update={"anchors": class_anchors}
                )
                pending[guard.id] = guard.model_copy(
                    update={
                        "anchors": anchors,
                        "members": (
                            common.model_copy(update={"anchors": class_anchors}),
                            *remaining,
                        ),
                    }
                )
            else:
                pending[guard.id] = guard.model_copy(update={"anchors": anchors})
            pending[rule.id] = rule.model_copy(
                update={
                    "condition": rule.condition.model_copy(update={"anchors": anchors})
                }
            )
        note = (
            _interaction_issue(roots, clause.interaction, ranges)
            if clause.interaction
            else None
        )
        if not pending and not note:
            continue
        proposed = nodes | pending
        if _matches_roots(
            [proposed[node.id] for node in roots], clause, proposed, ranges
        ):
            if note and clause.interaction:
                proposed[note.id] = note.model_copy(
                    update={
                        "anchors": (ranges.span(clause.interaction.connector),),
                        "reason": PENALTY_INTERACTION_UNRESOLVED,
                    }
                )
            nodes = proposed
            changed = True
    return (
        artifact.model_copy(update={"nodes": tuple(nodes.values())})
        if changed
        else artifact
    )


def _local_penalties(body: Passage) -> PenaltyList | None:
    suffix = _SUPPLEMENT.search(body.text)
    base = body.slice(0, suffix.start()) if suffix else body
    matches = list(_SENTENCE.finditer(base.text))
    if len(matches) != 1 or not matches[0]["liability"]:
        return None
    base_words = base.slice(matches[0].end())
    if suffix is None:
        return _read_penalty_list(base_words)
    if not suffix["condition"] or _read_sanctions(base_words) is None:
        return None
    parts = Capture(body, suffix)
    fine_words = parts["fine"]
    fine = _SANCTION.match(fine_words.text)
    if (
        not fine
        or not fine["continuation"]
        or not re.match(r"(?:$|[,;]\s+)", fine_words.text[fine.end() :])
    ):
        return None
    daily = fine_words.slice(0, fine.end())
    return PenaltyList(
        base_words, ContinuingFine(parts["wording"], parts["condition"], daily), "and"
    )


def _check_local_continuing_scope(
    source: Source,
    nodes: dict[str, Node],
    roots: tuple[Node, ...],
    excluded: tuple[Anchor, ...],
) -> None:
    """Require an explicit local gate even when the surrounding clause is unfamiliar."""
    ranges: SourceRanges | None = None
    for region in _sentencing_regions(source):
        body = region.slice(0, -1) if region.text.endswith(".") else region
        if not (penalties := _local_penalties(body)):
            continue
        if ranges is None:
            ranges = SourceRanges(source)
        local = penalties.supplement.condition
        condition = ranges.span(local) if local else None
        rate = ranges.span(penalties.supplement.fine)
        scope = ranges.span(body)
        if any(overlaps(scope, part) for part in excluded):
            continue
        if any(
            (
                isinstance(root, Issue)
                and (condition is None or ranges.covers(root.anchors, condition))
                and ranges.covers(root.anchors, rate)
            )
            or (
                isinstance(root, Effect)
                and root.mode == "state"
                and ranges.covers(root.anchors, scope)
            )
            for root in roots
        ):
            continue
        base_span = ranges.span(penalties.base)
        valid = 0
        shared = False
        for rule in roots:
            if not isinstance(rule, Conditional) or (
                condition is not None and condition not in rule.condition.anchors
            ):
                continue
            effect = nodes[rule.then.to]
            covers_base = any(
                overlaps(anchor, base_span)
                for anchor in (*rule.then.anchors, *effect.anchors)
            )
            if covers_base and condition is not None:
                shared = True
            guard = nodes[rule.condition.to]
            tests = guard.members if isinstance(guard, All) else (rule.condition,)
            if (
                rule.otherwise is None
                and not covers_base
                and isinstance(effect, Effect)
                and effect.mode == "state"
                and ranges.covers(effect.anchors, rate)
                and ranges.covers(rule.then.anchors, rate)
                and (
                    condition is None
                    or any(
                        isinstance(atom := nodes[test.to], Atom)
                        and condition in atom.anchors
                        and condition in test.anchors
                        for test in tests
                    )
                )
            ):
                valid += 1
        if penalties.conjunction != "and":
            raise CompilerError(
                Diagnostic(
                    "EVIDENCE_SCOPE",
                    f"The penalty limbs at bytes [{base_span.start}, {rate.end}) do not establish "
                    "a cumulative further fine. Keep the written relationship or withhold the list.",
                    source_id=source.id,
                )
            )
        if valid != 1 or shared:
            message = (
                f"The further fine must retain its complete charging period at bytes [{rate.start}, {rate.end}). "
                "Keep that period on the further fine or withhold the affected sanction."
            )
            if condition is not None:
                message = (
                    f"The continuing-offence condition at bytes [{condition.start}, {condition.end}) "
                    f"governs only the further daily fine at bytes [{rate.start}, {rate.end}). "
                    "Show that relationship or withhold the affected sanction."
                )
            raise CompilerError(
                Diagnostic(
                    "EVIDENCE_SCOPE",
                    message,
                    source_id=source.id,
                )
            )


def unresolved_offence_tiers(
    source: Source,
) -> tuple[tuple[Passage, Literal["state", "require"]], ...]:
    unresolved: list[tuple[Passage, Literal["state", "require"]]] = []
    for region in _sentencing_regions(source):
        body = region.slice(0, -1) if region.text.endswith(".") else region
        head = _SENTENCE.search(body.text)
        if (
            head
            and _offence_limbs(body.slice(head.end()))
            and _sentencing_clause(region) is None
        ):
            unresolved.append((body, "state" if head["liability"] else "require"))
    return tuple(unresolved)


def _check_unresolved_tiers(
    source: Source, roots: tuple[Node, ...], excluded: tuple[Anchor, ...]
) -> None:
    pending = unresolved_offence_tiers(source)
    if not pending:
        return
    ranges = SourceRanges(source)
    for body, mode in pending:
        extent = ranges.span(body)
        if any(overlaps(extent, excluded_span) for excluded_span in excluded):
            continue
        overlapping = tuple(
            root for root in roots if any(overlaps(extent, a) for a in root.anchors)
        )
        if (
            len(overlapping) == 1
            and (
                isinstance(overlapping[0], Issue)
                or isinstance(overlapping[0], Effect)
                and overlapping[0].mode == mode
            )
            and ranges.covers(overlapping[0].anchors, extent)
        ):
            continue
        raise CompilerError(
            Diagnostic(
                "EVIDENCE_SCOPE",
                f"Keep the written relationship between the conviction and each offence-history penalty at bytes "
                f"[{extent.start}, {extent.end}). The relationship between the penalties is unresolved. "
                "Quote the whole clause or withhold the affected penalties.",
                source_id=source.id,
            )
        )


def check_sentencing_scope(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> tuple[tuple[SentencingClause, ...], frozenset[str]]:
    clauses = sentencing_clauses(source)
    nodes = {node.id: node for node in artifact.nodes}
    roots = tuple(nodes[key] for key in artifact.roots)
    if not clauses:
        _check_unresolved_tiers(source, roots, excluded)
        _check_local_continuing_scope(source, nodes, roots, excluded)
        return (), frozenset()
    ranges = SourceRanges(source)
    verified = []
    verified_groups: set[str] = set()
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
        if not _matches_roots(overlapping, clause, nodes, ranges):
            root = overlapping[0] if len(overlapping) == 1 else None
            conviction = ranges.span(clause.conviction) if clause.conviction else None
            message = (
                f"The sentencing clause at bytes [{extent.start}, {extent.end}) needs its written bearer, "
                "conviction condition, and complete sanction and limits with their stated force and relationship."
            )
            rule = next(
                (item for item in overlapping if isinstance(item, Conditional)), None
            )
            if clause.tiers:
                message = _tier_scope_message(clause, overlapping, nodes, ranges)
            elif (
                rule
                and conviction
                and not ranges.covers(rule.condition.anchors, conviction)
            ):
                message = f"The sentencing condition must cite the written conviction trigger at bytes [{conviction.start}, {conviction.end})."
            elif supplement := clause.supplement:
                fine = ranges.span(supplement.fine)
                message = f"The further fine must retain its complete daily wording at bytes [{fine.start}, {fine.end})."
                if supplement.condition:
                    condition = ranges.span(supplement.condition)
                    message = (
                        "Keep the base sanction under its common condition. The continuing-offence "
                        f"condition at bytes [{condition.start}, {condition.end}) governs the further fine alone. "
                        + message
                    )
            raise CompilerError(
                Diagnostic(
                    "EVIDENCE_ASSERTION"
                    if isinstance(root, Effect) and root.mode != clause.mode
                    else "EVIDENCE_SCOPE",
                    message,
                    source_id=source.id,
                    node_id=root.id if root else None,
                )
            )
        verified.append(clause)
        verified_groups.update(
            root.condition.to
            for root in overlapping
            if isinstance(root, Conditional)
            and isinstance(nodes[root.condition.to], All)
        )
    return tuple(verified), frozenset(verified_groups)
