"""Rules for complete selections with explicit subsection and paragraph boundaries."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from .diagnostics import CompilerError
from .extract import (
    Evidence,
    ExtractionProposal,
    Selection,
    clause_segments,
    ground_proposal,
)
from .rule_draft import Draft, Test, except_when, guarded, test_group

_HEADING = re.compile(r"\d+[A-Z]*\.[^\S\r\n]*(?:[—–][^\S\r\n]*)?")
_SUBSECTION = re.compile(r"^\((\d+[A-Z]?)\)[^\S\r\n]+", re.MULTILINE)


class _Unmatched(Exception):
    """A phrase or its exact occurrence did not match this rule."""


@dataclass(frozen=True, slots=True)
class _Passage:
    start: int
    text: str

    def slice(self, start: int, end: int | None = None) -> "_Passage":
        text = self.text[start:end]
        return _Passage(
            self.start + start + len(text) - len(text.lstrip()), text.strip()
        )

    def match(self, pattern: str) -> "_Capture":
        match = re.fullmatch(pattern, self.text, re.IGNORECASE)
        if match is None:
            raise _Unmatched
        return _Capture(self, match)

    def word(self, pattern: str) -> "_Passage":
        matches = list(re.finditer(pattern, self.text, re.IGNORECASE))
        if len(matches) != 1:
            raise _Unmatched
        return self.slice(*matches[0].span())


@dataclass(frozen=True, slots=True)
class _Capture:
    passage: _Passage
    match: re.Match[str]

    def __getitem__(self, group: str | int) -> _Passage:
        start, end = self.match.span(group)
        if start < 0 or start == end:
            raise _Unmatched
        return self.passage.slice(start, end)


class _Graph:
    def __init__(self, selection: Selection) -> None:
        self.selection = selection
        self.draft = Draft()
        self.slices = [*(selection.segments), *clause_segments(selection)]
        text = selection.source.text
        self.byte_offsets = [0]
        for char in text:
            self.byte_offsets.append(self.byte_offsets[-1] + len(char.encode("utf-8")))

    def evidence(self, phrase: _Passage) -> Evidence:
        start = self.byte_offsets[phrase.start]
        excerpt = phrase.text.encode("utf-8")
        for segment in self.slices:
            relative = start - segment.start
            if relative < 0:
                continue
            raw = segment.text.encode("utf-8")
            if excerpt and raw.find(excerpt) == relative == raw.rfind(excerpt):
                return Evidence(segment=segment.id, excerpt=phrase.text)
        raise _Unmatched

    def atom(self, *parts: _Passage) -> Test:
        evidence = tuple(map(self.evidence, parts))
        return self.draft.node("atom", evidence[0], excerpts=evidence), evidence

    def effect(
        self, mode: Literal["permit", "require", "prohibit", "state"], *parts: _Passage
    ) -> Test:
        evidence = tuple(map(self.evidence, parts))
        return self.draft.node(
            "effect", evidence[0], value=mode, excerpts=evidence
        ), evidence

    def rule(self, condition: Test, effect: Test) -> Test:
        return guarded(self.draft, condition, *effect), (*condition[1], *effect[1])

    def group(self, kind: Literal["all", "any"], *members: Test) -> Test:
        return test_group(self.draft, kind, list(members))

    def mention(
        self,
        owner: Test,
        phrase: _Passage,
        *,
        target: Test | None = None,
        unresolved: bool = False,
    ) -> Test:
        evidence = self.evidence(phrase)
        resolution = (
            "local" if target else "unresolved" if unresolved else "outside_selection"
        )
        reference = self.draft.node("reference", evidence, value=resolution)
        self.draft.link(owner[0], "mentions", reference, evidence)
        if target:
            self.draft.link(reference, "refers_to", target[0], evidence)
        return owner

    def exception(self, target: Test, cue: _Passage, test: Test) -> Test:
        evidence = self.evidence(cue)
        return except_when(self.draft, target[0], evidence, test), (evidence,)


def _subsections(selection: Selection) -> dict[str, _Passage]:
    passage = _Passage(0, selection.source.text).slice(0)
    if passage.text.startswith("\ufeff"):
        passage = passage.slice(1)
    if heading := _HEADING.match(passage.text):
        passage = passage.slice(heading.end())
    markers = list(_SUBSECTION.finditer(passage.text))
    if not markers or markers[0].start() != 0:
        return {}
    ends = [*(marker.start() for marker in markers[1:]), len(passage.text)]
    result = {
        marker[1]: passage.slice(marker.end(), end)
        for marker, end in zip(markers, ends, strict=True)
    }
    return result if len(result) == len(markers) else {}


type _Sections = dict[str, _Passage]


def _require_sections(sections: _Sections, *labels: str) -> tuple[_Passage, ...]:
    if tuple(sections) != labels:
        raise _Unmatched
    return tuple(sections.values())


def _award_status(graph: _Graph, sections: _Sections) -> list[Test]:
    status, variation, made, saving = _require_sections(sections, "1", "2", "3", "4")
    award = status.match(
        r"(An\s+award\s+made\s+by\s+[^.;]+?)\s+(is\s+final\s+and\s+binding\s+[^.;]+?)"
        r"\s+and\s+(may\s+be\s+relied\s+upon\s+[^.;]+)\."
    )
    change = variation.match(
        r"(Except\s+(as\s+provided\s+in\s+(Articles?\s+\d+[A-Z]?)\s+and\s+"
        r"(\d+[A-Z]?\(\d+[A-Z]?\))\s+of\s+the\s+Model\s+Law)),\s+"
        r"(upon\s+an\s+award\s+being\s+made,\s+including\s+[^.;]+?\s+(section\s+\d+[A-Z]*)),"
        r"\s+([^.;]+?\s+must\s+not\s+vary[^.;]+)\."
    )
    timing = made.match(
        r"(For\s+the\s+purposes\s+of\s+(subsection\s+\(2\)),\s+an\s+award\s+is\s+made)"
        r"\s+(when\s+it\s+has\s+been\s+signed\s+and\s+delivered\s+in\s+"
        r"accordance\s+with\s+(Article\s+\d+[A-Z]?\s+of\s+the\s+Model\s+Law))\."
    )
    review = saving.match(
        r"((This\s+section)\s+does\s+not\s+affect\s+the\s+right\s+of\s+"
        r"[^.;]+?\s+to\s+challenge\s+the\s+award\s+[^.;]+?\s+and\s+(the\s+Model\s+Law))\."
    )

    bar = graph.rule(
        graph.mention(graph.atom(change[5]), change[6]),
        graph.effect("prohibit", change[7]),
    )
    exception = graph.mention(
        graph.mention(graph.atom(change[2]), change[3]), change[4]
    )
    qualified = graph.exception(bar, change[1], exception)
    return [
        graph.rule(graph.atom(award[1]), graph.effect("state", award[2])),
        graph.rule(graph.atom(award[1]), graph.effect("permit", award[3])),
        qualified,
        graph.rule(
            graph.mention(graph.atom(timing[3]), timing[4]),
            graph.mention(
                graph.effect("state", timing[1]), timing[2], target=qualified
            ),
        ),
        graph.mention(
            graph.mention(graph.effect("state", review[1]), review[2], unresolved=True),
            review[3],
        ),
    ]


def _marriage_licensing(graph: _Graph, sections: _Sections) -> list[Test]:
    ordinary, permission, licensed = _require_sections(sections, "1", "2", "3")
    relationships = ordinary.match(
        r"(A\s+marriage\s+solemnised\s+[^,.;]+?)\s+"
        r"(between\s+[^,.;]+?\s+(first\s+column\s+of\s+the\s+First\s+Schedule)),\s+or\s+"
        r"(between\s+[^,.;]+?\s+(second\s+column\s+of\s+that\s+Schedule)),\s+(is\s+void)\."
    )
    licence = permission.match(
        r"(Despite\s+(subsection\s+\(1\))\s+and\s+(the\s+First\s+Schedule)),\s+"
        r"(the\s+Minister\s+may\s+grant\s+a\s+licence\s+[^.;]+?),\s+"
        r"(if\s+the\s+Minister\s+is\s+satisfied\s+[^.;]+)\."
    )
    validity = licensed.match(
        r"(A\s+marriage\s+solemnised\s+under\s+(such\s+a\s+licence))\s+(is\s+valid)\."
    )

    categories = graph.group(
        "any",
        graph.mention(graph.atom(relationships[2]), relationships[3]),
        graph.mention(graph.atom(relationships[4]), relationships[5]),
    )
    void = graph.rule(
        graph.group("all", graph.atom(relationships[1]), categories),
        graph.effect("state", relationships[6]),
    )
    power = graph.mention(
        graph.mention(
            graph.effect("permit", licence[1], licence[4]), licence[2], target=void
        ),
        licence[3],
    )
    grant = graph.rule(graph.atom(licence[5]), power)
    return [
        void,
        grant,
        graph.rule(
            graph.mention(graph.atom(validity[1]), validity[2], target=grant),
            graph.effect("state", validity[3]),
        ),
    ]


_RULES: tuple[Callable[[_Graph, _Sections], list[Test]], ...] = (
    _award_status,
    _marriage_licensing,
)


def propose_structured(selection: Selection) -> ExtractionProposal | None:
    sections = _subsections(selection)
    if not sections:
        return None
    for recognise in _RULES:
        graph = _Graph(selection)
        try:
            roots = recognise(graph, sections)
        except _Unmatched:
            continue
        proposal = graph.draft.proposal(selection, *(root[0] for root in roots))
        try:
            ground_proposal(selection, proposal)
        except CompilerError as error:
            if all(
                d.code in {"UNACCOUNTED_QUALIFIER", "RESOURCE_LIMIT"}
                for d in error.diagnostics
            ):
                continue
            raise
        return proposal
    return None
