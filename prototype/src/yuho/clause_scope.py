"""Bounded source scopes shared by recognition and proposal grounding."""

import re
from dataclasses import dataclass
from itertools import pairwise

from . import coordinated
from .alternative_triggers import (
    JudgmentClause,
    TrailingAlternatives,
    UnresolvedTrailingChoice,
    match_judgment,
    match_mixed_trailing_tests,
    match_qualified_alternatives,
    match_trailing_alternatives,
)
from .ast import (
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
    Effect,
    EnrichedArtifact,
    ExceptionModifier,
    Issue,
    Node,
    Qualified,
    containment,
)
from .diagnostics import CompilerError, Diagnostic
from .layout import (
    MAX_RULE_CHARACTERS,
    MAX_SCOPE_BLOCKS,
    NUMBERED_SUBSECTION,
    SECTION_HEADING,
)
from .modal import EffectMode, complete_clause_fragment, effect_mode
from .operative_scope import LimitedPower, SplitDuties, limited_power, split_duties
from .partial_duties import AFTER_SENTENCE, PartialDuties, match_partial_duties
from .rule_passage import Capture, Passage
from .source import Anchor, Source

_SUBJECT = r"(?:the|an?|any|every|each)(?:\s+[\w’'‑-]+){1,5}?"
_MODAL = r"(?:must|shall)\s+not|must|shall|may"
_CONSEQUENCE = rf"(?P<subject>{_SUBJECT})\s+(?P<modal>{_MODAL})\s+(?P<body>[^.,:;!?]+)"
_BASIS = re.compile(
    rf"(?P<subject>{_SUBJECT})\s+(?P<modal>{_MODAL})\s+"
    r"(?P<body>(?:be\s+(?:based|founded)\s+(?:on|upon)|be\s+supported\s+by|"
    r"rely\s+(?:on|upon))\s+(?P<basis>[^.,:;!?]+))\.",
    re.I,
)
_COORDINATION = re.compile(r"\s+(?:and|or)\s+", re.I)
_BASIS_MEMBER = re.compile(
    r"(?:(?:the|an?|any|each)\s+\w|"
    r"(?:(?:duly|properly|previously|lawfully|personally)\s+)?"
    r"(?:[a-z]{2,}(?:ed|en)|sworn|made|sent|read|given|held)\b)",
    re.I,
)
_ADDITIONAL_CLAUSE = re.compile(r"\b(?:is|are|was|were|has|have)\b", re.I)
_OTHER_SCOPE = re.compile(
    r"\b(?:if|unless|except|only|where|whenever|provided|but|subject\s+to|"
    r"otherwise|despite|notwithstanding|must|shall|may)\b",
    re.I,
)
# Bare coordinated verb heads can share a single following object. An earlier
# alternative with its own object or condition stays outside this grammar.
_ACTION = (
    r"[a-z]{2,}s(?:\s+to(?:\s+[a-z]+){1,4}\s+(?:to|with|for|of)|\s+(?:to|with|for))?"
)
_ALTERNATIVES = rf"(?P<actions>{_ACTION}(?:\s*,\s*(?:or\s+)?{_ACTION}){{0,6}}\s*,?\s+or\s+{_ACTION})"
_ACTION_TOKEN = re.compile(_ACTION, re.I)
_SHARED = (
    r"(?P<object>(?:the|an?|any|every|each)\s+[^.;:!?]+?),\s*"
    r"(?P<qualifier>(?:in\s+the\s+(?:discharge|performance|exercise|course)\s+of|"
    r"in\s+(?:either|each|every)\s+case|during|while|without)\s+[^.;:!?]+?)"
)
_RELATIVE_OFFENCE = re.compile(
    rf"(?P<actor>{_SUBJECT})\s+who\s+{_ALTERNATIVES}\s+{_SHARED}\s*,?\s+"
    r"(?P<consequence>(?:(?:is|shall\s+be)\s+guilty\s+of|commits)\s+an?\s+offence)\.",
    re.I,
)
_CONDITIONAL_ALTERNATIVES = re.compile(
    rf"if\s+(?P<actor>{_SUBJECT})\s+{_ALTERNATIVES}\s+{_SHARED}\s*,\s*"
    rf"(?P<consequence>{_CONSEQUENCE})\.",
    re.I,
)
_SENTENCE = re.compile(
    rf"(?:(?:\s|\ufeff)*{SECTION_HEADING.pattern})?[^.!?]+\.(?=\s|$)"
)
_NUMBERED_CONTINUATION = re.compile(r"[—–]\s*(?=\(\d+[A-Z]?\))")
_LETTERED = re.compile(r"^([ \t]+)\(([a-z])\)[^\S\r\n]+", re.M)
_PARAGRAPH_CONDITION = re.compile(
    r"(?P<action>[^,;:.!?]+?)\s+(?P<condition>(?:if|when|where)\s+[^,;:.!?]+)",
    re.I,
)
_CONDITION_CUE = re.compile(r"(?:if|when|where)\s+", re.I)
_PARAGRAPH_CHOICE = re.compile(r";\s*(?P<join>and|or)?\Z", re.I)


@dataclass(frozen=True, slots=True)
class BasisClause:
    wording: Passage
    mode: EffectMode


@dataclass(frozen=True, slots=True)
class SharedAlternatives:
    wording: Passage
    actor: Passage
    actions: tuple[Passage, ...]
    object: Passage
    qualifier: Passage
    consequence: Passage
    mode: EffectMode
    relative: bool

    @property
    def guard(self) -> Passage:
        return self.wording.slice(
            0, self.qualifier.start - self.wording.start + len(self.qualifier.text)
        )


@dataclass(frozen=True, slots=True)
class LetteredScope:
    wording: Passage
    power: Passage
    mode: EffectMode
    actions: tuple[tuple[Passage, tuple[Passage, ...]], ...]
    choice: Passage


@dataclass(frozen=True, slots=True)
class CheckedClauseScope:
    isolated: tuple[tuple[int, int], ...] = ()
    verified_if: frozenset[int] = frozenset()
    verified_groups: frozenset[str] = frozenset()


type ClauseScope = (
    BasisClause
    | JudgmentClause
    | SharedAlternatives
    | LetteredScope
    | TrailingAlternatives
    | UnresolvedTrailingChoice
    | LimitedPower
    | SplitDuties
    | PartialDuties
)


def _lettered_scope(passage: Passage) -> LetteredScope | None:
    if "\n" not in passage.text:
        return None
    marks = list(_LETTERED.finditer(passage.text))
    if not 2 <= len(marks) <= MAX_SCOPE_BLOCKS:
        return None
    indent = marks[0][1]
    if any(
        mark[1] != indent or mark[2] != chr(ord("a") + i)
        for i, mark in enumerate(marks)
    ):
        return None
    opening = passage.slice(0, marks[0].start())
    try:
        lead = coordinated.lead_match(opening)
    except coordinated.UnsupportedBranch:
        return None
    if (
        not lead
        or lead["modal"].casefold() != "may"
        or lead["predicate"]
        or lead["before"]
        or lead["after"]
        or coordinated.restriction_span(lead)
    ):
        return None
    items = [
        passage.slice(mark.end(), marks[i + 1].start() if i + 1 < len(marks) else None)
        for i, mark in enumerate(marks)
    ]
    closing = coordinated.CLOSING_CONDITION.fullmatch(items[-1].text)
    shared: tuple[Passage, ...] = ()
    if closing:
        qualifier = Capture(items[-1], closing)["condition"]
        dedent = closing["indent"]
        if (
            len(dedent) >= len(indent)
            or not indent.startswith(dedent)
            or not _CONDITION_CUE.match(qualifier.text)
            or not coordinated.valid_condition(qualifier.text)
        ):
            return None
        shared = (qualifier,)
        items[-1] = Capture(items[-1], closing)["body"]
    elif not items[-1].text.endswith("."):
        return None
    else:
        items[-1] = items[-1].slice(0, -1)
    choice = None
    for i, item in enumerate(items[:-1]):
        end = _PARAGRAPH_CHOICE.search(item.text)
        if not end:
            return None
        if i == len(items) - 2:
            if not end["join"] or end["join"].casefold() != "or":
                return None
            choice = item.slice(*end.span("join"))
        elif end["join"]:
            return None
        items[i] = item.slice(0, end.start())
    assert choice is not None
    actions: list[tuple[Passage, tuple[Passage, ...]]] = []
    for item in items:
        local = _PARAGRAPH_CONDITION.fullmatch(item.text)
        scopes = shared
        action = item
        if local:
            parts = Capture(item, local)
            action, condition = parts["action"], parts["condition"]
            if not coordinated.valid_condition(
                condition.text
            ) or coordinated.has_separate_action(action.text):
                return None
            # An interrogative object can look like a trailing condition.
            if re.match(
                r"(?:determine|decide|verify|check|ask|consider|establish|ascertain)\b",
                action.text,
                re.I,
            ):
                return None
            if (
                item is items[-1]
                and not shared
                and not any(guards for _, guards in actions)
            ):
                return None
            scopes = (*shared, condition)
        if not coordinated.valid_action(action.text):
            return None
        actions.append((action, scopes))
    if not any(scopes for _, scopes in actions):
        return None
    return LetteredScope(
        passage, Capture(opening, lead)["power"], "permit", tuple(actions), choice
    )


def bounded_scope(passage: Passage) -> ClauseScope | None:
    """Find only the bounded forms whose owning text can be checked locally."""
    passage = passage.slice(0)
    if passage.text.startswith("\ufeff"):
        passage = passage.slice(1)
    if lead := SECTION_HEADING.match(passage.text) or _NUMBERED_CONTINUATION.match(
        passage.text
    ):
        passage = passage.slice(lead.end())
    if subsection := NUMBERED_SUBSECTION.match(passage.text):
        passage = passage.slice(subsection.end())
    if len(passage.text) > MAX_RULE_CHARACTERS:
        return None
    if match := _BASIS.fullmatch(passage.text):
        body = match["body"]
        mode = effect_mode(match["subject"], match["modal"], body)
        _, *members = _COORDINATION.split(match["basis"])
        if (
            mode is not None
            and members
            and all(
                _BASIS_MEMBER.match(member) and not _ADDITIONAL_CLAUSE.search(member)
                for member in members
            )
            and not _OTHER_SCOPE.search(body)
            and complete_clause_fragment(body)
        ):
            return BasisClause(passage, mode)
    if match := _RELATIVE_OFFENCE.fullmatch(passage.text):
        mode, relative = "state", True
    elif match := _CONDITIONAL_ALTERNATIVES.fullmatch(passage.text):
        if _OTHER_SCOPE.search(match["body"]):
            return None
        mode, relative = (
            effect_mode(match["subject"], match["modal"], match["body"]),
            False,
        )
    else:
        return (
            match_judgment(passage)
            or match_qualified_alternatives(passage)
            or match_partial_duties(passage)
            or split_duties(passage)
            or limited_power(passage)
            or match_trailing_alternatives(passage)
            or match_mixed_trailing_tests(passage)
            or _lettered_scope(passage)
        )
    if (
        mode is None
        or _OTHER_SCOPE.search(match["object"] + " " + match["qualifier"])
        or not complete_clause_fragment(match["qualifier"].strip())
    ):
        return None
    parts = Capture(passage, match)
    alternatives = parts["actions"]
    return SharedAlternatives(
        passage,
        parts["actor"],
        tuple(
            alternatives.slice(*item.span())
            for item in _ACTION_TOKEN.finditer(alternatives.text)
        ),
        parts["object"],
        parts["qualifier"],
        parts["consequence"],
        mode,
        relative,
    )


def _alternatives(
    node: Node, nodes: dict[str, Node]
) -> tuple[tuple[Anchor, ...], ...] | None:
    """Enumerate positive branches with at most one disjunction per conjunction."""
    if isinstance(node, Atom):
        return (node.anchors,)
    if not isinstance(node, (All, Any)):
        return None
    shared: tuple[Anchor, ...] = ()
    branches: tuple[tuple[Anchor, ...], ...] = ()
    for member in node.members:
        paths = _alternatives(nodes[member.to], nodes)
        if paths is None:
            return None
        if isinstance(node, Any):
            if len(branches) + len(paths) > MAX_SCOPE_BLOCKS:
                return None
            branches += paths
        elif len(paths) == 1:
            shared += paths[0]
        elif branches:
            return None
        else:
            branches = paths
    return tuple(shared + path for path in branches) if branches else (shared,)


def _without_cue(qualifier: Passage) -> Passage:
    return qualifier.slice(len(qualifier.text.split(maxsplit=1)[0]))


def source_clauses(source: Source) -> tuple[ClauseScope, ...]:
    sentences = [
        (sentence.start(), sentence.end())
        for sentence in _SENTENCE.finditer(source.text)
    ]
    tail = sentences[-1][1] if sentences else 0
    if source.text[tail:].strip():
        sentences.append((tail, len(source.text)))
    clauses: list[ClauseScope] = []
    index = 0
    while index < len(sentences):
        start, end = sentences[index]
        if index + 1 < len(sentences):
            next_end = sentences[index + 1][1]
            if (
                next_end - start <= MAX_RULE_CHARACTERS
                and AFTER_SENTENCE.match(source.text, end, next_end)
                and isinstance(
                    pair := bounded_scope(Passage(start, source.text[start:next_end])),
                    PartialDuties,
                )
            ):
                clauses.append(pair)
                index += 2
                continue
        if clause := bounded_scope(Passage(start, source.text[start:end])):
            clauses.append(clause)
        index += 1
    return tuple(clauses)


def check_clause_scope(
    artifact: Artifact | EnrichedArtifact,
    source: Source,
    excluded: tuple[Anchor, ...],
    joint: dict[tuple[int, int], frozenset[str]],
) -> CheckedClauseScope:
    clauses = source_clauses(source)
    if not clauses:
        return CheckedClauseScope()
    nodes = {node.id: node for node in artifact.nodes}
    roots = tuple(nodes[key] for key in artifact.roots)
    raw = source.original_bytes()
    char_to_byte = [0]
    for char in source.text:
        char_to_byte.append(char_to_byte[-1] + len(char.encode()))

    def material_anchors(node: Node) -> tuple[Anchor, ...]:
        return node.anchors + tuple(
            anchor
            for role, link in containment(node)
            if role not in {"mentions", "subject_to"}
            for anchor in material_anchors(nodes[link.to])
        )

    root_spans = {root.id: material_anchors(root) for root in roots}

    def bounds(piece: Passage) -> tuple[int, int]:
        return char_to_byte[piece.start], char_to_byte[piece.start + len(piece.text)]

    def covers(anchors: tuple[Anchor, ...], piece: Passage) -> bool:
        cursor, end = bounds(piece)
        for span in sorted(anchors, key=lambda item: item.start):
            if span.source_id != source.id or span.end <= cursor:
                continue
            if span.start >= end or raw[cursor : span.start].decode().strip():
                return False
            cursor = max(cursor, span.end)
            if cursor >= end:
                return True
        return False

    def within(anchors: tuple[Anchor, ...], *parts: Passage) -> bool:
        ranges = [bounds(part) for part in parts]
        return all(
            a.source_id == source.id
            and any(left <= a.start < a.end <= right for left, right in ranges)
            for a in anchors
        )

    def within_labelled_clause(anchors: tuple[Anchor, ...], clause: Passage) -> bool:
        start, end = bounds(clause)
        for item in anchors:
            if item.source_id != source.id or item.end > end:
                return False
            if item.start < start:
                prefix = (
                    raw[item.start : start]
                    .decode()
                    .lstrip()
                    .removeprefix("\ufeff")
                    .lstrip()
                )
                if heading := SECTION_HEADING.match(prefix):
                    prefix = prefix[heading.end() :]
                if prefix.strip() and not NUMBERED_SUBSECTION.fullmatch(prefix):
                    return False
        return True

    def supports_partial_duties(connected: list[Node], clause: PartialDuties) -> bool:
        if not clause.local or len(connected) != 2:
            return False
        issues = [node for node in connected if isinstance(node, Issue)]
        if len(issues) != 1 or not (
            covers(issues[0].anchors, clause.withheld)
            and within(issues[0].anchors, clause.withheld)
        ):
            return False
        offset = clause.first.start - clause.wording.start
        end = offset + len(clause.first.text)
        first_with_punctuation = clause.wording.slice(
            offset, end + int(clause.wording.text[end : end + 1] == ".")
        )
        (owner,) = (node for node in connected if not isinstance(node, Issue))
        effect: Node = owner
        if clause.trigger is not None:
            if not isinstance(owner, Conditional) or owner.otherwise is not None:
                return False
            guard = nodes[owner.condition.to]
            if not (
                isinstance(guard, Atom)
                and covers(guard.anchors, _without_cue(clause.trigger))
                and covers(owner.condition.anchors, clause.trigger)
                and within(guard.anchors + owner.condition.anchors, clause.trigger)
                and covers(owner.then.anchors, clause.first)
                and within(owner.then.anchors, first_with_punctuation)
                and within(owner.anchors, clause.trigger, first_with_punctuation)
            ):
                return False
            effect = nodes[owner.then.to]
        return (
            isinstance(effect, Effect)
            and effect.mode == clause.mode
            and covers(effect.anchors, clause.first)
            and within(effect.anchors, first_with_punctuation)
        )

    def supports_judgment(
        rule: Conditional, guard: Node, effect: Node, clause: JudgmentClause
    ) -> bool:
        def punctuated(part: Passage) -> Passage:
            start = part.start - clause.wording.start
            if clause.wording.text[start + len(part.text) :] == ".":
                return clause.wording.slice(start)
            return part

        def complete_test(test: Node, part: Passage, required: Passage) -> bool:
            if not isinstance(test, Atom):
                return False
            anchors = test.anchors
            return (
                covers(anchors, required)
                and within(anchors, punctuated(part))
                and all(left.end <= right.start for left, right in pairwise(anchors))
            )

        required = _without_cue(clause.condition)
        local = clause.interruption
        if local is None:
            if not complete_test(guard, clause.condition, required):
                return False
        else:
            if not isinstance(guard, All) or len(guard.members) != 2:
                return False
            for part, content in ((clause.condition, required), (local, local)):
                if not any(
                    complete_test(nodes[link.to], part, content)
                    and covers(link.anchors, content)
                    and within(link.anchors, punctuated(part))
                    for link in guard.members
                ):
                    return False
            if not covers(rule.condition.anchors, local):
                return False
        return (
            isinstance(effect, Effect)
            and effect.mode == clause.mode
            and all(covers(effect.anchors, part) for part in clause.effect)
            and within(
                effect.anchors + rule.then.anchors,
                *(punctuated(part) for part in clause.effect),
            )
            and covers(rule.then.anchors, clause.effect[-1])
            and covers(rule.condition.anchors, required)
            and within_labelled_clause(rule.condition.anchors, clause.wording)
        )

    def supports(
        node: Node,
        clause: BasisClause
        | SharedAlternatives
        | TrailingAlternatives
        | LimitedPower
        | JudgmentClause,
    ) -> bool:
        if isinstance(clause, LimitedPower):
            start, end = bounds(clause.wording)
            return (
                isinstance(node, Effect)
                and node.mode == "permit"
                and all(covers(node.anchors, part) for part in clause.evidence)
                and all(
                    a.source_id == source.id and start <= a.start < a.end <= end
                    for a in node.anchors
                )
            )
        if isinstance(clause, BasisClause):
            return (
                isinstance(node, Effect)
                and node.mode == clause.mode
                and covers(node.anchors, clause.wording.slice(0, -1))
            )
        if not isinstance(node, Conditional) or node.otherwise is not None:
            return False
        consequence = nodes[node.then.to]
        guard = nodes[node.condition.to]
        if isinstance(clause, JudgmentClause):
            return supports_judgment(node, guard, consequence, clause)
        if isinstance(clause, TrailingAlternatives):
            if not (
                isinstance(consequence, Effect)
                and consequence.mode == clause.mode
                and covers(consequence.anchors, clause.effect)
            ):
                return False
            paths = _alternatives(guard, nodes)
            if paths is None or len(paths) != len(clause.options):
                return False
            if clause.choice_wording is not None:
                # A complete local effect can include its final full stop.
                permitted_effect = clause.effect
                relative_end = (
                    clause.effect.start - clause.wording.start + len(clause.effect.text)
                )
                if clause.wording.text[relative_end:] == ".":
                    permitted_effect = clause.wording.slice(
                        clause.effect.start - clause.wording.start
                    )
                condition_end = (
                    clause.condition.start
                    - clause.wording.start
                    + len(clause.condition.text)
                )
                permitted_condition = clause.wording.slice(
                    clause.condition.start - clause.wording.start, condition_end + 1
                )
                condition_evidence = node.condition.anchors
                if not (
                    within(consequence.anchors + node.then.anchors, permitted_effect)
                    # A whole-sentence link can cite the written relationship.
                    # The paths below still need their own material evidence.
                    and (
                        within(condition_evidence, permitted_condition)
                        or within_labelled_clause(condition_evidence, clause.wording)
                        and covers(condition_evidence, clause.condition)
                    )
                    and (
                        clause.criterion is None
                        or clause.common is not None
                        and covers(condition_evidence, _without_cue(clause.common))
                    )
                ):
                    return False
            represented = set()
            for path in paths:
                if (
                    threshold := clause.criterion or clause.common
                ) is not None and not covers(path, _without_cue(threshold)):
                    return False
                tests = [
                    i
                    for i, (test, _) in enumerate(clause.options)
                    if covers(path, test)
                ]
                if len(tests) != 1 or tests[0] in represented:
                    return False
                i = tests[0]
                for j, (_, local) in enumerate(clause.options):
                    if local is not None and covers(path, _without_cue(local)) != (
                        i == j
                    ):
                        return False
                if clause.choice_wording is not None:
                    assert clause.common is not None
                    following = (
                        clause.options[i + 1][0].start - clause.wording.start
                        if i + 1 < len(clause.options)
                        else condition_end + 1
                    )
                    option = clause.wording.slice(
                        clause.options[i][0].start - clause.wording.start, following
                    )
                    lead = clause.wording.slice(
                        clause.common.start - clause.wording.start,
                        clause.choice_wording.start - clause.wording.start,
                    )
                    if not within(path, lead, option):
                        return False
                represented.add(i)
            return True
        if not (
            isinstance(consequence, Effect)
            and consequence.mode == clause.mode
            and covers(consequence.anchors, clause.consequence)
            and (
                not clause.relative
                or covers(consequence.anchors, clause.actor)
                or covers(guard.anchors, clause.actor)
            )
        ):
            return False
        if isinstance(guard, Atom):
            return covers(guard.anchors, clause.guard)
        paths = _alternatives(guard, nodes)
        if paths is None or len(paths) != len(clause.actions):
            return False
        represented = set()
        for anchors in paths:
            if not (
                covers(anchors, clause.object)
                and covers(anchors, clause.qualifier)
                and (
                    covers(anchors, clause.actor)
                    or (clause.relative and covers(consequence.anchors, clause.actor))
                )
            ):
                return False
            actions = [
                index
                for index, action in enumerate(clause.actions)
                if covers(anchors, action)
            ]
            if len(actions) != 1 or actions[0] in represented:
                return False
            represented.add(actions[0])
        return True

    def supports_split_duties(clause: SplitDuties, connected: list[Node]) -> bool:
        if len(connected) != 2:
            return False
        second_with_punctuation = clause.wording.slice(
            clause.second.start - clause.wording.start
        )
        roles: set[str] = set()
        for root in connected:
            if not isinstance(root, Conditional) or root.otherwise is not None:
                return False
            test = nodes[root.condition.to]
            if not (
                isinstance(test, Atom)
                and covers(test.anchors, _without_cue(clause.trigger))
                and within(test.anchors, clause.trigger)
                and within(root.condition.anchors, clause.trigger)
            ):
                return False
            after = nodes[root.then.to]
            if isinstance(after, Effect):
                if not (
                    after.mode == "require"
                    and covers(after.anchors, clause.first)
                    and within(after.anchors + root.then.anchors, clause.first)
                ):
                    return False
                roles.add("first")
                continue
            if not isinstance(after, Qualified) or len(after.modifiers) != 1:
                return False
            effect = nodes[after.target.to]
            exception = nodes[after.modifiers[0].to]
            if not (
                isinstance(effect, Effect)
                and effect.mode == "require"
                and covers(effect.anchors, clause.second)
                and (not clause.inherits_actor or covers(effect.anchors, clause.actor))
                and within(
                    effect.anchors + after.target.anchors,
                    clause.actor,
                    second_with_punctuation,
                )
                and covers(after.target.anchors, clause.second)
                and isinstance(exception, ExceptionModifier)
                and covers(
                    exception.target.anchors, clause.proviso.slice(0, len("unless"))
                )
            ):
                return False
            criterion = nodes[exception.condition.to]
            if not (
                isinstance(criterion, Atom)
                and covers(criterion.anchors, clause.criterion)
                and within(
                    criterion.anchors + exception.condition.anchors, clause.proviso
                )
            ):
                return False
            roles.add("second")
        return roles == {"first", "second"}

    def supports_lettered(clause: LetteredScope, connected: list[Node]) -> bool:
        represented: set[int] = set()
        for root in connected:
            if isinstance(root, Conditional) and root.otherwise is None:
                effect = nodes[root.then.to]
                paths = _alternatives(nodes[root.condition.to], nodes)
                if paths is None or len(paths) != 1:
                    return False
                (test_evidence,) = paths
            else:
                effect = root
                test_evidence = ()
            if not (
                isinstance(effect, Effect)
                and effect.mode == clause.mode
                and covers(effect.anchors, clause.power)
            ):
                return False
            indices = {
                index
                for index, (action, _) in enumerate(clause.actions)
                if covers(effect.anchors, action)
            }
            if not indices or indices & represented:
                return False
            if len(indices) > 1 and (
                len(indices) != len(clause.actions)
                or not covers(effect.anchors, clause.choice)
            ):
                return False
            for index in indices:
                _, scopes = clause.actions[index]
                if bool(scopes) != bool(test_evidence):
                    return False
                for scope in scopes:
                    cue = _CONDITION_CUE.match(scope.text)
                    assert cue is not None
                    if not covers(test_evidence, scope.slice(cue.end())):
                        return False
                ranges = [bounds(scope) for scope in scopes]
                if any(
                    a.source_id != source.id
                    or not any(
                        left <= a.start < a.end <= right for left, right in ranges
                    )
                    for a in test_evidence
                ):
                    return False
            represented.update(indices)
        return len(represented) == len(clause.actions)

    def group_witnesses(
        root: Node, clause: SharedAlternatives | TrailingAlternatives | JudgmentClause
    ) -> set[str]:
        # supports() already matched the owner, force, options and their expected
        # paths. Vouch only for leaves that express complete grammatical roles.
        if not isinstance(root, Conditional):
            return set()
        guard = nodes[root.condition.to]
        if not isinstance(guard, (All, Any)):
            return set()
        if isinstance(clause, JudgmentClause):
            return {guard.id}  # supports_judgment matched both separately bounded atoms
        if isinstance(clause, SharedAlternatives):
            slots = [
                (p, p)
                for p in (
                    clause.actor,
                    *clause.actions,
                    clause.object,
                    clause.qualifier,
                )
            ]
        else:
            slots = [(test, test) for test, _ in clause.options]
            for part in [
                clause.criterion or clause.common,
                *(local for _, local in clause.options),
            ]:
                if part is not None:
                    slots.append((part, _without_cue(part)))
        groups = set()

        def members(node: Node) -> set[int]:
            if isinstance(node, Atom):
                hits = {
                    i
                    for i, (_, required) in enumerate(slots)
                    if covers(node.anchors, required)
                }
                if hits and within(node.anchors, *(slots[i][0] for i in hits)):
                    return hits
            if isinstance(node, (All, Any)):
                represented = [members(nodes[edge.to]) for edge in node.members]
                for index, edge in enumerate(node.members):
                    others = set().union(
                        *(part for i, part in enumerate(represented) if i != index)
                    )
                    exclusive = represented[index] - others
                    if not any(covers(edge.anchors, slots[i][1]) for i in exclusive):
                        return set()
                groups.add(node.id)
                return set.union(*represented)
            return set()

        return groups if members(guard) else set()

    isolated = []
    verified_if = set()
    verified_groups = set()
    for clause in clauses:
        start, end = bounds(clause.wording)
        if any(a.start <= start and end <= a.end for a in excluded):
            continue
        connected = [
            node
            for node in roots
            if any(
                a.source_id == source.id and a.start < end and start < a.end
                for a in root_spans[node.id]
            )
        ]
        if len(connected) == 1:
            (node,) = connected
            if isinstance(node, Issue) and covers(node.anchors, clause.wording):
                continue
        if isinstance(clause, PartialDuties):
            # A complete derivation of exactly this clause can distinguish
            # a request from the duty and deadline triggered by that request.
            if joint.get((start, end)) == frozenset(root.id for root in connected):
                continue
            if supports_partial_duties(connected, clause):
                isolated.append(bounds(clause.withheld))
                continue
            requirement = "a warning covering every statement that the unresolved qualification could govern"
        elif isinstance(clause, SplitDuties):
            if supports_split_duties(clause, connected):
                continue
            requirement = "two separate duties on the shared trigger, with the exception limited to the second"
        elif isinstance(clause, LetteredScope):
            if supports_lettered(clause, connected):
                continue
            requirement = (
                "the shared power and the written conditions on their own paragraphs"
            )
        elif isinstance(clause, UnresolvedTrailingChoice):
            requirement = (
                "a withheld region for the unresolved combination of conditions"
            )
        else:
            if len(connected) == 1 and supports(connected[0], clause):
                if isinstance(
                    clause, (JudgmentClause, SharedAlternatives, TrailingAlternatives)
                ):
                    verified_groups.update(group_witnesses(connected[0], clause))
                if (
                    isinstance(clause, JudgmentClause)
                    and clause.condition.text.split(maxsplit=1)[0].lower() == "if"
                ):
                    verified_if.add(bounds(clause.condition)[0])
                if (
                    isinstance(clause, TrailingAlternatives)
                    and clause.choice_wording is not None
                    and clause.common is not None
                    and clause.common.text.split(maxsplit=1)[0].casefold() == "if"
                ):
                    verified_if.add(bounds(clause.common)[0])
                continue
            if isinstance(clause, BasisClause):
                requirement = "the complete coordinated basis on its effect"
            elif isinstance(clause, JudgmentClause):
                requirement = "the decision-maker, assessment standard and complete assessed proposition on one governing test"
            elif isinstance(clause, LimitedPower):
                requirement = "the complete power, approval, instrument, alternatives and written limits on their common effect"
            elif isinstance(clause, TrailingAlternatives):
                requirement = "each alternative condition with its own qualification and any common qualification"
            else:
                requirement = "every alternative with its shared object and qualification on the same condition"
        raise CompilerError(
            Diagnostic(
                "EVIDENCE_SCOPE",
                f"The clause at bytes [{start}, {end}) needs {requirement}, or a withheld region covering the clause.",
                source_id=source.id,
            )
        )
    return CheckedClauseScope(
        tuple(isolated), frozenset(verified_if), frozenset(verified_groups)
    )
