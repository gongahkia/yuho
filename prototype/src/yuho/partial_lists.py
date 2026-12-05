"""Recover independent branches of a bounded conjunctive statutory list."""

import re
from dataclasses import dataclass
from typing import Literal

from . import coordinated
from .ast import (
    All,
    Artifact,
    Atom,
    Conditional,
    Effect,
    EnrichedArtifact,
    Issue,
    Node,
    Qualified,
)
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS, MAX_SCOPE_BLOCKS, SECTION_HEADING
from .numbered_scope import numbered_parts
from .rule_passage import Capture, Passage, Unmatched
from .source import Anchor, Source

_LETTER = re.compile(r"^([ \t]*)\(([a-z])\)[^\S\r\n]+", re.M)
_LOCAL_TEST = re.compile(
    r"(?P<test>(?:if|when|where)\s+[^,;.!?]+),\s*(?P<action>[^,]+)", re.I
)
_CLIPPING_NOTE = re.compile(
    r"\s*\[(?:remainder\s+of\s+(?:paragraph\s+\([a-z]\)|this\s+paragraph)\s+missing|"
    r"text\s+(?:missing|cut\s+off|omitted))\]\Z",
    re.I,
)
_UNFINISHED_OBJECT = re.compile(r"\b(?:to|of|from|in|by|under|for|with)\s*\Z", re.I)
_CLIPPED_BRANCH_SCOPE = re.compile(
    r"[,;.!?\r\n]|\b(?:if|when|where|unless|which|while|after|before|or|and)\b",
    re.I,
)
_WIDER = re.compile(
    r"\b(?:otherwise|provided|except|despite|notwithstanding|former|latter|"
    r"paragraphs?|subsections?|instead|apply|disapply|waive|exempt|suspend|override|"
    r"(?:preceding|previous|foregoing|earlier|these|both|all)\s+"
    r"(?:duties|requirements|obligations|rules|cases|provisions))\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class LocalAction:
    region: Passage
    action: Passage
    conditions: tuple[Passage, ...]


@dataclass(frozen=True, slots=True)
class WithheldAction:
    region: Passage
    status: Literal["ambiguous", "unsupported"]
    reason: str


@dataclass(frozen=True, slots=True)
class PartialList:
    lead: Passage
    mode: Literal["permit", "require"]
    actions: tuple[LocalAction, ...]
    withheld: tuple[WithheldAction, ...]


def partial_list(passage: Passage) -> PartialList | None:
    if len(passage.text) > MAX_RULE_CHARACTERS or (
        passage.text.endswith(".") and not coordinated.mixed_connectives(passage.text)
    ):
        return None
    marks = list(_LETTER.finditer(passage.text))
    if not 2 <= len(marks) <= MAX_SCOPE_BLOCKS or any(
        mark[2] != chr(ord("a") + index) or mark[1] != marks[0][1]
        for index, mark in enumerate(marks)
    ):
        return None
    opening = passage.slice(0, marks[0].start())
    try:
        match = coordinated.lead_match(opening)
    except coordinated.UnsupportedBranch:
        return None
    if not match or match["predicate"] or coordinated.restriction_span(match):
        return None
    head = Capture(opening, match)
    shared = [head[key] for key in ("before", "after") if match[key]]
    if any(
        not re.match(r"(?:if|when|where)\b", test.text, re.I)
        or coordinated.mixed_connectives(test.text)
        or _WIDER.search(test.text)
        for test in shared
    ):
        return None
    actions = []
    withheld = []
    ends = [*(mark.start() for mark in marks[1:]), len(passage.text)]
    for index, (mark, end) in enumerate(zip(marks, ends, strict=True)):
        region = passage.slice(mark.start(), end)
        final = index == len(marks) - 1
        body = passage.slice(mark.end(), end)
        if final and not body.text.endswith("."):
            cut = _CLIPPING_NOTE.search(body.text)
            readable = body.text[: cut.start()].rstrip() if cut else body.text
            if not (
                _UNFINISHED_OBJECT.search(readable)
                and coordinated.independently_scoped_action(readable)
                and not _WIDER.search(readable)
                and not _CLIPPED_BRANCH_SCOPE.search(readable)
            ):
                return None
            withheld.append(
                WithheldAction(
                    region,
                    "unsupported",
                    "ends before the object or destination of the action is complete.",
                )
            )
            continue
        punctuation = r"\." if final else r";\s*and" if index == len(marks) - 2 else ";"
        try:
            branch = body.match(rf"(?P<body>[^;.!?\r\n]+?){punctuation}")["body"]
        except Unmatched:
            return None
        prefix = _LOCAL_TEST.fullmatch(branch.text)
        if _WIDER.search(branch.text):
            return None
        if prefix and coordinated.mixed_connectives(prefix["test"]):
            if (
                not coordinated.independently_scoped_action(prefix["action"])
                or not coordinated.valid_action(prefix["action"])
                or coordinated.has_separate_action(prefix["action"])
            ):
                return None
            withheld.append(
                WithheldAction(
                    region,
                    "ambiguous",
                    "mixes 'and' and 'or' without establishing their grouping.",
                )
            )
            continue
        try:
            [(action, conditions)] = coordinated.branches(
                (branch,),
                shared,
                inline=False,
                stated_content=False,
                truncated=not final,
            )
        except (coordinated.AttachmentAmbiguity, coordinated.UnsupportedBranch):
            return None
        if coordinated.has_separate_action(action.text) or any(
            coordinated.mixed_connectives(condition.text)
            or not re.match(r"(?:if|when|where)\b", condition.text, re.I)
            for condition in conditions
        ):
            return None
        actions.append(LocalAction(region, action, tuple(conditions)))
    if not actions or not withheld:
        return None
    return PartialList(
        head["power"],
        "permit" if match["modal"].lower() == "may" else "require",
        tuple(actions),
        tuple(withheld),
    )


def check_partial_lists(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> tuple[tuple[int, int], ...]:
    if not _LETTER.search(source.text):
        return ()
    _, numbered = numbered_parts(source)
    passage = Passage(0, source.text).slice(0)
    if heading := SECTION_HEADING.match(passage.text):
        passage = passage.slice(heading.end())
    partitions = (
        (
            unit.qualification.consequence if unit.qualification else unit.clause
            for unit in numbered
        )
        if numbered
        else (passage,)
    )
    lists = [model for unit in partitions if (model := partial_list(unit))]
    if not lists:
        return ()
    offsets = [0]
    for char in source.text:
        offsets.append(offsets[-1] + len(char.encode()))
    nodes = {node.id: node for node in artifact.nodes}
    roots = tuple(nodes[key] for key in artifact.roots)
    issues = tuple(
        anchor for node in roots if isinstance(node, Issue) for anchor in node.anchors
    )

    def span(part: Passage) -> Anchor:
        return Anchor(
            source_id=source.id,
            start=offsets[part.start],
            end=offsets[part.start + len(part.text)],
        )

    def covers(anchors: tuple[Anchor, ...], part: Passage) -> bool:
        extent = span(part)
        return any(
            a.source_id == source.id and a.start <= extent.start < extent.end <= a.end
            for a in anchors
        )

    def overlaps(anchors: tuple[Anchor, ...], part: Passage) -> bool:
        extent = span(part)
        return any(
            a.source_id == source.id and a.start < extent.end and extent.start < a.end
            for a in anchors
        )

    def statement(node: Node) -> Node:
        while isinstance(node, Qualified):
            node = nodes[node.target.to]
        return node

    def consequence(node: Node) -> Node:
        node = statement(node)
        return statement(nodes[node.then.to]) if isinstance(node, Conditional) else node

    def supports(node: Node, part: LocalAction, lead: Passage, mode: str) -> bool:
        node = statement(node)
        effect = consequence(node)
        if not (
            isinstance(effect, Effect)
            and effect.mode == mode
            and effect.anchors == (span(lead), span(part.action))
        ):
            return False
        if not part.conditions:
            return isinstance(node, Effect)
        if not isinstance(node, Conditional) or node.otherwise is not None:
            return False
        test = nodes[node.condition.to]
        atoms = (
            tuple(nodes[link.to] for link in test.members)
            if isinstance(test, All)
            else (test,)
        )
        expected = tuple(span(condition) for condition in part.conditions)
        return (
            node.condition.anchors == expected
            and len(atoms) == len(expected)
            and all(
                isinstance(atom, Atom) and atom.anchors == (anchor,)
                for atom, anchor in zip(atoms, expected, strict=True)
            )
        )

    def reject() -> None:
        raise CompilerError(
            Diagnostic(
                "EVIDENCE_SCOPE",
                "Keep the shared conditions on each retained action and withhold the unresolved list paragraph.",
                source_id=source.id,
            )
        )

    isolated = []
    for model in lists:
        if covers(excluded, model.lead):
            continue
        supported_effects = set()
        regions = (
            *(held.region for held in model.withheld),
            *(action.region for action in model.actions),
        )
        for missing in model.withheld:
            region = missing.region
            if any(
                overlaps(consequence(node).anchors, region)
                for node in roots
                if not isinstance(node, Issue)
            ):
                reject()
            if not covers(issues, region):
                reject()
            extent = span(region)
            isolated.append((extent.start, extent.end))
        for part in model.actions:
            present = tuple(
                node
                for node in roots
                if not isinstance(node, Issue)
                and overlaps(consequence(node).anchors, part.region)
            )
            if present:
                if len(present) != 1 or not supports(
                    present[0], part, model.lead, model.mode
                ):
                    reject()
                supported_effects.add(consequence(present[0]).id)
            elif not covers(issues, part.region):
                reject()
        if any(
            isinstance(node, Effect)
            and node.id not in supported_effects
            and any(overlaps(node.anchors, part) for part in (model.lead, *regions))
            for node in artifact.nodes
        ):
            reject()
    return tuple(isolated)
