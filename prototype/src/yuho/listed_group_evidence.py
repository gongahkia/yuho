"""Ground an explicitly quantified list and any prerequisite shared by its items."""

import re
from dataclasses import dataclass

from .alternative_triggers import _qualified_mode
from .assessment_ownership import _parts
from .ast import (
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
    Effect,
    EnrichedArtifact,
    Link,
    Node,
    Not,
)
from .layout import MAX_RULE_CHARACTERS
from .modal import complete_clause_fragment, complete_simple_test
from .ownership import SourceRanges, contains
from .rule_passage import Capture, Passage
from .source import Anchor, Source

_HEAD = re.compile(
    r"(?P<effect>[^,:;.!?—–]+?)\s+(?P<cue>if)\s+"
    r"(?:(?P<common>[^,:;.!?—–]+?)\s+and\s+(?P<choice>at\s+least\s+one\s+of\s+"
    r"(?:these|the\s+following)(?:\s+(?:conditions|grounds))?\s+"
    r"(?:holds|applies|is\s+(?:met|satisfied))))?\s*[:—–]\s*",
    re.IGNORECASE,
)
_MARK = re.compile(r"\(([a-z])\)\s+", re.IGNORECASE)
_NESTING = re.compile(
    r"\b(?:and|or|nor|if|whether|when|where|unless|except|otherwise|provided|only|subject\s+to|must|shall|may)\b",
    re.IGNORECASE,
)
_NEGATIVE = re.compile(
    r"(?P<subject>[\w’' -]+?)\s+(?:do|does|did)\s+(?P<not>not)\s+(?P<action>[\w’' -]+)",
    re.IGNORECASE,
)
_NOUN = r"(?:a|an|the|any|each|every)\s+(?:[\w’'‑-]+\s+){0,4}[\w’'‑-]+"
_REQUIRED = re.compile(rf"{_NOUN}\s+(?:is|are)\s+required", re.IGNORECASE)
_CLASS = re.compile(
    rf"{_NOUN}\s+(?:is|are)\s+(?:in|within|part\s+of|members?\s+of)\s+{_NOUN}",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _Item:
    body: Passage
    # Delimiters can occur in links to a member, but another member cannot.
    region: Anchor


def _items(body: Passage, start: int, ranges: SourceRanges) -> list[_Item]:
    # Use the same lettered-sibling parser as statutory assessments. Include
    # adjacent list syntax in the permissible bounds of each membership link.
    listed = body.slice(start)
    if (
        not _MARK.match(listed.text)
        or not (parsed := _parts(listed, body))
        or parsed[0] != "or"
    ):
        return []
    _, parts = parsed
    if not all(
        re.fullmatch(r"[\w’'‑\s-]+", p.text)
        and len(p.text.split()) >= 2
        and not _NESTING.search(p.text)
        and complete_clause_fragment(p.text)
        for p in parts
    ):
        return []
    marks = list(_MARK.finditer(body.text, start))
    if len(marks) != len(parts):
        return []
    items = []
    previous_end = start
    for i, item in enumerate(parts):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body.text)
        items.append(_Item(item, ranges.span(body.slice(previous_end, end))))
        previous_end = item.start - body.start + len(item.text)
    return items


def _member_matches(
    item: _Item, link: Link, nodes: dict[str, Node], ranges: SourceRanges
) -> bool:
    node = nodes[link.to]
    span = ranges.span(item.body)
    if not (
        all(contains(item.region, a) for a in link.anchors + node.anchors)
        and ranges.covers(link.anchors, span)
    ):
        return False
    if isinstance(node, Atom):
        return ranges.covers(node.anchors, span)
    negative = _NEGATIVE.fullmatch(item.body.text)
    if not isinstance(node, Not) or negative is None:
        return False
    parts = Capture(item.body, negative)
    subject, negation, action = (
        ranges.span(parts[key]) for key in ("subject", "not", "action")
    )
    operand = nodes[node.operand.to]
    if not isinstance(operand, Atom):
        return False
    return (
        ranges.covers(node.anchors, negation)
        and ranges.covers(node.operand.anchors, action)
        and all(contains(item.region, a) for a in node.operand.anchors)
        and ranges.covers(operand.anchors, subject)
        and ranges.covers(operand.anchors, action)
        and all(
            contains(item.region, a)
            and (a.end <= negation.start or a.start >= negation.end)
            for a in operand.anchors
        )
    )


def checked_list_groups(
    artifact: Artifact | EnrichedArtifact, source: Source
) -> frozenset[str]:
    if len(source.text) > MAX_RULE_CHARACTERS or len(artifact.roots) != 1:
        return frozenset()
    whole = Passage(0, source.text).slice(0)
    if not whole.text.endswith(".") or not (head := _HEAD.match(whole.text)):
        return frozenset()
    body = whole.slice(0, -1)
    parts = Capture(body, head)
    common = parts["common"] if head["common"] else None
    if common and (
        _NESTING.search(common.text) or not complete_simple_test(common.text)
    ):
        return frozenset()
    effect_text = parts["effect"].text
    mode = _qualified_mode(effect_text)
    if mode is None and not _NESTING.search(effect_text):
        if _REQUIRED.fullmatch(effect_text):
            mode = "require"
        elif _CLASS.fullmatch(effect_text):
            mode = "state"
    nodes = {n.id: n for n in artifact.nodes}
    owner = nodes[artifact.roots[0]]
    if mode is None or not isinstance(owner, Conditional) or owner.otherwise:
        return frozenset()
    effect = nodes[owner.then.to]
    ranges = SourceRanges(source)
    consequence, cue = ranges.span(parts["effect"]), ranges.span(parts["cue"])
    if not (
        isinstance(effect, Effect)
        and effect.mode == mode
        and effect.anchors == (consequence,)
        and ranges.covers(owner.then.anchors, consequence)
        and all(
            consequence.start <= a.start < a.end <= cue.end for a in owner.then.anchors
        )
    ):
        return frozenset()
    items = _items(body, head.end(), ranges)
    if not items:
        return frozenset()
    guard = ranges.span(body.slice(head.start("cue")))
    group = nodes[owner.condition.to]
    if not all(contains(guard, a) for a in group.anchors + owner.condition.anchors):
        return frozenset()
    ids = {group.id}
    incoming = owner.condition
    if common:
        if not isinstance(group, All) or len(group.members) != 2:
            return frozenset()
        shared, opening = ranges.span(common), ranges.span(parts["choice"])
        if not (
            ranges.covers(group.anchors, shared)
            and ranges.covers(group.anchors, opening)
            and ranges.covers(incoming.anchors, shared)
            and all(contains(guard, a) for edge in group.members for a in edge.anchors)
        ):
            return frozenset()
        for first, second in (group.members, tuple(reversed(group.members))):
            atom = nodes[first.to]
            if (
                isinstance(atom, Atom)
                and atom.anchors == (shared,)
                and ranges.covers(first.anchors, shared)
                and all(
                    cue.start <= a.start < a.end <= opening.start for a in first.anchors
                )
                and all(a.start >= shared.end for a in second.anchors)
                and ranges.covers(second.anchors, opening)
            ):
                group = nodes[second.to]
                break
        else:
            return frozenset()
    elif not all(
        ranges.covers(incoming.anchors, ranges.span(item.body)) for item in items
    ):
        return frozenset()
    if (
        not isinstance(group, Any)
        or len(group.members) != len(items)
        or not all(contains(guard, a) for a in group.anchors)
        or not all(
            ranges.covers(group.anchors, ranges.span(item.body))
            and _member_matches(item, link, nodes, ranges)
            for item, link in zip(items, group.members, strict=True)
        )
    ):
        return frozenset()
    return frozenset(ids | {group.id})
