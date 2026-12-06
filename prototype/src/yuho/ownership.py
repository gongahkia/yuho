"""Compare source-local relationships with evidence on the validated AST."""

from itertools import accumulate

from .ast import ExceptionModifier, Link, Node, TemporalModifier, containment
from .rule_passage import Passage
from .source import Anchor, Source


def contains(outer: Anchor, inner: Anchor) -> bool:
    return (
        outer.source_id == inner.source_id
        and outer.start <= inner.start < inner.end <= outer.end
    )


def overlaps(left: Anchor, right: Anchor) -> bool:
    return (
        left.source_id == right.source_id
        and left.start < right.end
        and right.start < left.end
    )


class SourceRanges:
    def __init__(self, source: Source):
        self.source = source
        self.raw = source.original_bytes()
        self.offsets = list(
            accumulate((len(c.encode()) for c in source.text), initial=0)
        )

    def span(self, part: Passage) -> Anchor:
        return Anchor(
            source_id=self.source.id,
            start=self.offsets[part.start],
            end=self.offsets[part.start + len(part.text)],
        )

    def covers(self, anchors: tuple[Anchor, ...], part: Anchor) -> bool:
        """Allow consecutive excerpts to divide a phrase only at whitespace."""
        cursor = part.start
        for anchor in anchors:
            if not overlaps(anchor, part) or anchor.end <= cursor:
                continue
            if self.raw[cursor : anchor.start].decode().strip():
                return False
            cursor = anchor.end
            if cursor >= part.end:
                return True
        return False


def modifier_borrows(nodes: dict[str, Node], extent: Anchor) -> bool:
    """Check the exception condition or timing event, including its clickable links."""

    def borrows(link: Link) -> bool:
        child = nodes[link.to]
        if any(
            contains(extent, a) or contains(a, extent)
            for a in (*link.anchors, *child.anchors)
        ):
            return True
        return any(
            borrows(edge)
            for role, edge in containment(child)
            if role in {"member", "operand"}
        )

    return any(
        borrows(node.condition)
        if isinstance(node, ExceptionModifier)
        else borrows(node.event)
        for node in nodes.values()
        if isinstance(node, (ExceptionModifier, TemporalModifier))
    )
