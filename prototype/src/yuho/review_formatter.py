"""Render a source-grounded draft in the indented review notation."""

import re

from .ast import (
    All,
    Any,
    Atom,
    Conditional,
    Definition,
    Effect,
    ExceptionModifier,
    Issue,
    Node,
    Not,
    Qualified,
    Reference,
)
from .diagnostics import CompilerError, Diagnostic
from .enrich import has_penalty_wording, infer_quantities, is_penalty_glue
from .review_parser import REVIEW_SOURCE_ID, SCOPE_KEYWORD
from .source import Anchor
from .validate import ValidatedArtifact

_COMPARE_PHRASES = {
    "no more than": "NO MORE THAN",
    "not more than": "NO MORE THAN",
    "not exceeding": "NO MORE THAN",
    "does not exceed": "NO MORE THAN",
    "do not exceed": "NO MORE THAN",
    "not exceed": "NO MORE THAN",
    "at most": "NO MORE THAN",
    "more than": "MORE THAN",
    "exceeds": "MORE THAN",
    "exceeding": "MORE THAN",
    "no less than": "AT LEAST",
    "not less than": "AT LEAST",
    "at least": "AT LEAST",
    "fewer than": "LESS THAN",
    "less than": "LESS THAN",
    "exactly": "EXACTLY",
}
_COMPARISON = re.compile(
    r"\b(?:" + "|".join(map(re.escape, _COMPARE_PHRASES)) + r")\b"
    r"(?=\s+(?:[$\d]|(?:a|an|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"twelve|fifteen|twenty|thirty|forty|fifty|sixty|ninety|hundred)\b))",
    re.IGNORECASE,
)
_CLAUSE_PUNCTUATION = re.compile(rb"[ \t]*([.!?](?!\d)|[;,])")


def format_review(validated: ValidatedArtifact) -> str:
    artifact = validated.artifact
    sources = {source.id: source.original_bytes() for source in artifact.sources}
    nodes = {node.id: node for node in artifact.nodes}
    referenced = {
        node.target.to
        for node in nodes.values()
        if isinstance(node, Reference) and node.target is not None
    }
    local_labels = {
        node_id: f"Reference target {index}"
        for index, node_id in enumerate(
            (node_id for node_id in nodes if node_id in referenced), start=1
        )
    }
    lines: list[str] = []
    quantity_owners: set[str] | None = None

    def owns_quantity(node_id: str) -> bool:
        nonlocal quantity_owners
        if quantity_owners is None:
            quantity_owners = {
                quantity.owner for quantity in infer_quantities(artifact.nodes, sources)
            }
        return node_id in quantity_owners

    def line(depth: int, text: str) -> None:
        lines.append("  " * depth + text)

    def evidence(anchors: tuple[Anchor, ...], *, penalty: bool = False) -> str:
        spans: list[Anchor] = []
        for span in anchors:
            if spans and span.source_id == spans[-1].source_id != REVIEW_SOURCE_ID:
                previous = spans[-1]
                overlap = previous.start <= span.end and span.start <= previous.end
                if overlap or (
                    penalty
                    and previous.end < span.start
                    and is_penalty_glue(
                        sources[span.source_id][previous.end : span.start]
                    )
                ):
                    spans[-1] = Anchor(
                        source_id=span.source_id,
                        start=min(previous.start, span.start),
                        end=max(previous.end, span.end),
                    )
                    continue
            spans.append(span)
        excerpts = [
            " ".join(sources[span.source_id][span.start : span.end].decode().split())
            for span in spans
        ]
        if penalty and spans and spans[-1].source_id != REVIEW_SOURCE_ID:
            last = spans[-1]
            # a notation body may end here even when the statutory sentence continues
            suffix = _CLAUSE_PUNCTUATION.match(sources[last.source_id], last.end)
            if suffix and has_penalty_wording(excerpts[-1]):
                excerpts[-1] += suffix[1].decode()
        return " … ".join(dict.fromkeys(text for text in excerpts if text))

    def wording_after_cue(
        anchors: tuple[Anchor, ...], *cues: str, penalty: bool = False
    ) -> str:
        first, *rest = anchors
        if first.source_id == REVIEW_SOURCE_ID and evidence((first,)) in cues:
            return evidence(tuple(rest))
        return evidence(anchors, penalty=penalty)

    def prose(depth: int, text: str) -> None:
        matches = list(_COMPARISON.finditer(text))
        if len(matches) != 1:
            line(depth, text)
            return
        (found,) = matches
        before = text[: found.start()].rstrip()
        if before:
            line(depth, before)
            depth += 1
        line(depth, _COMPARE_PHRASES[found[0].lower()])
        line(depth + 1, text[found.end() :].lstrip())

    def render_reference(node: Reference, depth: int) -> None:
        line(depth, evidence(node.anchors))
        if node.target:
            line(depth, f"See {local_labels[node.target.to]}")
        elif node.resolution == "outside_selection":
            line(depth, "Outside this selection")
        else:
            line(depth, "Unresolved in this selection")

    def render(node: Node, depth: int, *, nested: bool = False) -> None:
        if node.id in local_labels:
            line(depth, local_labels[node.id])
            depth += 1
        if isinstance(node, Conditional):
            line(depth, "IF")
            render(nodes[node.condition.to], depth + 1)
            line(depth, "THEN")
            render(nodes[node.then.to], depth + 1)
            if node.otherwise:
                line(depth, "ELSE")
                render(nodes[node.otherwise.to], depth + 1)
        elif isinstance(node, Qualified):
            target = nodes[node.target.to]
            if isinstance(target, Qualified):
                line(depth, SCOPE_KEYWORD)
                render(target, depth + 1)
            else:
                render(target, depth)
            for link in node.modifiers:
                modifier = nodes[link.to]
                if isinstance(modifier, ExceptionModifier):
                    line(depth, "UNLESS")
                    test = nodes[modifier.condition.to]
                    render(test, depth + 1)
                    wording = wording_after_cue(modifier.anchors, "UNLESS", "ONLY IF")
                    if wording and (
                        wording != evidence(test.anchors) or owns_quantity(modifier.id)
                    ):
                        line(depth + 1, "Exception wording")
                        prose(depth + 2, wording)
                else:
                    assert modifier.kind == "subject_to"
                    reference = nodes[modifier.reference.to]
                    assert isinstance(reference, Reference)
                    line(depth, "SUBJECT TO")
                    render_reference(reference, depth + 1)
        elif isinstance(node, (All, Any)):
            if nested:
                line(
                    depth,
                    "All of the following"
                    if node.kind == "all"
                    else "Any of the following",
                )
                depth += 1
            for index, child in enumerate(node.members):
                if index:
                    line(depth, "AND" if node.kind == "all" else "OR")
                render(nodes[child.to], depth + bool(index), nested=True)
        elif isinstance(node, Not):
            line(depth, "NOT")
            render(nodes[node.operand.to], depth + 1, nested=True)
        elif isinstance(node, Effect):
            mode = node.mode.upper()
            line(depth, mode)
            prose(
                depth + 1,
                wording_after_cue(node.anchors, mode, penalty=node.mode != "prohibit"),
            )
        elif isinstance(node, Definition):
            prose(depth, evidence(node.term))
            line(depth, node.mode.upper())
            prose(depth + 1, evidence(node.meaning))
        elif isinstance(node, Atom):
            prose(depth, evidence(node.anchors))
        elif isinstance(node, Issue):
            line(depth, "ISSUE")
            line(depth + 1, node.reason)
            line(depth + 1, evidence(node.anchors))
        else:
            raise CompilerError(
                Diagnostic(
                    "REVIEW_FORMAT",
                    f"Cannot format a standalone {node.kind} node.",
                    node_id=node.id,
                )
            )
        if isinstance(node, (Atom, Definition, Effect)):
            for link in node.references:
                reference = nodes[link.to]
                assert isinstance(reference, Reference)
                line(depth + 1, "Source reference")
                render_reference(reference, depth + 2)

    for root in artifact.roots:
        if lines:
            lines.append("")
        render(nodes[root], 0)
    return "\n".join(lines) + "\n"
