"""Require a source witness for an explicit Boolean split in an operative condition."""

import re
from dataclasses import dataclass
from itertools import pairwise
from typing import Never

from .ast import (
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
    EnrichedArtifact,
    ExceptionModifier,
    Link,
    Node,
    containment,
)
from .diagnostics import CompilerError, Diagnostic
from .group_recovery import complete_group_guard
from .modal import complete_simple_test
from .ownership import contains
from .source import Anchor, Source

_TOKEN = re.compile(r"[\w]+(?:[’'‑-][\w]+)*|[^\w\s]")
_SUBORDINATION = re.compile(
    r"\b(?:if|unless|except|whether|although|despite|without|only|either|both|"
    r"that|who|which|believes?|thinks?|finds?|determines?|satisfied|"
    r"appear(?:s)?\s+to|in\s+the\s+opinion)\b",
    re.IGNORECASE,
)
_ADVERBS = re.compile(r"[^\W\d_]+ly(?:\s+and\s+[^\W\d_]+ly)*", re.IGNORECASE)
_PREPOSITION = re.compile(
    r"(?:with|without|in\s+the\s+absence\s+of)\s+[^,;]+", re.IGNORECASE
)
_AUTHORITY = re.compile(
    r"(?:at\s+the\s+instance|with\s+the\s+(?:\w+\s+)?consent)", re.IGNORECASE
)


def _fail(
    group: All | Any, source: Source, reason: str, *, conflict: bool = False
) -> Never:
    raise CompilerError(
        Diagnostic(
            "EVIDENCE_SCOPE" if conflict else "GROUP_SCOPE_UNVERIFIED",
            reason,
            node_id=group.id,
            source_id=source.id,
        )
    )


@dataclass(frozen=True)
class _Term:
    text: str
    start: int
    end: int


class _Guard:
    """Use positions, so equally spelled words in different branches stay distinct."""

    def __init__(self, source: Source, span: Anchor):
        self.source = source
        self.span = span
        self.raw = source.original_bytes()
        text = self.raw[span.start : span.end].decode()
        offsets = [span.start]
        for char in text:
            offsets.append(offsets[-1] + len(char.encode()))
        self.terms = [
            _Term(m[0].casefold(), offsets[m.start()], offsets[m.end()])
            for m in _TOKEN.finditer(text)
        ]

    def local(self, anchors: tuple[Anchor, ...]) -> bool:
        for a in anchors:
            if contains(self.span, a):
                continue
            # The incoming condition link can include its actual cue or number.
            if (
                a.source_id != self.span.source_id
                or a.start >= self.span.start
                or a.end > self.span.end
            ):
                return False
            if not re.fullmatch(
                r"\s*(?:\(\d+[A-Z]?\)\s*)?(?:(?:if|where|when|unless|except)\s*)?",
                self.raw[a.start : self.span.start].decode(),
                re.IGNORECASE,
            ):
                return False
        return True

    def indices(self, anchors: tuple[Anchor, ...]) -> set[int]:
        return {
            i
            for i, term in enumerate(self.terms)
            if any(
                a.source_id == self.span.source_id
                and a.start <= term.start
                and term.end <= a.end
                for a in anchors
            )
        }

    def phrase(self, ids: set[int]) -> str:
        return self.raw[self.terms[min(ids)].start : self.terms[max(ids)].end].decode()

    def gap(self, left: int, right: int) -> str:
        return self.raw[self.terms[left].end : self.terms[right].start].decode().strip()


@dataclass(frozen=True)
class _Reading:
    words: set[int]
    # The distinguishing words are the evidence a parent needs for this member.
    # The rest can include a repeated actor or object outside the list itself.
    focus: set[int]


def _parallel_heads(
    phrases: list[str], shared: set[int], guard: _Guard, first: int, last: int
) -> bool:
    if all(re.fullmatch(r"[^\W\d_]+ly", s, re.IGNORECASE) for s in phrases):
        return not shared
    if not shared:
        return False
    # For coordinated verbs, share the relative's actual bearer. General prefixes
    # such as "believes that" and "does not" cannot be distributed over a choice.
    if all(re.fullmatch(r"[a-z]+s", s, re.IGNORECASE) for s in phrases):
        before = {i for i in shared if i < first}
        who = next(
            (i for i, term in enumerate(guard.terms[:first]) if term.text == "who"),
            None,
        )
        tail = {i for i in shared if i > last}
        # A short direct object supplies an unambiguous shared complement.
        # Counting phrases, nested objects and subsequent qualifications stay opaque.
        return (
            who is not None
            and bool(before)
            and before == set(range(who))
            and re.fullmatch(
                r"(?:any|every|each|an?|the)\s+[^\W\d_]+",
                guard.phrase(before),
                re.IGNORECASE,
            )
            is not None
            and bool(tail)
            and tail == set(range(last + 1, len(guard.terms)))
            and re.fullmatch(
                r"(?:an?|the|any)\s+[^\W\d_]+", guard.phrase(tail), re.IGNORECASE
            )
            is not None
            and shared == before | tail
        )
    return all(_AUTHORITY.fullmatch(s) for s in phrases) and min(shared) > first


_INCOMPLETE_ARM = re.compile(
    r"\b(?:is|are|was|were|has|have)\s+"
    r"(?:(?:not|still|already|only|also|very)\s+)*"
    r"(?:an?|the|no|neither|either|not|never|still|already|only|also|both|very|"
    r"its|his|her|their|our|my|your|of|to|from|with|without|at|by|for|in|on)\s*$",
    re.IGNORECASE,
)


def incomplete_group_arm(phrase: str) -> bool:
    return _INCOMPLETE_ARM.search(phrase) is not None


def _finite(phrase: str) -> bool:
    return (
        not incomplete_group_arm(phrase)
        and not _SUBORDINATION.search(phrase)
        and not re.search(r"\b(?:and|or|nor)\b", phrase, re.IGNORECASE)
        and re.fullmatch(
            r"(?:[a-z]|it|he|she|they|(?:the|an?|its|his|her|their)\s+[^\W\d_]+)\s+"
            r"(?:is|are|was|were|has|have|opens|closes|exists|expires|dies|arrives|departs)"
            r"(?:\s+(?:(?:not|still|already|an?|the)\s+)?[\w’'-]+)?",
            phrase,
            re.IGNORECASE,
        )
        is not None
        and complete_simple_test(phrase)
    )


class _Proof:
    def __init__(self, guard: _Guard, nodes: dict[str, Node], verified: frozenset[str]):
        self.guard = guard
        self.nodes = nodes
        self.verified = verified

    def member(self, group: All | Any, link: Link, *, top: bool = False) -> _Reading:
        node = self.nodes[link.to]
        if isinstance(node, (All, Any)):
            part = self.group(node, top=top)
        elif isinstance(node, Atom) and all(
            contains(self.guard.span, a) for a in node.anchors
        ):
            words = self.guard.indices(node.anchors)
            part = _Reading(words, words)
        else:
            _fail(
                group,
                self.guard.source,
                "The member is not a complete test inside this governing condition.",
            )
        if not self.guard.local(link.anchors) or not self.guard.local(node.anchors):
            _fail(
                group,
                self.guard.source,
                "The branch or its link quotes outside its governing condition.",
            )
        if not part.focus or not part.focus <= self.guard.indices(link.anchors):
            _fail(
                group,
                self.guard.source,
                "The membership link does not cite its own distinguishing wording.",
            )
        return part

    def group(self, group: All | Any, *, top: bool) -> _Reading:
        guard = self.guard
        if group.id in self.verified:
            ids = guard.indices(group.anchors)
            return _Reading(ids, ids)
        parts = [self.member(group, link) for link in group.members]
        words = set.union(*(p.words for p in parts))
        common = set.intersection(*(p.words for p in parts))
        # Compare only what distinguishes the members; repeated qualifiers in all
        # alternatives must remain attached to them, wherever they occur in the source.
        differences = [p.focus - common for p in parts]
        if not all(differences):
            _fail(
                group,
                guard.source,
                "At least one branch lacks a distinct source occurrence.",
            )
        order = sorted(range(len(parts)), key=lambda i: min(differences[i]))
        ordered = [differences[i] for i in order]
        focus = set.union(*differences)
        if not focus <= guard.indices(group.anchors):
            _fail(
                group,
                guard.source,
                "The group evidence omits wording specific to one of its members.",
            )
        for i, link in enumerate(group.members):
            if guard.indices(link.anchors) & (focus - differences[i]):
                _fail(
                    group,
                    guard.source,
                    "A membership click borrows wording unique to a different member.",
                )

        if top and isinstance(group, All) and self.shared_qualification(group, parts):
            return _Reading(words, focus)

        if any(max(a) >= min(b) for a, b in pairwise(ordered)):
            _fail(
                group,
                guard.source,
                "The members cross each other in the source; their attachment is unresolved.",
            )
        limits = []
        bracketed_groups = set()
        delimiters: set[int] = set()
        for i in order:
            first, last = min(differences[i]), max(differences[i])
            child = self.nodes[group.members[i].to]
            if (
                isinstance(child, (All, Any))
                and first > 0
                and last + 1 < len(guard.terms)
                and guard.terms[first - 1].text == "("
                and guard.terms[last + 1].text == ")"
            ):
                first -= 1
                last += 1
                delimiters.update((first, last))
                bracketed_groups.add(i)
            limits.append((first, last))
        gaps = []
        for (_, last), (first, _) in pairwise(limits):
            gaps.append(guard.gap(last, first))
            delimiters.update(range(last + 1, first))
        joins = []
        for gap in gaps:
            delimiter = re.fullmatch(r",?\s*(and|or)", gap, re.IGNORECASE)
            joins.append(delimiter[1].casefold() if delimiter else None)
        if not joins[-1] or any(
            gap != "," and not join for gap, join in zip(gaps, joins)
        ):
            _fail(
                group,
                guard.source,
                "The words separating the proposed members do not establish one connective.",
            )
        stated = {join for join in joins if join}
        expected = "and" if isinstance(group, All) else "or"
        if stated != {expected}:
            _fail(
                group,
                guard.source,
                "The proposed group changes the connective between its members."
                if len(stated) == 1
                else "The source mixes connectives without establishing this grouping.",
                conflict=len(stated) == 1,
            )

        phrases = [guard.phrase(d) for d in ordered]
        if not (
            (
                not common
                and all(
                    i in bracketed_groups or _finite(s) for i, s in zip(order, phrases)
                )
            )
            or _parallel_heads(
                phrases, common, guard, min(ordered[0]), max(ordered[-1])
            )
        ):
            _fail(
                group,
                guard.source,
                "The connective is written, but the extent of each alternative is unresolved.",
            )
        return _Reading(words | delimiters, focus)

    def shared_qualification(self, group: All, parts: list[_Reading]) -> bool:
        """Accept an implicit AND only for an expressly positioned common modifier."""
        if len(parts) != 2:
            return False
        guard = self.guard
        for i, j in ((0, 1), (1, 0)):
            if not isinstance(self.nodes[group.members[j].to], (All, Any)):
                continue
            modifier, choice = parts[i], parts[j]
            if max(modifier.words) >= min(choice.focus):
                continue
            phrase = guard.phrase(modifier.words)
            start = guard.terms[min(modifier.words)].start
            end = guard.terms[max(modifier.words)].end
            before = guard.raw[guard.span.start : start].decode().rstrip().casefold()
            after = guard.raw[end : guard.terms[min(choice.focus)].start].decode()
            if (
                _ADVERBS.fullmatch(phrase)
                and before.endswith(" who")
                and not after.strip()
            ) or (
                _PREPOSITION.fullmatch(phrase)
                and re.search(r"\bwho\s*,\s*\Z", before)
                and re.match(r"\s*,", after)
            ):
                return True
        return False

    def complete(self, group: All | Any, incoming: Link) -> None:
        result = self.member(group, incoming, top=True)
        missing = [
            t.text
            for i, t in enumerate(self.guard.terms)
            if i not in result.words and t.text not in {",", "who"}
        ]
        if missing:
            _fail(
                group,
                self.guard.source,
                "The proposed branches leave part of their complete governing condition unaccounted for.",
            )


def check_group_evidence(
    artifact: Artifact | EnrichedArtifact,
    source: Source,
    *,
    verified: frozenset[str] = frozenset(),
) -> None:
    """Check each condition tree; previously proved ids refer to this exact artifact only."""
    groups = {node.id: node for node in artifact.nodes if isinstance(node, (All, Any))}
    pending = groups.keys() - verified
    if not pending:
        return
    nodes = {node.id: node for node in artifact.nodes}
    parents = {
        edge.to: node for node in nodes.values() for _, edge in containment(node)
    }
    uncertain: CompilerError | None = None
    for group_id in sorted(pending):
        group = groups[group_id]
        ancestor = parents[group.id]
        if isinstance(ancestor, (All, Any)) and ancestor.id not in verified:
            continue  # the outer group's proof visits all its members
        try:
            if not isinstance(ancestor, (Conditional, ExceptionModifier)) or (
                not (extent := complete_group_guard(artifact, source, ancestor))
            ):
                _fail(
                    group,
                    source,
                    "The complete condition and its governing consequence could not be established.",
                )
            _Proof(_Guard(source, extent), nodes, verified).complete(
                group, ancestor.condition
            )
        except CompilerError as error:
            if error.diagnostics[0].code != "GROUP_SCOPE_UNVERIFIED":
                raise
            if uncertain is None:
                uncertain = error
    if uncertain is not None:
        raise uncertain
