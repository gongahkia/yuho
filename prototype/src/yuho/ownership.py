"""Compare source-local relationships with evidence on the validated AST."""

import re
from itertools import accumulate, pairwise
from typing import NoReturn

from .ast import (
    Artifact,
    Atom,
    Conditional,
    Effect,
    EnrichedArtifact,
    ExceptionModifier,
    Issue,
    Link,
    Node,
    Reference,
    TemporalModifier,
    containment,
)
from .citations import SUBSECTION_ID
from .diagnostics import CompilerError, Diagnostic
from .effect_force import check_effect_force
from .modal import MODAL_VERB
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


def _omission(
    leaf: Atom | Effect, source: Source, lo: int, hi: int, *, link: bool = False
) -> NoReturn:
    words = source.original_bytes()[lo:hi].decode()
    start = hi - len(words.lstrip().encode())
    end = lo + len(words.rstrip().encode())
    phrase = " ".join(words.split())
    if len(phrase) > 100:
        phrase = phrase[:97] + "…"
    role = "condition" if isinstance(leaf, Atom) else "consequence"
    if link:
        role += " link"
    raise CompilerError(
        Diagnostic(
            "EVIDENCE_SCOPE",
            f"The {role} omits “{phrase}” at bytes [{start}, {end}). "
            "Keep these words with their governing rule.",
            node_id=leaf.id,
            source_id=source.id,
        )
    )


def check_link_quotations(nodes: tuple[Node, ...], source: Source) -> None:
    """Words inside a continuous child quotation matter on its link too."""
    children = {n.id: n for n in nodes}
    raw = source.original_bytes()
    for rule in nodes:
        if not isinstance(rule, Conditional):
            continue
        test = children[rule.condition.to]
        for role, link in containment(rule):
            leaf = children[link.to]
            if not isinstance(leaf, (Atom, Effect)):
                continue
            for left, right in pairwise(link.anchors):
                lo, hi = left.end, right.start
                if lo >= hi or not any(
                    contains(a, left) and contains(a, right) for a in leaf.anchors
                ):
                    continue
                gap = raw[lo:hi].decode()
                if not re.search(r"\w", gap):
                    continue
                # An actor and its action can straddle the same rule's test.
                if role == "then" and all(
                    a.end <= b.start
                    and re.fullmatch(r"[\s,]*", raw[a.end : b.start].decode())
                    for a, b in pairwise((left, *test.anchors, right))
                ):
                    continue
                _omission(leaf, source, lo, hi, link=True)


def check_interrupted_claims(
    nodes: tuple[Node, ...], source: Source, verified: tuple[Anchor, ...]
) -> None:
    """A parent quotation cannot account for words cut out of a test or effect."""
    if not all(
        isinstance(n, (Atom, Effect, Conditional, Reference, Issue)) for n in nodes
    ):
        return
    leaves = [n for n in nodes if isinstance(n, (Atom, Effect))]
    if all(len(n.anchors) == 1 for n in leaves):
        return
    # Only inspect an uninterrupted omission. A gap containing another leaf
    # (e.g. an embedded condition) needs the corresponding ownership proof.
    spans = sorted(
        (a.start, a.end)
        for n in nodes
        if isinstance(n, (Atom, Effect, Issue))
        for a in n.anchors
    )
    gaps = set()
    cursor = spans[0][1]
    for start, end in spans[1:]:
        if start > cursor:
            gaps.add((cursor, start))
        cursor = max(end, cursor)
    # A repeated lead can straddle a gap in its sibling's copy. Sharing
    # the lead does not license shortening it in just one statement.
    effects = [a for n in leaves if isinstance(n, Effect) for a in n.anchors]
    raw = source.original_bytes()
    for leaf in leaves:
        for left, right in pairwise(leaf.anchors):
            lo, hi = left.end, right.start
            if lo >= hi or any(v.start <= lo and hi <= v.end for v in verified):
                continue
            if (lo, hi) not in gaps and not (
                isinstance(leaf, Effect)
                and any(a.start <= left.start and right.end <= a.end for a in effects)
                and not any(lo <= start < stop <= hi for start, stop in spans)
            ):
                continue
            words = raw[lo:hi].decode()
            if (
                not re.search(r"\w", words)
                or re.search(r"[.!?](?:\s|$)", words)
                or re.fullmatch(
                    r"\s*(?:[—–:]|;(?:\s+(?:and|or))?)\s*\((?:[a-z]{1,2}|[0-9]+)\)\s*",
                    words,
                    re.IGNORECASE,
                )
                or (
                    source.recover_text(left).casefold() in {"and", "or"}
                    and re.fullmatch(r"\s*\([a-z]{1,2}\)\s*", words, re.IGNORECASE)
                )
                or (
                    words.strip().casefold() == "who"
                    and any(start < left.start and stop == lo for start, stop in spans)
                )
            ):
                continue
            _omission(leaf, source, lo, hi)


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


def _unquoted_end(
    ranges: SourceRanges,
    leaf: Atom | Effect,
    start: int,
    stop: int,
    *,
    between: bool = False,
    link: bool = False,
) -> None:
    """A conditional may cite its connective separately from its two leaves."""
    if start >= stop:
        return
    words = ranges.raw[start:stop].decode()
    if between and re.fullmatch(
        r"\s*,?\s*(?:then|if|when|where|(?:which|that|who)\s+(?:is|are)|"
        r"in\s+(?:(?:a|any|the)\s+)?cases?\s+(?:in\s+which|where))\s*",
        words,
        re.IGNORECASE,
    ):
        return
    words = words.rstrip(" \r\n\t,;.")
    if re.search(r"\w", words):
        _omission(leaf, ranges.source, start, start + len(words.encode()), link=link)


def _check_shortened_link(
    ranges: SourceRanges, leaf: Atom | Effect, evidence: tuple[Anchor, ...]
) -> None:
    if not evidence or evidence[:-1] != leaf.anchors[:-1]:
        return
    link = evidence[-1]
    claim = leaf.anchors[-1]
    if (
        link.start == claim.start
        and link.end < claim.end
        and not re.fullmatch(
            r"(?:if|when|where|then)", ranges.source.recover_text(link), re.IGNORECASE
        )
    ):
        _unquoted_end(ranges, leaf, link.end, claim.end, link=True)


def _check_sentence_end(
    ranges: SourceRanges, span: Anchor, nodes: tuple[Node, ...]
) -> None:
    """A shared parent cannot supply the final words of a child claim."""
    end = max(
        (
            a.end
            for node in nodes
            if not isinstance(node, Conditional)
            for a in node.anchors
            if overlaps(span, a)
        ),
        default=0,
    )
    if end > span.end:
        return
    closing = {
        node.id: node
        for node in nodes
        if isinstance(node, (Atom, Effect)) and node.anchors[-1].end == end
    }
    if not closing:
        return
    _unquoted_end(ranges, next(iter(closing.values())), end, span.end)
    for node in nodes:
        if isinstance(node, Conditional):
            for _, link in containment(node):
                if leaf := closing.get(link.to):
                    _check_shortened_link(ranges, leaf, link.anchors)


def _check_effect_boundary(ranges: SourceRanges, root: Effect, span: Anchor) -> None:
    source = ranges.source
    # An opening adjunct ending at the comma limits the whole
    # statement. A subsection number alone supplies no such limit.
    start = root.anchors[0].start
    if span.start < start and root.anchors[-1].end <= span.end:
        prefix = ranges.raw[span.start : start].decode().rstrip()
        if (
            len(root.anchors) == 1
            and MODAL_VERB.search(prefix)
            and prefix.endswith(("“", "‘", '"'))
            and ranges.raw[root.anchors[0].end : span.end]
            .decode()
            .lstrip()
            .startswith(("”", "’", '"'))
        ):
            raise CompilerError(
                Diagnostic(
                    "EVIDENCE_SCOPE",
                    "The quoted words alone cannot establish the rule. Keep the actor, force and "
                    f"complete action at bytes [{span.start}, {span.end}).",
                    node_id=root.id,
                    source_id=source.id,
                )
            )
        if prefix.endswith(",") and re.search(r"\w", prefix):
            _omission(root, source, span.start, start)
    if span.start < (end := root.anchors[-1].end) <= span.end:
        _unquoted_end(ranges, root, end, span.end)


def sentence_body(sentence: Passage) -> Passage:
    # Only after proving the sentence boundary may a wrapped number be
    # separated from the statement without changing its source position.
    marker = re.match(rf"{SUBSECTION_ID}\s+", sentence.text)
    return sentence.slice(marker.end()) if marker else sentence


def check_assertion_boundaries(
    artifact: Artifact | EnrichedArtifact,
    source: Source,
    sentences: tuple[Passage, ...],
    excluded: tuple[Anchor, ...],
) -> None:
    """Check the ending even when the rest has several possible owners."""
    if not sentences or not all(
        isinstance(n, (Atom, Effect, Conditional, Reference, Issue))
        for n in artifact.nodes
    ):
        return
    nodes = {n.id: n for n in artifact.nodes}
    ranges = SourceRanges(source)
    for sentence in sentences:
        span = ranges.span(sentence_body(sentence))
        if any(overlaps(span, a) for a in excluded):
            continue
        owners = [
            nodes[key]
            for key in artifact.roots
            if any(overlaps(span, a) for a in nodes[key].anchors)
        ]
        if not owners:
            continue
        root = owners[0]
        if len(owners) == 1 and isinstance(root, Effect):
            _check_effect_boundary(ranges, root, span)
            if all(contains(span, a) for a in root.anchors):
                check_effect_force(source, root)
            continue
        _check_sentence_end(ranges, span, artifact.nodes)
        if len(owners) != 1 or not isinstance(root, Conditional) or root.otherwise:
            continue
        test, effect = nodes[root.condition.to], nodes[root.then.to]
        if isinstance(effect, Effect) and all(
            contains(span, a) for a in effect.anchors
        ):
            check_effect_force(source, effect)
        if not (
            isinstance(test, Atom)
            and isinstance(effect, Effect)
            and len(test.anchors) == len(effect.anchors) == 1
            and contains(span, guard := test.anchors[0])
            and contains(span, outcome := effect.anchors[0])
        ):
            continue
        first: Atom | Effect
        second: Atom | Effect
        if guard.end <= outcome.start:
            first, second = test, effect
        elif outcome.end <= guard.start:
            first, second = effect, test
        else:
            continue
        _unquoted_end(
            ranges, first, first.anchors[0].end, second.anchors[0].start, between=True
        )
        _unquoted_end(ranges, second, second.anchors[0].end, span.end)
        _check_shortened_link(ranges, test, root.condition.anchors)
        _check_shortened_link(ranges, effect, root.then.anchors)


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
