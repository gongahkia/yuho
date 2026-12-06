"""Verify an interrupted qualification on coordinated statutory conduct."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import IntFlag, auto

from .ast import (
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
    Effect,
    EnrichedArtifact,
    Issue,
    Link,
    Node,
    Not,
    Qualified,
    SanctionGroup,
)
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS
from .modal import EffectMode, effect_mode
from .ownership import SourceRanges, contains, modifier_borrows, overlaps
from .rule_passage import Capture, Passage
from .source import Anchor, Source

# Only the local relative clause and its consequence need known boundaries.
# The opening of the provision and the wording following liability are free.
_HEAD = r"[a-z]{2,}s(?:\s+to\s+(?:be\s+)?[a-z]+)?"
_QUALIFICATION = (
    r"(?:(?:with(?:out)?|in\s+the\s+absence\s+of)\s+"
    r"(?:(?:the|a|an|any|prior|written|express|lawful|reasonable|proper)\s+)*"
    r"(?:consent|permission|authority|authorisation|authorization|approval|excuse|licence)\b"
    r"|(?:knowing|intending|having\s+reason\s+to\s+believe)\s+that\b)"
    r"[^,;.!?—–]*"
)
_QUALIFIED = r",\s*(?P<qualification>" + _QUALIFICATION + r"),\s*"
_INTRO = re.compile(r"\bwho(?:ever)?\b", re.IGNORECASE)
_OBJECT = r"(?:an?|any|the|that|such|every|another)\s+[^,;.!?—–]+?"
_OUTCOME = (
    r"(?P<outcome>(?:is\s+guilty\s+of|shall\s+be\s+guilty\s+of|commits)\s+an?\s+offence"
    r"|(?:may|must|shall)\s+(?:not\s+)?(?!(?:be|have|not)\b)[a-z]+)"
)
_END = rf",?\s+{_OUTCOME}\b"
# An explicit second object belongs only to its own act. With two bare
# heads, the sole object following the second head is shared.
_PAIR = rf"(?P<first>{_HEAD})(?:\s+(?P<first_object>{_OBJECT}))?\s+(?P<join>or|and)"
_LAST = rf"(?P<second>{_HEAD})\s+(?P<object>{_OBJECT})"
_SHARED = re.compile(_QUALIFIED + _PAIR + r"\s+" + _LAST + _END, re.IGNORECASE)
_LOCAL = re.compile(r"\s+" + _PAIR + _QUALIFIED + _LAST + _END, re.IGNORECASE)
_OTHER_RULE = re.compile(
    r"\b(?:who|whoever|whom|which|if|whether|when|where|may|must|shall|commits|guilty|unless|except|otherwise)\b"
    r"|\s+that\b",
    re.IGNORECASE,
)
_QUOTED = re.compile(r'“[^”]*(?:”|$)|"[^"]*(?:"|$)|‘[^’]*(?:’|$)')
_QUESTION = re.compile(
    r"\b(?P<force>may|must|shall)\s+(?:state|say|decide|determine|record|consider|ask|specify|indicate)\s+whether\b[^;.!?]*\Z",
    re.IGNORECASE,
)
_BEARER = re.compile(
    r"\b(?:no|any|every|each|the|an?)(?:\s+[\w’'‑-]+){1,4}\s*\Z", re.IGNORECASE
)
_LEADING = re.compile(
    r"(?<![\w’'-])(?P<test>(?:if|when|where|(?:on|upon)\s+(?:an?|the)\s+(?:request|application))"
    r"\s+[^.,;:!?]+),\s*(?:(?:no|any|every|each|the|an?)\s+[\w’'‑-]+(?:\s+[\w’'‑-]+){0,3}\s*)?\Z",
    re.IGNORECASE,
)
_MODAL_OUTCOME = re.compile(
    r"(?P<force>may|(?:shall|must)(?:\s+not)?)\s+(?P<action>[^,;.!?]+)", re.IGNORECASE
)
_PENALTY = re.compile(
    r"\s+(?:and\s+)?(?:shall\s+be|is)\s+liable\b[^;.!?]*", re.IGNORECASE
)


class _Part(IntFlag):
    NONE = 0
    QUALIFICATION = auto()
    FIRST = auto()
    SECOND = auto()
    OBJECT = auto()
    LOCAL_CONJUNCT = auto()
    PREREQUISITE = auto()


@dataclass(frozen=True)
class _Conduct:
    qualification: Anchor
    first: Anchor
    second: Anchor
    object: Anchor | None
    join: Anchor
    outcome: Anchor
    mode: EffectMode
    prerequisite: Anchor | None
    question: Anchor | None
    penalty: Anchor | None
    wording: Anchor
    either: bool
    shared: bool
    closed: bool


def _conduct(text: str, ranges: SourceRanges) -> Iterator[_Conduct]:
    passage = Passage(0, text)
    quotes = iter(_QUOTED.finditer(text))
    quote = next(quotes, None)
    for intro in _INTRO.finditer(text):
        while quote and quote.end() <= intro.start():
            quote = next(quotes, None)
        if quote and quote.start() <= intro.start():
            continue
        end = intro.start() + MAX_RULE_CHARACTERS
        for pattern in (_SHARED, _LOCAL):
            match = pattern.match(text, intro.end(), end)
            if not match or (quote and quote.start() < match.end()):
                continue
            if _OTHER_RULE.search(match["object"]) or _OTHER_RULE.search(
                match["first_object"] or ""
            ):
                continue
            parts = Capture(passage, match)
            a, b = parts["first"], parts["second"]
            obj: Anchor | None = ranges.span(parts["object"])
            if match["first_object"]:
                a = passage.slice(a.start, match.end("first_object"))
                b = passage.slice(b.start, match.end("object"))
                obj = None
            start = max(0, intro.start() - MAX_RULE_CHARACTERS)
            leading = _LEADING.search(text, start, intro.start())
            question = _QUESTION.search(text, start, intro.start())
            mode: EffectMode = "state"
            if question:
                mode = "permit" if question["force"].lower() == "may" else "require"
            elif "offence" not in match["outcome"].lower():
                modal = _MODAL_OUTCOME.match(text, match.start("outcome"), end)
                bearer = _BEARER.search(text, start, intro.start())
                if not modal or (not bearer and intro[0].lower() != "whoever"):
                    continue
                read_mode = effect_mode(
                    bearer[0].strip() if bearer else intro[0],
                    modal["force"],
                    modal["action"],
                )
                if read_mode is None:
                    continue
                mode = read_mode
            penalty = _PENALTY.match(text, match.end())
            # Only a fully bounded generic bearer and a closed offence may attest
            # a complete group. Other sentences still receive the local check.
            sentence_start = max(
                text.rfind(mark, start, intro.start()) for mark in ".!?"
            )
            prefix_start = max(start, sentence_start + 1)
            prefix = text[prefix_start : intro.start()]
            if leading:
                prior = text[prefix_start : leading.start()]
                prefix = (
                    text[leading.end("test") : intro.start()].lstrip().removeprefix(",")
                )
            else:
                prior = ""
            bearer = re.fullmatch(
                r"\s*(?:\(\d+[A-Z]?\)\s*)?(?P<person>(?:any|a|every|each)\s+person\s+)?",
                prefix,
                re.IGNORECASE,
            )
            closed = (
                (not start or sentence_start >= start)
                and re.fullmatch(r"\s*(?:\(\d+[A-Z]?\)\s*)?", prior) is not None
                and bearer is not None
                and (
                    bool(bearer["person"])
                    if intro[0].lower() == "who"
                    else not bearer["person"]
                )
                and re.match(r"\s*\.", text[match.end() : end]) is not None
            )
            yield _Conduct(
                ranges.span(parts["qualification"]),
                ranges.span(a),
                ranges.span(b),
                obj,
                ranges.span(parts["join"]),
                ranges.span(parts["outcome"]),
                mode,
                ranges.span(passage.slice(*leading.span("test"))) if leading else None,
                ranges.span(passage.slice(question.start(), match.end()))
                if question
                else None,
                ranges.span(passage.slice(*penalty.span())) if penalty else None,
                ranges.span(
                    passage.slice(
                        leading.start() if leading else intro.start(), match.end()
                    )
                ),
                match["join"].lower() == "or",
                pattern is _SHARED,
                closed,
            )
            break


def _combine(left: set[_Part], right: set[_Part]) -> set[_Part]:
    # The fixed local features bound this product independently of AST size.
    return {a | b for a in left for b in right}


@dataclass(frozen=True)
class _Pair:
    kind: str
    left: "_Test"
    right: "_Test"


type _Test = tuple[Anchor, ...] | _Pair


def _verified_tree(
    item: _Conduct, rule: Conditional, nodes: dict[str, Node], ranges: SourceRanges
) -> set[str]:
    """Identify the complete parsed conduct tree at the written liability statement."""
    effect = nodes[rule.then.to]
    if (
        not isinstance(effect, Effect)
        or effect.anchors != (item.outcome,)
        or not item.closed
        or rule.otherwise is not None
        or item.question is not None
        or item.mode != "state"
    ):
        return set()
    suffix = (item.object,) if item.object else ()
    left: _Test = (item.first, *suffix)
    right: _Test = (item.second, *suffix)
    join = "any" if item.either else "all"
    qual: _Test = (item.qualification,)
    tree: _Test = (
        _Pair("all", _Pair(join, left, right), qual)
        if item.shared
        else _Pair(join, left, _Pair("all", right, qual))
    )
    if item.prerequisite:
        tree = _Pair("all", tree, (item.prerequisite,))

    def match(edge: Link, expected: _Test) -> set[str] | None:
        node = nodes[edge.to]
        if isinstance(expected, tuple):
            if (
                isinstance(node, Atom)
                and set(node.anchors) == set(expected)
                and set(edge.anchors) == set(node.anchors)
            ):
                return set()
            return None
        if (
            not isinstance(node, (All, Any))
            or node.kind != expected.kind
            or len(node.members) != 2
            or not all(contains(item.wording, a) for a in node.anchors + edge.anchors)
            or not all(
                ranges.covers(node.anchors, a) and ranges.covers(edge.anchors, a)
                for member in node.members
                for a in member.anchors
            )
        ):
            return None
        for a, b in (node.members, tuple(reversed(node.members))):
            left_groups = match(a, expected.left)
            right_groups = match(b, expected.right)
            if left_groups is not None and right_groups is not None:
                return left_groups | right_groups | {node.id}
        return None

    return match(rule.condition, tree) or set()


def _check(
    artifact: Artifact | EnrichedArtifact, ranges: SourceRanges, item: _Conduct
) -> set[str]:
    nodes = {node.id: node for node in artifact.nodes}
    covered = set()
    withheld = any(
        isinstance(node, Issue)
        and ranges.covers(node.anchors, item.question or item.wording)
        for node in nodes.values()
    )
    qualified = _Part.QUALIFICATION
    first, second = _Part.FIRST, _Part.SECOND
    obj = _Part.OBJECT if item.object is not None else _Part.NONE
    expected = (
        {
            (qualified if item.shared else _Part.NONE) | first | obj,
            qualified | second | obj,
        }
        if item.either
        else {
            qualified
            | first
            | second
            | obj
            | (_Part.NONE if item.shared else _Part.LOCAL_CONJUNCT)
        }
    )

    if item.prerequisite is not None:
        expected = {mask | _Part.PREREQUISITE for mask in expected}

    def reject() -> None:
        raise CompilerError(
            Diagnostic(
                "EVIDENCE_SCOPE",
                f"Keep the qualification at bytes [{item.qualification.start}, {item.qualification.end}) "
                "on its written conduct, with the stated connective and common object.",
                source_id=item.qualification.source_id,
            )
        )

    if modifier_borrows(nodes, item.qualification):
        reject()

    def conjunct_attachment(bits: _Part, *, opaque: bool = False) -> _Part:
        if item.either or not (bits & qualified):
            return bits
        actions = bits & (first | second)
        if item.shared and actions in {first, second}:
            reject()
        if not item.shared:
            if actions == first:
                reject()
            if actions == second or (opaque and actions == first | second):
                return bits | _Part.LOCAL_CONJUNCT
        return bits

    def leaves(anchors: tuple[Anchor, ...]) -> set[_Part]:
        bits = _Part.NONE
        for flag, extent in (
            (qualified, item.qualification),
            (first, item.first),
            (second, item.second),
            (obj, item.object),
            (_Part.PREREQUISITE, item.prerequisite),
        ):
            if extent is not None and ranges.covers(anchors, extent):
                bits |= flag
        if bits & first and bits & second:
            # A leaf can carry an opaque choice only if it quotes the actual join.
            if not any(
                contains(a, item.first) and contains(a, item.second) for a in anchors
            ):
                reject()
            if item.either:
                left = bits & ~second
                return {left if item.shared else left & ~qualified, bits & ~first}
        return {conjunct_attachment(bits, opaque=True)}

    def paths(link: Link) -> set[_Part]:
        test = nodes[link.to]
        if isinstance(test, Atom):
            result = leaves(test.anchors)
        elif isinstance(test, All):
            result = {_Part.NONE}
            for member in test.members:
                result = _combine(result, paths(member))
            result = {conjunct_attachment(bits) for bits in result}
        elif isinstance(test, Any):
            result = set().union(*(paths(member) for member in test.members))
        else:
            if isinstance(test, Not) and any(
                overlaps(a, item.wording) for a in nodes[test.operand.to].anchors
            ):
                reject()
            return {_Part.NONE}

        # Parent or relationship evidence alone cannot introduce a feature.
        # Conversely a proven member's own link must open that test or join.
        if not (
            isinstance(test, (All, Any)) and ranges.covers(link.anchors, item.join)
        ):
            for flag, span in (
                (qualified, item.qualification),
                (first, item.first),
                (second, item.second),
            ):
                if any(mask & flag for mask in result) and not ranges.covers(
                    link.anchors, span
                ):
                    reject()
        return result

    def visit(node: Node, conditions: set[_Part]) -> None:
        if isinstance(node, Conditional):
            target = nodes[node.then.to]
            if (
                isinstance(target, Effect)
                and ranges.covers(target.anchors, item.outcome)
                and not ranges.covers(node.then.anchors, item.outcome)
            ):
                reject()
            visit(target, _combine(conditions, paths(node.condition)))
            if node.otherwise:
                visit(nodes[node.otherwise.to], conditions)
        elif isinstance(node, Qualified):
            visit(nodes[node.target.to], conditions)
        elif isinstance(node, SanctionGroup):
            for member in node.members:
                visit(nodes[member.to], conditions)
        elif isinstance(node, Effect):
            tied = any(overlaps(a, item.outcome) for a in node.anchors)
            outcome = _combine(conditions, leaves(node.anchors))
            if tied:
                if (
                    not ranges.covers(node.anchors, item.outcome)
                    or node.mode != item.mode
                    or (
                        item.question is not None
                        and (
                            not ranges.covers(node.anchors, item.question)
                            or conditions != {_Part.NONE}
                        )
                    )
                    or not outcome.issubset(expected)
                ):
                    reject()
                covered.update(outcome)
            # A separate sanction may inherit the conduct of its offence.
            elif any(bits & (first | second | qualified) for bits in outcome) and (
                item.penalty is None
                or not all(contains(item.penalty, a) for a in node.anchors)
            ):
                reject()

    for root in artifact.roots:
        visit(nodes[root], {_Part.NONE})
    if covered != expected and not (withheld and not covered):
        reject()
    verified: set[str] = set()
    for root_id in artifact.roots:
        rule = nodes[root_id]
        if isinstance(rule, Conditional):
            verified.update(_verified_tree(item, rule, nodes, ranges))
    return verified


def check_conduct_ownership(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> frozenset[str]:
    if not _INTRO.search(source.text):
        return frozenset()
    ranges = SourceRanges(source)
    verified: set[str] = set()
    for item in _conduct(source.text, ranges):
        if not any(contains(a, item.wording) for a in excluded):
            verified.update(_check(artifact, ranges, item))
    return frozenset(verified)


def has_conduct_qualification(source: Source) -> bool:
    return bool(
        _INTRO.search(source.text)
        and next(_conduct(source.text, SourceRanges(source)), None)
    )
