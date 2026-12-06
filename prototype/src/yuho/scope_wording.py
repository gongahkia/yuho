"""Validate local relationships that exact quotations alone cannot establish."""

import re
from collections.abc import Iterator

from .ast import (
    Any,
    Artifact,
    Atom,
    Conditional,
    Definition,
    Effect,
    EnrichedArtifact,
    ExceptionModifier,
    Issue,
    Node,
    Qualified,
    Reference,
    TemporalModifier,
)
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS
from .modal import complete_simple_test
from .record_scope import record_body
from .rule_passage import Passage
from .source import Anchor, Source
from .temporal_scope import sentence_regions

EVEN_IF = re.compile(r"\beven\s+if\b", re.I)
_DISJUNCTION = re.compile(r"\bor\b", re.I)
_OTHER_CONNECTIVE = re.compile(r"\b(?:and|nor|either|whether|whichever|only)\b", re.I)
_LEADING_GUARD = re.compile(
    r"(?:if|when|where)\s+(?P<guard>[^,;.!?]+),\s+[^,;.!?]+\.",
    re.I,
)
_SHARED_SUBJECT = re.compile(
    r"(?P<subject>(?:the|an?|each|every|any)\s+[\w’'‑-]+"
    r"(?:\s+[\w’'‑-]+){0,5}?)\s+"
    r"(?:denies|declines|objects|fails|refuses|does\s+not|has\s+not)\b",
    re.I,
)
_SHARED_PREDICATE = re.compile(
    r"(?:does\s+not|has\s+not|fails\s+to|refuses\s+to)\s+\S", re.I
)
_NESTED_TIME = re.compile(
    r"\b(?:presum(?:e[sd]?|ing)|deem(?:s|ed|ing)?|find(?:s|ing)?|found)\s+"
    r"that\s+[^,;.!?—–]+,\s*"
    r"(?P<time>(?:when|while|before|after|at\s+the\s+time(?:\s+when)?)\s+[^,;.!?—–]+),"
    r"\s*[^,;.!?—–]+",
    re.I,
)
_BEFORE_CONCESSION = re.compile(r"[^,;.!?—–]*?(?:,\s*)?\Z")
_COORDINATED_HEAD = re.compile(r"(?:\([a-z]{1,3}\)|and|but)\s+", re.I)
_DEFINITION_JOIN = re.compile(r"\s+and\s+(?:includes?|means?|excludes?)\b", re.I)
_OPENING_TEST = re.compile(r"(?:if|when|where|unless|once)\b", re.I)
_UNFINISHED_EFFECT = re.compile(r"\b(?:may|must|shall)(?:\s+not)?\Z", re.I)


def _alternatives(
    sentence: Passage,
) -> tuple[Passage, Passage, Passage, Passage | None] | None:
    match = _LEADING_GUARD.fullmatch(sentence.text)
    if match is None or _OTHER_CONNECTIVE.search(match["guard"]):
        return None
    options = list(_DISJUNCTION.finditer(match["guard"]))
    if len(options) != 1:
        return None
    (connector,) = options
    guard = sentence.slice(*match.span("guard"))
    left, right = guard.slice(0, connector.start()), guard.slice(connector.end())
    subject = None
    if not (complete_simple_test(left.text) and complete_simple_test(right.text)):
        shared = _SHARED_SUBJECT.match(left.text)
        if shared is None or not _SHARED_PREDICATE.match(right.text):
            return None
        subject = left.slice(*shared.span("subject"))
    return guard, left, right, subject


def has_scope_wording(source: Source) -> bool:
    return bool(
        EVEN_IF.search(source.text)
        or _NESTED_TIME.search(source.text)
        or (
            _DISJUNCTION.search(source.text)
            and any(
                len(sentence.text) <= MAX_RULE_CHARACTERS and _alternatives(sentence)
                for sentence in sentence_regions(source.text)
            )
        )
    )


def _leaf_wording(node: Node) -> tuple[Anchor, ...]:
    if isinstance(node, Definition):
        return node.meaning
    return node.anchors if isinstance(node, (Effect, Atom)) else ()


def _consequences(node: Node, nodes: dict[str, Node]) -> Iterator[Effect]:
    while isinstance(node, (Qualified, Conditional)):
        if isinstance(node, Conditional):
            if node.otherwise:
                yield from _consequences(nodes[node.otherwise.to], nodes)
            node = nodes[node.then.to]
        else:
            node = nodes[node.target.to]
    if isinstance(node, Effect):
        yield node


def _matches_alternatives(
    test: Node,
    left: Anchor,
    right: Anchor,
    subject: Anchor | None,
    nodes: dict[str, Node],
) -> bool:
    if isinstance(test, Atom):
        return any(_contains(a, left) and _contains(a, right) for a in test.anchors)
    if not isinstance(test, Any) or len(test.members) != 2:
        return False
    for member, branch, other in zip(
        test.members, (left, right), (right, left), strict=True
    ):
        child = nodes[member.to]
        if not (
            isinstance(child, Atom)
            and any(_contains(a, branch) for a in child.anchors)
            and any(_contains(a, branch) for a in member.anchors)
            and not any(_contains(a, other) for a in child.anchors)
        ):
            return False
        if (
            subject is not None
            and branch == right
            and not any(_contains(a, subject) for a in child.anchors)
        ):
            return False
    return True


def _contains(outer: Anchor, inner: Anchor) -> bool:
    return (
        outer.source_id == inner.source_id
        and outer.start <= inner.start < inner.end <= outer.end
    )


def _overlaps(left: Anchor, right: Anchor) -> bool:
    return (
        left.source_id == right.source_id
        and left.start < right.end
        and right.start < left.end
    )


def check_scope_wording(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> frozenset[str]:
    concessions = tuple(EVEN_IF.finditer(source.text))
    embedded_times = tuple(_NESTED_TIME.finditer(source.text))
    sentences = (
        sentence_regions(source.text) if _DISJUNCTION.search(source.text) else ()
    )
    if not (concessions or embedded_times or sentences):
        return frozenset()
    nodes = {node.id: node for node in artifact.nodes}
    withheld = (
        *excluded,
        *(
            a
            for node in nodes.values()
            if isinstance(node, Issue)
            for a in node.anchors
        ),
    )
    offsets = [0]
    for char in source.text:
        offsets.append(offsets[-1] + len(char.encode()))

    def anchor(start: int, end: int) -> Anchor:
        return Anchor(source_id=source.id, start=offsets[start], end=offsets[end])

    def span(passage: Passage) -> Anchor:
        return anchor(passage.start, passage.start + len(passage.text))

    def reject(extent: Anchor, reason: str) -> None:
        raise CompilerError(
            Diagnostic(
                "EVIDENCE_SCOPE",
                f"{reason} See source bytes [{extent.start}, {extent.end}).",
                source_id=source.id,
            )
        )

    relationships = tuple(
        (link.to, (*link.anchors, *nodes[link.to].anchors))
        for node in nodes.values()
        if (
            link := node.condition
            if isinstance(node, (Conditional, ExceptionModifier))
            else node.event
            if isinstance(node, TemporalModifier)
            else None
        )
        is not None
    )
    raw = source.original_bytes()

    def used_as_separate_test(topic: Anchor, owner: str | None = None) -> bool:
        return any(
            any(_overlaps(a, topic) for a in anchors)
            and (
                target != owner
                or not any(
                    a.start < topic.start
                    and a.source_id == source.id
                    and _OPENING_TEST.match(source.recover_text(a).lstrip())
                    for a in anchors
                )
            )
            for target, anchors in relationships
        )

    def preserve(wording: Anchor, topic: Anchor, *, message: str) -> None:
        if any(_contains(a, wording) for a in withheld):
            return
        if any(
            any(_contains(a, wording) for a in _leaf_wording(node))
            and not used_as_separate_test(topic, node.id)
            for node in nodes.values()
        ):
            return
        reject(topic, message)

    def linked_concession(head: Anchor, topic: Anchor) -> bool:
        # A cited explanatory state can keep the concession separate from
        # the real condition, provided its local reference names that rule.
        if used_as_separate_test(topic):
            return False
        return any(
            isinstance(ref := nodes[link.to], Reference)
            and ref.resolution == "local"
            and ref.target is not None
            and any(_contains(a, topic) for a in (*link.anchors, *ref.target.anchors))
            and isinstance(rule := nodes[ref.target.to], Conditional)
            and rule.otherwise is None
            and any(
                a.source_id == source.id
                and a.start > topic.end
                and raw[topic.end : a.start].decode().strip() == ","
                and _OPENING_TEST.match(source.recover_text(a).lstrip())
                for a in rule.condition.anchors
            )
            and any(
                _contains(a, head)
                for effect in _consequences(nodes[rule.then.to], nodes)
                for a in effect.anchors
            )
            for node in nodes.values()
            if isinstance(node, Effect)
            and node.mode == "state"
            and any(_contains(a, topic) for a in node.anchors)
            for link in node.references
        )

    for match in concessions:
        # Include the concession's predicate and adjacent governing wording.
        # A bare cue or a conditional parent spanning both pieces is insufficient.
        earliest = max(0, match.start() - MAX_RULE_CHARACTERS)
        latest = match.end() + MAX_RULE_CHARACTERS
        prefix = _BEFORE_CONCESSION.search(source.text[earliest : match.start()])
        tail = re.match(r"[^,;.!?—–]+", source.text[match.end() : latest])
        if tail is None or not tail[0].strip():
            cue = anchor(*match.span())
            if not any(_contains(a, cue) for a in withheld):
                reject(cue, "The concession is missing the circumstance it introduces.")
            continue
        end = match.end() + len(tail[0].rstrip())
        start = match.start()
        head = record_body(prefix[0].rstrip().removesuffix(",")) if prefix else None
        if prefix and head and head.text:
            if join := _COORDINATED_HEAD.match(head.text):
                head = head.slice(join.end())
            start = earliest + prefix.start() + head.start
        predicate_end = end
        if head is None or not head.text or _UNFINISHED_EFFECT.search(head.text):
            suffix = re.match(r"\s*,\s*[^,;.!?—–]+", source.text[end:latest])
            if suffix:
                end += len(suffix[0].rstrip())
        topic = anchor(match.start(), predicate_end)
        if (
            start < match.start()
            and head
            and linked_concession(anchor(start, start + len(head.text)), topic)
        ):
            continue
        if join := _DEFINITION_JOIN.search(source.text, match.end(), predicate_end):
            meaning = anchor(match.start(), join.start())
            if any(
                isinstance(node, Definition)
                and any(_contains(a, anchor(start, end)) for a in node.anchors)
                and any(_contains(a, meaning) for a in node.meaning)
                and not used_as_separate_test(topic)
                for node in nodes.values()
            ):
                continue
        preserve(
            anchor(start, end),
            topic,
            message="Keep the full concession with the wording it qualifies.",
        )

    for match in embedded_times:
        preserve(
            anchor(*match.span()),
            anchor(*match.span("time")),
            message="Keep the embedded time on the fact being presumed, deemed or found.",
        )

    verified_guards = set()
    for sentence in sentences:
        if len(sentence.text) > MAX_RULE_CHARACTERS or not (
            parts := _alternatives(sentence)
        ):
            continue
        extent = span(sentence.slice(0, -1))
        if any(_contains(a, extent) for a in withheld):
            continue
        guard, left, right, subject = parts
        guard_span, left_span, right_span = span(guard), span(left), span(right)
        shared = span(subject) if subject is not None else None
        consequence = anchor(guard_span.end, extent.end)
        affected = {
            node.id
            for node in nodes.values()
            if isinstance(node, Effect)
            and any(_overlaps(a, consequence) for a in node.anchors)
        }
        accounted = set()
        for rule in nodes.values():
            if (
                isinstance(rule, Conditional)
                and rule.otherwise is None
                and all(
                    any(_contains(a, branch) for a in rule.condition.anchors)
                    for branch in (left_span, right_span)
                )
                and _matches_alternatives(
                    nodes[rule.condition.to], left_span, right_span, shared, nodes
                )
            ):
                owners = {
                    effect.id for effect in _consequences(nodes[rule.then.to], nodes)
                }
                if owners & affected:
                    accounted.update(owners)
                    verified_guards.add(rule.condition.to)
        if not affected or not affected <= accounted:
            reject(
                guard_span,
                "Keep each written alternative in the condition on its own consequence.",
            )
    return frozenset(verified_guards)
