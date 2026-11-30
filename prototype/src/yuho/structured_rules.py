"""Rules for complete selections with explicit subsection and paragraph boundaries."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Literal, cast

from .ast import SanctionGroupMode
from .diagnostics import CompilerError
from .enrich import (
    ADDITIONAL_SANCTION_CHOICE,
    CONDITIONAL_FINE,
    LETTERED_PENALTY,
    LIFE_OR_TERM,
    NON_LIFE_CONDITION,
    PENALTY_CATEGORY,
    is_complete_penalty_effect,
    match_additional_sanction,
    match_imprisonment_range,
    match_life_or_term,
)
from .extract import (
    CODE_PUNISHMENT_SCOPE,
    COMPARATIVE_PENALTY_EXCLUSION,
    SERIES_CAUSATION,
    Evidence,
    ExtractionProposal,
    Selection,
    clause_segments,
    definition_term_segments,
    ground_proposal,
    interrupted_verb_segments,
    schedule_number_segments,
    shared_citation_segments,
)
from .layout import (
    DELETED_SUBSECTION,
    MAX_RULE_CHARACTERS,
    MAX_SCOPE_BLOCKS,
    NUMBERED_EXCEPTION,
    ORDINAL_EXCEPTION,
    ORDINAL_EXCEPTION_NAMES,
    exception_subheading,
    schedule_entries,
    subsection_body_end,
)
from .rule_draft import Draft, Test, except_when, guarded, test_group

_HEADING = re.compile(r"(?P<section>\d+[A-Z]*)\.[^\S\r\n]*(?:[—–][^\S\r\n]*)?")
_SUBSECTION = re.compile(r"^\((\d+[A-Z]?)\)[^\S\r\n]+", re.MULTILINE)
_LETTER = re.compile(r"^([ \t]*)\(([a-z])\)[^\S\r\n]+", re.MULTILINE)
_LETTER_WITH_INSERTIONS = re.compile(
    r"^([ \t]*)\(([a-z]{1,2})\)[^\S\r\n]+", re.MULTILINE
)
_ROMAN = re.compile(r"^([ \t]*)\(([ivx]+)\)[^\S\r\n]+", re.MULTILINE)
_CAPITAL_LETTER = re.compile(r"^([ \t]*)\(([A-Z])\)[^\S\r\n]+", re.MULTILINE)
_TWO_PARAGRAPHS = re.compile(r"^([ \t]*)\(([ab])\)[^\S\r\n]+", re.MULTILINE)
_EXPLANATION = re.compile(
    r"^[^\S\r\n]*Explanation[^\S\r\n]+([1-9]\d*)\.[—–][^\S\r\n]*",
    re.IGNORECASE | re.MULTILINE,
)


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
        self.source = selection.source
        self.draft = Draft()
        self.slices = [
            *selection.segments,
            *clause_segments(selection),
            *interrupted_verb_segments(selection),
            *shared_citation_segments(selection),
            *definition_term_segments(selection),
        ]
        text = selection.source.text
        self.byte_offsets = [0]
        for char in text:
            self.byte_offsets.append(self.byte_offsets[-1] + len(char.encode("utf-8")))

    def evidence(self, phrase: _Passage) -> Evidence:
        # Check the matched position before choosing a segment for repeated wording.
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

    def rule(
        self,
        condition: Test,
        effect: Test,
        *,
        wording: _Passage | None = None,
        cue: _Passage | None = None,
    ) -> Test:
        if cue is not None:
            condition = condition[0], (self.evidence(cue), *condition[1])
        evidence = (
            (self.evidence(wording),)
            if wording is not None
            else (*condition[1], *effect[1])
        )
        return guarded(self.draft, condition, *effect, excerpts=evidence), evidence

    def group(
        self,
        kind: Literal["all", "any"],
        *members: Test,
        wording: tuple[_Passage, ...] = (),
    ) -> Test:
        return test_group(
            self.draft, kind, list(members), excerpts=tuple(map(self.evidence, wording))
        )

    def sanction_group(
        self, mode: SanctionGroupMode, passage: _Passage, *members: Test
    ) -> Test:
        evidence = self.evidence(passage)
        root = self.draft.node("sanction_group", evidence, value=mode)
        for member, excerpts in members:
            self.draft.link(root, "sanction", member, *excerpts)
        return root, (evidence,)

    def negate(self, cue: _Passage, test: Test) -> Test:
        evidence = self.evidence(cue)
        node = self.draft.node("not", evidence)
        self.draft.link(node, "operand", test[0], *test[1])
        return node, (evidence,)

    def mention(
        self,
        owner: Test,
        phrase: _Passage,
        *continuations: _Passage,
        target: Test | None = None,
        target_excerpt: _Passage | None = None,
        unresolved: bool = False,
    ) -> Test:
        evidence = tuple(self.evidence(item) for item in (phrase, *continuations))
        resolution = (
            "local" if target else "unresolved" if unresolved else "outside_selection"
        )
        reference = self.draft.node(
            "reference", evidence[0], value=resolution, excerpts=evidence
        )
        self.draft.link(owner[0], "mentions", reference, *evidence)
        if target:
            anchors = (
                (*evidence, self.evidence(target_excerpt))
                if target_excerpt
                else evidence
            )
            self.draft.link(reference, "refers_to", target[0], *anchors)
        return owner

    def exception(self, target: Test, cue: _Passage, test: Test) -> Test:
        evidence = self.evidence(cue)
        return except_when(self.draft, target[0], evidence, test), (evidence,)

    def subject_to(
        self,
        target: Test,
        cue: _Passage,
        citation: _Passage,
        *,
        restriction: Test | None = None,
    ) -> Test:
        evidence = self.evidence(cue)
        cite = self.evidence(citation)
        reference = self.draft.node(
            "reference", cite, value="local" if restriction else "outside_selection"
        )
        if restriction:
            self.draft.link(reference, "refers_to", restriction[0], cite)
        modifier = self.draft.node("subject_to", evidence)
        qualified = self.draft.node("qualified", evidence)
        self.draft.link(modifier, "subject_to", reference, cite)
        self.draft.link(qualified, "modifier", modifier, evidence)
        self.draft.link(qualified, "qualifies", target[0], evidence)
        return qualified, (evidence,)

    def definition(
        self,
        anchor: _Passage,
        term: _Passage | tuple[_Passage, ...],
        *meaning: _Passage,
        mode: Literal["means", "includes", "excludes"] = "means",
    ) -> Test:
        evidence = self.evidence(anchor)
        node = self.draft.node(
            "definition",
            evidence,
            value=mode,
            term=tuple(
                map(self.evidence, (term,) if isinstance(term, _Passage) else term)
            ),
            meaning=tuple(map(self.evidence, meaning)),
        )
        return node, (evidence,)

    def ambiguity(self, passage: _Passage, reason: str) -> Test:
        evidence = self.evidence(passage)
        return self.draft.node("issue", evidence, value="ambiguous", reason=reason), (
            evidence,
        )


def _provision_body(text: str) -> _Passage:
    passage = _Passage(0, text).slice(0)
    if passage.text.startswith("\ufeff"):
        passage = passage.slice(1)
    if heading := _HEADING.match(passage.text):
        passage = passage.slice(heading.end())
    return passage


def _subsections(passage: _Passage) -> dict[str, _Passage]:
    markers = list(_SUBSECTION.finditer(passage.text))
    if not markers or markers[0].start() != 0:
        return {}
    ends = [*(marker.start() for marker in markers[1:]), len(passage.text)]
    result = {
        marker[1]: passage.slice(
            marker.end(), subsection_body_end(passage.text, marker.end(), end)
        )
        for marker, end in zip(markers, ends, strict=True)
    }
    return result if len(result) == len(markers) else {}


type _Sections = dict[str, _Passage]


def _require_sections(sections: _Sections, *labels: str) -> tuple[_Passage, ...]:
    if tuple(sections) != labels:
        raise _Unmatched
    return tuple(sections.values())


def _list_parts(
    passage: _Passage,
    labels: tuple[str, ...],
    *,
    marker: re.Pattern[str] = _LETTER,
    nested: bool = False,
) -> tuple[_Passage, tuple[_Passage, ...], str]:
    marks = list(marker.finditer(passage.text))
    if not marks:
        raise _Unmatched
    indent = marks[0][1]
    if nested and all(mark[1].startswith(indent) for mark in marks):
        marks = [mark for mark in marks if mark[1] == indent]
    if tuple(mark[2] for mark in marks) != labels or any(
        mark[1] != indent for mark in marks
    ):
        raise _Unmatched
    ends = [*(mark.start() for mark in marks[1:]), len(passage.text)]
    return (
        passage.slice(0, marks[0].start()),
        tuple(
            passage.slice(mark.end(), end)
            for mark, end in zip(marks, ends, strict=True)
        ),
        indent,
    )


def _lettered_list(
    passage: _Passage, *, nested: bool = False
) -> tuple[_Passage, tuple[_Passage, ...], str]:
    first = _LETTER.search(passage.text)
    if first is None:
        raise _Unmatched
    count = sum(mark[1] == first[1] for mark in _LETTER.finditer(passage.text))
    if not 2 <= count <= MAX_SCOPE_BLOCKS:
        raise _Unmatched
    return _list_parts(
        passage, tuple(chr(ord("a") + index) for index in range(count)), nested=nested
    )


def _list_wording(
    items: tuple[_Passage, ...],
    *,
    join: Literal["and", "or"] | None = None,
    final: str = r"\.",
) -> tuple[_Passage, ...]:
    return tuple(
        item.match(
            r"(?P<body>[^.\r\n]+?)"
            + (
                final
                if index == len(items) - 1
                else rf";\s*{join}"
                if join and index == len(items) - 2
                else ";"
            )
        )["body"]
        for index, item in enumerate(items)
    )


_SECTION_NUMBER = r"[1-9]\d{0,3}[A-Z]*"
_COMPARATIVE_PRONOUN = r"(?:he|she|they|(?:that|the)\s+person)"
_PROVISION_CITATION = rf"{_SECTION_NUMBER}(?:\([0-9A-Za-z]+\))*"
_EXTERNAL_CITATION = re.compile(
    rf"\b(?:(?:sections?|Parts?)\s+{_PROVISION_CITATION}"
    rf"(?:(?:,\s*|\s+(?:and|or|to)\s+){_PROVISION_CITATION})*"
    r"|this\s+(?:Act|Part|Division|Chapter))(?![\w(])",
    re.I,
)


def _external_mentions(graph: _Graph, node: Test, part: _Passage) -> Test:
    for match in _EXTERNAL_CITATION.finditer(part.text):
        graph.mention(node, part.slice(*match.span()))
    return node


_LINE_GAP = r"(?:[^\S\r\n]*\r?\n)+"


def _require_dedent(parent: str, actual: str) -> None:
    if len(actual) >= len(parent) or not parent.startswith(actual):
        raise _Unmatched


def _numbered_explanations(
    passage: _Passage,
) -> tuple[_Passage, list[_Passage]]:
    if (first := _EXPLANATION.search(passage.text)) is None:
        return passage, []
    explanations: list[_Passage] = []
    offset = first.start()
    for line in passage.text[offset:].splitlines(keepends=True):
        wording = line.rstrip()
        if wording:
            match = _EXPLANATION.match(wording)
            if (
                match is None
                or match[1] != str(len(explanations) + 1)
                or not wording.endswith(".")
                or len(wording) <= match.end() + 1
            ):
                raise _Unmatched
            # The indentation belongs to the archived explanation row.
            explanations.append(_Passage(passage.start + offset, wording))
        offset += len(line)
    return passage.slice(0, first.start()), explanations


def _numbered_copular_definitions(graph: _Graph, sections: _Sections) -> list[Test]:
    if tuple(sections) != tuple(str(number) for number in range(1, len(sections) + 1)):
        raise _Unmatched
    *previous, last = sections.values()
    last, explanations = _numbered_explanations(last)
    roots = []
    for definition in (*previous, last):
        parts = definition.match(
            r'(?:a|an)\s+(?:"(?P<straight>[^"\r\n]+)"|“(?P<curly>[^”\r\n]+)”)'
            r"\s+is\s+(?P<meaning>[^.!?\r\n]+)\."
        )
        term = parts["straight" if parts.match["straight"] is not None else "curly"]
        roots.append(graph.definition(definition, term, parts["meaning"]))
    roots.extend(graph.effect("state", explanation) for explanation in explanations)
    return roots


def _dishonesty_routes(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, (intent, standards), _ = _list_parts(passage, ("a", "b"))
    classification = lead.match(
        r"(?P<effect>a\s+person\s+\((?P<actor>[A-Z])\)\s+is\s+said\s+to\s+do\s+"
        r"an\s+act\s+dishonestly)\s+(?P<cue>if[^\S\r\n]*[—–:])"
    )
    first = intent.match(
        r"(?P<test>(?P<actor>[A-Z])\s+does\s+that\s+act\s+with\s+"
        r"the\s+intention\s+of\s+causing\s+[^.;]+);\s+or"
    )
    second = standards.match(
        r"(?P<objective>that\s+act\s+done\s+by\s+(?P<actor>[A-Z])\s+"
        r"is\s+dishonest\s+by\s+the\s+ordinary\s+standards\s+of\s+"
        r"reasonable\s+and\s+honest\s+persons)\s+and\s+"
        r"(?P<knowledge>(?P<knower>[A-Z])\s+knows\s+that\s+"
        r"that\s+act\s+is\s+dishonest\s+by\s+such\s+standards)\."
    )
    actor = classification["actor"].text
    if any(
        part.text != actor
        for part in (first["actor"], second["actor"], second["knower"])
    ):
        raise _Unmatched
    intention = first["test"]
    intent_test = graph.atom(intention)
    for term in re.finditer(
        r"\bwrongful\s+(?:gain|loss)\b", intention.text, re.IGNORECASE
    ):
        graph.mention(intent_test, intention.slice(*term.span()))
    standards_test = graph.group(
        "all",
        graph.atom(second["objective"]),
        graph.atom(second["knowledge"]),
        wording=(standards,),
    )
    alternatives = graph.group(
        "any", intent_test, standards_test, wording=(intent, standards)
    )
    return [
        graph.rule(
            alternatives,
            graph.effect("state", classification["effect"]),
            wording=passage,
            cue=classification["cue"],
        )
    ]


def _taking_by_movement(graph: _Graph, passage: _Passage) -> list[Test]:
    clause, explanations = _numbered_explanations(passage)
    taking = clause.match(
        r"whoever,\s*(?P<intent>intending\s+to\s+take\s+(?P<fault>dishonestly)"
        r"\s+any\s+movable\s+property\s+out\s+of\s+the\s+possession\s+of\s+"
        r"[^,.;]+?\s+without\s+[^,.;]+?\s+consent),\s*"
        r"(?P<movement>moves\s+that\s+property\s+in\s+order\s+to\s+such\s+taking),\s*"
        r"(?P<effect>is\s+said\s+to\s+commit\s+[^\W\d_]+(?:-[^\W\d_]+)*\.)"
    )
    intention = graph.atom(taking["intent"])
    graph.mention(intention, taking["fault"])
    condition = graph.group("all", intention, graph.atom(taking["movement"]))
    return [
        graph.rule(condition, graph.effect("state", taking["effect"]), wording=clause),
        *(graph.effect("state", explanation) for explanation in explanations),
    ]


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


def _conditional_exemption_orders(graph: _Graph, sections: _Sections) -> list[Test]:
    options, cancellation, earlier, expiry, meaning = _require_sections(
        sections, "1", "2", "3", "4", "5"
    )
    base = options.match(
        r"(A\s+block\s+exemption\s+order\s+may\s+impose\s+conditions\s+or\s+obligations\s+"
        r"subject\s+to\s+which\s+a\s+block\s+exemption\s+has\s+effect)\."
    )
    lead, limbs, _ = _list_parts(cancellation, ("a", "b", "c"))
    power = lead.match(r"(A\s+block\s+exemption\s+order\s+may\s+provide)\s*[—–:]")[1]
    breach = limbs[0].match(r"(that\s+breach\s+of\s+a\s+condition\b[^.;]+);")[1]
    notice = limbs[1].match(
        r"(that\s+if\s+there\s+is\s+a\s+failure\s+to\s+comply\s+with\s+an\s+obligation\b[^.;]+);\s+and"
    )[1]
    outside = limbs[2].match(
        r"(that\s+if\s+the\s+Commission\s+considers\s+[^.;]+?\s+(section\s+\d+[A-Z]*)"
        r"\s+applies,\s+it\s+may\s+cancel\s+[^.;]+)\."
    )
    prior_effect = earlier.match(
        r"(A\s+block\s+exemption\s+order\s+may\s+provide\s+for\s+[^.;]+?\s+"
        r"earlier\s+than\s+[^.;]+)\."
    )[1]
    stop = expiry.match(
        r"(A\s+block\s+exemption\s+order\s+may\s+provide\s+that\s+"
        r"the\s+order\s+ceases\s+to\s+have\s+effect\s+at\s+the\s+end\s+of\s+a\s+(specified)\s+period)\."
    )
    defined = meaning.match(
        r"(In\s+this\s+section,\s+([“\"]specified[”\"])\s+means\s+(specified\s+in\s+a\s+block\s+exemption\s+order))\."
    )
    definition = graph.definition(defined[1], defined[2], defined[3])
    return [
        graph.effect("permit", base[1]),
        graph.effect("permit", power, breach),
        graph.effect("permit", power, notice),
        graph.mention(graph.effect("permit", power, outside[1]), outside[2]),
        graph.effect("permit", prior_effect),
        graph.mention(graph.effect("permit", stop[1]), stop[2], target=definition),
        definition,
    ]


def _preliminary_certificate(graph: _Graph, sections: _Sections) -> list[Test]:
    application, form, decision = _require_sections(sections, "1", "2", "3")
    eligible = application.match(
        r"(A\s+developer\s+of\s+[^.;]+?\s+(section\s+\d+[A-Z]*)\s+applies\s+"
        r"who\s+intends\s+[^.;]+?),\s+(may\s+apply\s+[^.;]+?(a\s+preliminary\s+certificate))\s*"
        r"\((called\s+in\s+this\s+Part\s+(a\s+[^()]+?))\)\."
    )
    application_lead, (parameters, documents), _ = _list_parts(form, ("a", "b"))
    requirements = application_lead.match(
        r"(An\s+application\s+for\s+a\s+(design\s+certificate)\s+must\s+be\s+made\s+"
        r"[^.;]+?,\s+and\s+must\s+be\s+accompanied\s+by)\s*[—–:]"
    )
    parameter_information = parameters.match(r"(information\s+on\s+[^.;]+);\s+and")[1]
    other_documents = documents.match(
        r"(any\s+other\s+documents\s+and\s+information\s+[^.;]+)\."
    )[1]

    decision_lead, (approve, direction, reject), _ = _list_parts(
        decision, ("a", "b", "c")
    )
    discretion = decision_lead.match(
        r"(Subject\s+to\s+(section\s+\d+[A-Z]*)),\s+(the\s+Director[-‑]General\s+may)\s*[—–:]"
    )
    approval = approve.match(
        r"(if\s+[^.;]+?\s+comply\s+with\s+[^,.;]+),\s+"
        r"(approve\s+the\s+application\s+and\s+issue\s+a\s+design\s+certificate\b[^.;]*);"
    )
    direction_effect = direction.match(
        r"(give\s+a\s+written\s+direction\b[^.;]+);\s+or"
    )[1]
    rejection = reject.match(r"(disapprove\s+the\s+application)\.")[1]

    definition = graph.definition(eligible[5], eligible[6], eligible[4])
    initial = graph.rule(
        graph.mention(graph.atom(eligible[1]), eligible[2]),
        graph.effect("permit", eligible[3]),
    )
    form_rule = graph.mention(
        graph.effect(
            "require", requirements[1], parameter_information, other_documents
        ),
        requirements[2],
        target=definition,
    )
    routes = (
        graph.rule(
            graph.atom(approval[1]), graph.effect("permit", discretion[3], approval[2])
        ),
        graph.effect("permit", discretion[3], direction_effect),
        graph.effect("permit", discretion[3], rejection),
    )
    return [
        initial,
        definition,
        form_rule,
        *(graph.subject_to(route, discretion[1], discretion[2]) for route in routes),
    ]


def _caveat_registration(graph: _Graph, sections: _Sections) -> list[Test]:
    notice, readiness, cancellation = _require_sections(sections, "1", "2", "3")
    lead, (order, withdrawal), _ = _list_parts(notice, ("a", "b"))
    obligations = lead.match(
        r"(Upon\s+lodg(?:e)?ment\s+of\s+a\s+dealing\s+the\s+registration\s+of\s+which\s+"
        r"is\s+prohibited\s+by\s+a\s+caveat),\s+"
        r"(the\s+Registrar\s+must\s+serve\s+on\s+the\s+caveator\s+[^.;]+?,\s+"
        r"(at\s+the\s+expiration\s+of\s+\d+\s+days?\s+from\s+the\s+date\s+of\s+the\s+"
        r"service\s+of\s+the\s+notice),\s+to\s+register\s+the\s+dealing),\s+and\s+"
        r"(the\s+Registrar\s+must\s+so\s+register\s+the\s+dealing)\s+"
        r"(unless\s+(within\s+the\s+period\s+of\s+\d+\s+days?)\s*[—–:])"
    )
    extension = order.match(
        r"(an\s+order\s+has\s+been\s+obtained\s+from\s+the\s+court\s+[^.;]+?)\s+and\s+"
        r"(the\s+order\s+or\s+a\s+duly\s+certified\s+copy\s+thereof\s+is\s+served\s+on\s+the\s+Registrar);\s+or"
    )
    withdrawn = withdrawal.match(
        r"(the\s+dealing\s+has\s+been\s+uplifted\s+or\s+withdrawn\s+or\s+otherwise\s+"
        r"becomes\s+incapable\s+of\s+registration)\."
    )[1]
    lodged = readiness.match(
        r"(For\s+the\s+purpose\s+of\s+(this\s+section),\s+a\s+dealing\s+is\s+not\s+deemed"
        r"\s+to\s+have\s+been\s+lodged\s+for\s+registration)\s+(until)\s+"
        r"(\(except\s+for\s+the\s+presence\s+of\s+a\s+caveat\)\s+it\s+is\s+in\s+order"
        r"\s+for\s+registration)\."
    )
    cancelled = cancellation.match(
        r"Where,\s+(after\s+the\s+service\s+of\s+the\s+notice\s+under\s+(subsection\s+\(1\))),"
        r"\s+(the\s+dealing\s+to\s+which\s+the\s+notice\s+relates\s+[^.;]+?),\s+"
        r"(the\s+effect\s+of\s+the\s+notice\s+is\s+cancelled\s+and\s+[^.;]+)\."
    )

    service = graph.rule(
        graph.atom(obligations[1]), graph.effect("require", obligations[2])
    )
    registration = graph.rule(
        graph.atom(obligations[1]),
        graph.effect("require", obligations[4], obligations[3]),
    )
    timely = graph.group(
        "all",
        graph.atom(obligations[6]),
        graph.group(
            "any",
            graph.group("all", graph.atom(extension[1]), graph.atom(extension[2])),
            graph.atom(withdrawn),
        ),
    )
    return [
        service,
        graph.exception(registration, obligations[5], timely),
        graph.rule(
            graph.negate(lodged[3], graph.atom(lodged[4])),
            graph.mention(graph.effect("state", lodged[1]), lodged[2], unresolved=True),
        ),
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(cancelled[1]), cancelled[2], target=service),
                graph.atom(cancelled[3]),
            ),
            graph.effect("state", cancelled[4]),
        ),
    ]


def _restructuring_restrictions(graph: _Graph, sections: _Sections) -> list[Test]:
    restriction, savings, invalidity = _require_sections(sections, "1", "2", "3")
    lead, (agreement, rights), indent = _list_parts(restriction, ("a", "b"))
    windows = lead.match(
        r"(No\s+person\s+may),\s+(at\s+any\s+time\s+after\s+the\s+commencement\s+and\s+"
        r"before\s+the\s+conclusion\s+of\s+[^,.;]+),\s+or\s+"
        r"(at\s+any\s+time\s+after\s+the\s+date\s+of\s+commencement\s+of\s+[^.;]+?"
        r"\s+until\s+[^.;]+?\s+(section\s+\d+[A-Z]*\(\d+[A-Z]?\))\s+or\s+[^.;]+?"
        r"\s+\(whichever\s+is\s+earlier\))\s*[—–:]"
    )
    agreement_action = agreement.match(r"(terminate\s+or\s+amend\b[^.;]+);\s+or")[1]
    reasons = rights.match(
        rf"(terminate\s+or\s+modify\b[^.;]+?,){_LINE_GAP}([ \t]*)"
        r"(by\s+reason\s+only\s+that)\s+(the\s+proceedings\s+are\s+commenced),\s+"
        r"(the\s+company\s+is\s+insolvent),\s+or\s+(the\s+company\s+has\s+entered\s+[^.;]+)\."
    )
    _require_dedent(indent, reasons.match[2])
    saving, (cash, credit), _ = _list_parts(savings, ("a", "b"))
    saving_lead = saving.match(
        r"(Nothing\s+in\s+this\s+section\s+is\s+to\s+be\s+construed\s+as)\s*[—–:]"
    )[1]
    cash_payment = cash.match(
        r"(prohibiting\s+a\s+person\s+from\s+requiring\s+payments\s+to\s+be\s+made\s+in\s+cash\b[^.;]+);\s+or"
    )[1]
    additional_credit = credit.match(
        r"(requiring\s+the\s+further\s+advance\s+of\s+money\s+or\s+credit)\."
    )[1]
    no_force = invalidity.match(
        r"(Any\s+provision\s+in\s+an\s+agreement\s+[^.;]+?\s+is\s+contrary\s+to\s+"
        r"(this\s+section))\s+(is\s+of\s+no\s+force\s+or\s+effect)\."
    )

    time = graph.group(
        "any", graph.atom(windows[2]), graph.mention(graph.atom(windows[3]), windows[4])
    )
    reason = graph.group(
        "any", *(graph.atom(reasons[3], reasons[n]) for n in (4, 5, 6))
    )
    return [
        graph.rule(
            graph.group("all", time, reason),
            graph.effect("prohibit", windows[1], agreement_action, reasons[1]),
        ),
        graph.effect("state", saving_lead, cash_payment),
        graph.effect("state", saving_lead, additional_credit),
        graph.rule(
            graph.mention(graph.atom(no_force[1]), no_force[2], unresolved=True),
            graph.effect("state", no_force[3]),
        ),
    ]


def _expedited_order(graph: _Graph, sections: _Sections) -> list[Test]:
    (subsection,) = _require_sections(sections, "1")
    lead, (prima_facie, closing), indent = _list_parts(
        subsection, ("a", "b"), nested=True
    )
    filing = lead.match(
        r"(Where,\s+upon\s+an\s+application\s+for\s+a\s+protection\s+order\s+under\s+"
        r"(section\s+\d+[A-Z]*\(\d+[A-Z]?\)),\s+the\s+court\s+is\s+satisfied\s+that)\s*[—–:]"
    )
    standard, (first, second, third), roman_indent = _list_parts(
        prima_facie, ("i", "ii", "iii"), marker=_ROMAN
    )
    _require_dedent(roman_indent, indent)
    evidence = standard.match(
        r"(there\s+is\s+prima\s+facie\s+evidence\s+that)\s*[—–:]"
    )[1]
    offence_sections = r"section\s+\d+[A-Z]*(?:,\s*\d+[A-Z]*)*\s+or\s+\d+[A-Z]*"
    original = first.match(
        rf"(the\s+respondent\s+has\s+contravened\s+({offence_sections})\s+in\s+respect\s+of\s+the\s+victim);"
    )
    prospect = second.match(
        r"(the\s+contravention\s+referred\s+to\s+in\s+(sub[-‑]paragraph\s+\(i\))\s+"
        r"is\s+likely\s+to\s+continue),\s+or\s+"
        rf"(the\s+respondent\s+is\s+likely\s+to\s+commit\s+a\s+contravention\s+of\s+"
        rf"({offence_sections})\s+in\s+respect\s+of\s+the\s+victim\s+imminently);\s+and"
    )
    effect = third.match(
        r"(the\s+contravention\s+referred\s+to\s+in\s+(sub[-‑]paragraph\s+\(ii\)),"
        r"\s+if\s+continued\s+or\s+committed,\s+is\s+likely\s+to\s+have\s+"
        r"a\s+substantial\s+adverse\s+effect\s+[^.;]+);\s+and"
    )
    power = closing.match(
        rf"(it\s+is\s+just\s+and\s+equitable\s+[^.;]+?\s+on\s+an\s+expedited\s+basis),{_LINE_GAP}"
        r"([ \t]*)(the\s+court\s+may),\s+(subject\s+to\s+(section\s+\d+[A-Z]*\(\d+[A-Z]?\))),"
        r"\s+(make\s+an\s+expedited\s+protection\s+order\s+[^.;]+?\s+(section\s+\d+[A-Z]*\(\d+[A-Z]?\)))\."
    )
    _require_dedent(indent, power.match[2])
    if filing.match[2].casefold().split() != power.match[7].casefold().split():
        raise _Unmatched

    application = graph.mention(graph.atom(filing[1]), filing[2])
    contravention = graph.mention(graph.atom(evidence, original[1]), original[2])
    likely = graph.group(
        "any",
        graph.mention(
            graph.atom(evidence, prospect[1]), prospect[2], target=contravention
        ),
        graph.mention(graph.atom(evidence, prospect[3]), prospect[4]),
    )
    harm = graph.mention(graph.atom(evidence, effect[1]), effect[2], target=likely)
    checks = graph.group(
        "all",
        application,
        graph.group("all", contravention, likely, harm),
        graph.atom(power[1]),
    )
    disposition = graph.mention(graph.effect("permit", power[3], power[6]), power[7])
    return [graph.subject_to(graph.rule(checks, disposition), power[4], power[5])]


def _advisory_referral(graph: _Graph, sections: _Sections) -> list[Test]:
    authority, duties, opinion, jurisdiction = _require_sections(
        sections, "1", "2", "3", "4"
    )
    referral = authority.match(
        r"(The\s+President\s+may\s+refer\s+to\s+a\s+tribunal\s+[^.;]+?)\s+"
        r"(which\s+has\s+arisen)\s+or\s+(appears\s+to\s+him\s+likely\s+to\s+arise)\."
    )
    obligations = duties.match(
        r"(Where\s+a\s+reference\s+is\s+made\s+to\s+a\s+tribunal\s+under\s+(clause\s+\(1\))),"
        r"\s+(it\s+shall\s+be\s+the\s+duty\s+of\s+the\s+tribunal\s+to\s+consider\s+and\s+answer"
        r"\s+[^.;]+?),\s+and\s+"
        r"(the\s+tribunal\s+shall\s+certify\s+[^.;]+?\s+(clause\s+\(1\))\s+with\s+reasons\s+for\s+its\s+answer),"
        r"\s+and\s+(any\s+Judge\s+in\s+the\s+tribunal\s+who\s+differs\s+[^.;]+?)"
        r"\s+(shall\s+in\s+like\s+manner\s+certify\s+[^.;]+)\."
    )
    majority = opinion.match(
        r"(The\s+opinion\s+of\s+the\s+majority\s+[^.;]+?\s+be\s+the\s+opinion\s+of\s+the\s+tribunal),"
        r"\s+and\s+(every\s+(such\s+opinion\s+of\s+the\s+tribunal)\s+shall\s+be\s+pronounced"
        r"\s+in\s+open\s+court)\."
    )
    bars = jurisdiction.match(
        r"(No\s+court\s+shall\s+have\s+jurisdiction\s+to\s+question)\s+"
        r"(the\s+opinion\s+of\s+any\s+tribunal)\s+or\s+"
        r"(the\s+validity\s+of\s+any\s+law,\s+or\s+any\s+provision\s+therein),\s+"
        r"(the\s+Bill\s+for\s+which\s+has\s+been\s+the\s+subject\s+of\s+a\s+reference\s+"
        r"to\s+a\s+tribunal\s+by\s+the\s+President\s+(under\s+this\s+Article))\."
    )

    refer = graph.rule(
        graph.group("any", graph.atom(referral[2]), graph.atom(referral[3])),
        graph.effect("permit", referral[1]),
    )

    def after_referral() -> Test:
        return graph.mention(graph.atom(obligations[1]), obligations[2], target=refer)

    tribunal_opinion = graph.effect("state", majority[1])
    return [
        refer,
        graph.rule(after_referral(), graph.effect("require", obligations[3])),
        graph.rule(
            after_referral(),
            graph.mention(
                graph.effect("require", obligations[4]), obligations[5], target=refer
            ),
        ),
        graph.rule(
            graph.group("all", after_referral(), graph.atom(obligations[6])),
            graph.effect("require", obligations[7]),
        ),
        tribunal_opinion,
        graph.mention(
            graph.effect("require", majority[2]), majority[3], target=tribunal_opinion
        ),
        graph.effect("prohibit", bars[1], bars[2]),
        graph.rule(
            graph.mention(graph.atom(bars[4]), bars[5], target=refer),
            graph.effect("prohibit", bars[1], bars[3]),
        ),
    ]


def _group_shareholding(graph: _Graph, sections: _Sections) -> list[Test]:
    grouping, qualification, calculation = _require_sections(sections, "3", "4", "5")
    lead, (one_holds_other, common_owner), _ = _list_parts(grouping, ("a", "b"))
    members = lead.match(
        r"(For\s+the\s+purposes\s+of\s+this\s+section,\s+(?:2|two)\s+Singapore\s+companies\s+"
        r"are\s+members\s+of\s+the\s+same\s+group)\s+if\s*[—–:]"
    )[1]
    shares = r"at\s+least\s+\d+(?:\.\d+)?\s*%\s+of"
    direct = one_holds_other.match(
        rf"({shares}\s+the\s+total\s+number\s+of\s+issued\s+ordinary\s+shares\s+in\s+one\s+company"
        r"\s+are\s+beneficially\s+held,\s+directly\s+or\s+indirectly,\s+by\s+the\s+other);\s+or"
    )[1]
    third = common_owner.match(
        rf"({shares}\s+the\s+total\s+number\s+of\s+issued\s+ordinary\s+shares\s+in\s+each\s+of\s+"
        r"the\s+(?:2|two)\s+companies\s+are\s+beneficially\s+held,\s+directly\s+or\s+indirectly,"
        r"\s+by\s+a\s+third\s+Singapore\s+company)\."
    )[1]
    lead, (profits, assets), _ = _list_parts(qualification, ("a", "b"))
    requirements = lead.match(
        rf"(A\s+Singapore\s+company\s+that\s+beneficially\s+holds,\s+directly\s+or\s+indirectly,"
        rf"\s+{shares}\s+[^.;]+?),\s+(does\s+not\s+satisfy\s+(subsection\s+\(3\)))"
        rf"\s+(unless\s+(additionally\s+it\s+is\s+beneficially\s+entitled\s+to\s+{shares})\s*[—–:])"
    )
    profit = profits.match(r"(any\s+residual\s+profits\s+[^.;]+);\s+and")[1]
    asset = assets.match(
        r"(any\s+residual\s+assets\s+[^.;]+\s+on\s+a\s+winding\s+up)\."
    )[1]
    fraction = r"beneficially\s+owns,\s+directly\s+or\s+indirectly,\s+a\s+fraction\s+of"
    factors = calculation.match(
        rf"(For\s+the\s+purpose\s+of\s+(subsection\s+\(3\))),\s+"
        rf"(where\s+a\s+Singapore\s+company\s+{fraction}\s+[^.;]+?\s+which\s+in\s+turn"
        rf"\s+{fraction}\s+[^.;]+?),\s+"
        r"(the\s+Singapore\s+company\s+is\s+deemed\s+to\s+have\s+[^.;]+?\s+"
        r"multiplication\s+of\s+those\s+(?:2|two)\s+fractions);\s+and\s+"
        rf"(where\s+the\s+third\s+Singapore\s+company\s+{fraction}\s+[^.;]+?),\s+"
        r"(the\s+Singapore\s+company\s+is\s+deemed\s+to\s+have\s+[^.;]+?\s+"
        r"multiplication\s+of\s+those\s+(?:3|three)\s+fractions,\s+and\s+so\s+on)\."
    )

    grouped = graph.rule(
        graph.group("any", graph.atom(direct), graph.atom(third)),
        graph.effect("state", members),
    )
    insufficient = graph.rule(
        graph.atom(requirements[1]),
        graph.mention(
            graph.effect("state", requirements[2]), requirements[3], target=grouped
        ),
    )
    residual = graph.group(
        "all", graph.atom(requirements[5], profit), graph.atom(requirements[5], asset)
    )
    first_product = graph.mention(
        graph.effect("state", factors[1], factors[4]), factors[2], target=grouped
    )
    next_product = graph.mention(
        graph.effect("state", factors[1], factors[6]), factors[2], target=grouped
    )
    return [
        grouped,
        graph.exception(insufficient, requirements[4], residual),
        graph.rule(graph.atom(factors[3]), first_product),
        graph.rule(
            graph.group("all", graph.atom(factors[3]), graph.atom(factors[5])),
            next_product,
        ),
    ]


def _incapacity_exception(graph: _Graph, sections: _Sections) -> list[Test]:
    routes, limitation = _require_sections(sections, "1", "2")
    lead, (nature, wrong, control), _ = _list_parts(routes, ("a", "b", "c"))
    opening = lead.match(
        r"(Nothing\s+is\s+an\s+offence)\s+(which\s+is\s+done\s+by\s+a\s+person\s+who,\s*"
        r"at\s+the\s+time\s+of\s+doing\s+it,\s*by\s+reason\s+of\s+unsoundness\s+of\s+mind,\s*is)\s*[—–:]"
    )
    grounds = (
        nature.match(r"(incapable\s+of\s+knowing\s+the\s+nature\s+of\s+the\s+act);")[1],
        wrong.match(
            r"(incapable\s+of\s+knowing\s+that\s+what\s+(?:he|she|the\s+person)\s+is\s+doing\s+is\s+wrong);\s*or"
        )[1],
        control.match(
            r"(completely\s+deprived\s+of\s+any\s+power\s+to\s+control\s+(?:his|her|their)\s+actions)\."
        )[1],
    )
    lead, (standards, law), _ = _list_parts(limitation, ("a", "b"))
    scope = lead.match(
        r"(?P<cue>(?P<reference>Subsection\s+\(1\)\((?P<target>[abc])\))\s+applies\s+only\s+if)\s+"
        r"(?P<test>the\s+person\s+is\s+incapable\s+of\s+knowing\s+that\s+(?:his|her|their)\s+act)\s*[—–:]"
    )
    standards_test = standards.match(
        r"(is\s+wrong\s+by\s+the\s+ordinary\s+standards\s+of\s+reasonable\s+and\s+honest\s+persons);\s*and"
    )[1]
    law_test = law.match(r"(is\s+wrong\s+as\s+contrary\s+to\s+law)\.")[1]
    rules = [
        graph.rule(graph.atom(opening[2], ground), graph.effect("state", opening[1]))
        for ground in grounds
    ]
    index = "abc".index(scope["target"].text.casefold())
    target = rules[index]
    requirement = graph.group(
        "all",
        graph.mention(
            graph.atom(scope["test"], standards_test), scope["reference"], target=target
        ),
        graph.atom(scope["test"], law_test),
        wording=(scope["test"], standards_test, law_test),
    )
    rules[index] = graph.exception(
        target, scope["cue"], graph.negate(scope["cue"], requirement)
    )
    return rules


def _omission_penalty_tiers(graph: _Graph, sections: _Sections) -> list[Test]:
    basic, specified = _require_sections(sections, "1", "2")
    first, basic_cases, _ = _list_parts(basic, ("a", "b"))
    second, specified_cases, _ = _list_parts(specified, ("a", "b"))
    offence = first.match(
        r"A\s+person\s+who,\s*(?P<duty>being\s+legally\s+bound\s+to\s+give\s+any\s+notice\s+or\s+to\s+furnish\s+information\s+"
        r"on\s+any\s+subject\s+to\s+any\s+public\s+servant,\s*as\s+such),\s*"
        r"(?P<omission>intentionally\s+omits\s+to\s+give\s+such\s+notice\s+or\s+to\s+furnish\s+such\s+information\s+"
        r"in\s+the\s+manner\s+and\s+at\s+the\s+time\s+required\s+by\s+law),\s*(?P<modal>shall\s*[—–:])"
    )
    tier = second.match(
        r"(?P<intro>If\s+the\s+notice\s+or\s+information\s+required\s+to\s+be\s+given)\s+"
        r"(?P<concerns>respects\s+the\s+commission\s+of\s+an\s+offence),\s*or\s+"
        r"(?P<required>is\s+required)\s+(?P<prevent>for\s+the\s+purpose\s+of\s+preventing\s+the\s+commission\s+of\s+an\s+offence)"
        r"\s+or\s+(?P<apprehend>in\s+order\s+to\s+the\s+apprehension\s+of\s+an\s+offender),\s*"
        r"(?P<guilty>any\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<cite>subsection\s+\(1\)))"
        r"\s+(?P<modal>shall\s*[—–:])"
    )

    def liability() -> Test:
        return graph.group(
            "all", graph.atom(offence["duty"]), graph.atom(offence["omission"])
        )

    primary = liability()
    return _person_penalty_rules(
        graph,
        (basic_cases, (primary, liability()), offence["modal"]),
        (
            specified_cases,
            (
                _information_penalty_guard(graph, tier, primary),
                _information_penalty_guard(graph, tier, primary),
            ),
            tier["modal"],
        ),
    )


def _information_penalty_guard(graph: _Graph, tier: _Capture, primary: Test) -> Test:
    circumstances = graph.group(
        "any",
        graph.atom(tier["intro"], tier["concerns"]),
        graph.atom(tier["intro"], tier["required"], tier["prevent"]),
        graph.atom(tier["intro"], tier["required"], tier["apprehend"]),
    )
    guilt = graph.mention(graph.atom(tier["guilty"]), tier["cite"], target=primary)
    return graph.group("all", circumstances, guilt)


def _assistance_penalty_tiers(graph: _Graph, sections: _Sections) -> list[Test]:
    basic, specified = _require_sections(sections, "1", "2")
    first, basic_cases, _ = _list_parts(basic, ("a", "b"))
    second, specified_cases, _ = _list_parts(specified, ("a", "b"))
    offence = first.match(
        r"A\s+person\s+who,\s*(?P<duty>being\s+bound\s+(?P<law>by\s+law)\s+to\s+"
        r"render\s+or\s+furnish\s+assistance\s+to\s+any\s+public\s+(?P<role>servant|officer)\s+"
        r"in\s+the\s+execution\s+of\s+the\s+public\s+(?P=role)[’']s\s+public\s+duty),\s*"
        r"(?P<omission>intentionally\s+omits\s+to\s+give\s+such\s+assistance),\s*"
        r"(?P<modal>shall\s*[—–:])"
    )
    role = offence["role"].text
    tier = second.match(
        r"(?P<demand>If\s+such\s+assistance\s+is\s+demanded\s+of\s+the\s+person\s+mentioned\s+in\s+"
        rf"(?P<cite>subsection\s+\(1\))\s+by\s+a\s+public\s+{role}\s+"
        r"(?P<competence>legally\s+competent\s+to\s+make\s+such\s+demand))\s+"
        r"(?P<purpose>for\s+the\s+purposes)\s+"
        r"(?P<execute>of\s+executing\s+any\s+process\s+lawfully\s+issued\s+by\s+a\s+court),\s*or\s+"
        r"(?P<prevent>of\s+preventing\s+the\s+commission\s+of\s+an\s+offence),\s*or\s+"
        r"(?P<suppress>of\s+suppressing\s+a\s+riot\s+or\s+an\s+affray),\s*or\s+"
        r"(?P<apprehend>of\s+apprehending\s+a\s+person\s+charged\s+with\s+or\s+guilty\s+of\s+an\s+offence),\s*"
        r"(?P<escape>or\s+of\s+having\s+escaped\s+from\s+lawful\s+custody),\s*"
        r"(?P<guilty>the\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+"
        r"(?P<that>that\s+subsection))\s+(?P<modal>shall\s*[—–:])"
    )

    def liability() -> Test:
        return graph.group(
            "all",
            graph.mention(graph.atom(offence["duty"]), offence["law"]),
            graph.atom(offence["omission"]),
        )

    def enhanced() -> Test:
        demand = graph.mention(graph.atom(tier["demand"]), tier["cite"], target=primary)
        graph.mention(demand, tier["competence"])
        purposes = graph.group(
            "any",
            *(
                graph.atom(tier["purpose"], tier[route])
                for route in ("execute", "prevent", "suppress", "apprehend")
            ),
        )
        guilt = graph.mention(graph.atom(tier["guilty"]), tier["that"], target=primary)
        return graph.group("all", demand, purposes, guilt)

    primary = liability()
    return [
        *_person_penalty_rules(
            graph,
            (basic_cases, (primary, liability()), offence["modal"]),
            (specified_cases, (enhanced(), enhanced()), tier["modal"]),
        ),
        graph.ambiguity(
            tier["escape"],
            "It is unclear what the words about escaping lawful custody qualify.",
        ),
    ]


def _false_information_penalty_tiers(graph: _Graph, sections: _Sections) -> list[Test]:
    basic, specified = _require_sections(sections, "1", "2")
    marker = _EXPLANATION_SUFFIX.search(specified.text)
    operative = specified.slice(0, marker.start()) if marker else specified
    first, basic_cases, _ = _list_parts(basic, ("a", "b"))
    second, specified_cases, _ = _list_parts(operative, ("a", "b"))
    offence = first.match(
        r"A\s+person\s+who,\s*(?P<duty>being\s+(?P<authority>legally\s+bound\s+to\s+furnish\s+information)"
        r"\s+on\s+any\s+subject\s+to\s+any\s+public\s+(?:servant|officer),\s*as\s+such),\s*"
        r"(?P<conduct>furnishes,\s*as\s+true,\s*information\s+on\s+the\s+subject)\s+"
        r"which\s+the\s+person\s+(?P<knows>knows)\s+or\s+(?P<belief>has\s+reason\s+to\s+believe)"
        r"\s+(?P<falsity>to\s+be\s+false),\s*(?P<modal>shall\s*[—–:])"
    )
    tier = second.match(
        r"(?P<intro>If\s+the\s+information\s+which\s+the\s+person\s+mentioned\s+in\s+"
        r"subsection\s+\(1\)\s+is\s+legally\s+bound\s+to\s+furnish)\s+"
        r"(?P<concerns>respects\s+the\s+commission\s+of\s+an\s+offence),\s*or\s+"
        r"(?P<required>is\s+required)\s+(?P<prevent>for\s+the\s+purpose\s+of\s+preventing\s+the\s+commission\s+of\s+an\s+offence)"
        r",?\s+or\s+(?P<apprehend>in\s+order\s+to\s+the\s+apprehension\s+of\s+an\s+offender),\s*"
        r"(?P<guilty>the\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<cite>that\s+subsection))"
        r"\s+(?P<modal>shall\s*[—–:])"
    )

    def liability() -> Test:
        return graph.group(
            "all",
            graph.mention(graph.atom(offence["duty"]), offence["authority"]),
            graph.atom(offence["conduct"]),
            graph.group(
                "any",
                *(
                    graph.atom(offence[route], offence["falsity"])
                    for route in ("knows", "belief")
                ),
            ),
        )

    primary = liability()
    basic_other = liability()
    enhanced = _information_penalty_guard(graph, tier, primary)
    rules = _person_penalty_rules(
        graph,
        (basic_cases, (primary, basic_other), offence["modal"]),
        (
            specified_cases,
            (enhanced, _information_penalty_guard(graph, tier, primary)),
            tier["modal"],
        ),
    )
    if not marker:
        return rules
    explanation = specified.slice(marker.start())
    extension = explanation.match(
        rf"{_EXPLANATION_LABEL}(?P<scope>In\s+(?P<here>this\s+section)\s+and\s+"
        r"(?P<sections>section\s+[1-9]\d{0,3}[A-Z]*)),\s*"
        rf"{_TERRITORIAL_INCLUSION},\s*and\s+"
        r'(?P<offender>[“"]offender[”"])\s+includes\s+(?P<allegation>any\s+person\s+who\s+is\s+alleged\s+'
        r"to\s+have\s+been\s+guilty\s+of\s+(?P<previous>any\s+such\s+act))\."
    )
    local_use = rules[2]
    included_offence = _territorial_offence_definition(
        graph,
        extension,
        local_use,
        tier["concerns"],
        explanation.slice(0, extension.match.end("hypothetical")),
    )
    offender = graph.definition(
        extension["scope"],
        extension["offender"],
        extension["allegation"],
        mode="includes",
    )
    graph.mention(offender, extension["sections"])
    graph.mention(
        offender, extension["here"], target=local_use, target_excerpt=tier["apprehend"]
    )
    graph.mention(
        offender,
        extension["previous"],
        target=included_offence,
        target_excerpt=extension["foreign"],
    )
    return [*rules, included_offence, offender]


def _process_interference_penalty_tiers(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    basic, specified = _require_sections(sections, "1", "2")
    first, (serving, affixing, proclamation, *basic_cases), indent = _list_parts(
        basic, ("a", "b", "c", "d", "e")
    )
    second, specified_cases, _ = _list_parts(specified, ("a", "b"))
    first.match(r"A\s+person\s+who\s+in\s+any\s+manner\s*[—–:]")
    service = serving.match(
        r"(?P<conduct>intentionally\s+prevents\s+the\s+serving\s+on\s+(?:himself|herself|themselves),\s*"
        r"or\s+on\s+any\s+other\s+person,\s+of\s+any\s+summons,\s*notice\s+or\s+order),\s*"
        r"(?P<issuer>proceeding\s+from\s+any\s+public\s+(?P<role>servant|officer)\s+"
        r"(?P<competence>legally\s+competent,\s*as\s+such\s+public\s+(?P=role),\s*"
        r"to\s+issue\s+such\s+summons,\s*notice\s+or\s+order));"
    )
    placement = affixing.match(
        r"(?P<prevent>intentionally\s+prevents\s+the\s+lawful\s+affixing\s+to\s+any\s+place\s+"
        r"of\s+any\s+such\s+summons,\s*notice\s+or\s+order),\s*or\s+"
        r"(?P<removal>intentionally\s+removes\s+any\s+such\s+summons,\s*notice\s+or\s+order"
        r"\s+from\s+any\s+place\s+to\s+which\s+it\s+is\s+lawfully\s+affixed);\s*or"
    )
    role = service["role"].text
    public = proclamation.match(
        r"(?P<conduct>intentionally\s+prevents\s+the\s+lawful\s+making\s+of\s+any\s+proclamation),\s*"
        rf"(?P<authority>under\s+the\s+authority\s+of\s+any\s+public\s+{role}\s+legally\s+competent,\s*"
        rf"as\s+such\s+public\s+{role},\s*to\s+direct\s+such\s+proclamation\s+to\s+be\s+made),"
        rf"{_LINE_GAP}(?P<dedent>[ \t]*)(?P<modal>shall\s*[—–:])"
    )
    _require_dedent(indent, public.match["dedent"])
    tier = second.match(
        r"(?P<order>If\s+the\s+summons,\s*notice,\s*order,\s*or\s+proclamation\s+is)\s+"
        r"(?P<attendance>to\s+attend\s+in\s+person\s+or\s+by\s+agent\s+before\s+a\s+court),\s*or\s+"
        r"(?P<production>to\s+produce\s+a\s+document\s+or\s+an\s+electronic\s+record\s+before\s+a\s+court),\s*"
        r"(?P<guilty>any\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+"
        r"(?P<cite>subsection\s+\(1\)))\s+(?P<modal>shall\s*[—–:])"
    )

    def liability() -> Test:
        issuer = graph.mention(graph.atom(service["issuer"]), service["competence"])
        return graph.group(
            "any",
            graph.group("all", graph.atom(service["conduct"]), issuer),
            *(
                graph.mention(
                    graph.atom(placement[branch]), placement[branch], target=issuer
                )
                for branch in ("prevent", "removal")
            ),
            graph.mention(
                graph.atom(public["conduct"], public["authority"]), public["authority"]
            ),
        )

    def enhanced() -> Test:
        return graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.atom(tier["order"], tier[reason])
                    for reason in ("attendance", "production")
                ),
            ),
            graph.mention(graph.atom(tier["guilty"]), tier["cite"], target=primary),
        )

    primary = liability()
    return _person_penalty_rules(
        graph,
        (tuple(basic_cases), (primary, liability()), public["modal"]),
        (specified_cases, (enhanced(), enhanced()), tier["modal"]),
    )


def _disobedience_penalty_tiers(graph: _Graph, sections: _Sections) -> list[Test]:
    basic, enhanced = _require_sections(sections, "1", "2")
    marker = _EXPLANATION_SUFFIX.search(enhanced.text)
    main = enhanced.slice(0, marker.start()) if marker else enhanced
    first, basic_cases, _ = _list_parts(basic, ("a", "b"))
    second, enhanced_cases, _ = _list_parts(main, ("a", "b"))
    ordinary = first.match(
        r"A\s+person\s+who,\s*(?P<knowledge>knowing\s+that\s+by\s+an\s+order\s+promulgated\s+by\s+"
        r"a\s+public\s+(?:servant|officer)\s+(?P<authority>lawfully\s+empowered\s+to\s+"
        r"promulgate\s+such\s+order)\s+the\s+person\s+is\s+directed)\s+"
        r"(?P<abstain>to\s+abstain\s+from\s+a\s+certain\s+act),\s*or\s+"
        r"(?P<property>to\s+take\s+certain\s+order\s+with\s+certain\s+property\s+in\s+"
        r"the\s+person[’']s\s+possession\s+or\s+under\s+the\s+person[’']s\s+management),\s*"
        r"(?P<conduct>disobeys\s+such\s+direction),\s*(?P<modal>shall),\s*"
        r"(?P<harm>if\s+such\s+disobedience\s+causes\s+or\s+tends\s+to\s+cause\s+obstruction,\s*"
        r"annoyance\s+or\s+injury,\s*or\s+risk\s+of\s+obstruction,\s*annoyance\s+or\s+injury,\s*"
        r"to\s+any\s+person\s+lawfully\s+employed)\s*[—–:]"
    )
    special = second.match(
        r"(?P<lead>If\s+such\s+disobedience\s+mentioned\s+in\s+(?P<cite>subsection\s+\(1\)))\s+"
        r"(?P<danger>causes\s+or\s+tends\s+to\s+cause\s+danger\s+to\s+human\s+life,\s*health\s+or\s+safety),\s*or\s+"
        r"(?P<disorder>causes\s+or\s+tends\s+to\s+cause\s+a\s+riot\s+or\s+an\s+affray),\s*"
        r"(?P<guilt>the\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+"
        r"(?P<that>that\s+subsection))\s+(?P<modal>shall\s*[—–:])"
    )

    def liability() -> Test:
        knowledge = graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(ordinary["knowledge"], ordinary[direction]),
                    ordinary["authority"],
                )
                for direction in ("abstain", "property")
            ),
        )
        return graph.group(
            "all",
            knowledge,
            graph.atom(ordinary["conduct"]),
            graph.atom(ordinary["harm"]),
        )

    def aggravation() -> Test:
        effects = graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(special["lead"], special[result]),
                    special["cite"],
                    target=primary,
                )
                for result in ("danger", "disorder")
            ),
        )
        guilt = graph.mention(
            graph.atom(special["guilt"]), special["that"], target=primary
        )
        return graph.group("all", effects, guilt)

    primary = liability()
    rules = _person_penalty_rules(
        graph,
        (basic_cases, (primary, liability()), ordinary["modal"]),
        (enhanced_cases, (aggravation(), aggravation()), special["modal"]),
    )
    if not marker:
        return rules
    explanation = enhanced.slice(marker.start()).match(
        rf"{_EXPLANATION_LABEL}(?P<intent>It\s+is\s+not\s+necessary\s+that\s+the\s+offender\s+"
        r"should\s+intend\s+to\s+produce\s+harm,\s*or\s+contemplate\s+(?:his|her|their)\s+"
        r"disobedience\s+as\s+likely\s+to\s+produce\s+harm)\.\s+"
        r"(?P<clarity>It\s+is\s+sufficient\s+that\s+(?:he\s+knows|she\s+knows|they\s+know)\s+of\s+"
        r"the\s+order\s+which\s+(?:he\s+disobeys|she\s+disobeys|they\s+disobey),\s*and\s+"
        r"that\s+(?:his|her|their)\s+disobedience\s+produces,\s*or\s+is\s+likely\s+to\s+produce,\s*harm)\."
    )
    return [
        *rules,
        graph.effect("state", explanation["intent"]),
        graph.effect("state", explanation["clarity"]),
    ]


def _person_penalty_rules(
    graph: _Graph,
    *tiers: tuple[tuple[_Passage, ...], tuple[Test, Test], _Passage],
) -> list[Test]:
    rules = []
    for categories, predicates, modal in tiers:
        for index, (paragraph, predicate) in enumerate(
            zip(categories, predicates, strict=True)
        ):
            close = (r";\s*or", r"\.")[index]
            branch = paragraph.match(
                rf"(?P<category>{PENALTY_CATEGORY}),\s*(?P<terms>{LETTERED_PENALTY}){close}"
            )
            category = (r"in\s+the\s+case\b", r"in\s+any\s+other\b")[index]
            if not re.match(
                category, branch["category"].text, re.I
            ) or not is_complete_penalty_effect("shall " + branch["terms"].text):
                raise _Unmatched
            rules.append(
                graph.rule(
                    graph.group("all", predicate, graph.atom(branch["category"])),
                    graph.effect("require", modal, branch["terms"]),
                )
            )
    return rules


def _lawful_taking_resistance(graph: _Graph, lead: _Passage) -> Test:
    words = lead.match(
        r"(?P<conduct>offers\s+any\s+resistance\s+to\s+the\s+taking\s+of\s+any\s+property)\s+"
        r"(?P<authority>by\s+the\s+lawful\s+authority\s+of\s+any\s+public\s+(?:servant|officer)),\s*"
        r"(?P<knowledge>knowing)\s+or\s+(?P<belief>having\s+reason\s+to\s+believe)\s+"
        r"(?P<status>that\s+the\s+person\s+is\s+such\s+public\s+(?:servant|officer))"
    )
    return graph.group(
        "all",
        graph.atom(words["conduct"], words["authority"]),
        graph.group(
            "any",
            graph.atom(words["knowledge"], words["status"]),
            graph.atom(words["belief"], words["status"]),
        ),
    )


def _public_officer_obstruction(graph: _Graph, lead: _Passage) -> Test:
    words = lead.match(
        r"(?P<conduct>intentionally\s+obstructs\s+any\s+sale\s+of\s+property)\s+"
        r"(?P<setting>offered\s+for\s+sale\s+by\s+the\s+lawful\s+authority\s+of\s+any\s+public\s+(?:servant|officer)\s+as\s+such)"
        r"|(?P<function>voluntarily\s+obstructs\s+any\s+public\s+(?P<role>servant|officer)\s+"
        r"in\s+the\s+discharge\s+of\s+the\s+public\s+(?P=role)[’']s\s+public\s+functions)"
    )
    if words.match["function"]:
        return graph.atom(words["function"])
    return graph.atom(words["conduct"], words["setting"])


def _authority_penalty_parts(
    passage: _Passage,
) -> tuple[_Capture, tuple[_Passage, ...]]:
    lead, categories, _ = _list_parts(passage, ("a", "b"))
    words = lead.match(
        r"A\s+person\s+who\s*(?P<conduct>[^;\r\n]+?),\s*(?P<modal>shall\s*[—–:])"
    )
    return words, categories


def _authority_sale_or_taking_penalties(graph: _Graph, passage: _Passage) -> list[Test]:
    words, categories = _authority_penalty_parts(passage)
    conduct = words["conduct"]
    build = (
        _lawful_taking_resistance
        if conduct.text.casefold().startswith("offers")
        else _public_officer_obstruction
    )
    return _person_penalty_rules(
        graph,
        (categories, (build(graph, conduct), build(graph, conduct)), words["modal"]),
    )


def _bid_at_authorised_sale(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, categories = _authority_penalty_parts(passage)
    words = lead["conduct"].match(
        r",\s*(?P<sale>at\s+any\s+sale\s+of\s+property\s+held\s+by\s+the\s+lawful\s+authority\s+of\s+"
        r"a\s+public\s+(?:servant|officer)\s+as\s+such),\s*"
        r"(?P<incapacity>purchases\s+or\s+bids\s+for\s+any\s+property\s+on\s+account\s+of\s+"
        r"the\s+person\s+or\s+another\s+person,\s*whom\s+the\s+person\s+knows\s+to\s+be\s+under\s+"
        r"a\s+legal\s+incapacity\s+to\s+purchase\s+that\s+property\s+at\s+that\s+sale),\s*or\s+"
        r"(?P<bid>bids\s+for\s+such\s+property)\s+"
        r"(?P<intent>not\s+intending\s+to\s+perform\s+the\s+obligations\s+under\s+which\s+"
        r"the\s+person\s+lays\s+(?:himself|herself|themselves)\s+by\s+such\s+bidding)"
    )

    def condition() -> Test:
        return graph.group(
            "all", graph.atom(words["sale"]), graph.atom(words["bid"], words["intent"])
        )

    return [
        *_person_penalty_rules(
            graph, (categories, (condition(), condition()), lead["modal"])
        ),
        graph.ambiguity(
            words["incapacity"],
            "The purchase or bidding route leaves the attachment of the known incapacity to the two named persons uncertain.",
        ),
    ]


def _obstruction_with_scope_clarification(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    general, clarification = _require_sections(sections, "1", "2")
    words, categories = _authority_penalty_parts(general)
    detail = clarification.match(
        r"For\s+the\s+purposes\s+of\s+(?P<scope>this\s+section),\s*"
        r"(?P<effect>an\s+obstruction\s+may\s+be\s+caused\s+other\s+than\s+by\s+the\s+use\s+of\s+"
        r"physical\s+means\s+or\s+threatening\s+language\s+by\s+a\s+person\s+against\s+a\s+public\s+(?:servant|officer))\."
    )
    conduct = words["conduct"]
    predicates = (
        _public_officer_obstruction(graph, conduct),
        _public_officer_obstruction(graph, conduct),
    )
    return [
        *_person_penalty_rules(graph, (categories, predicates, words["modal"])),
        graph.mention(
            graph.effect("state", detail["effect"]),
            detail["scope"],
            target=predicates[0],
        ),
    ]


_INTENDED_OR_LIKELY_CAUSE = (
    r"(?P<intend>intending\s+thereby\s+to\s+cause),\s*or\s+"
    rf"(?P<likely>knowing\s+it\s+to\s+be\s+likely\s+that\s+{_COMPARATIVE_PRONOUN}\s+will\s+thereby\s+cause),"
)


def _evidence_for_intended_conviction(graph: _Graph, words: _Capture) -> Test:
    conduct = graph.group(
        "any",
        *(graph.atom(words[key], words["evidence"]) for key in ("give", "fabricate")),
    )
    return graph.group(
        "all",
        conduct,
        graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(words[fault], words["conviction"], words["term"]),
                    words["law"],
                )
                for fault in ("intend", "likely")
            ),
        ),
    )


def _penalty_for_intended_conviction(graph: _Graph, sections: _Sections) -> list[Test]:
    fixed_search, life_search = _require_sections(sections, "1", "2")
    trigger = (
        r"Whoever\s+(?P<give>gives)\s+or\s+(?P<fabricate>fabricates)\s+(?P<evidence>false\s+evidence),\s*"
        rf"{_INTENDED_OR_LIKELY_CAUSE}\s*"
        r"(?P<conviction>any\s+person\s+to\s+be\s+convicted\s+of\s+an\s+offence\s+which\s+"
        r"(?P<law>by\s+this\s+Code\s+or\s+under\s+any\s+other\s+law\s+for\s+the\s+time\s+being\s+in\s+force)\s+"
        r"is\s+not\s+capital),\s*but\s+(?P<term>punishable\s+with\s+imprisonment\s+"
    )
    term = fixed_search.match(
        trigger
        + r"for\s+a\s+term\s+of\s+[1-9]\d*\s+years\s+or\s+upwards),\s*"
        + rf"(?P<penalty>{COMPARATIVE_PENALTY_EXCLUSION.pattern})\."
    )
    life = life_search.match(
        trigger
        + r"for\s+life),\s*(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(life["penalty"].text):
        raise _Unmatched
    return [
        graph.rule(
            _evidence_for_intended_conviction(graph, term),
            graph.mention(graph.effect("require", term["penalty"]), term["comparator"]),
        ),
        graph.rule(
            _evidence_for_intended_conviction(graph, life),
            graph.effect("require", life["penalty"]),
        ),
    ]


_GIVE_GRATIFICATION = (
    r"gives,\s*confers,\s*or\s+procures,\s*promises\s+or\s+offers\s+to\s+give,\s*confer,\s*"
    r"or\s+procure\s+or\s+attempts\s+to\s+procure,\s*any\s+gratification\s+to,\s*upon,\s*or\s+for\s+any\s+person"
)
_JUDICIAL_APPEARANCE = r"(?P<proceeding>in\s+any\s+judicial\s+proceeding)"
_WITNESS_RESULT = (
    r"(?P<false>give\s+false\s+testimony)\s+or\s+(?P<withhold>withhold\s+true\s+testimony)\s+or\s+"
    r"(?P<abstain>abstain\s+from\s+giving\s+evidence)"
)


def _witness_testimony_choice(graph: _Graph, words: _Capture, definition: Test) -> Test:
    context: tuple[_Passage, ...] = (words["witness"], words["proceeding"])
    if words.match.groupdict().get("modal"):
        context = (*context, words["modal"])
    return graph.group(
        "all",
        graph.atom(words["conduct"]),
        graph.mention(
            graph.atom(*context),
            words["proceeding"],
            target=definition,
        ),
        graph.group(
            "any",
            *(graph.atom(words[route]) for route in ("false", "withhold", "abstain")),
        ),
    )


def _interference_with_reporting_or_testimony(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    provision, glossary = _require_sections(sections, "1", "2")
    lead, (reporting, witness, inducement, receipt), indent = _list_parts(
        provision, ("a", "b", "c", "d")
    )
    lead.match(r"Whoever\s*[—–:]")
    definition_words = glossary.match(
        r'In\s+(?P<scope>this\s+section),\s*(?P<term>“judicial\s+proceeding”|"judicial\s+proceeding")\s+'
        r"(?P<means>means)\s+(?P<meaning>any\s+proceeding\s+in\s+the\s+course\s+of\s+which\s+evidence\s+is\s+or\s+may\s+be\s+legally\s+taken)\."
    )
    definition = graph.definition(
        definition_words["means"], definition_words["term"], definition_words["meaning"]
    )
    suppressed = reporting.match(
        rf"(?P<conduct>{_GIVE_GRATIFICATION}),\s*"
        r"(?P<agreement>upon\s+any\s+agreement\s+or\s+understanding\s+that\s+any\s+person\s+who\s+is\s+aware\s+of\s+any\s+offence)\s+"
        r"\((?P<duty>being\s+an\s+offence\s+which\s+any\s+person\s+is\s+legally\s+bound\s+to\s+give\s+information\s+respecting\s+that\s+offence)\)\s+"
        r"(?P<outcome>will\s+abstain\s+from\s+reporting\s+that\s+offence\s+to\s+the\s+police\s+or\s+any\s+agency\s+charged\s+by\s+law\s+with\s+the\s+duty\s+of\s+investigating\s+offences);"
    )
    bribed = witness.match(
        rf"(?P<conduct>{_GIVE_GRATIFICATION},\s*upon\s+any\s+agreement\s+or\s+understanding)\s+"
        r"(?P<witness>that\s+any\s+person\s+called\s+or\s+to\s+be\s+called\s+as\s+a\s+witness)\s+"
        rf"{_JUDICIAL_APPEARANCE}\s+(?P<modal>will)\s+{_WITNESS_RESULT};"
    )
    induced = inducement.match(
        r"(?P<conduct>attempts\s+by\s+any\s+means\s+to\s+induce)\s+"
        r"(?P<witness>a\s+person\s+called\s+or\s+to\s+be\s+called\s+as\s+a\s+witness)\s+"
        rf"{_JUDICIAL_APPEARANCE}\s+to\s+{_WITNESS_RESULT};\s*or"
    )
    received = receipt.match(
        r"(?P<conduct>asks,\s*receives,\s*or\s+obtains,\s*or\s+agrees\s+or\s+attempts\s+to\s+receive\s+or\s+obtain,\s*"
        r"any\s+property\s+or\s+benefit\s+of\s+any\s+kind\s+for\s+(?:himself|herself|themselves),\s*or\s+any\s+other\s+person,\s*"
        r"upon\s+any\s+agreement\s+or\s+understanding)\s+"
        r"(?P<witness>that\s+any\s+person\s+will\s+as\s+a\s+witness)\s+"
        rf"{_JUDICIAL_APPEARANCE}\s+{_WITNESS_RESULT},"
        rf"{_LINE_GAP}(?P<indent>[ \t]*)(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    _require_dedent(indent, received.match["indent"])
    if not is_complete_penalty_effect(received["penalty"].text):
        raise _Unmatched
    report = graph.group(
        "all",
        graph.atom(suppressed["conduct"]),
        graph.mention(
            graph.atom(
                suppressed["agreement"], suppressed["duty"], suppressed["outcome"]
            ),
            suppressed["duty"],
        ),
    )
    criteria = graph.group(
        "any",
        report,
        *(
            _witness_testimony_choice(graph, words, definition)
            for words in (bribed, induced, received)
        ),
    )
    rule = graph.rule(criteria, graph.effect("require", received["penalty"]))
    graph.mention(definition, definition_words["scope"], target=rule)
    return [rule, definition]


_IMMEDIATE_PHYSICAL_FEAR = r"of\s+instant\s+death,\s*(?:or\s+)?of\s+instant\s+hurt,\s*or\s+of\s+instant\s+wrongful\s+restraint"


def _robbery_by_theft(graph: _Graph, passage: _Passage) -> Test:
    words = passage.match(
        r'(?P<finding>(?P<theft>Theft)\s+is\s+(?:“robbery”|"robbery"))\s+(?P<if>if),\s*'
        r"(?P<before>in\s+order\s+to\s+commit\s+theft),\s*or\s+(?P<during>in\s+committing\s+the\s+theft),\s*or\s+"
        r"(?P<away>in\s+carrying\s+away\s+or\s+attempting\s+to\s+carry\s+away\s+property\s+obtained\s+by\s+the\s+theft),\s*"
        r"(?P<conduct>the\s+offender,\s*for\s+that\s+end,\s*voluntarily\s+causes\s+or\s+attempts\s+to\s+cause\s+to\s+any\s+person)\s+"
        r"(?P<physical>death,\s*or\s+hurt,\s*or\s+wrongful\s+restraint),\s*or\s+"
        rf"(?P<fear>fear\s+{_IMMEDIATE_PHYSICAL_FEAR})\."
    )
    stages = graph.group(
        "any", *(graph.atom(words[key]) for key in ("before", "during", "away"))
    )
    harms = graph.group(
        "any",
        *(graph.atom(words["conduct"], words[key]) for key in ("physical", "fear")),
    )
    return graph.rule(
        graph.group("all", stages, harms),
        graph.mention(graph.effect("state", words["finding"]), words["theft"]),
        cue=words["if"],
        wording=passage,
    )


def _robbery_by_extortion(graph: _Graph, passage: _Passage) -> tuple[Test, Test]:
    sentence, explanation = _split_unnumbered_tail(passage, r"Explanation\.[—–]")
    words = sentence.match(
        r'(?P<finding>(?P<extortion>Extortion)\s+is\s+(?:“robbery”|"robbery"))\s+(?P<if>if)\s+'
        r"(?P<presence>the\s+offender,\s*at\s+the\s+time\s+of\s+committing\s+the\s+extortion,\s*is\s+in\s+the\s+presence\s+of\s+the\s+person\s+put\s+in\s+fear),\s*and\s+"
        rf"(?P<fear>commits\s+the\s+extortion\s+by\s+putting\s+that\s+person\s+in\s+fear\s+{_IMMEDIATE_PHYSICAL_FEAR}\s+"
        r"to\s+that\s+person\s+or\s+to\s+some\s+other\s+person),\s*and,\s*"
        r"(?P<delivery>by\s+so\s+putting\s+in\s+fear,\s*induces\s+the\s+person\s+so\s+put\s+in\s+fear\s+"
        r"then\s+and\s+there\s+to\s+deliver\s+up\s+the\s+thing\s+extorted)\."
    )
    detail = explanation.match(
        r"Explanation\.[—–]\s*(?P<effect>The\s+offender\s+is\s+said\s+to\s+be\s+present)\s+"
        rf"(?P<if>if)\s+(?P<near>{_COMPARATIVE_PRONOUN}\s+is\s+sufficiently\s+near\s+to\s+put\s+the\s+other\s+person\s+"
        rf"in\s+fear\s+{_IMMEDIATE_PHYSICAL_FEAR})\."
    )
    presence = graph.atom(words["presence"])
    rule = graph.rule(
        graph.group(
            "all", presence, graph.atom(words["fear"]), graph.atom(words["delivery"])
        ),
        graph.mention(graph.effect("state", words["finding"]), words["extortion"]),
        cue=words["if"],
        wording=sentence,
    )
    scope = graph.rule(
        graph.atom(detail["near"]),
        graph.mention(
            graph.effect("state", detail["effect"]), detail["effect"], target=presence
        ),
        cue=detail["if"],
        wording=explanation,
    )
    return rule, scope


def _robbery_classification(graph: _Graph, sections: _Sections) -> list[Test]:
    scope, taking, demand = _require_sections(sections, "1", "2", "3")
    words = scope.match(
        r"(?P<scope>In\s+all\s+robbery)\s+"
        r"(?P<effect>there\s+is\s+either\s+(?P<theft>theft)\s+or\s+(?P<extortion>extortion))\."
    )
    theft = _robbery_by_theft(graph, taking)
    extortion, presence = _robbery_by_extortion(graph, demand)
    note = graph.effect("state", words["effect"])
    graph.mention(note, words["theft"], target=theft)
    graph.mention(note, words["extortion"], target=extortion)
    return [graph.rule(graph.atom(words["scope"]), note), theft, extortion, presence]


def _external_piracy_and_sentence(graph: _Graph, sections: _Sections) -> list[Test]:
    defining, punishment = _require_sections(sections, "1", "2")
    source = defining.match(
        r"(?P<finding>A\s+person\s+commits\s+piracy)\s+who\s+"
        r"(?P<test>does\s+any\s+act\s+that,\s*by\s+(?P<law>the\s+law\s+of\s+nations),\s*is\s+piracy)\."
    )
    words = punishment.match(
        r"Whoever\s+(?P<base>commits\s+piracy)\s+"
        r"(?P<life>shall\s+be\s+punished\s+with\s+imprisonment\s+for\s+life)\s+and\s+"
        r"(?P<caning>shall\s+be\s+liable\s+to\s+caning),\s*(?P<but>but\s+if)\s+"
        r"(?P<scope>while\s+committing\s+or\s+attempting\s+to\s+commit\s+piracy)\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+(?P<murder>murders\s+or\s+attempts\s+to\s+murder\s+another\s+person)\s+or\s+"
        rf"(?P<danger>does\s+any\s+act\s+that\s+is\s+likely\s+to\s+endanger\s+the\s+life\s+of\s+another\s+person)\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+(?P<death>shall\s+be\s+punished\s+with\s+death)\."
    )
    offence = graph.rule(
        graph.mention(graph.atom(source["test"]), source["law"]),
        graph.effect("state", source["finding"]),
        wording=defining,
    )

    def aggravated() -> Test:
        return graph.group(
            "all",
            graph.mention(graph.atom(words["scope"]), words["scope"], target=offence),
            graph.group(
                "any", graph.atom(words["murder"]), graph.atom(words["danger"])
            ),
        )

    ordinary_terms: tuple[tuple[Literal["require", "state"], str], ...] = (
        ("require", "life"),
        ("state", "caning"),
    )
    ordinary = [
        graph.exception(
            graph.rule(
                graph.mention(graph.atom(words["base"]), words["base"], target=offence),
                graph.effect(mode, words[kind]),
            ),
            words["but"],
            aggravated(),
        )
        for mode, kind in ordinary_terms
    ]
    return [
        offence,
        *ordinary,
        graph.rule(
            aggravated(), graph.effect("require", words["death"]), cue=words["but"]
        ),
    ]


def _induced_prejudice_classification(graph: _Graph, sections: _Sections) -> list[Test]:
    base, excluded, inclusion, deeming, glossary = _require_sections(
        sections, "1", "2", "3", "4", "5"
    )
    lead, alternatives, _ = _list_parts(base, ("a", "b", "c", "d", "e", "f"))
    words = lead.match(
        rf"For\s+the\s+purposes\s+of\s+(?P<scope>section\s+{_PROVISION_CITATION})\s+and\s+"
        r"(?P<subject>subject\s+to\s+(?P<except>subsections\s+\(2\))\s+and\s+(?P<deemed>\(4\))),\s*"
        r"(?P<finding>an\s+act\s+or\s+omission\s+intended\s+to\s+be\s+induced\s+is\s+to\s+a\s+person[’']s\s+prejudice)\s+"
        r"(?P<iff>if,\s*and\s+only\s+if),\s*(?P<trigger>it\s+is\s+one\s+which,\s*(?P<future>if\s+it\s+occurs,\s*will))\s*[—–:]"
    )
    effects = _list_wording(alternatives, join="or")
    if not all(re.match(r"result\s+in\s+", part.text, re.I) for part in effects[:-1]):
        raise _Unmatched
    acceptance = effects[-1].match(
        r"be\s+the\s+result\s+of\s+(?:his|her|their)\s+having\s+accepted\s+a\s+"
        r"(?P<instrument>false\s+instrument)\s+as\s+genuine\s+in\s+connection\s+with\s+(?:his|her|their)\s+performance\s+of\s+any\s+duty"
    )
    disregarded = excluded.match(
        r"For\s+the\s+purpose\s+of\s+this\s+section,\s*"
        r"(?P<duty>an\s+act\s+which\s+a\s+person\s+has\s+an\s+enforceable\s+duty\s+to\s+do)\s+and\s+"
        r"(?P<omission>an\s+omission\s+to\s+do\s+an\s+act\s+which\s+a\s+person\s+is\s+not\s+entitled\s+to\s+do)\s+"
        r"(?P<ignored>shall\s+be\s+disregarded)\."
    )
    machine = inclusion.match(
        r"The\s+reference\s+in\s+(?P<reference>section\s+"
        rf"{_PROVISION_CITATION})\s+to\s+(?P<person>inducing\s+a\s+person\s+\(B\)\s+to\s+accept\s+a\s+false\s+instrument\s+as\s+genuine)\s+"
        r"(?P<includes>includes\s+a\s+reference\s+to)\s+"
        r"(?P<machine>inducing\s+a\s+machine\s+to\s+respond\s+to\s+an\s+instrument\s+as\s+if\s+it\s+were\s+a\s+genuine\s+instrument)\."
    )
    treated = deeming.match(
        r"(?P<where>Where)\s+(?P<condition>(?P<ref>subsection\s+\(3\))\s+applies),\s*"
        r"(?P<act>the\s+act\s+or\s+omission\s+intended\s+to\s+be\s+induced\s+by\s+the\s+machine\s+responding\s+to\s+the\s+instrument)\s+"
        r"(?P<effect>shall\s+be\s+treated\s+as\s+an\s+act\s+or\s+omission\s+to\s+a\s+person[’']s\s+prejudice)\."
    )
    losses = glossary.match(
        r"In\s+(?P<reference>subsection\s+\(1\)\(a\)),\s*(?P<term>[“\"]loss[”\"])\s+"
        r"(?P<includes>includes)\s+(?P<missed>a\s+loss\s+by\s+not\s+getting\s+what\s+one\s+might\s+get),\s*"
        r"as\s+well\s+as\s+(?P<parted>a\s+loss\s+by\s+parting\s+with\s+what\s+one\s+has)\."
    )
    if (
        words["scope"].text.casefold().split()
        != machine["reference"].text.casefold().split()
    ):
        raise _Unmatched
    branches = [graph.atom(words["future"], part) for part in effects]
    graph.mention(branches[-1], acceptance["instrument"])
    assessment = graph.exception(
        graph.mention(graph.effect("state", words["finding"]), words["scope"]),
        words["iff"],
        graph.negate(
            words["trigger"],
            graph.group("any", *branches, wording=(words["trigger"],)),
        ),
    )
    ignore = graph.rule(
        graph.group(
            "any", graph.atom(disregarded["duty"]), graph.atom(disregarded["omission"])
        ),
        graph.effect("require", disregarded["ignored"]),
    )
    machine_scope = graph.mention(
        graph.definition(
            machine["includes"], machine["person"], machine["machine"], mode="includes"
        ),
        machine["reference"],
    )
    machine_rule = graph.rule(
        graph.mention(
            graph.atom(treated["condition"], treated["act"]),
            treated["ref"],
            target=machine_scope,
        ),
        graph.effect("state", treated["effect"]),
        cue=treated["where"],
    )
    assessment = graph.subject_to(
        assessment, words["subject"], words["except"], restriction=ignore
    )
    assessment = graph.subject_to(
        assessment, words["subject"], words["deemed"], restriction=machine_rule
    )
    loss = graph.mention(
        graph.definition(
            losses["includes"],
            losses["term"],
            losses["missed"],
            losses["parted"],
            mode="includes",
        ),
        losses["reference"],
        target=branches[0],
    )
    return [assessment, ignore, machine_scope, machine_rule, loss]


def _representation_scope_rules(
    graph: _Graph, provision: _Passage
) -> tuple[Test, Test, Test, Test]:
    lead, (definition, false, expression, system), _ = _list_parts(
        provision, ("a", "b", "c", "d")
    )
    scope = lead.match(
        rf"For\s+the\s+purposes\s+of\s+this\s+section\s+and\s+(?P<reference>section\s+{_PROVISION_CITATION})\s*[—–:]"
    )
    meaning = definition.match(
        r'(?P<term>[“"]representation[”"])\s+(?P<means>means)\s+'
        r"(?P<definition>any\s+representation\s+as\s+to\s+fact\s+or\s+law,\s*including\s+"
        r"a\s+representation\s+as\s+to\s+the\s+state\s+of\s+mind\s+of\s+the\s+person\s+making\s+the\s+representation,\s*or\s+any\s+other\s+person);"
    )
    untruth = false.match(
        r"(?P<effect>a\s+person\s+makes\s+a\s+false\s+representation)\s+(?P<if>if)\s+"
        r"(?P<actual>it\s+is\s+untrue\s+or\s+misleading),\s*and\s+"
        r"(?P<knows>that\s+person\s+knows\s+that\s+it)\s+(?P<is>is),\s*or\s+(?P<might>might\s+be),\s*"
        r"(?P<incorrect>untrue\s+or\s+misleading);"
    )
    form = expression.match(
        r"(?P<effect>a\s+representation\s+may\s+be\s+express\s+or\s+implied);\s*and"
    )
    deemed = system.match(
        r"(?P<effect>a\s+representation\s+may\s+be\s+regarded\s+as\s+made)\s+(?P<if>if)\s+"
        r"(?P<submitted>it\s+\(or\s+anything\s+implying\s+it\)\s+is\s+submitted\s+in\s+any\s+form\s+to\s+any\s+system\s+or\s+device\s+"
        r"designed\s+to\s+receive,\s*convey\s+or\s+respond\s+to\s+communications\s+\(with\s+or\s+without\s+human\s+intervention\))\."
    )
    defined = graph.mention(
        graph.definition(meaning["means"], meaning["term"], meaning["definition"]),
        scope["reference"],
    )
    finding = graph.rule(
        graph.group(
            "all",
            graph.atom(untruth["actual"]),
            graph.group(
                "any",
                *(
                    graph.atom(untruth["knows"], untruth[key], untruth["incorrect"])
                    for key in ("is", "might")
                ),
            ),
        ),
        graph.mention(
            graph.effect("state", untruth["effect"]), untruth["effect"], target=defined
        ),
        cue=untruth["if"],
    )
    forms = graph.mention(
        graph.effect("state", form["effect"]), form["effect"], target=defined
    )
    submission = graph.rule(
        graph.atom(deemed["submitted"]),
        graph.mention(
            graph.effect("state", deemed["effect"]), deemed["effect"], target=defined
        ),
        cue=deemed["if"],
    )
    return defined, finding, forms, submission


def _financial_interest_deception(graph: _Graph, sections: _Sections) -> list[Test]:
    if tuple(sections) not in (("1", "2", "3", "4"), ("1", "2", "3", "4", "5")):
        raise _Unmatched
    provision, facts, sentencing, limit, *glossary = sections.values()
    lead, (false_rep, non_disclosure, abuse), _ = _list_parts(
        provision, ("a", "b", "c")
    )
    opening = lead.match(
        r"(?P<guilt>A\s+person\s+shall\s+be\s+guilty\s+of\s+an\s+offence)\s+(?P<if>if)\s+"
        rf"{_COMPARATIVE_PRONOUN},\s*(?P<fault>fraudulently\s+or\s+dishonestly)\s*[—–:]"
    )
    false = false_rep.match(r"(?P<action>makes\s+a\s+false\s+representation);")
    omissions = non_disclosure.match(
        r"(?P<action>fails\s+to\s+disclose\s+to\s+another\s+person\s+information\s+which\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+is\s+under\s+a\s+legal\s+duty\s+to\s+disclose);\s*or"
    )
    position = abuse.match(
        r"(?P<action>abuses,\s*whether\s+by\s+act\s+or\s+omission,\s*a\s+position\s+which\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+occupies\s+in\s+which\s+{_COMPARATIVE_PRONOUN}\s+is\s+expected\s+to\s+"
        r"safeguard,\s*or\s+not\s+to\s+act\s+against,\s*the\s+financial\s+interests\s+of\s+another\s+person)\."
    )
    materiality = facts.match(
        r"(?P<effect>A\s+person\s+may\s+be\s+guilty\s+of\s+an\s+offence\s+(?P<scope>under\s+subsection\s+\(1\))\s+"
        r"whether\s+or\s+not\s+the\s+acts\s+in\s+subsection\s+\(1\)\(a\),\s*\(b\)\s+or\s+\(c\)\s+were\s+material)\."
    )
    conviction = sentencing.match(
        r"(?P<guilty>A\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<ref>subsection\s+\(1\)))\s+"
        r"(?P<sentence>shall\s+on\s+conviction\s+(?P<penalty>be\s+punished\s+with\s+[^.;!?]+))\."
    )
    if not is_complete_penalty_effect("shall " + conviction["penalty"].text):
        raise _Unmatched
    notes = _representation_scope_rules(graph, glossary[0]) if glossary else ()
    representation = graph.mention(
        graph.atom(false["action"]), false["action"], target=notes[1] if notes else None
    )
    acts = graph.group(
        "any",
        representation,
        graph.mention(graph.atom(omissions["action"]), omissions["action"]),
        graph.atom(position["action"]),
    )
    rule = graph.rule(
        graph.group("all", graph.atom(opening["fault"]), acts),
        graph.effect("state", opening["guilt"]),
        cue=opening["if"],
    )
    if glossary:
        exclusion = limit.match(
            r"(?P<cue>This\s+section\s+does\s+not\s+apply\s+where)\s+"
            r"(?P<acts>the\s+false\s+representation,\s*failure\s+to\s+disclose\s+or\s+abuse\s+of\s+position\s+mentioned\s+in\s+"
            r"(?P<scope>subsection\s+\(1\)))\s+"
            r"(?P<contract>is\s+directly\s+connected\s+with\s+a\s+written\s+or\s+oral\s+contract\s+for\s+the\s+supply\s+of\s+goods\s+or\s+services)\."
        )
        restriction = graph.mention(
            graph.atom(exclusion["acts"], exclusion["contract"]),
            exclusion["scope"],
            target=acts,
        )
    else:
        exclusion = limit.match(
            r"(?P<cue>This\s+section\s+does\s+not\s+apply\s+to)\s+"
            r"(?P<acts>any\s+act\s+mentioned\s+in\s+(?P<scope>subsection\s+\(1\)))\s+"
            rf"(?P<other>which\s+would\s+constitute\s+an\s+offence\s+under\s+(?P<reference>section\s+{_PROVISION_CITATION}))\."
        )
        restriction = graph.group(
            "all",
            graph.mention(
                graph.atom(exclusion["acts"]), exclusion["scope"], target=acts
            ),
            graph.mention(graph.atom(exclusion["other"]), exclusion["reference"]),
        )
    qualified = graph.exception(rule, exclusion["cue"], restriction)
    return [
        qualified,
        graph.mention(
            graph.effect("state", materiality["effect"]),
            materiality["scope"],
            target=qualified,
        ),
        graph.rule(
            graph.mention(
                graph.atom(conviction["guilty"]), conviction["ref"], target=qualified
            ),
            graph.effect("require", conviction["sentence"]),
        ),
        *notes,
    ]


def _remote_communication_finding(graph: _Graph, sections: _Sections) -> list[Test]:
    classification, glossary = _require_sections(sections, "1", "2")
    words = classification.match(
        r'(?P<finding>A\s+person\s+\((?P<actor>[A-Z])\)\s+is\s+said\s+to\s+[“"]cheat\s+by\s+remote\s+communication[”"])\s+'
        r"(?P<if>if)\s+(?P<cheats>(?P=actor)\s+cheats\s+by\s+deceiving\s+another\s+person\s+\((?P<target>[A-Z])\)),\s*and\s+"
        r"(?P<means>the\s+deception\s+is\s+conducted\s+mainly\s+by\s+way\s+of\s+(?P<ref>remote\s+communication\s+with\s+(?P=target)))\."
    )
    lead, (internet, device, broadcast, other), indent = _list_parts(
        glossary, ("a", "b", "c", "d")
    )
    definition = lead.match(
        r'(?P<scope>In\s+this\s+section),\s*(?P<term>[“"]remote\s+communication[”"])\s+'
        r"(?P<means>means)\s+(?P<method>communication\s+through)\s*[—–:]"
    )
    internet.match(r"the\s+Internet;")
    device.match(r"telephone\s+or\s+any\s+other\s+communication\s+device;")
    broadcast.match(r"television\s+or\s+radio;\s*or")
    tail = other.match(
        r"(?P<other>any\s+other\s+kind\s+of\s+electronic\s+or\s+other\s+technology\s+for\s+facilitating\s+communication),"
        rf"{_LINE_GAP}(?P<indent>[ \t]*)(?P<except>but\s+excludes)\s+"
        r"(?P<order>any\s+specific\s+system\s+or\s+method\s+of\s+communication\s+that\s+the\s+Minister,\s*"
        r"(?P<gazette>by\s+order\s+in\s+the\s+Gazette),\s*declares\s+is\s+not\s+remote\s+communication\s+for\s+the\s+purposes\s+of\s+this\s+section)\."
    )
    _require_dedent(indent, tail.match["indent"])
    meaning = graph.definition(
        definition["scope"],
        definition["term"],
        definition["method"],
        *_list_wording(
            (internet, device, broadcast, tail["other"]), join="or", final=""
        ),
    )
    qualified = graph.exception(
        meaning,
        tail["except"],
        graph.mention(graph.atom(tail["order"]), tail["gazette"]),
    )
    trigger = graph.group(
        "all",
        graph.mention(graph.atom(words["cheats"]), words["cheats"]),
        graph.mention(graph.atom(words["means"]), words["ref"], target=qualified),
    )
    return [
        graph.rule(
            trigger,
            graph.effect("state", words["finding"]),
            cue=words["if"],
            wording=classification,
        ),
        qualified,
    ]


_RANGE_AND_CANING = (
    r"(?P<sentence>(?P<prison>shall\s+be\s+punished\s+with\s+imprisonment\s+for\s+a\s+term\s+[^.;!?]+?)"
    r"\s+and\s+(?P<caning>with\s+caning(?:\s+with\s+not\s+less\s+than\s+[1-9]\d*\s+strokes?)?))"
)


def _required_range_and_caning(graph: _Graph, words: _Capture) -> Test:
    if match_imprisonment_range(words["prison"].text) is None:
        raise _Unmatched
    return graph.sanction_group(
        "all_of",
        words["sentence"],
        graph.effect("require", words["prison"]),
        graph.effect("require", words["caning"]),
    )


def _harm_to_facilitate_offence(graph: _Graph, sections: _Sections) -> list[Test]:
    provision, enhancement = _require_sections(sections, "1", "2")
    base = provision.match(
        r"Whoever,\s*(?P<purpose>in\s+order\s+to\s+commit\s+or\s+to\s+facilitate\s+the\s+commission\s+of\s+an\s+offence\s+against\s+any\s+person\s+"
        rf"under\s+(?P<reference>section\s+{_PROVISION_CITATION})),\s*"
        r"(?P<act>voluntarily\s+causes\s+or\s+attempts\s+to\s+cause\s+to\s+that\s+person)\s+"
        r"(?P<harm>death,\s*or\s+hurt,\s*or\s+wrongful\s+restraint),\s*or\s+"
        rf"(?P<fear>fear\s+of\s+instant\s+death,\s*instant\s+hurt\s+or\s+instant\s+wrongful\s+restraint),\s*{_RANGE_AND_CANING}\."
    )
    lead, (place, age), indent = _list_parts(enhancement, ("a", "b"))
    words = lead.match(
        r"Whoever\s+(?P<offence>commits\s+an\s+offence\s+under\s+(?P<citation>subsection\s+\(1\)))\s*[—–:]"
    )
    location = place.match(r"(?P<case>in\s+a\s+lift\s+in\s+any\s+building);\s*or")[
        "case"
    ]
    youth = age.match(
        r"(?P<case>against\s+any\s+person\s+below\s+[1-9]\d*\s+years\s+of\s+age),"
        rf"{_LINE_GAP}(?P<indent>[ \t]*){_RANGE_AND_CANING}\."
    )
    _require_dedent(indent, youth.match["indent"])
    conduct = graph.group(
        "all",
        graph.mention(graph.atom(base["purpose"]), base["reference"]),
        graph.group(
            "any", *(graph.atom(base["act"], base[key]) for key in ("harm", "fear"))
        ),
    )
    special = graph.rule(
        graph.group(
            "all",
            graph.mention(
                graph.atom(words["offence"]), words["citation"], target=conduct
            ),
            graph.group("any", graph.atom(location), graph.atom(youth["case"])),
        ),
        _required_range_and_caning(graph, youth),
    )
    standard = _required_range_and_caning(graph, base)
    graph.draft.link(special[0], "otherwise", standard[0], *standard[1])
    return [graph.rule(conduct, special)]


def _found_equipped_and_burden(graph: _Graph, sections: _Sections) -> list[Test]:
    provision, burden, presumption = _require_sections(sections, "1", "2", "3")
    lead, (armed, disguised, equipment), indent = _list_parts(
        provision, ("a", "b", "c")
    )
    opening = lead.match(r"(?P<found>Any\s+person\s+who\s+is\s+found)\s*[—–:]")
    weapons = armed.match(
        r"(?P<armed>armed\s+with)\s+(?P<type>any\s+instrument\s+for\s+shooting,\s*stabbing\s+or\s+cutting),\s*or\s+"
        r"(?P<risk>any\s+instrument\s+which,\s*used\s+as\s+a\s+weapon\s+of\s+offence,\s*is\s+likely\s+to\s+cause\s+death),\s*"
        r"(?P<without>without)\s+(?P<authority>lawful\s+authority)\s+or\s+(?P<purpose>a\s+lawful\s+purpose);"
    )
    disguise = disguised.match(
        r"(?P<act>having\s+(?:his|her|their)\s+face\s+covered\s+or\s+otherwise\s+found\s+disguised)\s+"
        r"(?P<intent>with\s+intent\s+to\s+commit\s+any\s+offence);\s*or"
    )
    last = equipment.match(
        r"(?P<equipped>equipped\s+with\s+any\s+article\s+or\s+instrument\s+for\s+use\s+in\s+the\s+course\s+of\s+or\s+"
        r"in\s+connection\s+with\s+any\s+(?P<breaking>house[-‐‑]breaking)),"
        rf"{_LINE_GAP}(?P<indent>[ \t]*)(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+and\s+"
        r"(?P<sentence>shall\s+(?P<conviction>on\s+conviction)\s+(?P<penalty>be\s+punished\s+with\s+[^;.!?]+));\s*and\s+"
        r"(?P<object>any\s+instrument\s+or\s+article),\s*(?P<listed>mentioned\s+in\s+paragraph\s+\(a\)\s+or\s+\(c\)),\s*"
        r"(?P<possessed>found\s+in\s+the\s+possession\s+of\s+that\s+person)\s+(?P<forfeit>shall\s+be\s+forfeited)\."
    )
    _require_dedent(indent, last.match["indent"])
    if not is_complete_penalty_effect("shall " + last["penalty"].text):
        raise _Unmatched
    proof = burden.match(
        r"(?P<context>In\s+any\s+prosecution\s+for\s+an\s+offence\s+under\s+(?P<citation>subsection\s+\(1\)\(a\))),\s*"
        r"(?P<sufficient>it\s+is\s+sufficient\s+for\s+the\s+prosecution\s+to\s+allege\s+and\s+prove\s+that\s+the\s+accused\s+was\s+found\s+"
        r"to\s+be\s+armed\s+with\s+any\s+instrument\s+mentioned\s+in\s+(?P<paragraph>paragraph\s+\(a\)))\s+and\s+"
        r"(?P<burden>the\s+burden\s+is\s+(?P<then>then)\s+on\s+the\s+accused\s+to\s+show\s+that\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+had\s+lawful\s+authority\s+or\s+a\s+lawful\s+purpose\s+to\s+be\s+so\s+armed)\."
    )
    categories, classes, _ = _list_parts(presumption, ("a", "b", "c", "d"))
    presumed = categories.match(
        r"(?P<effect>An\s+article\s+or\s+instrument\s+is\s+presumed\s+to\s+be\s+carried\s+with\s+lawful\s+authority)"
        r"\s+(?P<if>if\s+it\s+is\s+carried\s+by)\s*[—–:]"
    )
    carriers = _list_wording(classes, join="or")
    for carrier, prefix in zip(
        carriers,
        (
            r"any\s+member\s+of\s+",
            r"a\s+forensic\s+specialist\s+or\s+law\s+enforcement\s+officer\s+",
            r"any\s+visiting\s+force\s+lawfully\s+present\s+",
            r"any\s+person\s+as\s+part\s+of\s+",
        ),
        strict=True,
    ):
        if not re.match(prefix, carrier.text, re.I):
            raise _Unmatched
    lawful = graph.atom(weapons["authority"])
    exception = graph.negate(
        weapons["without"], graph.group("any", lawful, graph.atom(weapons["purpose"]))
    )
    weapon = graph.group(
        "any",
        *(graph.atom(weapons["armed"], weapons[key]) for key in ("type", "risk")),
    )
    unauthorised = graph.group("all", weapon, exception)
    gear = graph.mention(graph.atom(last["equipped"]), last["breaking"])
    guilt = graph.rule(
        graph.group(
            "all",
            graph.atom(opening["found"]),
            graph.group(
                "any",
                unauthorised,
                graph.atom(disguise["act"], disguise["intent"]),
                gear,
            ),
        ),
        graph.effect("state", last["guilt"]),
    )
    item = graph.mention(
        graph.atom(last["object"], last["possessed"]), last["possessed"], target=guilt
    )
    for route in (unauthorised, gear):
        graph.mention(item, last["listed"], target=route)
    forfeiture = graph.rule(
        item, graph.effect("require", last["object"], last["forfeit"])
    )

    def trial() -> Test:
        return graph.mention(
            graph.atom(proof["context"]), proof["citation"], target=unauthorised
        )

    prosecution = graph.rule(
        trial(),
        graph.mention(
            graph.effect("state", proof["sufficient"]),
            proof["paragraph"],
            target=weapon,
        ),
    )
    accused = graph.rule(
        trial(),
        graph.mention(
            graph.effect("state", proof["burden"]), proof["then"], target=prosecution
        ),
    )
    return [
        guilt,
        graph.rule(
            graph.mention(
                graph.atom(last["conviction"]), last["conviction"], target=guilt
            ),
            graph.effect("require", last["sentence"]),
        ),
        forfeiture,
        prosecution,
        accused,
        graph.rule(
            graph.group(
                "any",
                *(
                    _external_mentions(graph, graph.atom(part), part)
                    for part in carriers
                ),
            ),
            graph.mention(
                graph.effect("state", presumed["effect"]),
                presumed["effect"],
                target=lawful,
            ),
            cue=presumed["if"],
        ),
    ]


def _attendance_penalty_tiers(graph: _Graph, sections: _Sections) -> list[Test]:
    basic, court = _require_sections(sections, "1", "2")
    first, basic_cases, _ = _list_parts(basic, ("a", "b"))
    second, court_cases, _ = _list_parts(court, ("a", "b"))
    offence = first.match(
        r"A\s+person\s+who,\s*(?P<duty>being\s+legally\s+bound\s+to\s+attend\s+in\s+person\s+or\s+by\s+an\s+agent\s+at\s+a\s+certain\s+place\s+and\s+time\s+"
        r"in\s+obedience\s+to\s+a\s+summons,\s*a\s+notice,\s*an\s+order\s+or\s+a\s+proclamation,\s*"
        r"proceeding\s+from\s+any\s+public\s+servant\s+legally\s+competent,\s*as\s+such\s+public\s+servant,\s*to\s+issue\s+the\s+same),\s*"
        r"(?P<omission>intentionally\s+omits\s+to\s+attend\s+at\s+the\s+place\s+or\s+time),\s*"
        r"(?P<departure>or\s+departs\s+from\s+the\s+place\s+where\s+the\s+person\s+is\s+bound\s+to\s+attend\s+"
        r"before\s+the\s+time\s+at\s+which\s+it\s+is\s+lawful\s+for\s+the\s+person\s+to\s+depart),\s*(?P<modal>shall\s*[—–:])"
    )
    tier = second.match(
        r"(?P<attendance>If\s+the\s+summons,\s*notice,\s*order\s+or\s+proclamation\s+is\s+to\s+attend\s+"
        r"in\s+person\s+or\s+by\s+(?:an\s+)?agent\s+before\s+a\s+court),\s*"
        r"(?P<guilty>any\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<cite>subsection\s+\(1\)))"
        r"\s+(?P<modal>shall\s*[—–:])"
    )

    def omission() -> Test:
        return graph.group(
            "all", graph.atom(offence["duty"]), graph.atom(offence["omission"])
        )

    def court_attendance() -> Test:
        # The cross-reference covers all of subsection (1), including its withheld route.
        return graph.group(
            "all",
            graph.atom(tier["attendance"]),
            graph.mention(graph.atom(tier["guilty"]), tier["cite"], unresolved=True),
        )

    return [
        *_person_penalty_rules(
            graph,
            (basic_cases, (omission(), omission()), offence["modal"]),
            (court_cases, (court_attendance(), court_attendance()), tier["modal"]),
        ),
        graph.ambiguity(
            offence["departure"],
            "Early departure is a separate route. It is unclear whether intentionally also governs that route.",
        ),
    ]


_FAULT_BURDEN = (
    r"the\s+prosecution\s+must\s+prove\s+the\s+fault\s+element\s+in\s+"
    r"order\s+to\s+establish\s+liability\s+under\s+the\s+offence"
)


def _intention_definition(graph: _Graph, sections: _Sections) -> list[Test]:
    act, effect, consequence, inference = _require_sections(
        sections, "1", "2", "3", "4"
    )
    doing = act.match(
        r"(A\s+person\s+is\s+said\s+to\s+do\s+an\s+act\s+intentionally)\s+where\s+"
        r"(that\s+person\s+does\s+an\s+act\s+deliberately)\."
    )
    header, (purpose, knowledge), _ = _list_parts(effect, ("a", "b"))
    causing = header.match(
        r"(A\s+person\s+is\s+said\s+to\s+cause\s+an\s+effect\s+intentionally)\s+where\s+"
        r"(that\s+person\s+does\s+anything\s+that\s+causes\s+an\s+effect)\s*[—–:]"
    )
    grounds = (
        purpose.match(r"(with\s+the\s+purpose\s+of\s+causing\s+that\s+effect);\s*or")[
            1
        ],
        knowledge.match(
            r"(knowing\s+that\s+that\s+effect\s+would\s+be\s+virtually\s+certain\s+"
            r"\(barring\s+an\s+unforeseen\s+intervention\)\s+to\s+result)\."
        )[1],
    )
    probability = consequence.match(
        r"To\s+avoid\s+doubt,\s*(a\s+person\s+does\s+not\s+intend\s+or\s+foresee\s+a\s+result\s+of\s+(?:his|her|their)\s+acts\s+"
        r"by\s+reason\s+only\s+of\s+it\s+being\s+a\s+natural\s+and\s+probable\s+consequence\s+of\s+those\s+acts)\."
    )
    marker = re.search(r"\r?\n[^\S\r\n]*Explanation\.[—–]", inference.text, re.I)
    clarification = inference.slice(0, marker.start()) if marker else inference
    court = clarification.match(
        r"To\s+avoid\s+doubt,\s*(?P<permission>nothing\s+in\s+this\s+section\s+prevents\s+a\s+court\s+from\s+relying\s+on)\s+"
        r"(?P<foresight>a\s+person[’']s\s+foresight\s+that\s+a\s+certain\s+effect\s+was\s+a\s+probable\s+consequence\s+of\s+(?:his|her|their)\s+act)\s+"
        r"(?P<infer>as\s+a\s+basis\s+to\s+draw\s+an\s+inference\s+that\s+the\s+person\s+(?P<cite>caused\s+that\s+effect\s+intentionally))\."
    )
    intention = graph.rule(
        graph.group(
            "all",
            graph.atom(causing[2]),
            graph.group("any", *(graph.atom(ground) for ground in grounds)),
        ),
        graph.effect("state", causing[1]),
    )
    rules = [
        graph.rule(graph.atom(doing[2]), graph.effect("state", doing[1])),
        intention,
        graph.effect("state", probability[1]),
        graph.rule(
            graph.atom(court["foresight"]),
            graph.mention(
                graph.effect("permit", court["permission"], court["infer"]),
                court["cite"],
                target=intention,
            ),
        ),
    ]
    if marker:
        explanation = inference.slice(marker.start()).match(
            r"Explanation\.[—–]\s*(Intention\s+is\s+distinct\s+from\s+motive\s+or\s+desire),\s*and\s+"
            r"(a\s+person\s+may\s+do\s+an\s+act\s+or\s+cause\s+an\s+effect\s+intentionally)\s+"
            r"(even\s+if\s+doing\s+so\s+was\s+not\s+(?:his|her|their)\s+motive\s+or\s+(?:he|she|they)\s+had\s+no\s+desire\s+to\s+do\s+so)\."
        )
        rules.extend(
            (
                graph.effect("state", explanation[1]),
                graph.rule(
                    graph.atom(explanation[3]), graph.effect("state", explanation[2])
                ),
            )
        )
    return rules


_ACT_FAULT_MODE = r"intentionally|knowingly|rashly|negligently|recklessly"
_ACT_FAULT_OPTION = rf"(?:{_ACT_FAULT_MODE}|with\s+wilful\s+blindness)\b"


def _aware_act(
    graph: _Graph, conduct: _Passage, subject: str, *, circumstance: bool
) -> Test:
    first, separator, certain = (
        (r"exists", r",\s+(?P<later>will\s+exist),?\s+", r"to\s+exist")
        if circumstance
        else (r"will\s+be\s+caused", r",?\s+", r"to\s+be\s+caused")
    )
    states = conduct.match(
        rf"(?P<initial>(?P<lead>does\s+(?:an|any)\s+act\s+with\s+awareness\s+that\s+{subject})"
        rf"\s+{first}){separator}or\s+(?P<certain>is\s+virtually\s+certain\s+"
        rf"\(barring\s+an\s+unforeseen\s+intervention\)\s+{certain})"
    )
    routes = [graph.atom(states["initial"])]
    if circumstance:
        routes.append(graph.atom(states["lead"], states["later"]))
    routes.append(graph.atom(states["lead"], states["certain"]))
    return graph.group("any", *routes, wording=(conduct,))


def _fault_definition(graph: _Graph, passage: _Passage, mode: str) -> Test:
    definition = passage.match(
        rf"Whoever\s+(?P<conduct>[^.;]+?),?\s+"
        rf"(?P<result>is\s+said\s+to\s+do\s+(?:so|that\s+act)\s+{mode}"
        r"(?:\s+in\s+respect\s+of\s+that\s+(?P<object>(?:particular\s+)?circumstance|effect))?)"
        r"(?:,\s*(?P<guard>if\s+it\s+would\s+have\s+been\s+unreasonable\s+to\s+have\s+taken\s+that\s+risk))?\."
    )
    conduct = definition["conduct"]
    if not definition.match["object"]:
        if definition.match["guard"]:
            raise _Unmatched
        objective = conduct.match(
            r"(?P<omission>omits\s+to\s+do\s+an\s+act\s+(?:which|that)\s+a\s+"
            r"reasonable\s+person\s+would\s+do),?\s+or\s+"
            r"(?P<act>does\s+(?:an|any)\s+act\s+(?:which|that)\s+a\s+"
            r"reasonable\s+person\s+would\s+not\s+do)"
        )
        condition = graph.group(
            "any", graph.atom(objective["omission"]), graph.atom(objective["act"])
        )
    else:
        circumstance = definition["object"].text.casefold().endswith("circumstance")
        article = "a" if circumstance else "an"
        subject = r"\s+".join([article, *definition["object"].text.split()])
        if definition.match["guard"]:
            eventuality = (
                r"exists\s+or\s+will\s+exist" if circumstance else r"will\s+be\s+caused"
            )
            conduct.match(
                r"does\s+(?:an|any)\s+act\s+knowing\s+that\s+there\s+is\s+a\s+real\s+risk\s+"
                rf"that\s+{subject}\s+{eventuality}"
            )
            # keep the disjunction within the risk, and qualify both outcomes
            condition = graph.group(
                "all", graph.atom(conduct), graph.atom(definition["guard"])
            )
        else:
            condition = _aware_act(graph, conduct, subject, circumstance=circumstance)
    return graph.rule(
        condition, graph.effect("state", definition["result"]), wording=passage
    )


def _fault_definitions_with_substitution(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    if len(sections) < 2:
        raise _Unmatched
    *definitions, alternative = _require_sections(
        sections, *(str(index) for index in range(1, len(sections) + 1))
    )
    wording = alternative.match(
        rf"(?P<applicability>Where\s+doing\s+an\s+act\s+(?P<mode>{_ACT_FAULT_MODE})\s+"
        r"is\s+a\s+fault\s+element\s+of\s+an\s+offence),\s+"
        r"(?P<result>that\s+fault\s+element\s+is\s+also\s+established)\s+where\s+"
        rf"(?P<lead>that\s+act\s+is\s+done)\s+(?P<options>{_ACT_FAULT_OPTION}"
        rf"(?:(?:\s*,\s*{_ACT_FAULT_OPTION})*\s*,?\s+or\s+{_ACT_FAULT_OPTION})?)\."
    )
    rules = [
        _fault_definition(graph, part, wording["mode"].text) for part in definitions
    ]
    options = wording["options"]
    routes = [
        graph.atom(wording["lead"], options.slice(*match.span()))
        for match in re.finditer(_ACT_FAULT_OPTION, options.text, re.IGNORECASE)
    ]
    condition = graph.group(
        "all",
        graph.atom(wording["applicability"]),
        graph.group("any", *routes, wording=(options,))
        if len(routes) > 1
        else routes[0],
    )
    return [
        *rules,
        graph.rule(
            condition, graph.effect("state", wording["result"]), wording=alternative
        ),
    ]


def _mistake_and_fault(graph: _Graph, sections: _Sections) -> list[Test]:
    defence, proof = _require_sections(sections, "1", "2")
    proof, explanations = _numbered_explanations(proof)
    opening = defence.match(
        r"(?P<unless>Unless\s+(?P<override>otherwise\s+provided\s+by\s+(?P<law>written\s+law))),\s*"
        r"(?P<effect>nothing\s+is\s+an\s+offence)\s+(?P<person>which\s+is\s+done\s+by\s+any\s+person\s+who)\s+"
        r"(?P<mistake>by\s+reason\s+of\s+a\s+mistake\s+of\s+fact)\s+or\s+(?P<ignorance>in\s+ignorance\s+of\s+a\s+fact)\s+"
        r"(?P<belief>in\s+good\s+faith\s+believes\s+(?:himself|herself|themselves)\s+to\s+be)\s+"
        r"(?P<bound>bound\s+by\s+law\s+to\s+do\s+it)\s+or\s+(?P<justified>justified\s+by\s+law\s+in\s+doing\s+it)\."
    )
    charge = proof.match(
        r"To\s+avoid\s+doubt,\s*(?P<guard>where\s+a\s+person\s+alleges\s+a\s+mistake\s+of\s+fact\s+or\s+ignorance\s+of\s+a\s+fact\s+"
        r"that\s+may\s+negate\s+the\s+fault\s+element\s+of\s+the\s+offence\s+that\s+the\s+person\s+is\s+charged\s+with),\s*"
        rf"(?P<burden>{_FAULT_BURDEN})\."
    )
    mistake = graph.rule(
        graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.atom(opening["person"], opening[key])
                    for key in ("mistake", "ignorance")
                ),
            ),
            graph.group(
                "any",
                *(
                    graph.atom(opening["belief"], opening[key])
                    for key in ("bound", "justified")
                ),
            ),
        ),
        graph.effect("state", opening["effect"]),
    )
    qualified = graph.exception(
        mistake,
        opening["unless"],
        graph.mention(graph.atom(opening["override"]), opening["law"]),
    )
    obligation = graph.effect("require", charge["burden"])
    rules = [qualified, graph.rule(graph.atom(charge["guard"]), obligation)]
    for explanation in explanations:
        node_count, link_count = len(graph.draft.nodes), len(graph.draft.links)
        try:
            rules.extend(
                _mistake_explanation(graph, explanation, qualified, obligation)
            )
        except _Unmatched:
            del graph.draft.nodes[node_count:]
            del graph.draft.links[link_count:]
            rules.append(
                graph.ambiguity(
                    explanation, "The scope of this explanation remains unresolved."
                )
            )
    return rules


def _mistake_of_law_and_fault(graph: _Graph, sections: _Sections) -> list[Test]:
    general, burden = _require_sections(sections, "1", "2")
    words = general.match(
        r"(?P<claim>A\s+person[’']s\s+mistake\s+of\s+law\s+or\s+ignorance\s+of\s+the\s+law)\s+"
        r"(?P<effect>is\s+not\s+a\s+defence\s+to\s+a\s+charge\s+for\s+an\s+offence)\s+"
        r"(?P<unless>unless\s+(?P<override>it\s+is\s+otherwise\s+provided\s+by\s+(?P<law>written\s+law)))\."
    )
    proof = burden.match(
        r"To\s+avoid\s+doubt,\s*(?P<claim>where\s+a\s+person\s+alleges\s+a\s+mistake\s+of\s+law\s+or\s+ignorance\s+of\s+the\s+law\s+"
        r"that\s+may\s+negate\s+the\s+fault\s+element\s+of\s+the\s+offence\s+that\s+the\s+person\s+is\s+charged\s+with),\s*"
        rf"(?P<burden>{_FAULT_BURDEN})\."
    )
    rule = graph.rule(
        graph.atom(words["claim"]), graph.effect("state", words["effect"])
    )
    return [
        graph.exception(
            rule,
            words["unless"],
            graph.mention(graph.atom(words["override"]), words["law"]),
        ),
        graph.rule(
            graph.atom(proof["claim"]), graph.effect("require", proof["burden"])
        ),
    ]


def _mistake_explanation(
    graph: _Graph, explanation: _Passage, qualified: Test, obligation: Test
) -> list[Test]:
    marker = _EXPLANATION.match(explanation.text)
    assert marker
    body = explanation.slice(marker.end())
    if marker[1] == "1":
        finding = body.match(
            r"(?P<elements>Where\s+the\s+physical\s+and\s+fault\s+elements\s+of\s+an\s+offence\s+are\s+proven),\s*and\s+"
            r"(?P<test>the\s+accused\s+person\s+proves\s+the\s+defence\s+under\s+(?P<cite>subsection\s+\(1\))),\s*"
            r"(?P<effect>the\s+accused\s+person\s+is\s+not\s+guilty\s+of\s+that\s+offence)\."
        )
        return [
            graph.rule(
                graph.group(
                    "all",
                    graph.atom(finding["elements"]),
                    graph.mention(
                        graph.atom(finding["test"]), finding["cite"], target=qualified
                    ),
                ),
                graph.effect("state", finding["effect"]),
                wording=explanation,
            )
        ]
    if marker[1] == "2":
        finding = body.match(
            r"(?P<allegation>Where\s+an\s+alleged\s+mistake\s+of\s+fact\s+or\s+ignorance\s+of\s+a\s+fact\s+may\s+negate\s+the\s+fault\s+element\s+of\s+an\s+offence),\s*"
            r"(?P<no_need>the\s+accused\s+person\s+does\s+not\s+need\s+to\s+rely\s+on\s+(?P<cite>the\s+defence\s+of\s+mistake))\.\s+"
            r"(?P<permission>The\s+accused\s+person\s+may\s+allege\s+the\s+mistake\s+of\s+fact\s+or\s+ignorance\s+of\s+the\s+fact\s+"
            r"for\s+the\s+purpose\s+of\s+raising\s+a\s+reasonable\s+doubt\s+that\s+the\s+accused\s+person\s+had\s+the\s+requisite\s+fault\s+element\s+"
            r"as\s+a\s+result\s+of\s+labouring\s+under\s+the\s+mistake\s+of\s+fact\s+or\s+ignorance\s+of\s+fact)\.\s+"
            rf"(?P<burden>{_FAULT_BURDEN})\."
        )
        return [
            graph.rule(graph.atom(finding["allegation"]), effect)
            for effect in (
                graph.mention(
                    graph.effect("state", finding["no_need"]),
                    finding["cite"],
                    target=qualified,
                ),
                graph.effect("permit", finding["permission"]),
                graph.mention(
                    graph.effect("require", finding["burden"]),
                    finding["burden"],
                    target=obligation,
                ),
            )
        ]
    raise _Unmatched


def _accident_and_fault(graph: _Graph, sections: _Sections) -> list[Test]:
    protection, allegation = _require_sections(sections, "1", "2")
    safeguards = (
        r"(?P<act>in\s+the\s+doing\s+of\s+a\s+lawful\s+act)\s+"
        r"(?P<manner>in\s+a\s+lawful\s+manner),\s*(?P<means>by\s+lawful\s+means),?\s+and\s+"
        r"(?P<care>with\s+proper\s+care\s+and\s+caution)"
    )
    defence = protection.match(
        r"(?P<effect>Nothing\s+is\s+an\s+offence)\s+(?P<by>which\s+is\s+done\s+by)\s+"
        rf"(?P<accident>accident)\s+or\s+(?P<misfortune>misfortune)\s+{safeguards}\."
    )
    marker = _EXPLANATION_SUFFIX.search(allegation.text)
    if marker is None:
        raise _Unmatched
    definition = allegation.slice(marker.start()).match(
        rf"{_EXPLANATION_LABEL}(?P<term>A\s+lawful\s+act)\s+(?P<scope>in\s+this\s+section)\s+is\s+"
        r"(?P<meaning>any\s+act\s+which\s+is\s+not\s+an\s+offence\s+under\s+(?P<code>this\s+(?:Act|Code))"
        r"\s+or\s+(?P<other>any\s+written\s+law)\s+and\s+which\s+is\s+not\s+otherwise\s+"
        r"prohibited\s+(?P<law>by\s+law))\."
    )
    body = allegation.slice(0, marker.start())
    intro, items, indent = _list_parts(body, ("a", "b"))
    intro.match(r"To\s+avoid\s+doubt,\s*where\s*[—–:]")
    first = items[0].match(
        rf"(?P<allegation>a\s+person\s+alleges\s+any\s+act\s+is\s+done\s+by\s+accident\s+or\s+misfortune\s+"
        rf"{safeguards});\s*and"
    )
    second = items[1].match(
        r"(?P<fault>the\s+doing\s+of\s+the\s+act\s+allegedly\s+by\s+accident\s+or\s+misfortune\s+may\s+negate\s+"
        r"the\s+fault\s+element\s+of\s+the\s+offence\s+that\s+the\s+person\s+is\s+charged\s+with),\s*"
        rf"\r?\n(?P<indent>[^\S\r\n]*)(?P<burden>{_FAULT_BURDEN})\."
    )
    _require_dedent(indent, second.match["indent"])
    lawful = graph.definition(
        definition["scope"], definition["term"], definition["meaning"]
    )
    for dependency in ("code", "other", "law"):
        graph.mention(lawful, definition[dependency])
    accident = graph.rule(
        graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.atom(defence["by"], defence[route])
                    for route in ("accident", "misfortune")
                ),
            ),
            graph.mention(
                graph.atom(defence["act"]),
                defence["act"],
                target=lawful,
                target_excerpt=definition["term"],
            ),
            *(graph.atom(defence[part]) for part in ("manner", "means", "care")),
        ),
        graph.effect("state", defence["effect"]),
        wording=protection,
    )
    burden = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(first["allegation"]), first["act"], target=lawful),
            graph.atom(second["fault"]),
        ),
        graph.effect("require", second["burden"]),
    )
    return [accident, burden, lawful]


def _necessary_defence_and_public_authority(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    proportionality, recourse = _require_sections(sections, "1", "2")
    limit = proportionality.match(
        r"(?P<right>The\s+right\s+of\s+private\s+defence)\s+does\s+not\s+extend\s+to\s+the\s+inflicting\s+"
        r"of\s+more\s+harm\s+than\s+it\s+is\s+reasonably\s+necessary\s+in\s+the\s+circumstances\."
    )
    opportunity = recourse.match(
        r"(?P<state>There\s+is\s+no\s+(?P<right>right\s+of\s+private\s+defence))\s+in\s+cases\s+in\s+which\s+"
        r"(?P<test>there\s+is\s+reasonable\s+opportunity\s+to\s+have\s+recourse\s+to\s+the\s+"
        r"protection\s+of\s+a\s+public\s+authority\s+in\s+the\s+circumstances)\."
    )
    return [
        graph.mention(graph.effect("state", proportionality), limit["right"]),
        graph.rule(
            graph.atom(opportunity["test"]),
            graph.mention(
                graph.effect("state", opportunity["state"]), opportunity["right"]
            ),
            wording=recourse,
        ),
    ]


def _intoxication_defences(graph: _Graph, sections: _Sections) -> list[Test]:
    ordinary, involuntary, wrongfulness, unsound = _require_sections(
        sections, "1", "2", "2A", "3"
    )
    baseline = ordinary.match(
        r"(?P<except>Except)\s+(?P<local>as\s+provided\s+in\s+this\s+section)\s+and\s+"
        r"(?P<external>in\s+section\s+[1-9]\d{0,3}[A-Z]*),\s*"
        r"(?P<effect>intoxication\s+shall\s+not\s+constitute\s+a\s+defence\s+to\s+any\s+criminal\s+charge)\."
    )
    intro, (conduct, wrong), indent = _list_parts(involuntary, ("a", "b"))
    effect = (
        r"(?P<effect>Intoxication\s+is\s+a\s+defence\s+to\s+any\s+criminal\s+charge)"
    )
    head = intro.match(
        effect
        + r"\s+(?P<time>if\s+by\s+reason\s+of\s+the\s+intoxication\s+the\s+person\s+charged,\s*"
        r"at\s+the\s+time\s+of\s+the\s+act\s+or\s+omission\s+complained\s+of)\s*[—–:]"
    )
    doing = conduct.match(
        r"(?P<test>did\s+not\s+know\s+what\s+(?:he|she|they)\s+(?:was|were)\s+doing);\s*or"
    )
    wrongness = wrong.match(
        r"(?P<test>did\s+not\s+know\s+that\s+such\s+act\s+or\s+omission\s+was\s+wrong),\s*\r?\n"
        r"(?P<indent>[^\S\r\n]*)and\s+(?P<caused>the\s+state\s+of\s+intoxication\s+was\s+caused)\s+"
        r"(?P<knowledge>without\s+the\s+knowledge)\s+or\s+(?P<will>against\s+the\s+will)\s+"
        r"(?P<person>of\s+the\s+person\s+charged\s+with\s+the\s+offence)\."
    )
    _require_dedent(indent, wrongness.match["indent"])
    before, (standard, law), _ = _list_parts(wrongfulness, ("a", "b"))
    only = before.match(
        r"(?P<restriction>Subsection\s+\(2\)\(b\)\s+only\s+applies\s+if)\s+"
        r"(?P<test>the\s+person\s+charged,\s*at\s+the\s+time\s+of\s+the\s+act\s+or\s+omission\s+"
        r"complained\s+of,\s*did\s+not\s+know\s+that\s+the\s+act\s+or\s+omission)\s*[—–:]"
    )
    standard.match(
        r"was\s+wrong\s+by\s+the\s+ordinary\s+standards\s+of\s+reasonable\s+and\s+honest\s+persons;\s*and"
    )
    legal = law.match(r"(?P<test>was\s+wrong\s+as\s+contrary\s+to\s+law)\.")

    def defence(test: _Passage) -> Test:
        return graph.rule(
            graph.group(
                "all",
                graph.atom(head["time"], test),
                graph.group(
                    "any",
                    *(
                        graph.atom(
                            wrongness["caused"], wrongness[cause], wrongness["person"]
                        )
                        for cause in ("knowledge", "will")
                    ),
                ),
            ),
            graph.effect("state", head["effect"]),
        )

    ignorance = defence(doing["test"])
    wrong_defence = graph.exception(
        defence(wrongness["test"]),
        only["restriction"],
        graph.negate(
            only["restriction"], graph.atom(only["test"], standard, legal["test"])
        ),
    )
    incapacity = unsound.match(
        effect
        + r"\s+(?P<test>if\s+by\s+reason\s+of\s+the\s+intoxication\s+the\s+person\s+charged\s+was\s+"
        r"of\s+unsound\s+mind\s+as\s+determined\s+in\s+accordance\s+with\s+(?P<authority>section\s+[1-9]\d{0,3}[A-Z]*))\."
    )
    lack_of_capacity = graph.rule(
        graph.mention(graph.atom(incapacity["test"]), incapacity["authority"]),
        graph.effect("state", incapacity["effect"]),
        wording=unsound,
    )
    local = graph.atom(baseline["local"])
    for branch in (ignorance, wrong_defence, lack_of_capacity):
        graph.mention(local, baseline["local"], target=branch)
    default = graph.exception(
        graph.effect("state", baseline["effect"]),
        baseline["except"],
        graph.group(
            "any",
            local,
            graph.mention(graph.atom(baseline["external"]), baseline["external"]),
        ),
    )
    return [default, ignorance, wrong_defence, lack_of_capacity]


def _effect_of_intoxication(graph: _Graph, sections: _Sections) -> list[Test]:
    disposition, fault, definition = _require_sections(sections, "1", "2", "3")
    section = _SECTION_NUMBER
    wording = disposition.match(
        rf"(?P<established>Where\s+the\s+defence\s+under\s+(?P<defence>section\s+{section})\s+is\s+established),\s*"
        r"then\s+(?P<acquit>the\s+accused\s+person\s+must\s+be\s+acquitted),\s*(?P<except>except\s+that)\s+"
        r"(?P<unsound>if\s+the\s+person\s+was\s+of\s+unsound\s+mind\s+by\s+reason\s+of\s+intoxication),\s*"
        rf"(?P<alternative>(?P<code>section\s+{section}\s+of\s+this\s+Code)\s+and\s+"
        rf"(?P<cpc>sections\s+{section}\s+and\s+{section}\s+of\s+the\s+Criminal\s+Procedure\s+Code\s+[12]\d{{3}})"
        r"\s+will\s+apply)\."
    )
    fault.match(
        r"Intoxication\s+shall\s+be\s+taken\s+into\s+account\s+for\s+the\s+purpose\s+of\s+determining\s+"
        r"whether\s+the\s+person\s+charged\s+had\s+formed\s+any\s+intention\s+or\s+had\s+any\s+knowledge\s+or\s+belief,\s*"
        r"specific\s+or\s+otherwise,\s*in\s+the\s+absence\s+of\s+which\s+(?:he|she|the\s+person)\s+would\s+not\s+be\s+guilty\s+of\s+the\s+offence\."
    )
    inclusion = definition.match(
        rf"(?P<scope>For\s+the\s+purposes\s+of\s+this\s+section\s+and\s+(?P<external>section\s+{section}))\s+"
        r'(?P<term>"intoxication"|“intoxication”)\s+shall\s+be\s+deemed\s+to\s+include\s+'
        r"(?P<meaning>a\s+state\s+produced\s+by\s+narcotics\s+or\s+drugs)\."
    )

    def established() -> Test:
        return graph.mention(graph.atom(wording["established"]), wording["defence"])

    acquit = graph.rule(established(), graph.effect("require", wording["acquit"]))
    apply = graph.effect("state", wording["alternative"])
    for citation in ("code", "cpc"):
        graph.mention(apply, wording[citation])
    return [
        graph.exception(acquit, wording["except"], graph.atom(wording["unsound"])),
        graph.rule(
            graph.group("all", established(), graph.atom(wording["unsound"])), apply
        ),
        graph.effect("require", fault),
        graph.mention(
            graph.definition(
                inclusion["scope"],
                inclusion["term"],
                inclusion["meaning"],
                mode="includes",
            ),
            inclusion["external"],
        ),
    ]


def _private_defence_and_public_authority(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    direct, directions = _require_sections(sections, "1", "2")
    directed, explanations = _numbered_explanations(directions)
    if len(explanations) != 2:
        raise _Unmatched
    first, second = (part.slice(0) for part in explanations)
    public = first.match(
        r"Explanation\s+1\.[—–]\s*A\s+person\s+is\s+not\s+deprived\s+of\s+the\s+right\s+of\s+private\s+"
        r"defence\s+against\s+an\s+act\s+done,\s*or\s+attempted\s+to\s+be\s+done,\s*by\s+a\s+public\s+servant,\s*as\s+such,\s*"
        r"(?P<unless>unless\s+(?P<actor>he|she|the\s+person)\s+(?P<knows>knows),?\s+or\s+(?P<reason>has\s+reason\s+to\s+believe),?\s+"
        r"(?P<status>that\s+the\s+person\s+doing\s+the\s+act\s+is\s+such\s+public\s+servant))\."
    )
    direction = second.match(
        r"Explanation\s+2\.[—–]\s*A\s+person\s+\((?P<A>[A-Z])\)\s+is\s+not\s+deprived\s+of\s+the\s+right\s+of\s+private\s+"
        r"defence\s+against\s+an\s+act\s+done,\s*or\s+attempted\s+to\s+be\s+done,\s*by\s+the\s+direction\s+of\s+a\s+public\s+servant,\s*"
        r"(?P<unless>unless\s+(?P<actor>(?P=A))\s+(?P<knows>knows),?\s+or\s+(?P<reason>has\s+reason\s+to\s+believe),?\s+"
        r"(?P<status>that\s+the\s+person\s+doing\s+the\s+act\s+\((?P<B>[A-Z])\)\s+is\s+acting\s+by\s+such\s+direction);\s*"
        r"or\s+unless\s+(?P<states>(?P=B)\s+states\s+the\s+authority\s+under\s+which\s+(?P=B)\s+acts),?\s+or,\s*"
        r"(?P<written>if\s+(?P=B)\s+has\s+authority\s+in\s+writing),\s*unless\s+"
        r"(?P<production>(?P=B)\s+produces\s+such\s+authority,\s*if\s+demanded))\."
    )
    if direction["A"].text.casefold() == direction["B"].text.casefold():
        raise _Unmatched
    roots: list[Test] = []
    for paragraph, explanation, indirect in (
        (direct, public, False),
        (directed, direction, True),
    ):
        authorization = r"by\s+the\s+direction\s+of" if indirect else r"by"
        subject = r"direction" if indirect else r"act"
        wording = paragraph.match(
            r"(?P<effect>There\s+is\s+no\s+right\s+of\s+private\s+defence)\s+"
            r"(?P<belief>against\s+an\s+act\s+which\s+does\s+not\s+cause\s+the\s+defender\s+to\s+"
            r"reasonably\s+believe\s+that\s+death\s+or\s+grievous\s+hurt\s+would\s+result),\s*"
            rf"(?P<source>if\s+done,\s*or\s+attempted\s+to\s+be\s+done,\s*{authorization}\s+a\s+public\s+servant)\s+"
            r"(?P<faith>acting\s+(?P<good_faith>in\s+good\s+faith)\s+under\s+the\s+actual\s+or\s+apparent\s+"
            r"authority\s+of\s+(?:his|her|the\s+public\s+servant['’]s)\s+office),\s*"
            rf"(?P<concession>though\s+that\s+{subject}\s+may\s+not\s+be\s+strictly\s+justifiable\s+by\s+law)\."
        )
        core = graph.rule(
            graph.group(
                "all",
                graph.atom(wording["belief"]),
                graph.atom(wording["source"]),
                graph.mention(graph.atom(wording["faith"]), wording["good_faith"]),
            ),
            graph.effect("state", wording["effect"]),
        )
        criteria = [
            graph.atom(explanation["actor"], explanation[fault], explanation["status"])
            for fault in ("knows", "reason")
        ]
        if indirect:
            criteria.extend(
                (
                    graph.atom(explanation["states"]),
                    graph.group(
                        "all",
                        graph.atom(explanation["written"]),
                        graph.atom(explanation["production"]),
                    ),
                )
            )
        qualified = graph.exception(
            core,
            explanation["unless"],
            graph.negate(explanation["unless"], graph.group("any", *criteria)),
        )
        roots.extend(
            (
                qualified,
                graph.mention(
                    graph.effect("state", wording["concession"]),
                    wording["concession"],
                    target=qualified,
                ),
            )
        )
    return roots


def _defence_belief_duration(graph: _Graph, sections: _Sections) -> list[Test]:
    starts, continues = _require_sections(sections, "1", "2")
    opening = starts.match(
        r"(?P<right>The\s+right\s+of\s+private\s+defence\s+of\s+the\s+body\s+starts)\s+"
        r"(?P<belief>as\s+soon\s+as\s+the\s+defender\s+reasonably\s+believes\s+that\s+there\s+is\s+danger\s+"
        r"to\s+the\s+body\s+\(either\s+(?:his|her|their)\s+own\s+or\s+that\s+of\s+any\s+other\s+person\))\s+"
        r"(?P<act>arising\s+from\s+any\s+act\s+which\s+is)\s+"
        r"(?P<offence>an\s+offence\s+against\s+the\s+human\s+body)\s+or\s+"
        r"(?P<alternatives>an\s+attempt\s+or\s+a\s+threat\s+to\s+commit\s+the\s+offence),\s*"
        r"(?P<clarification>though\s+the\s+offence\s+may\s+not\s+have\s+been\s+committed)\."
    )
    later = continues.match(
        r"(?P<effect>The\s+right\s+of\s+private\s+defence\s+continues)\s+"
        r"(?P<test>as\s+long\s+as\s+the\s+belief\s+of\s+danger\s+mentioned\s+in\s+(?P<ref>subsection\s+\(1\))\s+continues)\."
    )
    belief = graph.group(
        "all",
        graph.atom(opening["belief"]),
        graph.group(
            "any",
            *(
                graph.atom(opening["act"], opening[basis])
                for basis in ("offence", "alternatives")
            ),
        ),
    )
    commencement = graph.rule(belief, graph.effect("state", opening["right"]))
    return [
        commencement,
        graph.mention(
            graph.effect("state", opening["clarification"]),
            opening["clarification"],
            target=commencement,
        ),
        graph.rule(
            graph.mention(
                graph.atom(later["test"]),
                later["ref"],
                target=belief,
                target_excerpt=opening["belief"],
            ),
            graph.effect("state", later["effect"]),
            wording=continues,
        ),
    ]


_PROPERTY_DANGER = (
    r"when\s+the\s+defender\s+reasonably\s+believes\s+that\s+there\s+was\s+a\s+danger\s+to\s+"
    r"property\s+\(either\s+(?:his|her|their)\s+own\s+or\s+that\s+of\s+any\s+other\s+person\)"
)


def _property_defence_duration(graph: _Graph, sections: _Sections) -> list[Test]:
    start, theft, robbery, trespass, housebreaking = _require_sections(
        sections, "1", "2", "3", "4", "5"
    )
    opening = start.match(
        r"(?P<effect>The\s+right\s+of\s+private\s+defence\s+of\s+property\s+starts)\s+"
        rf"(?P<belief>{_PROPERTY_DANGER})\s+(?P<arises>arising\s+from\s+any\s+act)\s+"
        r"(?P<offence>which\s+is\s+an\s+offence\s+falling\s+under\s+the\s+definition\s+of\s+"
        r"theft,\s*robbery,\s*mischief\s+or\s+criminal\s+trespass),?\s+or\s+"
        r"(?P<attempt>which\s+is\s+an\s+attempt\s+to\s+commit\s+such\s+an\s+offence)\."
    )
    commencement = graph.rule(
        graph.group(
            "all",
            graph.atom(opening["belief"]),
            graph.group(
                "any",
                *(
                    graph.atom(opening["arises"], opening[mode])
                    for mode in ("offence", "attempt")
                ),
            ),
        ),
        graph.effect("state", opening["effect"]),
        wording=start,
    )
    prefix = (
        r"(?P<right>The\s+right\s+of\s+private\s+defence\s+of\s+property\s+against\s+"
    )
    lead, items, _ = _list_parts(theft, ("a", "b", "c"))
    limit = lead.match(
        rf"{prefix}theft)\s+(?P<continues>continues)\s+(?P<till>till)\s*[—–:]"
    )
    retreat, help_, recovery = _list_wording(items, join="or")
    retreat.match(
        r"the\s+offender\s+has\s+effected\s+(?:his|her|their)\s+retreat\s+with\s+the\s+property"
    )
    help_.match(r"the\s+assistance\s+of\s+a\s+public\s+authority\s+is\s+obtained")
    recovery.match(r"the\s+property\s+has\s+been\s+recovered")
    violent = robbery.match(
        rf"{prefix}robbery)\s+(?P<continues>continues)\s+"
        r"(?P<force>as\s+long\s+as\s+the\s+offender\s+causes\s+or\s+attempts\s+to\s+cause\s+to\s+"
        r"any\s+person\s+death\s+or\s+hurt\s+or\s+wrongful\s+restraint),?\s+or\s+"
        r"(?P<fear>as\s+long\s+as\s+the\s+fear\s+of\s+instant\s+death\s+or\s+of\s+instant\s+hurt\s+"
        r"or\s+of\s+instant\s+personal\s+restraint\s+continues)\."
    )
    criminal = trespass.match(
        rf"{prefix}criminal\s+trespass\s+or\s+mischief)\s+(?P<continues>continues)\s+"
        r"(?P<ongoing>as\s+long\s+as\s+the\s+offender\s+continues\s+in\s+the\s+commission\s+of\s+criminal\s+trespass\s+or\s+mischief)\."
    )
    break_in = housebreaking.match(
        rf"{prefix}house[-‐‑]breaking)\s+(?P<continues>continues)\s+"
        r"(?P<ongoing>as\s+long\s+as\s+such\s+house[-‐‑]breaking\s+continues)\."
    )

    def duration(wording: _Capture) -> Test:
        return graph.mention(
            graph.effect(
                "state", wording.passage.slice(0, wording.match.end("continues"))
            ),
            wording["right"],
            target=commencement,
            target_excerpt=opening["effect"],
        )

    return [
        commencement,
        graph.exception(
            duration(limit),
            limit["till"],
            graph.group(
                "any", *(graph.atom(event) for event in (retreat, help_, recovery))
            ),
        ),
        graph.rule(
            graph.group(
                "any", graph.atom(violent["force"]), graph.atom(violent["fear"])
            ),
            duration(violent),
        ),
        *(
            graph.rule(graph.atom(branch["ongoing"]), duration(branch))
            for branch in (criminal, break_in)
        ),
    ]


def _enumerated_property_defence(graph: _Graph, sections: _Sections) -> list[Test]:
    rule, details = _require_sections(sections, "1", "2")
    leader, (robbery, housebreaking, fire, threatened), indent = _list_parts(
        rule, ("a", "b", "c", "d"), nested=True
    )
    wording = leader.match(
        _DEFENCE_LIMIT
        + rf"(?P<belief>{_PROPERTY_DANGER})\s+arising\s+from\s+any\s+of\s+the\s+following\s+descriptions:"
    )
    first = robbery.match(r"(?P<offence>robbery);")
    night, (entrance, leaving), deeper = _list_parts(
        housebreaking, ("i", "ii"), marker=_ROMAN
    )
    _require_dedent(deeper, indent)
    night_time = night.match(
        r"(?P<offence>house[-‐‑]breaking\s+committed)\s+"
        r"(?P<after>after\s+(?:1[0-2]|[1-9])\s+p\.m\.)\s+and\s+"
        r"(?P<before>before\s+(?:1[0-2]|[1-9])\s+a\.m\.)\s+and\s+"
        r"(?P<wrongdoer>if\s+the\s+wrongdoer)\s*[—–:]"
    )
    entry = entrance.match(
        r"(?P<action>effects\s+(?:his|her|their)\s+entrance\s+into\s+the\s+house\s+or\s+any\s+part\s+of\s+it)\s+"
        r"(?P<ways>in\s+any\s+of\s+the\s+(?:6|six)\s+ways\s+described\s+in\s+subsection\s+\(2\));\s*or"
    )
    departure = leaving.match(
        r"(?P<purpose>being\s+in\s+the\s+house\s+or\s+any\s+part\s+of\s+it\s+for\s+the\s+purpose\s+of\s+"
        r"committing\s+an\s+offence),?\s+or\s+(?P<completed>having\s+committed\s+an\s+offence\s+therein),\s*"
        r"(?P<action>the\s+wrongdoer\s+leaves\s+the\s+house\s+or\s+any\s+part\s+of\s+it)\s+"
        r"(?P<ways>in\s+any\s+of\s+these\s+(?:6|six)\s+ways);"
    )
    structure = r"building,\s*tent,\s*container\s+or\s+vessel"
    damage = fire.match(
        rf"(?P<offence>mischief\s+by\s+fire\s+committed\s+on\s+any\s+{structure}),\s*"
        rf"(?P<scope>which\s+{structure}\s+is\s+used)\s+"
        r"(?P<dwelling>as\s+a\s+human\s+dwelling),?\s+or\s+"
        r"(?P<custody>as\s+a\s+place\s+for\s+the\s+custody\s+of\s+property);"
    )
    threat = threatened.match(
        r"(?P<offence>theft,\s*mischief\s+or\s+house[-‐‑]breaking),\s*"
        r"(?P<belief>under\s+such\s+circumstances\s+where\s+the\s+defender\s+reasonably\s+believes\s+that\s+"
        r"death\s+or\s+grievous\s+hurt\s+will\s+be\s+the\s+consequence,\s*"
        r"if\s+such\s+right\s+of\s+private\s+defence\s+is\s+not\s+exercised)\."
    )
    term, methods, _ = _list_parts(details, ("a", "b", "c", "d", "e", "f"))
    definition = term.match(
        r"For\s+the\s+purposes\s+of\s+(?P<scope>subsection\s+\(1\)\(b\)),\s*"
        r"(?P<ways>the\s+(?:6|six)\s+ways\s+of\s+entry\s+or\s+leaving\s+by\s+a\s+wrongdoer)\s+"
        r"are\s+as\s+follows:"
    )
    descriptions = _list_wording(methods)
    for description in descriptions:
        description.match(
            r"if\s+the\s+wrongdoer\s+(?:enters\s+or\s+leaves|effects\s+(?:his|her|their)\s+"
            r"entry\s+or\s+leaving)\s+[^;.!?\r\n]+"
        )
    ways = graph.group("any", *(graph.atom(method) for method in descriptions))
    night_breaking = graph.group(
        "all",
        *(graph.atom(night_time[part]) for part in ("offence", "after", "before")),
        graph.group(
            "any",
            graph.mention(
                graph.atom(entry["action"], entry["ways"]),
                entry["ways"],
                target=ways,
                target_excerpt=definition["ways"],
            ),
            graph.group(
                "all",
                graph.group(
                    "any",
                    graph.atom(departure["purpose"]),
                    graph.atom(departure["completed"]),
                ),
                graph.mention(
                    graph.atom(departure["action"], departure["ways"]),
                    departure["ways"],
                    target=ways,
                    target_excerpt=definition["ways"],
                ),
            ),
            wording=(night_time["wrongdoer"],),
        ),
    )
    arson = graph.group(
        "all",
        graph.atom(damage["offence"]),
        graph.group(
            "any",
            *(
                graph.atom(damage["scope"], damage[use])
                for use in ("dwelling", "custody")
            ),
        ),
    )
    catalogued = graph.group(
        "all",
        graph.atom(wording["belief"]),
        graph.group(
            "any",
            graph.atom(first["offence"]),
            night_breaking,
            arson,
            graph.group(
                "all", graph.atom(threat["offence"]), graph.atom(threat["belief"])
            ),
        ),
    )
    return [
        _defence_under_restrictions(graph, wording, catalogued),
        graph.rule(
            ways,
            graph.mention(
                graph.effect("state", definition["ways"]),
                definition["scope"],
                target=night_breaking,
                target_excerpt=night_time["offence"],
            ),
            wording=details,
        ),
    ]


def _scheduled_offence(
    graph: _Graph,
    sections: _Sections,
    schedule: tuple[Test, _Passage] | None = None,
) -> list[Test]:
    application, definitions, powers = _require_sections(sections, "1", "2", "3")
    lead, (separate, split, intended), _ = _list_parts(application, ("a", "b", "c"))
    threshold = lead.match(
        r"(?P<offence>A\s+specified\s+offence)\s+(?P<effect>is\s+deemed\s+to\s+have\s+been\s+committed\s+in\s+Singapore)\s+where\s*[—–:]"
    )
    separate_acts = separate.match(
        r"(?P<here>(?P<first>a\s+relevant\s+act)\s+of\s+the\s+specified\s+offence\s+occurs\s+in\s+Singapore)\s+and\s+"
        r"(?P<abroad>(?P<other>any\s+other\s+relevant\s+act)\s+of\s+that\s+specified\s+offence\s+occurs\s+outside\s+Singapore);"
    )
    split_act = split.match(
        r"(?P<criterion>(?P<act>a\s+relevant\s+act)\s+of\s+the\s+specified\s+offence\s+occurs\s+partly\s+in\s+Singapore\s+and\s+partly\s+outside\s+Singapore,\s*"
        r"whether\s+or\s+not\s+other\s+relevant\s+acts\s+of\s+that\s+specified\s+offence\s+occur\s+in\s+Singapore);\s*or"
    )
    intended_effect = intended.match(
        r"(?P<intent>the\s+specified\s+offence\s+involved\s+an\s+intention)\s+"
        r"(?P<gain>to\s+make\s+a\s+gain)\s+or\s+(?P<loss>cause\s+a\s+loss\s+or\s+exposure\s+to\s+a\s+risk\s+of\s+loss)\s+"
        r"or\s+(?P<harm>to\s+cause\s+harm\s+to\s+any\s+person\s+in\s+body,\s*mind,\s*reputation\s+or\s+property),\s*and\s+"
        r"(?P<happens>that\s+gain,\s*loss\s+or\s+harm\s+occurs\s+in\s+Singapore)\."
    )
    terms = definitions.match(
        r"In\s+this\s+section\s*[—–:]\s*"
        r"(?P<act_definition>“(?P<act>relevant\s+act)”,\s*(?P<relation>in\s+relation\s+to\s+a\s+specified\s+offence),\s*means\s+"
        r"(?P<physical>an\s+act\s+or\s+omission\s+\(whether\s+occurring\s+wholly\s+or\s+partly\s+in\s+or\s+outside\s+Singapore\)"
        r"\s+which\s+is\s+a\s+physical\s+element\s+of\s+the\s+specified\s+offence));\s*"
        r"(?P<offence_definition>“(?P<offence>specified\s+offence)”\s+means\s+"
        r"(?P<listed>an\s+offence\s+specified\s+in\s+(?P<schedule>the\s+Schedule)\s+and\s+includes\s+"
        r"an\s+attempt\s+to\s+commit\s+the\s+offence,\s*an\s+abetment\s+of\s+the\s+offence\s+and\s+"
        r"a\s+criminal\s+conspiracy\s+to\s+commit\s+the\s+offence))\."
    )
    amend = powers.match(
        r"(?P<power>The\s+Minister\s+may,\s*by\s+order\s+in\s+the\s+Gazette,\s*amend\s+(?P<schedule>the\s+Schedule))\."
    )
    relevant = graph.definition(
        terms["act_definition"], terms["act"], terms["physical"]
    )
    specified = graph.mention(
        graph.definition(
            terms["offence_definition"], terms["offence"], terms["listed"]
        ),
        terms["schedule"],
        target=schedule[0] if schedule else None,
        target_excerpt=schedule[1] if schedule else None,
    )
    graph.mention(relevant, terms["relation"], target=specified)
    power = graph.mention(
        graph.effect("permit", amend["power"]),
        amend["schedule"],
        target=schedule[0] if schedule else None,
        target_excerpt=schedule[1] if schedule else None,
    )
    conditions = graph.group(
        "any",
        graph.group(
            "all",
            graph.mention(
                graph.atom(separate_acts["here"]),
                separate_acts["first"],
                target=relevant,
            ),
            graph.mention(
                graph.atom(separate_acts["abroad"]),
                separate_acts["other"],
                target=relevant,
            ),
        ),
        graph.mention(
            graph.atom(split_act["criterion"]), split_act["act"], target=relevant
        ),
        graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.atom(intended_effect["intent"], intended_effect[key])
                    for key in ("gain", "loss", "harm")
                ),
            ),
            graph.atom(intended_effect["happens"]),
        ),
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(
                    graph.atom(threshold["offence"]),
                    threshold["offence"],
                    target=specified,
                ),
                conditions,
            ),
            graph.effect("state", threshold["effect"]),
        ),
        relevant,
        specified,
        power,
    ]


_RULEMAKER = r"(?:The|An?)\s+[A-Za-z][A-Za-z’' -]{0,58}?"
_INSTRUMENT = r"(?:regulations|rules)"


def _delegated_regulation_rules(graph: _Graph, sections: _Sections) -> list[Test]:
    (first, opening), *later = sections.items()
    lead, purposes, _ = _lettered_list(opening)
    authority = lead.match(
        rf"(?P<general>(?P<grant>(?P<actor>{_RULEMAKER})\s+may\s+make\s+"
        rf"(?P<instrument>{_INSTRUMENT}))\s+for\s+(?:the\s+)?carrying\s+out\s+"
        r"(?:of\s+)?(?:this\s+(?:Act|Part|Division|section))),?\s+"
        r"and,\s*(?P<scope>without\s+limiting\s+such\s+general\s+power),\s*"
        r"may\s+make\s+(?P=instrument)\s+for\s+(?:any\s+of\s+)?the\s+following\s+purposes\s*[:—–]"
    )
    general = _external_mentions(
        graph, graph.effect("permit", authority["general"]), authority["general"]
    )
    roots = [general]
    for purpose in _list_wording(purposes):
        permission = graph.effect("permit", authority["grant"], purpose)
        graph.mention(permission, authority["scope"], target=general)
        roots.append(_external_mentions(graph, permission, purpose))

    grants = [general]
    actor = re.escape(authority["actor"].text)
    instrument = re.escape(authority["instrument"].text)
    for _, passage in later:
        if re.match(r"Without\s+limiting\b", passage.text, re.I):
            definition, recognition = _supplementary_regulations(
                graph, passage, first, general, actor, instrument
            )
            roots.extend((definition, recognition))
            grants.append(recognition)
        else:
            roots.append(_delegated_offence(graph, passage, grants, instrument))
    return roots


def _supplementary_regulations(
    graph: _Graph,
    passage: _Passage,
    first: str,
    general: Test,
    actor: str,
    instrument: str,
) -> tuple[Test, Test]:
    header, items, _ = _lettered_list(passage)
    scope = header.match(
        rf"Without\s+limiting\s+(?P<cite>subsection\s+\({first}\)),\s*"
        rf"(?P<grant>{actor}\s+may\s+make\s+{instrument}\s+to\s+provide\s+for\s+[^()!?.;\r\n]+?)\s+of\s+"
        r"(?P<definition>(?P<meaning>(?:a|an)\s+[^()!?.;\r\n]+?)\s*\(called\s+in\s+this\s+(?:section|subsection)\s+"
        r"(?P<term>(?:a|an)\s+(?P<name>[A-Za-z][A-Za-z -]{0,48}?))\))\s+"
        r"(?P<cue>where\s+the\s+(?P=name))\s*[—–:]"
    )
    definition = graph.definition(scope["definition"], scope["term"], scope["meaning"])
    tests = tuple(
        _external_mentions(graph, graph.atom(part), part)
        for part in _list_wording(items, join="and")
    )
    subject = graph.mention(
        graph.atom(scope["meaning"]), scope["cue"], target=definition
    )
    effect = graph.mention(
        graph.effect("permit", scope["grant"], scope["meaning"]),
        scope["cite"],
        target=general,
    )
    return definition, graph.rule(graph.group("all", subject, *tests), effect)


def _delegated_offence(
    graph: _Graph, passage: _Passage, grants: list[Test], instrument: str
) -> Test:
    parts = passage.match(
        rf"(?P<permission>{instrument}\s+made\s+(?P<citation>under\s+this\s+section)\s+may\s+provide\s+that)\s+"
        r"(?P<offence>a\s+contravention\s+of\s+a\s+specified\s+provision\s+shall\s+be\s+an\s+offence)\s+"
        r"(?P<penalty>and\s+shall\s+be\s+punishable\s+with\s+(?P<terms>[^.!?;\r\n]+))\."
    )
    if not is_complete_penalty_effect("shall be punished with " + parts["terms"].text):
        raise _Unmatched
    effect = graph.effect(
        "permit", parts["permission"], parts["offence"], parts["penalty"]
    )
    for grant in grants:
        graph.mention(effect, parts["citation"], target=grant)
    return effect


_LOCAL_LABEL = r"\([1-9]\d{0,3}[A-Z]?\)(?:\([a-z]+\))*"
_ROMAN_LABELS = ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x")
_FAULT = r"intentionally|negligently|knowingly|recklessly"


def _financial_conduct(
    graph: _Graph, part: _Passage, *, cited_provision: _Passage | None = None
) -> Test:
    conduct = (
        r"(?P<subject>[^.!?;,\r\n]+?\s+has)\s+"
        rf"(?P<first>{_FAULT})(?:\s+or\s+(?P<other>{_FAULT}))?\s+"
        r"(?P<contravention>contravened"
        + (r")\s*[—–:]" if cited_provision else r"\s+[^.!?;\r\n]+)")
    )
    parts = part.match(conduct)
    act = (
        graph.atom(parts["subject"], parts["contravention"], cited_provision)
        if cited_provision
        else graph.atom(parts["subject"], parts["contravention"])
    )
    _external_mentions(graph, act, cited_provision or parts["contravention"])
    first = graph.atom(parts["first"])
    fault = (
        graph.group("any", first, graph.atom(parts["other"]))
        if parts.match["other"]
        else first
    )
    return graph.group("all", act, fault)


def _financial_power(
    graph: _Graph, section: _Passage, label: str, sections: _Sections
) -> tuple[Test, dict[str, Test], str, _Passage]:
    tail = re.search(
        r"^([ \t]*)(?=require,\s*by\s+written\s+notice,)", section.text, re.I | re.M
    )
    if tail is None:
        raise _Unmatched
    head, items, indent = _lettered_list(section.slice(0, tail.start()), nested=True)
    _require_dedent(indent, tail[1])
    authority = head.match(
        rf"(?P<subject>Subject\s+to\s+(?P<cite>subsection\s+\((?P<exception>[1-9]\d{{0,3}}[A-Z]?)\))),\s*"
        rf"(?P<permission>(?P<actor>{_RULEMAKER})\s+may),\s*"
        r"(?P<cue>if\s+it\s+is\s+satisfied\s+that)\s*[—–:]"
    )
    exception_label = authority["exception"].text
    if exception_label == label or exception_label not in sections:
        raise _Unmatched
    exclusion = sections[exception_label].match(
        rf"(?P<scope>Subsection\s+\({label}\)\s+does\s+not\s+apply)\s+(?:in\s+relation\s+to|to)\s+"
        r"(?P<condition>[^.!?;\r\n]+)\."
    )
    notice = section.slice(tail.start()).match(
        r"(require,\s*by\s+written\s+notice,\s*[^.!?;\r\n]+?\s+to\s+pay\s+a\s+financial\s+penalty)\."
    )[1]
    cases: dict[str, Test] = {}
    tests = []
    for index, paragraph in enumerate(items):
        suffix = (
            ","
            if index == len(items) - 1
            else r";\s*or"
            if index == len(items) - 2
            else ";"
        )
        test = paragraph.match(r"(?s)(?P<body>.+?)" + suffix)["body"]
        key = f"({label})({chr(ord('a') + index)})"
        if _ROMAN.search(test.text):
            count = len(list(_ROMAN.finditer(test.text)))
            if not 2 <= count <= len(_ROMAN_LABELS):
                raise _Unmatched
            trigger, subitems, nested_indent = _list_parts(
                test, _ROMAN_LABELS[:count], marker=_ROMAN
            )
            _require_dedent(nested_indent, indent)
            alternatives = []
            for roman, leaf in zip(
                _ROMAN_LABELS[:count],
                _list_wording(subitems, join="or", final=""),
                strict=True,
            ):
                branch = _financial_conduct(graph, trigger, cited_provision=leaf)
                cases[f"{key}({roman})"] = branch
                alternatives.append(branch)
            predicate = graph.group("any", *alternatives)
        else:
            predicate = _financial_conduct(graph, test)
        cases[key] = predicate
        tests.append(predicate)
    power = graph.rule(
        graph.group("any", *tests),
        graph.effect("permit", authority["permission"], notice),
        cue=authority["cue"],
    )
    condition = _external_mentions(
        graph, graph.atom(exclusion["condition"]), exclusion["condition"]
    )
    limited = graph.exception(power, exclusion["scope"], condition)
    result = graph.subject_to(
        limited, authority["subject"], authority["cite"], restriction=condition
    )
    cases[f"({label})"] = power
    return result, cases, exception_label, authority["actor"]


_FINANCIAL_LIMIT = (
    r"(?P<trigger>A\s+financial\s+penalty\s+imposed\s+on\s+[^.;\r\n]+?\s+under\s+"
    rf"(?P<cite>subsection\s+(?P<label>{_LOCAL_LABEL})))\s+"
    r"(?P<maximum>must\s+not\s+exceed\s+(?P<object>the\s+maximum\s+amount\s+to\s+be\s+prescribed))"
    r",\s*(?P<ceiling>which\s+in\s+no\s+case\s+may\s+be\s+more\s+than)\s+the\s+following\s*[:—–]"
)


def _ordinary_ceiling_test(graph: _Graph, condition: _Passage) -> Test:
    # "by an organisation whose" couples the occurrence date and its turnover.
    split = re.fullmatch(
        r"(?P<date>in\s+the\s+case\s+of\s+a\s+contravention\s+on\s+or\s+after\s+[^;]+?)\s+"
        r"(?P<actor>by\s+(?:a|an)\s+[^;]+?\s+whose\s+annual\s+turnover\s+[^;]+)$",
        condition.text,
        re.I,
    )
    if split:
        parts = _Capture(condition, split)
        return graph.group(
            "all",
            _external_mentions(graph, graph.atom(parts["date"]), parts["date"]),
            graph.atom(parts["actor"]),
        )
    return _external_mentions(graph, graph.atom(condition), condition)


def _financial_ceilings(
    graph: _Graph,
    label: str,
    section: _Passage,
    cases: dict[str, Test],
    targets: dict[str, Test | None],
) -> list[Test]:
    head, items, _ = _lettered_list(section)
    ceiling = head.match(_FINANCIAL_LIMIT)
    if (branch := cases.get(ceiling["label"].text)) is None:
        raise _Unmatched

    def scope() -> Test:
        return graph.mention(
            graph.atom(ceiling["trigger"]), ceiling["cite"], target=branch
        )

    maximum = graph.rule(scope(), graph.effect("require", ceiling["maximum"]))
    targets[f"({label})"] = maximum
    bands = [
        item.match(
            r"(?P<case>in\s+(?:the\s+case\s+of\s+[^.!?;\r\n]+?|any\s+other\s+case))\s+[—–]\s+"
            r"(?P<amount>\$\d[\d,]*(?:\s+(?:thousand|million|billion))?"
            r"|\d+(?:\.\d+)?\s*(?:%|per\s+cent)\s+of\s+[^.!?;\r\n]+)"
        )
        for item in _list_wording(items)
    ]
    if bands[-1]["case"].text.casefold().split() != [
        "in",
        "any",
        "other",
        "case",
    ] or any(
        band["case"].text.casefold().split()[:4] != ["in", "the", "case", "of"]
        for band in bands[:-1]
    ):
        raise _Unmatched
    keys = [f"({label})({chr(ord('a') + index)})" for index in range(len(bands))]
    if len(bands) > 2:
        # Residual scope depends on which preceding bands can apply together.
        targets.update(dict.fromkeys(keys))
        marker = _LETTER.search(section.text)
        assert marker
        return [
            maximum,
            graph.ambiguity(
                section.slice(marker.start()),
                "The excerpt does not settle priority if the stated ceiling categories overlap.",
            ),
        ]
    first, other = bands
    rules = [maximum]
    for key, test, tier in zip(
        keys,
        (
            _ordinary_ceiling_test(graph, first["case"]),
            graph.negate(other["case"], _ordinary_ceiling_test(graph, first["case"])),
        ),
        bands,
        strict=True,
    ):
        rule = graph.rule(
            graph.group("all", scope(), test),
            graph.effect(
                "require", ceiling["object"], ceiling["ceiling"], tier["amount"]
            ),
        )
        targets[key] = rule
        rules.append(rule)
    return rules


_LIMIT_CITATIONS = (
    rf"(?P<cites>subsections?\s+{_LOCAL_LABEL}(?:\s+and\s+{_LOCAL_LABEL})?)"
)


def _financial_limit_references(
    graph: _Graph, owner: Test, value: _Passage, targets: dict[str, Test | None]
) -> Test:
    for match in re.finditer(_LOCAL_LABEL, value.text):
        label = match[0]
        graph.mention(
            owner,
            value.slice(*match.span()),
            target=targets.get(label),
            unresolved=label in targets,
        )
    return owner


def _financial_determination(
    graph: _Graph, section: _Passage, actor: _Passage, label: str, power: Test
) -> list[Test]:
    opening, items, _ = _lettered_list(section)
    wording = opening.match(
        rf"(?P<actor>{re.escape(actor.text)})\s+(?P<must>must),\s*"
        rf"(?P<timing>in\s+determining\s+the\s+amount\s+of\s+a\s+financial\s+penalty\s+imposed\s+under\s+(?P<cite>subsection\s+\({label}\))),\s*"
        r"(?P<regard>have\s+regard\s+to),\s*and\s+"
        rf"(?P<weight>give\s+such\s+weight\s+as\s+{re.escape(actor.text)}\s+considers\s+appropriate\s+to),\s*"
        r"(?P<matters>all\s+of\s+the\s+following\s+matters)\s*[:—–]"
    )

    def determination() -> Test:
        return graph.mention(
            graph.atom(wording["timing"]), wording["cite"], target=power
        )

    roots = [
        graph.rule(
            determination(),
            _external_mentions(
                graph,
                graph.effect(
                    "require",
                    wording["actor"],
                    wording["must"],
                    wording["regard"],
                    factor,
                ),
                factor,
            ),
        )
        for factor in _list_wording(items)
    ]
    roots.append(
        graph.rule(
            determination(),
            graph.effect(
                "permit", wording["actor"], wording["weight"], wording["matters"]
            ),
        )
    )
    return roots


def _financial_penalty_rules(graph: _Graph, sections: _Sections) -> list[Test]:
    (label, first), *later = sections.items()
    if not re.match(r"Subject\s+to\s+subsection\b", first.text, re.I):
        raise _Unmatched
    power, branches, exception_label, actor = _financial_power(
        graph, first, label, sections
    )
    roots = [power]
    targets: dict[str, Test | None] = {}
    for key, section in later:
        if key == exception_label:
            continue
        if re.match(r"A\s+financial\s+penalty\s+imposed\s+on\b", section.text, re.I):
            roots.extend(_financial_ceilings(graph, key, section, branches, targets))
        elif re.match(r"For\s+the\s+purposes\s+of\b", section.text, re.I):
            context = section.match(
                rf"(?P<scope>For\s+the\s+purposes\s+of\s+{_LIMIT_CITATIONS}),\s+(?P<body>[^.!?;\r\n]+)\."
            )
            body = context["body"]
            if re.match(
                r"different\s+maximum\s+amounts\s+may\s+be\s+prescribed\b",
                body.text,
                re.I,
            ):
                effect = graph.effect("permit", context["scope"], body)
            else:
                meaning = body.match(
                    r"(?P<term>the\s+[^,.;\r\n]+?)\s+is\s+(?P<meaning>the\s+amount\s+ascertained\s+from\s+[^.;\r\n]+)"
                )
                effect = graph.definition(section, meaning["term"], meaning["meaning"])
            roots.append(
                _financial_limit_references(graph, effect, context["cites"], targets)
            )
        else:
            roots.extend(
                _financial_determination(
                    graph, section, actor, label, branches[f"({label})"]
                )
            )
    return roots


_DEFINITION_SCOPE = re.compile(
    r"In\s+(?:this\s+section|(?P<citation>subsection\s+\((?P<label>[1-9]\d{0,3}[A-Z]?)\)))\s*[—–:]",
    re.I,
)
_QUOTED_DECLARATION = re.compile(
    r'^(?P<term>"[^"\r\n]+"|“[^”\r\n]+”)\s+(?P<mode>means|includes|excludes)\s+',
    re.I | re.M,
)
_DEFINITION_BACK_REFERENCE = re.compile(
    r"\b(?:means|includes|excludes|despite|notwithstanding|except|unless|provided\s+that|"
    r"subject\s+to|(?:this|that|preceding|following)\s+(?:section|subsection)|"
    r"(?:definition|meaning)\s+of|subsections?\s+\()\b",
    re.I,
)


def _definition_meanings(content: _Passage, final: str) -> tuple[_Passage, ...]:
    if not _LETTER.search(content.text):
        return (content.match(r"([^\r\n.;]+)" + final)[1],)
    lead, items, _ = _lettered_list(content)
    intro = lead.match(r"(?:any\s+of\s+the\s+following(?:\s+[\w -]+)?)?\s*[—–:]")
    conjunction = re.search(r";\s*(and|or)$", items[-2].text, re.I)
    if conjunction is None and not " ".join(lead.text.casefold().split()).startswith(
        "any of the following"
    ):
        raise _Unmatched
    join = (
        cast(Literal["and", "or"], conjunction[1].casefold()) if conjunction else None
    )
    _list_wording(items, join=join, final=final)
    return intro.passage, *items


type _DefinitionClause = tuple[
    _Passage, Literal["means", "includes", "excludes"], tuple[_Passage, ...]
]


def _definition_clauses(block: _Passage) -> dict[str, _DefinitionClause]:
    markers = list(_QUOTED_DECLARATION.finditer(block.text))
    if not markers or markers[0].start() != 0 or len(markers) > MAX_SCOPE_BLOCKS:
        raise _Unmatched
    definitions: dict[str, _DefinitionClause] = {}
    ends = [*(marker.start() for marker in markers[1:]), len(block.text)]
    for index, (marker, end) in enumerate(zip(markers, ends, strict=True)):
        term = _Capture(block, marker)["term"]
        key = " ".join(term.text[1:-1].casefold().split())
        if key in definitions:
            raise _Unmatched
        content = block.slice(marker.end(), end)
        mode = cast(Literal["means", "includes", "excludes"], marker["mode"].casefold())
        meanings = _definition_meanings(
            content, r"\." if index == len(markers) - 1 else ";"
        )
        definitions[key] = term, mode, meanings
    return definitions


def _definitions_beside_unresolved_offences(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    if len(sections) < 2:
        raise _Unmatched
    roots: list[Test] = []
    encountered: set[tuple[str, str]] = set()
    kept = withheld = 0
    for passage in sections.values():
        if (intro := _DEFINITION_SCOPE.match(passage.text)) is None:
            # Admit only an ordinary offence clause with an explicit, separate
            # penalty. Wording that could modify the definitions blocks recovery.
            if (
                not re.match(r"(?:Whoever|(?:A|Any)\s+person)\s", passage.text, re.I)
                or _DEFINITION_BACK_REFERENCE.search(passage.text)
                or not (
                    penalty := re.search(
                        r"\bshall\s+be\s+punished\s+with\s+[^.;]+\.$",
                        passage.text,
                        re.I,
                    )
                )
                or not is_complete_penalty_effect(penalty[0])
            ):
                raise _Unmatched
            evidence = graph.evidence(passage)
            issue = graph.draft.node(
                "issue",
                evidence,
                value="unsupported",
                reason="The operative offence wording remains unresolved.",
            )
            roots.append((issue, (evidence,)))
            withheld += 1
            continue
        clauses = _definition_clauses(passage.slice(intro.end()))
        for name, (term, mode, meanings) in clauses.items():
            key = (intro["label"] or "", name)
            if key in encountered:
                raise _Unmatched
            encountered.add(key)
            definition = graph.definition(
                passage.slice(0, intro.end()), term, *meanings, mode=mode
            )
            if intro["citation"]:
                citation = _Capture(passage, intro)["citation"]
                graph.mention(
                    definition, citation, unresolved=intro["label"].upper() in sections
                )
            for meaning in meanings:
                _external_mentions(graph, definition, meaning)
            roots.append(definition)
            kept += 1
    if not kept or not withheld:
        raise _Unmatched
    return roots


def _offence_with_alternative_outcome_and_definitions(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    operative, glossary = _require_sections(sections, "1", "2")
    intro = _DEFINITION_SCOPE.match(glossary.text)
    if intro is None or intro["label"] != "1":
        raise _Unmatched
    scope = _Capture(glossary, intro)["citation"]
    lead, items, indent = _lettered_list(operative)
    wording = lead.match(
        rf"(?P<conduct>Whoever\s+commits\s+(?P<offence>{_COMPARATIVE_NOUN}"
        rf"(?:\s+{_COMPARATIVE_NOUN}){{0,3}}?))\s+"
        r"(?P<act>by\s+doing\s+any\s+act)\s+"
        r"(?P<actual>which\s+causes),?\s+or\s+"
        r"(?P<known>which\s+(?:he|she|the\s+person)\s+knows\s+is\s+likely\s+to\s+cause),?\s+"
        rf"(?P<outcome>(?:a|an)\s+{_COMPARATIVE_NOUN}(?:\s+{_COMPARATIVE_NOUN}){{0,2}}\s+to)"
        r"\s*[—–:]"
    )
    tail = items[-1].match(
        r"(?P<limb>[^;.!?\r\n]+),\s*\r?\n"
        r"(?P<indent>[^\S\r\n]*)(?P<penalty>shall\s+be\s+punished\s+with\s+[^;.!?\r\n]+)\."
    )
    _require_dedent(indent, tail.match["indent"])
    if not is_complete_penalty_effect(tail["penalty"].text):
        raise _Unmatched
    limbs = _list_wording((*items[:-1], tail["limb"]), join="or", final="")
    clauses = _definition_clauses(glossary.slice(intro.end()))
    definitions: dict[str, tuple[Test, _Passage]] = {}
    for name, (term, mode, meanings) in clauses.items():
        definition = graph.definition(scope, term, *meanings, mode=mode)
        for meaning in meanings:
            _external_mentions(graph, definition, meaning)
        definitions[name] = definition, term

    affected = []
    used = set()
    for limb in limbs:
        if _DEFINITION_BACK_REFERENCE.search(limb.text):
            raise _Unmatched
        if re.search(r"\b(?:if|where|when|shall|must|may)\b", limb.text, re.I):
            raise _Unmatched
        test = graph.atom(limb)
        for name, (definition, term) in definitions.items():
            pattern = r"\b" + r"\s+".join(map(re.escape, name.split())) + r"\b"
            for match in re.finditer(pattern, limb.text, re.I):
                graph.mention(
                    test,
                    limb.slice(*match.span()),
                    target=definition,
                    target_excerpt=term,
                )
                used.add(name)
        affected.append(test)
    if used != definitions.keys():
        raise _Unmatched
    trigger = graph.group(
        "all",
        graph.mention(graph.atom(wording["conduct"]), wording["offence"]),
        graph.group(
            "any",
            *(
                graph.atom(wording["act"], wording[mode], wording["outcome"])
                for mode in ("actual", "known")
            ),
        ),
        graph.group("any", *affected),
    )
    rule = graph.rule(trigger, graph.effect("require", tail["penalty"]))
    for definition, _ in definitions.values():
        graph.mention(definition, scope, target=rule, target_excerpt=wording["conduct"])
    return [rule, *(definition for definition, _ in definitions.values())]


def _contextual_offence_meanings(graph: _Graph, sections: _Sections) -> list[Test]:
    base, expanded, threshold = _require_sections(sections, "1", "2", "3")
    number = _SECTION_NUMBER
    listing = rf"{number}(?:\s*,\s*{number})*(?:,?\s+and\s+{number})?"
    default = base.match(
        r"(?P<except>Except)\s+(?P<domains>in\s+the\s+Chapters\s+and\s+sections\s+mentioned\s+in)\s+"
        r"(?P<second>subsections\s+\(2\))\s+and\s+(?P<third>\(3\)),\s+"
        r'(?P<definition>(?P<term>[“"]offence[”"])\s+denotes\s+'
        r"(?P<meaning>a\s+thing\s+made\s+punishable\s+by\s+(?P<authority>this\s+(?:Act|Code))))\."
    )
    term = re.escape(default["term"].text)
    broader = expanded.match(
        rf"(?P<scope>In\s+(?P<chapters>Chapters\s+{listing}),\s+and\s+in\s+"
        rf"(?P<sections>sections\s+{listing})),\s+"
        rf"(?P<term>{term})\s+denotes\s+(?P<meaning>a\s+thing\s+punishable\s+under\s+"
        r"this\s+(?:Act|Code)\s+or\s+under\s+(?P<other>any\s+other\s+written\s+law\s+"
        r"for\s+the\s+time\s+being\s+in\s+force))\."
    )
    limit = threshold.match(
        rf"(?P<scope>In\s+(?P<sections>sections\s+{listing})),\s+"
        rf"(?P<effect>{term}\s+(?P<same>has\s+the\s+same\s+meaning))\s+"
        r"(?P<condition>when\s+the\s+thing\s+punishable\s+under\s+(?P<authority>any\s+other\s+law\s+"
        r"for\s+the\s+time\s+being\s+in\s+force)\s+is\s+punishable\s+under\s+such\s+law\s+"
        r"with\s+imprisonment\s+for\s+a\s+term\s+of\s+(?:[1-9]\d*|six|twelve)\s+months?\s+"
        r"or\s+upwards,\s+whether\s+with\s+or\s+without\s+fine)\."
    )
    wider_definition = graph.definition(
        broader["scope"], broader["term"], broader["meaning"]
    )
    for citation in ("chapters", "sections", "other"):
        graph.mention(wider_definition, broader[citation])
    conditional_definition = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(limit["scope"]), limit["sections"]),
            graph.mention(graph.atom(limit["condition"]), limit["authority"]),
        ),
        graph.mention(
            graph.effect("state", limit["effect"]),
            limit["same"],
            target=wider_definition,
            target_excerpt=broader["meaning"],
        ),
        wording=threshold,
    )
    basic_definition = graph.mention(
        graph.definition(default["definition"], default["term"], default["meaning"]),
        default["authority"],
    )
    exclusions = graph.group(
        "any",
        graph.mention(
            graph.atom(default["domains"], default["second"]),
            default["second"],
            target=wider_definition,
        ),
        graph.mention(
            graph.atom(default["domains"], default["third"]),
            default["third"],
            target=conditional_definition,
        ),
    )
    return [
        graph.exception(basic_definition, default["except"], exclusions),
        wider_definition,
        conditional_definition,
    ]


def _definition_with_additional_inclusions(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    base, examples = _require_sections(sections, "1", "2")
    core = base.match(
        r'The\s+(?:words?|term)\s+(?P<term>"[^"\r\n]+"|“[^”\r\n]+”)\s+'
        r"denotes?\s+(?P<meaning>[^;.!?]+)\."
    )
    term = re.escape(core["term"].text)
    added = examples.match(
        r"(?P<scope>(?:Notwithstanding|Without\s+limiting)\s+the\s+generality\s+of\s+"
        r"(?P<cite>subsection\s+\(1\))),\s*"
        rf"(?P<term>{term})\s+includes\s+(?P<meaning>[^;.!?]+)\."
    )
    if any(
        _DEFINITION_BACK_REFERENCE.search(item["meaning"].text)
        for item in (core, added)
    ):
        raise _Unmatched
    definition = graph.definition(base, core["term"], core["meaning"])
    inclusion = graph.mention(
        graph.definition(
            added["scope"], added["term"], added["meaning"], mode="includes"
        ),
        added["cite"],
        target=definition,
        target_excerpt=core["term"],
    )
    return [definition, inclusion]


def _series_of_acts_and_omissions(graph: _Graph, sections: _Sections) -> list[Test]:
    base, clarification = _require_sections(sections, "1", "2")
    first = r'(?P<act>The\s+word\s+(?P<act_term>“act”|"act")\s+denotes\s+(?P<act_meaning>as\s+well\s+(?P<acts>a\s+series\s+of\s+acts)\s+as\s+a\s+single\s+act))'
    second = r'(?P<omission>the\s+word\s+(?P<omission_term>“omission”|"omission")\s+denotes\s+(?P<omission_meaning>as\s+well\s+(?P<omissions>a\s+series\s+of\s+omissions)\s+as\s+a\s+single\s+omission))'
    terms = base.match(rf"{first};\s+{second}\.")
    wording = clarification.match(
        rf"To\s+avoid\s+doubt,\s*{SERIES_CAUSATION.pattern}\."
    )
    act = graph.definition(terms["act"], terms["act_term"], terms["act_meaning"])
    omission = graph.definition(
        terms["omission"], terms["omission_term"], terms["omission_meaning"]
    )
    target = act if wording["kind"].text.casefold() == "acts" else omission
    condition = graph.mention(
        graph.atom(wording["condition"]),
        wording["series"],
        target=target,
        target_excerpt=terms[wording["kind"].text.casefold()],
    )
    return [
        act,
        omission,
        graph.rule(
            condition, graph.effect("state", wording["effect"]), wording=clarification
        ),
    ]


def _fault_and_physical_elements(graph: _Graph, sections: _Sections) -> list[Test]:
    mental, factual = _require_sections(sections, "1", "2")
    examples = rf"{_COMPARATIVE_NOUN}(?:,\s*{_COMPARATIVE_NOUN})*,?\s+and\s+{_COMPARATIVE_NOUN}"
    fault = mental.match(
        r"(?P<term>A\s+fault\s+element\s+of\s+an\s+offence)\s+refers\s+to\s+"
        r"(?P<proof>any\s+state\s+of\s+mind,\s*proof\s+of\s+which\s+is\s+needed\s+"
        r"to\s+establish\s+liability\s+under\s+that\s+offence),\s*"
        rf"(?P<examples>including\s+but\s+not\s+limited\s+to\s+{examples})\."
    )
    physical = factual.match(
        r"(?P<term>A\s+physical\s+element\s+of\s+an\s+offence)\s+refers\s+to\s+"
        r"(?P<proof>any\s+fact,\s*proof\s+of\s+which\s+is\s+needed\s+"
        r"to\s+establish\s+liability\s+under\s+that\s+offence),\s*"
        r"(?P<cue>and\s+that\s+is\s+not)\s+"
        r"(?P<exclusion>(?P<other>a\s+fault\s+element)\s+of\s+that\s+offence)\."
    )
    fault_element = graph.definition(
        mental, fault["term"], fault["proof"], fault["examples"]
    )
    exclusion = graph.mention(
        graph.atom(physical["exclusion"]),
        physical["other"],
        target=fault_element,
        target_excerpt=fault["term"],
    )
    physical_element = graph.definition(
        factual.slice(0, physical.match.end("proof")),
        physical["term"],
        physical["proof"],
    )
    return [
        fault_element,
        graph.exception(physical_element, physical["cue"], exclusion),
    ]


_CORRUPTION_OR_INJURY = r"(?P<corrupt>corruptly)\s+or\s+(?P<injury>with\s+intent\s+to\s+cause\s+injury\s+to\s+any\s+person)"


def _corruption_or_injury(graph: _Graph, wording: _Capture) -> Test:
    return graph.group(
        "any", graph.atom(wording["corrupt"]), graph.atom(wording["injury"])
    )


def _unlawful_exercise_of_custody_powers(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    offence, sentence = _require_sections(sections, "1", "2")
    lead, (act, knowledge), indent = _list_parts(offence, ("a", "b"))
    pronoun = _COMPARATIVE_PRONOUN
    authority = lead.match(
        r"Whoever,\s*(?P<office>being\s+in\s+an\s+office\s+that\s+gives\s+(?:him|her|them|the\s+person)\s+legal\s+authority)\s+"
        r"(?P<committal>to\s+commit\s+persons)\s+(?P<trial>for\s+trial)\s+or\s+"
        r"(?P<confine>to\s+confinement),?\s+or\s+(?P<keep>to\s+keep\s+persons\s+in\s+confinement)\s*[—–:]"
    )
    actions = act.match(
        rf"{_CORRUPTION_OR_INJURY},\s*(?P<committal>commits\s+the\s+person\s+or\s+any\s+other\s+person)\s+"
        r"(?P<trial>for\s+trial)\s+or\s+(?P<confine>to\s+confinement),?\s+or\s+"
        r"(?P<keep>keeps\s+the\s+person\s+or\s+any\s+other\s+person\s+in\s+confinement),\s*"
        r"(?P<exercise>in\s+the\s+exercise\s+of\s+(?P<source>that\s+authority));\s+and"
    )
    knowing = knowledge.match(
        rf"(?P<knowledge>knowing\s+that\s+in\s+doing\s+so\s+{pronoun}\s+(?:is|are)\s+acting\s+contrary\s+to\s+law),"
        rf"{_LINE_GAP}(?P<dedent>[ \t]*)(?P<guilty>shall\s+be\s+guilty\s+of\s+an\s+offence)\."
    )
    _require_dedent(indent, knowing.match["dedent"])
    conviction = sentence.match(
        r"(?P<convicted>Any\s+person\s+convicted\s+of\s+an\s+offence\s+under\s+(?P<cite>subsection\s+\(1\)))\s+"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(conviction["penalty"].text, that_term=True):
        raise _Unmatched
    office = graph.group(
        "any",
        *(
            graph.atom(authority["office"], authority["committal"], authority[way])
            for way in ("trial", "confine")
        ),
        graph.atom(authority["office"], authority["keep"]),
    )
    conduct = graph.group(
        "any",
        *(
            graph.atom(actions["committal"], actions[way])
            for way in ("trial", "confine")
        ),
        graph.atom(actions["keep"]),
    )
    exercise = graph.mention(
        graph.atom(actions["exercise"]),
        actions["source"],
        target=office,
        target_excerpt=authority["office"],
    )
    rule = graph.rule(
        graph.group(
            "all",
            office,
            conduct,
            exercise,
            _corruption_or_injury(graph, actions),
            graph.mention(graph.atom(knowing["knowledge"]), knowing["knowledge"]),
        ),
        graph.effect("state", knowing["guilty"]),
    )
    penalty = graph.rule(
        graph.mention(
            graph.atom(conviction["convicted"]), conviction["cite"], target=rule
        ),
        graph.effect("require", conviction["penalty"]),
        wording=sentence,
    )
    return [rule, penalty]


def _offence_class_penalties(
    graph: _Graph,
    items: tuple[_Passage, ...],
    conduct: Callable[[], Test],
    modal: _Passage | None = None,
) -> list[Test]:
    join: Literal["and"] | None = (
        "and" if re.search(r";\s*and$", items[-2].text, re.I) else None
    )
    death, life, term = _list_wording(items, join=join)
    fine = r"(?P<fine>shall\s+also\s+be\s+liable\s+to\s+[^.;!?]+)"
    first = death.match(
        r"(?P<condition>if\s+the\s+offence(?:\s+(?:for\s+which\s+the\s+person\s+was\s+in\s+custody,?\s+"
        r"or\s+is\s+ordered\s+to\s+be\s+apprehended|"
        rf"which\s+{_COMPARATIVE_PRONOUN}\s+(?:knows|know)\s+or\s+(?:believes|believe)\s+to\s+have\s+been\s+committed),?)?\s+"
        r"is\s+punishable\s+with\s+death),\s*"
        rf"(?:{_COMPARATIVE_PRONOUN}\s+)?(?P<effect>(?P<shall>shall\s+)?be\s+punished\s+with\s+"
        rf"imprisonment[^,.;!?]+),?\s+and\s+{fine}"
    )
    second = life.match(
        r"(?P<condition>if\s+the\s+offence\s+is\s+punishable\s+with\s+imprisonment\s+for\s+life,?\s+"
        r"or\s+(?:with\s+)?imprisonment\s+which\s+may\s+extend\s+to\s+[1-9]\d*\s+years),\s*"
        rf"(?:{_COMPARATIVE_PRONOUN}\s+)?(?P<effect>shall\s+be\s+punished\s+with\s+"
        rf"imprisonment[^,.;!?]+),?\s+and\s+{fine}"
    )
    third = term.match(
        r"(?P<condition>if\s+the\s+offence\s+is\s+punishable\s+with\s+imprisonment\s+"
        r"(?:which\s+may\s+extend\s+to\s+(?:one|[1-9]\d*)\s+years?\s+and\s+not\s+to"
        r"|(?:for\s+any\s+term\s+)?not\s+extending\s+to)\s+[1-9]\d*\s+years),\s*"
        rf"(?:{_COMPARATIVE_PRONOUN}\s+)?(?P<effect>shall\s+be\s+punished\s+with\s+imprisonment\s+"
        r"for\s+a\s+term\s+which\s+may\s+extend\s+to\s+one[-‐‑](?:half|third|fourth|fifth|sixth|eighth|tenth)\s+"
        r"(?:part\s+)?of\s+(?P<basis>the\s+longest\s+term\s+of\s+(?:the\s+)?imprisonment\s+provided\s+"
        r"for\s+(?:the|that)\s+offence),?\s+or\s+with\s+fine,?\s+or\s+with\s+both)"
    )
    if bool(first.match["shall"]) == (modal is not None):
        raise _Unmatched

    def guarded(tier: _Capture, effect: Test) -> Test:
        criterion = tier["condition"]
        return graph.rule(
            graph.group(
                "all", conduct(), graph.mention(graph.atom(criterion), criterion)
            ),
            effect,
        )

    rules: list[Test] = []
    for tier, shared in ((first, modal), (second, None)):
        penalty = tier["effect"]
        wording = f"shall {penalty.text}" if shared else penalty.text
        if (
            not is_complete_penalty_effect(wording)
            or match_additional_sanction(tier["fine"].text) is None
        ):
            raise _Unmatched
        anchors = (shared, penalty) if shared else (penalty,)
        rules.extend(
            (
                guarded(tier, graph.effect("require", *anchors)),
                guarded(tier, graph.effect("state", tier["fine"])),
            )
        )
    relative = graph.mention(graph.effect("require", third["effect"]), third["basis"])
    return [*rules, guarded(third, relative)]


def _harbouring_with_offence_tiers(graph: _Graph, sections: _Sections) -> list[Test]:
    main, definition = _require_sections(sections, "1", "2")
    lead, items, _ = _list_parts(main, ("a", "b", "c"))
    harbour = r"(?P<harbour>harbours)\s+or\s+(?P<conceal>conceals)"
    modal: _Passage | None
    if re.match(r"Whenever\s+an\s+offence\b", lead.text, re.I):
        wording = lead.match(
            r"(?P<offence>Whenever\s+an\s+offence\s+has\s+been\s+committed),\s+"
            rf"whoever\s+{harbour}\s+(?P<person>a\s+person)\s+"
            rf"(?P<subject>whom\s+{_COMPARATIVE_PRONOUN})\s+(?P<knows>knows|know)\s+or\s+"
            r"(?P<believes>has\s+reason\s+to\s+believe)\s+(?P<offender>to\s+be\s+the\s+offender),\s+"
            r"(?P<intent>with\s+the\s+intention\s+of\s+screening\s+(?:him|her|them|that\s+person)\s+"
            r"from\s+legal\s+punishment),\s+(?P<modal>shall)\s*[—–:]"
        )
        modal = wording["modal"]
        starting = wording["offence"]

        def prerequisite() -> Test:
            return graph.group(
                "all",
                graph.atom(starting),
                graph.group(
                    "any",
                    *(
                        graph.atom(
                            wording["person"],
                            wording["subject"],
                            wording[basis],
                            wording["offender"],
                        )
                        for basis in ("knows", "believes")
                    ),
                ),
            )
    else:
        wording = lead.match(
            r"(?P<escape>Whenever\s+any\s+person\s+convicted\s+of,?\s+or\s+charged\s+with\s+an\s+offence,\s*"
            r"(?P<lawful>being\s+in\s+lawful\s+custody\s+for\s+that\s+offence),\s*escapes\s+from\s+such\s+custody),\s*or\s+"
            r"(?P<order>whenever\s+a\s+public\s+servant,\s*"
            r"(?P<authority>in\s+the\s+exercise\s+of\s+the\s+lawful\s+powers\s+of\s+such\s+public\s+servant),\s*"
            r"orders\s+a\s+certain\s+person\s+to\s+be\s+apprehended\s+for\s+an\s+offence),\s*"
            r"whoever,\s*(?P<knows>knowing\s+of)\s+(?P<escape_known>such\s+escape)\s+or\s+"
            rf"(?P<order_known>order\s+for\s+apprehension),\s*{harbour}\s+(?P<person>that\s+person)\s+"
            r"(?P<intent>with\s+the\s+intention\s+of\s+preventing\s+(?:him|her|them|that\s+person)\s+"
            r"from\s+being\s+apprehended),\s*shall\s+be\s+punished\s+in\s+the\s+manner\s+following\s*[—–:]"
        )
        modal = None
        starting = wording["escape"]

        def prerequisite() -> Test:
            routes = []
            for event, law in (("escape", "lawful"), ("order", "authority")):
                trigger = graph.mention(graph.atom(wording[event]), wording[law])
                known = graph.mention(
                    graph.atom(wording["knows"], wording[f"{event}_known"]),
                    wording[f"{event}_known"],
                    target=trigger,
                )
                routes.append(graph.group("all", trigger, known))
            return graph.group("any", *routes)

    def conduct() -> Test:
        return graph.group(
            "all",
            prerequisite(),
            graph.group(
                "any",
                graph.mention(
                    graph.atom(wording["harbour"], wording["person"]),
                    wording["harbour"],
                ),
                graph.atom(wording["conceal"], wording["person"]),
            ),
            graph.atom(wording["intent"]),
        )

    rules = _offence_class_penalties(graph, items, conduct, modal)
    return [*rules, *_harbouring_extended_offence(graph, definition, rules, starting)]


def _harbouring_extended_offence(
    graph: _Graph, definition: _Passage, operative: list[Test], starting: _Passage
) -> list[Test]:
    scope = r"(?P<scope>In\s+(?P<here>this\s+section)),\s*"
    if re.search(r"includes\s+also\s+any\s+act\s+or\s+omission", definition.text, re.I):
        extension = definition.match(
            scope + r'(?P<term>[“"]offence[”"])\s+includes\s+also\s+'
            r"(?P<foreign>any\s+act\s+or\s+omission\s+of\s+which\s+a\s+person\s+is\s+alleged\s+to\s+have\s+been\s+"
            rf"guilty\s+(?:out\s+of|outside)\s+(?P<place>{_TERRITORY}))\s+which\s+"
            rf"(?P<hypothetical>if\s+{_COMPARATIVE_PRONOUN}\s+had\s+been\s+guilty\s+of\s+it\s+in\s+(?P=place)\s+"
            r"would\s+have\s+been\s+punishable\s+as\s+an\s+offence)\s+and\s+"
            rf"(?P<jurisdiction>for\s+which\s+{_COMPARATIVE_PRONOUN}\s+(?:is|are)\s+under\s+"
            r"(?P<law>any\s+law\s+relating\s+to\s+extradition,\s*or\s+otherwise),\s*liable\s+to\s+"
            r"be\s+apprehended\s+or\s+detained\s+in\s+custody\s+in\s+(?P=place)),\s+and\s+"
            r"(?P<deeming>every\s+such\s+act\s+or\s+omission\s+shall\s+for\s+the\s+purpose"
            r"\s+of\s+(?P<deeming_scope>this\s+section)\s+be\s+deemed\s+to\s+be\s+punishable\s+as\s+"
            r"if\s+the\s+accused\s+person\s+had\s+been\s+guilty\s+of\s+it\s+in\s+(?P=place))\."
        )
        dependency = extension["hypothetical"]
    else:
        extension = definition.match(
            scope
            + _TERRITORIAL_INCLUSION
            + r",?\s+and\s+(?P<deeming>every\s+such\s+act\s+shall\s+for\s+the\s+purposes?\s+of\s+"
            r"(?P<deeming_scope>this\s+section)\s+be\s+deemed\s+to\s+be\s+punishable\s+as\s+"
            r"if\s+the\s+accused\s+person\s+had\s+been\s+guilty\s+of\s+it\s+in\s+(?P=place))\."
        )
        dependency = extension["listed"]

    def criterion() -> Test:
        conditions = [
            graph.atom(extension["foreign"]),
            graph.mention(graph.atom(extension["hypothetical"]), dependency),
        ]
        if "jurisdiction" in extension.match.re.groupindex:
            conditions.append(
                graph.mention(graph.atom(extension["jurisdiction"]), extension["law"])
            )
        return graph.group("all", *conditions)

    inclusion = graph.definition(
        extension["scope"], extension["term"], extension["foreign"], mode="includes"
    )
    for rule in operative:
        graph.mention(
            inclusion, extension["here"], target=rule, target_excerpt=starting
        )
    interpretation = graph.rule(criterion(), inclusion)
    deeming = graph.mention(
        graph.effect("state", extension["deeming"]),
        extension["deeming_scope"],
        target=interpretation,
    )
    return [interpretation, graph.rule(criterion(), deeming)]


def _homicide_of_a_different_person(graph: _Graph, sections: _Sections) -> list[Test]:
    main, defence = _require_sections(sections, "1", "2")
    pronoun = _COMPARATIVE_PRONOUN
    intended = (
        rf"the\s+person\s+whose\s+death\s+{pronoun}\s+intended\s+or\s+knew\s+"
        rf"{_REFLEXIVE}\s+to\s+be\s+likely\s+to\s+cause"
    )
    wording = main.match(
        r"(?P<person>If\s+a\s+person),\s*"
        rf"(?P<action>by\s+doing\s+anything\s+which\s+{pronoun})\s+"
        r"(?P<intends>intends|intend)\s+or\s+(?P<knows>(?:knows|know)\s+to\s+be\s+likely)\s+"
        r"(?P<death>to\s+cause\s+death),\s*"
        r"(?P<actual>commits\s+(?P<offence>culpable\s+homicide)\s+by\s+causing\s+the\s+death\s+"
        rf"of\s+any\s+person\s+whose\s+death\s+{pronoun}\s+neither\s+(?:intends|intend)\s+nor\s+"
        rf"(?:knows|know)\s+{_REFLEXIVE}\s+to\s+be\s+likely\s+to\s+cause),\s*"
        r"(?P<description>the\s+culpable\s+homicide\s+committed\s+by\s+the\s+offender\s+is\s+of\s+the\s+"
        rf"description\s+of\s+which\s+it\s+would\s+have\s+been\s+if\s+{pronoun}\s+had\s+caused\s+"
        rf"the\s+death\s+of\s+{intended})\."
    )
    relief = defence.match(
        r"To\s+avoid\s+doubt,\s*(?P<condition>in\s+the\s+circumstances\s+mentioned\s+in\s+(?P<cite>subsection\s+\(1\))),\s*"
        r"(?P<effect>the\s+accused\s+person\s+may\s+rely\s+on\s+(?P<law>any\s+defence\s+or\s+exception\s+in\s+law)\s+"
        rf"as\s+though\s+the\s+accused\s+person\s+had\s+caused\s+the\s+death\s+of\s+{intended})\."
    )
    fault = graph.group(
        "any",
        *(
            graph.atom(
                wording["person"], wording["action"], wording[mode], wording["death"]
            )
            for mode in ("intends", "knows")
        ),
    )
    comparison = graph.rule(
        graph.group(
            "all",
            fault,
            graph.mention(graph.atom(wording["actual"]), wording["offence"]),
        ),
        graph.effect("state", wording["description"]),
        wording=main,
    )
    return [
        comparison,
        graph.rule(
            graph.mention(
                graph.atom(relief["condition"]), relief["cite"], target=comparison
            ),
            graph.mention(graph.effect("permit", relief["effect"]), relief["law"]),
            wording=defence,
        ),
    ]


def _assault_with_combined_sanctions(graph: _Graph, sections: _Sections) -> list[Test]:
    first, second = _require_sections(sections, "1", "2")
    wording = first.match(
        r"(?P<actor>Whoever)\s+(?P<assault>assaults)\s+or\s+(?P<force>uses\s+criminal\s+force)\s+"
        r"(?P<person>to\s+any\s+person),\s*(?P<intent>intending\s+to\s+outrage)\s+or\s+"
        rf"(?P<knowledge>knowing\s+it\s+to\s+be\s+likely\s+that\s+{_COMPARATIVE_PRONOUN}\s+will\s+thereby\s+outrage)\s+"
        r"(?P<object>the\s+modesty\s+of\s+that\s+person),\s*"
        r"shall\s+be\s+punished\s+with\s+(?P<penalties>[^.;!?]+)\."
    )
    younger = second.match(
        r"(?P<offence>Whoever\s+commits\s+an\s+offence\s+under\s+(?P<cite>subsection\s+\(1\)))\s+"
        r"(?P<age>against\s+any\s+person\s+below\s+[1-9]\d{0,2}\s+years\s+of\s+age)\s+"
        r"shall\s+be\s+punished\s+with\s+(?P<penalties>[^.;!?]+)\."
    )
    acts = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(wording["actor"], wording[act], wording["person"]),
                wording[act],
            )
            for act in ("assault", "force")
        ),
    )
    fault = graph.group(
        "any",
        *(
            graph.atom(wording[mode], wording["object"])
            for mode in ("intent", "knowledge")
        ),
    )
    ordinary = graph.rule(
        graph.group("all", acts, fault),
        _combined_sanctions(graph, wording["penalties"]),
        wording=first,
    )
    return [
        ordinary,
        graph.rule(
            graph.group(
                "all",
                graph.mention(
                    graph.atom(younger["offence"]), younger["cite"], target=ordinary
                ),
                graph.atom(younger["age"]),
            ),
            _combined_sanctions(graph, younger["penalties"]),
            wording=second,
        ),
    ]


def _sustained_abuse_definitions(
    graph: _Graph, glossary: _Passage
) -> tuple[list[Test], dict[str, Test], dict[str, Test], Test]:
    quoted = r'(?:“[^”\r\n]+”|"[^"\r\n]+")'
    head = glossary.match(
        r"(?P<scope>In\s+this\s+section)\s*[—–:]\s*"
        r'(?P<child>[“"]child[”"])\s+means\s+(?P<age>a\s+person\s+below\s+[1-9]\d{0,2}\s+years\s+of\s+age);\s*'
        rf'(?P<domestic>[“"]domestic\s+worker[”"]),\s*(?P<related>{quoted},\s*{quoted}\s+and\s+{quoted})\s+'
        rf"(?P<employment>have\s+the\s+meanings\s+given\s+by\s+(?P<employment_cite>section\s+{_PROVISION_CITATION}));\s*"
        r'(?P<neglect>[“"]neglect[”"])\s+means\s+(?P<care>the\s+failure\s+by\s+a\s+'
        r"relevant\s+person\s+to\s+provide\s+any\s+or\s+adequate\s+essential\s+care\s+"
        r"\(such\s+as\s+but\s+not\s+limited\s+to\s+[^().;\r\n]+\)\s+to\s+the\s+extent\s+of\s+"
        r"causing\s+personal\s+injury\s+or\s+physical\s+pain\s+to,?\s*or\s+injury\s+to\s+the\s+physical\s+"
        r"health\s+of\s+any\s+child,\s*domestic\s+worker\s+or\s+vulnerable\s+person);\s*"
        r'(?P<role>[“"]relevant\s+person[”"])\s+means\s+(?P<roles>[—–:]\s*[^“".]+)'
        r'(?P<abuse>[“"]sustained\s+abuse[”"])\s+means\s+(?P<course>a\s+course\s+of\s+conduct)\s+which\s+consists\s+of\s+'
        r"(?P<hurt>voluntarily\s+causing\s+hurt)\s+or\s+(?P<knowing>knowingly\s+causing\s+(?P<neglect_word>neglect)),?\s+"
        r"(?P<both>or\s+both),?\s+(?P<person>of\s+a\s+child,\s*domestic\s+worker\s+or\s+vulnerable\s+person)\s+"
        r'on\s*(?P<frequency>[—–:]\s*[^“".]+)'
        rf'(?P<vulnerable>[“"]vulnerable\s+person[”"])\s+(?P<protection>has\s+the\s+meaning\s+given\s+by\s+'
        rf"(?P<protection_cite>section\s+{_PROVISION_CITATION}))\."
    )
    scope = head["scope"]
    categories = {
        "child": graph.definition(scope, head["child"], head["age"]),
        "domestic": graph.mention(
            graph.definition(scope, head["domestic"], head["employment"]),
            head["employment_cite"],
        ),
        "vulnerable": graph.mention(
            graph.definition(scope, head["vulnerable"], head["protection"]),
            head["protection_cite"],
        ),
    }
    related = [
        graph.mention(
            graph.definition(
                scope, head["related"].slice(*term.span()), head["employment"]
            ),
            head["employment_cite"],
        )
        for term in re.finditer(quoted, head["related"].text)
    ]
    neglect = graph.definition(scope, head["neglect"], head["care"])

    _, items, _ = _list_parts(head["roles"], ("a", "b", "c"))
    roles = {}
    for name, title, item in zip(
        categories,
        ("child", "domestic worker", "vulnerable person"),
        _list_wording(items, join="and", final=";"),
        strict=True,
    ):
        role = item.match(
            rf"(?P<case>in\s+the\s+case\s+of\s+a\s+{title}),\s*(?P<meaning>[^.;!?]+)"
        )
        if _DEFINITION_BACK_REFERENCE.search(role["meaning"].text):
            raise _Unmatched
        roles[name] = graph.rule(
            graph.mention(
                graph.atom(role["case"]), role["case"], target=categories[name]
            ),
            graph.definition(scope, head["role"], role["meaning"]),
        )

    _, items, _ = _list_parts(head["frequency"], ("a", "b"))
    multiple, single = _list_wording(items, join="or", final=";")
    times = multiple.match(r"(?P<count>(?:[2-9]\d*|[1-9]\d+)\s+or\s+more\s+occasions)")
    extended = single.match(
        r"(?P<single>a\s+single\s+occasion)\s+(?P<qualifier>if\s+the\s+conduct\s+is\s+protracted)"
    )
    abuse = graph.rule(
        graph.group(
            "all",
            graph.group(
                "any",
                graph.atom(head["hurt"], head["person"]),
                graph.mention(
                    graph.atom(head["knowing"], head["person"]),
                    head["neglect_word"],
                    target=neglect,
                ),
                wording=(head["both"],),
            ),
            graph.group(
                "any",
                graph.atom(times["count"]),
                graph.group(
                    "all",
                    graph.atom(extended["single"]),
                    graph.atom(extended["qualifier"]),
                ),
            ),
        ),
        graph.definition(scope, head["abuse"], head["course"]),
    )
    return (
        [*categories.values(), *related, neglect, *roles.values(), abuse],
        categories,
        roles,
        abuse,
    )


_EXPLANATION_BLOCK = re.compile(
    r"^[^\S\r\n]*Explanation(?:[^\S\r\n]+(?P<number>[1-9]\d*))?\.[—–][^\S\r\n]*",
    re.I | re.M,
)
_EXCEPTION_ONLY_IF = re.compile(
    r"^[^\S\r\n]*Paragraph\s+\(a\)\(ii\)\s+of\s+the\s+above\s+exception\b",
    re.I | re.M,
)


def _numbered_exception_blocks(
    passage: _Passage,
) -> tuple[_Passage, tuple[tuple[_Passage, _Passage], ...]]:
    marks = list(NUMBERED_EXCEPTION.finditer(passage.text))
    if not 1 <= len(marks) <= MAX_SCOPE_BLOCKS or [m["number"] for m in marks] != [
        str(index) for index in range(1, len(marks) + 1)
    ]:
        raise _Unmatched
    prefix = passage.slice(0, marks[0].start())
    line = prefix.text.rsplit("\n", 1)[-1]
    first_line = passage.text[marks[0].start() :].splitlines()[0]
    if exception_subheading(line.strip(), first_line):
        prefix = prefix.slice(0, len(prefix.text) - len(line))
    ends = [*(mark.start() for mark in marks[1:]), len(passage.text)]
    blocks = tuple(
        (passage.slice(*mark.span("label")), passage.slice(mark.end(), end))
        for mark, end in zip(marks, ends, strict=True)
    )
    if any(
        len(block.text) > MAX_RULE_CHARACTERS or not block.text.endswith(".")
        for _, block in blocks
    ):
        raise _Unmatched
    return prefix, blocks


def _ordinal_exception_blocks(
    passage: _Passage,
) -> tuple[_Passage, list[tuple[_Passage, _Passage]], _Passage]:
    marks = list(ORDINAL_EXCEPTION.finditer(passage.text))
    if tuple(mark["ordinal"].casefold() for mark in marks) != ORDINAL_EXCEPTION_NAMES:
        raise _Unmatched
    terminal = re.search(
        r"(?m)^[^\S\r\n]*Explanation to Exceptions[^\S\r\n]*\r?$", passage.text
    )
    if terminal is None or terminal.start() <= marks[-1].end():
        raise _Unmatched

    def before_heading(fragment: _Passage, following: str) -> _Passage:
        preceding, newline, line = fragment.text.rpartition("\n")
        if (
            newline
            and line == line.lstrip()
            and preceding.rstrip().endswith(".")
            and exception_subheading(line.strip(), following)
        ):
            return fragment.slice(0, len(preceding))
        return fragment

    ends = [*(mark.start() for mark in marks[1:]), terminal.start()]
    blocks = []
    for mark, end in zip(marks, ends, strict=True):
        label = passage.slice(*mark.span("label"))
        block = before_heading(passage.slice(mark.end(), end), passage.text[end:])
        if not block.text.endswith(".") or len(block.text) > MAX_RULE_CHARACTERS:
            raise _Unmatched
        blocks.append((label, block))
    prefix = before_heading(
        passage.slice(0, marks[0].start()), passage.text[marks[0].start() :]
    )
    return prefix, blocks, passage.slice(terminal.end())


def _defamation_exception_rules(
    graph: _Graph, cases: list[tuple[_Passage, _Passage]]
) -> tuple[list[Test], list[Test]]:
    exceptions, clarifications = [], []
    for index, (label, block) in enumerate(cases):
        core, explanations = _explanation_blocks(block)
        if index == 0:
            words = core.match(
                r"(?P<effect>It\s+is\s+not\s+defamation)\s+(?P<truth>to\s+impute\s+anything\s+which\s+is\s+true\s+concerning\s+any\s+person),\s*"
                r"(?P<if>if)\s+(?P<public>it\s+is\s+for\s+the\s+public\s+good\s+that\s+the\s+imputation\s+should\s+be\s+made\s+or\s+published)\.\s*"
                r"(?P<fact>Whether\s+or\s+not\s+it\s+is\s+for\s+the\s+public\s+good\s+is\s+a\s+question\s+of\s+fact)\."
            )
            result = graph.rule(
                graph.group(
                    "all", graph.atom(words["truth"]), graph.atom(words["public"])
                ),
                graph.effect("state", words["effect"]),
                wording=label,
                cue=words["if"],
            )
            clarifications.append(
                graph.mention(
                    graph.effect("state", words["fact"]), words["fact"], target=result
                )
            )
        elif index >= 8:
            words = core.match(
                r"(?P<effect>It\s+is\s+not\s+defamation)\s+(?P<action>to\s+(?:make\s+an\s+imputation|convey\s+a\s+caution)[^.;\r\n]+?),\s*"
                r"(?P<provided>provided\s+that)\s+(?P<purpose>the\s+(?:imputation\s+is\s+made\s+in\s+good\s+faith\s+for\s+the\s+protection|"
                r"caution\s+is\s+intended\s+for\s+the\s+good)[^.;\r\n]+)\."
            )
            result = graph.rule(
                graph.group(
                    "all", graph.atom(words["action"]), graph.atom(words["purpose"])
                ),
                graph.effect("state", words["effect"]),
                wording=label,
                cue=words["provided"],
            )
        else:
            words = core.match(
                r"(?P<effect>It\s+is\s+not\s+defamation)\s+(?P<condition>(?:to|in)\s+[^.\r\n]+)\."
            )
            condition = graph.atom(words["condition"])
            if faith := re.search(r"\bgood\s+faith\b", words["condition"].text, re.I):
                graph.mention(condition, words["condition"].slice(*faith.span()))
            result = graph.rule(
                condition, graph.effect("state", words["effect"]), wording=label
            )
        if len(explanations) != (1 if index in (3, 5) else 0):
            raise _Unmatched
        if explanations:
            note = explanations[0]
            if index == 3:
                words = note.match(
                    r"(?P<authority>A\s+Magistrate\s+or\s+other\s+officer\s+holding\s+an\s+inquiry\s+in\s+open\s+court\s+preliminary\s+to\s+a\s+trial\s+in\s+a\s+court\s+of\s+justice),\s*"
                    r"(?P<effect>is\s+a\s+court\s+within\s+the\s+meaning\s+of\s+the\s+(?P<scope>above\s+section))\."
                )
                clarification = graph.rule(
                    graph.atom(words["authority"]),
                    graph.mention(
                        graph.effect("state", words["effect"]),
                        words["scope"],
                        target=result,
                    ),
                )
            else:
                words = note.match(
                    r"(?P<effect>A\s+performance\s+may\s+be\s+submitted\s+to\s+the\s+judgment\s+of\s+the\s+public\s+expressly\s+or\s+by\s+acts\s+on\s+the\s+part\s+of\s+"
                    r"the\s+author\s+which\s+imply\s+such\s+submission\s+to\s+the\s+judgment\s+of\s+the\s+public)\."
                )
                clarification = graph.mention(
                    graph.effect("state", words["effect"]),
                    words["effect"],
                    target=result,
                )
            clarifications.append(clarification)
        exceptions.append(result)
    return exceptions, clarifications


def _reputational_harm_scope(graph: _Graph, passage: _Passage) -> Test:
    words = passage.match(
        r"(?P<statement>No\s+imputation\s+is\s+said\s+to\s+harm\s+a\s+person[’']s\s+reputation),\s*(?P<unless>unless)\s+"
        r"(?P<view>that\s+imputation\s+directly\s+or\s+indirectly,\s*in\s+the\s+estimation\s+of\s+others),\s*"
        r"(?P<moral>lowers\s+the\s+moral\s+or\s+intellectual\s+character\s+of\s+that\s+person),\s*or\s+"
        r"(?P<calling>lowers\s+the\s+character\s+of\s+that\s+person\s+in\s+respect\s+of\s+his\s+calling),\s*or\s+"
        r"(?P<credit>lowers\s+the\s+credit\s+of\s+that\s+person),\s*or\s+"
        r"(?P<body>causes\s+it\s+to\s+be\s+believed\s+that\s+the\s+body\s+of\s+that\s+person\s+is\s+in\s+a\s+loathsome\s+state,\s*or\s+"
        r"in\s+a\s+state\s+generally\s+considered\s+as\s+disgraceful)\."
    )
    boundary = graph.group(
        "all",
        graph.atom(words["view"]),
        graph.group(
            "any",
            *(graph.atom(words[k]) for k in ("moral", "calling", "credit", "body")),
        ),
    )
    return graph.exception(
        graph.effect("state", words["statement"]), words["unless"], boundary
    )


def _defamation_explanations(
    graph: _Graph, notes: tuple[_Passage, ...], classification: Test
) -> list[Test]:
    deceased, groups, form, _, medium = notes
    dead = deceased.match(
        r"(?P<effect>It\s+may\s+amount\s+to\s+defamation)\s+(?P<imputation>to\s+impute\s+anything\s+to\s+a\s+deceased\s+person),\s*"
        r"(?P<if>if\s+(?P<would>the\s+imputation\s+would\s+harm\s+the\s+reputation\s+of\s+that\s+person\s+if\s+living)),\s*and\s+"
        r"(?P<intent>is\s+intended\s+to\s+be\s+hurtful\s+to\s+the\s+feelings\s+of\s+his\s+family\s+or\s+other\s+near\s+relatives)\."
    )
    companies = groups.match(
        r"(?P<effect>It\s+may\s+amount\s+to\s+defamation)\s+(?P<subject>to\s+make\s+an\s+imputation\s+concerning\s+a\s+company,\s*or\s+an\s+association\s+or\s+a\s+collection\s+of\s+persons\s+as\s+such)\."
    )
    irony = form.match(
        r"(?P<subject>An\s+imputation\s+in\s+the\s+form\s+of\s+an\s+alternative,\s*or\s+expressed\s+ironically),?\s+(?P<effect>may\s+amount\s+to\s+defamation)\."
    )
    means = medium.match(
        r"(?P<effect>An\s+imputation\s+may\s+be\s+made\s+or\s+published\s+in\s+written,\s*electronic\s+or\s+other\s+media)\."
    )
    return [
        graph.rule(
            graph.group(
                "all", *(graph.atom(dead[k]) for k in ("imputation", "would", "intent"))
            ),
            graph.mention(
                graph.effect("state", dead["effect"]),
                dead["effect"],
                target=classification,
            ),
            cue=dead["if"],
        ),
        *(
            graph.rule(
                graph.atom(words["subject"]),
                graph.mention(
                    graph.effect("state", words["effect"]),
                    words["effect"],
                    target=classification,
                ),
            )
            for words in (companies, irony)
        ),
        graph.mention(
            graph.effect("state", means["effect"]),
            means["effect"],
            target=classification,
        ),
    ]


def _defamation_with_named_exceptions(graph: _Graph, passage: _Passage) -> list[Test]:
    main, blocks, presumptive = _ordinal_exception_blocks(passage)
    operative, explanations = _explanation_blocks(main)
    if len(explanations) != 5 or len(operative.text) > MAX_RULE_CHARACTERS:
        raise _Unmatched
    words = operative.match(
        r"Whoever,\s*(?P<words>by\s+words\s+either\s+spoken\s+or\s+intended\s+to\s+be\s+read),\s*or\s+(?P<signs>by\s+signs),\s*or\s+"
        r"(?P<visible>by\s+visible\s+representations),\s*(?P<make>makes)\s+or\s+(?P<publish>publishes)\s+(?P<imputation>any\s+imputation\s+concerning\s+any\s+person),\s*"
        r"(?P<intention>intending\s+to\s+harm),\s*or\s+(?P<know>knowing)\s+or\s+(?P<reason>having\s+reason\s+to\s+believe)\s+"
        r"(?P<harm>that\s+such\s+imputation\s+will\s+harm),\s*(?P<reputation>the\s+reputation\s+of\s+such\s+person),\s*"
        r"(?P<said>is\s+said),\s*(?P<except>except\s+in\s+the\s+cases\s+hereinafter\s+excepted),\s*(?P<finding>to\s+defame\s+that\s+person)\."
    )
    boundary = _reputational_harm_scope(graph, explanations[3])
    media = graph.group(
        "any", *(graph.atom(words[name]) for name in ("words", "signs", "visible"))
    )
    imputation = graph.group(
        "any",
        *(graph.atom(words[name], words["imputation"]) for name in ("make", "publish")),
    )
    mental = graph.group(
        "any",
        graph.mention(
            graph.atom(words["intention"], words["reputation"]),
            words["reputation"],
            target=boundary,
        ),
        *(
            graph.mention(
                graph.atom(words[name], words["harm"], words["reputation"]),
                words["reputation"],
                target=boundary,
            )
            for name in ("know", "reason")
        ),
    )
    exceptions, notes = _defamation_exception_rules(graph, blocks)
    classification = graph.exception(
        graph.rule(
            graph.group("all", media, imputation, mental),
            graph.effect("state", words["said"], words["finding"]),
        ),
        words["except"],
        graph.group(
            "any",
            *(
                graph.mention(graph.atom(label), label, target=rule)
                for (label, _), rule in zip(blocks, exceptions, strict=True)
            ),
        ),
    )
    return [
        classification,
        boundary,
        *_defamation_explanations(graph, explanations, classification),
        *exceptions,
        *notes,
        _good_faith_presumption(graph, presumptive, exceptions),
    ]


def _good_faith_presumption(
    graph: _Graph, passage: _Passage, exceptions: list[Test]
) -> Test:
    words = passage.match(
        r"(?P<proof>In\s+proving\s+the\s+existence\s+of\s+circumstances\s+as\s+a\s+defence\s+under\s+the\s+"
        r"(?P<scope>Second,\s*Third,\s*Fifth,\s*Sixth,\s*Seventh,\s*Eighth,\s*Ninth\s+or\s+Tenth)\s+exception),\s*"
        r"(?P<effect>good\s+faith\s+shall\s+be\s+presumed)\s+(?P<unless>unless)\s+(?P<contrary>the\s+contrary\s+appears)\."
    )
    scope = words["scope"]
    circumstance = graph.atom(words["proof"])
    for name in re.finditer(r"\w+", scope.text):
        label = name[0].casefold()
        if label in ORDINAL_EXCEPTION_NAMES:
            graph.mention(
                circumstance,
                scope.slice(*name.span()),
                target=exceptions[ORDINAL_EXCEPTION_NAMES.index(label)],
            )
    return graph.exception(
        graph.rule(circumstance, graph.effect("state", words["effect"])),
        words["unless"],
        graph.atom(words["contrary"]),
    )


def _explanation_blocks(passage: _Passage) -> tuple[_Passage, tuple[_Passage, ...]]:
    marks = list(_EXPLANATION_BLOCK.finditer(passage.text))
    if not marks:
        return passage, ()
    if [mark["number"] for mark in marks] not in (
        [None],
        [str(i) for i in range(1, len(marks) + 1)],
    ):
        raise _Unmatched
    stops = [*(mark.start() for mark in marks[1:]), len(passage.text)]
    parts = tuple(
        passage.slice(mark.end(), end) for mark, end in zip(marks, stops, strict=True)
    )
    if any(not part.text.endswith(".") for part in parts):
        raise _Unmatched
    return passage.slice(0, marks[0].start()), parts


def _classified_harm_guard(graph: _Graph, wording: _Passage) -> Test:
    if match := re.fullmatch(
        r"(?P<intent>if\s+it\s+is\s+done\s+with\s+the\s+intention\s+of\s+causing\s+bodily\s+injury\s+to\s+any\s+person),\s+"
        r"and\s+(?P<sufficiency>the\s+bodily\s+injury\s+intended\s+to\s+be\s+inflicted\s+is\s+sufficient\s+"
        r"in\s+the\s+ordinary\s+course\s+of\s+nature\s+to\s+cause\s+death)",
        wording.text,
        re.I,
    ):
        pieces = _Capture(wording, match)
        return graph.group(
            "all", graph.atom(pieces["intent"]), graph.atom(pieces["sufficiency"])
        )
    pattern = (
        r"(?P<knowledge>if\s+the\s+person\s+committing\s+the\s+act\s+knows\s+that\s+it\s+is\s+so\s+"
        r"imminently\s+dangerous\s+that\s+it\s+must\s+in\s+all\s+probability\s+cause)\s+"
        r"(?P<death>death),?\s+or\s+(?P<injury>such\s+bodily\s+injury\s+as\s+is\s+likely\s+to\s+cause\s+death),\s+"
        r"and\s+(?P<excuse>commits\s+such\s+act\s+without\s+any\s+excuse\s+for\s+incurring\s+the\s+risk\s+"
        r"of\s+causing\s+death,?\s+or\s+such\s+injury\s+as\s+aforesaid)"
    )
    if match := re.fullmatch(pattern, wording.text, re.I):
        parts = _Capture(wording, match)
        return graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.atom(parts["knowledge"], parts[k])
                    for k in ("death", "injury")
                ),
            ),
            graph.atom(parts["excuse"]),
        )
    wording.match(r"if\s+[^;.!?\r\n]+")
    return graph.atom(wording)


def _exception_definitions(
    graph: _Graph,
    passages: tuple[_Passage, ...],
    section: str | None,
    routes: dict[str, Test],
) -> tuple[dict[str, Test], list[_Passage]]:
    definitions: dict[str, Test] = {}
    notes = []
    for part in passages:
        if re.match(r"The\s+word\s+[“\"]premeditation[”\"]\s+means\b", part.text, re.I):
            heading, options, _ = _list_parts(part, ("a", "b"))
            intro = heading.match(
                r'The\s+word\s+(?P<term>[“"]premeditation[”"])\s+means\s+'
                r"(?P<meaning>the\s+offender[’']s\s+intention,\s+which\s+was\s+formed\s+prior\s+to\s+"
                r"the\s+circumstances\s+[^.;!?]+?)\s*[—–:]"
            )
            first, second = _list_wording(options, join="or")
            variants = first.match(
                rf"(?P<first>to\s+cause\s+death\s+in\s+(?P<reference>section\s+(?P<number>{_SECTION_NUMBER})\(a\)))\s+or\s+"
                rf"(?P<injury>to\s+cause\s+such\s+bodily\s+injury\s+as\s+is\s+mentioned\s+in)\s+"
                rf"(?P<section>section\s+(?P<repeated>{_SECTION_NUMBER}))(?P<b>\(b\))\s+or\s+(?P<c>\(c\))"
            )
            danger = second.match(
                rf"to\s+do\s+an\s+act\s+knowing\s+that\s+the\s+act\s+is\s+so\s+imminently\s+dangerous\s+"
                rf"in\s+the\s+way\s+mentioned\s+in\s+(?P<reference>section\s+(?P<number>{_SECTION_NUMBER})\(d\))"
            )
            same_section = (
                section is not None
                and section.casefold()
                == variants["number"].text.casefold()
                == variants["repeated"].text.casefold()
                == danger["number"].text.casefold()
            )
            intention = graph.group(
                "any",
                graph.mention(
                    graph.atom(variants["first"]),
                    variants["reference"],
                    target=routes.get("a") if same_section else None,
                ),
                *(
                    graph.mention(
                        graph.atom(
                            variants["injury"], variants["section"], variants[label]
                        ),
                        variants["section"],
                        variants[label],
                        target=routes.get(label) if same_section else None,
                    )
                    for label in ("b", "c")
                ),
                graph.mention(
                    graph.atom(second),
                    danger["reference"],
                    target=routes.get("d") if same_section else None,
                ),
            )
            definitions["premeditation"] = graph.rule(
                intention, graph.definition(heading, intro["term"], intro["meaning"])
            )
        elif match := re.fullmatch(
            r'The\s+word\s+(?P<term>[“"]fight[”"])\s+includes\s+'
            r"(?P<exchange>the\s+exchange\s+of\s+blows\s+even\s+if\s+the\s+blows\s+do\s+not\s+land\s+on\s+their\s+target)"
            r"\s+and\s+includes\s+(?P<single>a\s+single\s+blow\s+or\s+punch)\.",
            part.text,
            re.I,
        ):
            wording = _Capture(part, match)
            definitions["fight"] = graph.definition(
                part,
                wording["term"],
                wording["exchange"],
                wording["single"],
                mode="includes",
            )
        else:
            notes.append(part)
    return definitions, notes


_PROVOCATION = (
    r"(?P<actor>the\s+offender)\s+(?P<loss>whilst\s+deprived\s+of\s+the\s+power\s+of\s+self[-‐‑]control\s+"
    r"by\s+(?P<provocation>grave\s+and\s+sudden\s+provocation)),\s*"
    r"(?P<provoker>causes\s+the\s+death\s+of\s+the\s+person\s+who\s+gave\s+the\s+provocation),\s+or\s+"
    r"(?P<other>causes\s+the\s+death\s+of\s+any\s+other\s+person\s+by\s+mistake\s+or\s+accident)"
)


def _classification_exception_guard(
    graph: _Graph, part: _Passage, definitions: dict[str, Test]
) -> Test:
    if match := re.fullmatch(_PROVOCATION, part.text, re.I):
        words = _Capture(part, match)
        return graph.group(
            "all",
            graph.atom(words["actor"], words["loss"]),
            graph.group(
                "any", graph.atom(words["provoker"]), graph.atom(words["other"])
            ),
        )
    pattern = (
        r"(?P<exercise>the\s+offender,\s+in\s+the\s+exercise\s+of\s+the\s+right\s+of\s+private\s+defence\s+of\s+person\s+or\s+property),\s*"
        r"(?P<excess>exceeds\s+the\s+power\s+given\s+to\s+him\s+by\s+law),\s+and\s+"
        r"(?P<death>causes\s+the\s+death\s+of\s+the\s+person\s+against\s+whom\s+he\s+is\s+exercising\s+such\s+right\s+of\s+defence),\s*"
        r"(?P<planning>without\s+(?P<term>premeditation))\s+and\s+"
        r"(?P<harm>without\s+any\s+intention\s+of\s+doing\s+more\s+harm\s+than\s+is\s+necessary\s+for\s+the\s+purpose\s+of\s+such\s+defence)"
    )
    if match := re.fullmatch(pattern, part.text, re.I):
        words = _Capture(part, match)
        return graph.group(
            "all",
            graph.mention(graph.atom(words["exercise"]), words["exercise"]),
            graph.atom(words["excess"]),
            graph.atom(words["death"]),
            graph.mention(
                graph.atom(words["planning"]),
                words["term"],
                target=definitions.get("premeditation"),
            ),
            graph.atom(words["harm"]),
        )
    pattern = (
        r"(?P<actor>the\s+offender),\s*"
        r"(?P<servant>being\s+a\s+public\s+servant),?\s+or\s+"
        r"(?P<aiding>aiding\s+a\s+public\s+servant\s+acting\s+for\s+the\s+advancement\s+of\s+public\s+justice),\s*"
        r"(?P<excess>exceeds\s+the\s+powers\s+given\s+to\s+him\s+by\s+law),\s+and\s+"
        r"(?P<death>causes\s+death\s+by\s+doing\s+an\s+act)\s+"
        r"(?P<belief>which\s+he,\s+in\s+(?P<good>good\s+faith),\s+believes\s+to\s+be\s+lawful\s+and\s+"
        r"necessary\s+for\s+the\s+due\s+discharge\s+of\s+his\s+duty\s+as\s+such\s+public\s+servant),\s+and\s+"
        r"(?P<ill>without\s+ill\s+will\s+towards\s+the\s+person\s+whose\s+death\s+is\s+caused)"
    )
    if match := re.fullmatch(pattern, part.text, re.I):
        words = _Capture(part, match)
        return graph.group(
            "all",
            graph.atom(words["actor"]),
            graph.group(
                "any",
                *(
                    graph.mention(graph.atom(words[k]), words[k])
                    for k in ("servant", "aiding")
                ),
            ),
            graph.mention(graph.atom(words["excess"]), words["excess"]),
            graph.atom(words["death"]),
            graph.mention(graph.atom(words["belief"]), words["good"]),
            graph.atom(words["ill"]),
        )
    pattern = (
        r"(?P<act>it\s+is\s+committed)\s+(?P<planning>without\s+(?P<term>premeditation))\s+"
        r"(?P<fight>in\s+a\s+sudden\s+fight)\s+(?P<heat>in\s+the\s+heat\s+of\s+passion\s+upon\s+a\s+sudden\s+quarrel),\s+and\s+"
        r"(?P<advantage>without\s+the\s+offender\s+having\s+taken\s+undue\s+advantage\s+or\s+acted\s+in\s+a\s+cruel\s+or\s+unusual\s+manner)"
    )
    if match := re.fullmatch(pattern, part.text, re.I):
        words = _Capture(part, match)
        return graph.group(
            "all",
            graph.atom(words["act"]),
            graph.mention(
                graph.atom(words["planning"]),
                words["term"],
                target=definitions.get("premeditation"),
            ),
            graph.mention(
                graph.atom(words["fight"]),
                words["fight"],
                target=definitions.get("fight"),
            ),
            graph.atom(words["heat"]),
            graph.atom(words["advantage"]),
        )
    pattern = (
        r"(?P<person>the\s+person\s+whose\s+death\s+is\s+caused),\s+"
        r"(?P<age>being\s+above\s+[1-9]\d{0,2}\s+years?\s+of\s+age),\s+"
        r"(?P<death>suffers\s+death)\s+or\s+(?P<risk>takes\s+the\s+risk\s+of\s+death)\s+"
        r"(?P<consent>with\s+(?:his|her|their)\s+own\s+consent)"
    )
    if match := re.fullmatch(pattern, part.text, re.I):
        words = _Capture(part, match)
        return graph.group(
            "all",
            graph.atom(words["person"]),
            graph.atom(words["age"]),
            graph.group(
                "any",
                *(graph.atom(words[k], words["consent"]) for k in ("death", "risk")),
            ),
        )
    pattern = (
        r"(?P<conduct>the\s+offender\s+being\s+a\s+woman\s+voluntarily\s+causes\s+the\s+death\s+of\s+her\s+child)\s+"
        r"(?P<age>being\s+a\s+child\s+below\s+[1-9]\d{0,2}\s+months?\s+of\s+age),\s+and\s+"
        r"(?P<condition>at\s+the\s+time\s+of\s+the\s+offence\s+the\s+balance\s+of\s+her\s+mind\s+was\s+disturbed)\s+"
        r"(?P<recovery>by\s+reason\s+of\s+her\s+not\s+having\s+fully\s+recovered\s+from\s+the\s+effect\s+of\s+giving\s+birth\s+to\s+the\s+child)\s+or\s+"
        r"(?P<lactation>by\s+reason\s+of\s+the\s+effect\s+of\s+lactation\s+consequent\s+upon\s+the\s+birth\s+of\s+the\s+child)"
    )
    if match := re.fullmatch(pattern, part.text, re.I):
        words = _Capture(part, match)
        return graph.group(
            "all",
            graph.atom(words["conduct"]),
            graph.atom(words["age"]),
            graph.atom(words["condition"]),
            graph.group(
                "any", graph.atom(words["recovery"]), graph.atom(words["lactation"])
            ),
        )
    part.match(r"[^.;!?\r\n]+")
    return graph.atom(part)


def _exception_provisos(graph: _Graph, passage: _Passage) -> tuple[_Capture, Test]:
    statement = r"The\s+above\s+exception\s+is\s+(?P<subject>subject\s+to\s+"
    if match := re.fullmatch(
        statement + r"(?P<target>the\s+proviso))\s+(?P<test>that\s+[^.;!?\r\n]+)\.",
        passage.text,
        re.I,
    ):
        words = _Capture(passage, match)
        return words, graph.atom(words["test"])
    lead, items, _ = _lettered_list(passage)
    words = lead.match(statement + r"(?P<target>the\s+following\s+provisos))\s*:")
    clauses = _list_wording(items)
    for clause in clauses:
        clause.match(r"that\s+[^.;!?\r\n]+")
    return words, graph.group("all", *(graph.atom(clause) for clause in clauses))


def _impairment_exception(graph: _Graph, passage: _Passage, finding: str) -> list[Test]:
    qualifier = _EXCEPTION_ONLY_IF.search(passage.text)
    if qualifier is None:
        raise _Unmatched
    core, limits = passage.slice(0, qualifier.start()), passage.slice(qualifier.start())
    header, (capacities, control), _ = _list_parts(
        core, ("a", "b"), marker=_TWO_PARAGRAPHS
    )
    opening = header.match(
        rf"(?P<effect>{finding})\s+(?P<cue>if)\s+"
        r"(?P<condition>at\s+the\s+time\s+of\s+the\s+acts\s+or\s+omissions\s+causing\s+the\s+death\s+concerned,\s+"
        r"the\s+offender\s+was\s+suffering\s+from\s+such\s+abnormality\s+of\s+mind\s+"
        r"\(whether\s+arising\s+from\s+[^()\r\n]+\))\s+"
        r"(?P<degree>as\s+substantially)\s*[—–:]"
    )
    if note := re.search(
        r"\r?\n[^\S\r\n]*\[Act\s+\d+\s+of\s+\d{4}\s+wef\s+[^\[\]\r\n]+\]$",
        capacities.text,
    ):
        capacities = capacities.slice(0, note.start())
    lead, choices, _ = _list_parts(capacities, ("i", "ii"), marker=_ROMAN)
    impairment = lead.match(
        r"(?P<capacity>impaired\s+the\s+offender[’']s\s+capacity)\s*[—–:]"
    )
    nature, wrongness = _list_wording(choices, join="or", final=r";\s*or")
    nature.match(
        r"to\s+know\s+the\s+nature\s+of\s+the\s+acts\s+or\s+omissions\s+in\s+causing\s+the\s+death\s+or\s+in\s+being\s+a\s+party\s+to\s+causing\s+the\s+death"
    )
    wrongness.match(r"to\s+know\s+whether\s+such\s+acts\s+or\s+omissions\s+are\s+wrong")
    other = control.match(
        r"(?P<control>impaired\s+the\s+offender[’']s\s+power\s+to\s+control\s+(?:his|her|their)\s+acts\s+or\s+omissions"
        r"\s+in\s+causing\s+the\s+death\s+or\s+being\s+a\s+party\s+to\s+causing\s+the\s+death)\."
    )
    lead, criteria, _ = _list_parts(limits, ("a", "b"))
    details = lead.match(
        r"(?P<scope>Paragraph\s+\(a\)\(ii\)\s+of\s+the\s+above\s+exception\s+applies\s+only\s+if),?\s+"
        r"(?P<condition>at\s+the\s+time\s+of\s+the\s+acts\s+or\s+omissions\s+causing\s+the\s+death\s+concerned,\s+"
        r"there\s+was\s+a\s+substantial\s+impairment\s+of\s+the\s+offender[’']s\s+capacity\s+to\s+know\s+"
        r"that\s+the\s+acts\s+or\s+omissions)\s*[—–:]"
    )
    ordinary, legal = _list_wording(criteria, join="and")
    ordinary.match(
        r"are\s+wrong\s+by\s+the\s+ordinary\s+standards\s+of\s+reasonable\s+and\s+honest\s+persons"
    )
    legal.match(r"are\s+wrong\s+as\s+contrary\s+to\s+law")
    ordinary_route = graph.rule(
        graph.group(
            "all",
            graph.atom(opening["condition"]),
            graph.group(
                "any",
                graph.atom(opening["degree"], impairment["capacity"], nature),
                graph.atom(opening["degree"], other["control"]),
            ),
        ),
        graph.effect("state", opening["effect"]),
        cue=opening["cue"],
    )
    wrongness_route = graph.rule(
        graph.group(
            "all",
            graph.atom(opening["condition"]),
            graph.atom(opening["degree"], impairment["capacity"], wrongness),
        ),
        graph.effect("state", opening["effect"]),
        cue=opening["cue"],
    )
    requirements = graph.group(
        "all", graph.atom(details["condition"]), graph.atom(ordinary), graph.atom(legal)
    )
    return [
        ordinary_route,
        graph.exception(
            wrongness_route,
            details["scope"],
            graph.negate(details["scope"], requirements),
        ),
    ]


def _classification_exception(
    graph: _Graph,
    passage: _Passage,
    finding: str,
    section: str | None,
    routes: dict[str, Test],
) -> tuple[list[Test], list[Test]]:
    body, explanations = _explanation_blocks(passage)
    definitions, notes = _exception_definitions(graph, explanations, section, routes)
    if match := re.search(
        r"^[^\S\r\n]*The\s+above\s+exception\s+is\s+subject\s+to\b",
        body.text,
        re.I | re.M,
    ):
        core, provisos = body.slice(0, match.start()), body.slice(match.start())
    else:
        core, provisos = body, None
    if _EXCEPTION_ONLY_IF.search(core.text):
        if definitions or notes or provisos:
            raise _Unmatched
        return _impairment_exception(graph, core, finding), []
    lead = core.match(
        rf"(?P<effect>{finding})\s+(?P<cue>if|when)\s+(?P<guard>[^.\r\n]+)\."
    )
    guard = _classification_exception_guard(graph, lead["guard"], definitions)
    if provisos:
        words, tests = _exception_provisos(graph, provisos)
        guard = graph.group("all", guard, tests)
    rule = graph.rule(
        guard, graph.effect("state", lead["effect"]), wording=core, cue=lead["cue"]
    )
    if provisos:
        rule = graph.subject_to(
            rule, words["subject"], words["target"], restriction=tests
        )
    roots = [
        *definitions.values(),
        *(
            graph.mention(graph.effect("state", wording), wording, target=rule)
            for wording in notes
        ),
    ]
    return [rule], roots


def _classification_with_numbered_exceptions(
    graph: _Graph, passage: _Passage, section: str | None
) -> list[Test]:
    lead, blocks = _numbered_exception_blocks(passage)
    header, items, _ = _lettered_list(lead)
    opening = header.match(
        r"(?P<except>Except\s+in\s+the\s+cases\s+hereinafter\s+excepted)\s+"
        r"(?P<effect>(?P<base>[^.;!?\r\n]+?)\s+is\s+(?P<classification>[^.;!?\r\n]+?))\s*[—–:]"
    )
    alternate = _list_wording(items, join="or")
    routes = {
        chr(ord("a") + index): _classified_harm_guard(graph, item)
        for index, item in enumerate(alternate)
    }
    premise = graph.mention(graph.atom(opening["base"]), opening["base"])
    rule = graph.rule(
        graph.group("all", premise, graph.group("any", *routes.values())),
        graph.effect("state", opening["effect"]),
    )
    finding = (
        r"\s+".join(map(re.escape, opening["base"].text.split())) + r"\s+is\s+not\s+"
    )
    finding += r"\s+".join(map(re.escape, opening["classification"].text.split()))
    roots = []
    conditions = []
    unresolved = False
    for label, block in blocks:
        # A different finding under the same heading could qualify an unrelated rule.
        if not re.match(rf"{finding}\s+(?:if|when)\b", block.text, re.I):
            raise _Unmatched
        checkpoint = len(graph.draft.nodes), len(graph.draft.links)
        try:
            rules, notes = _classification_exception(
                graph, block, finding, section, routes
            )
        except _Unmatched:
            n, links = checkpoint
            del graph.draft.nodes[n:]
            del graph.draft.links[links:]
            start = label.start - passage.start
            preceding = passage.text[:start].rstrip()
            heading = preceding.rsplit("\n", 1)[-1]
            if exception_subheading(
                heading.strip(), passage.text[start:].splitlines()[0]
            ):
                start = len(preceding) - len(heading)
            anchored_block = passage.slice(
                start, block.start - passage.start + len(block.text)
            )
            roots.append(
                graph.ambiguity(
                    anchored_block,
                    "This numbered exception may displace the classification. Its conditions are unresolved.",
                )
            )
            unresolved = True
            continue
        roots.extend((*rules, *notes))
        condition = graph.atom(label)
        for exception in rules:
            graph.mention(condition, label, target=exception)
        conditions.append(condition)
    if unresolved:
        cue = opening["except"]
        conditions.append(graph.mention(graph.atom(cue), cue, unresolved=True))
    exclusions = (
        graph.group("any", *conditions) if len(conditions) > 1 else conditions[0]
    )
    return [graph.exception(rule, opening["except"], exclusions), *roots]


def _death_by_sustained_abuse(graph: _Graph, sections: _Sections) -> list[Test]:
    main, glossary = _require_sections(sections, "1", "2")
    lead, items, _ = _list_parts(main, ("a", "b"))
    wording = lead.match(
        r"(?P<actor>A\s+(?P<role>relevant\s+person))\s+(?P<death>who\s+causes\s+the\s+death\s+of\s+any)\s+"
        r"(?P<child>child),\s*(?P<domestic>domestic\s+worker)\s+or\s+(?P<vulnerable>vulnerable\s+person)\s+"
        r"(?P<cause>by\s+(?P<abuse>sustained\s+abuse))\s+shall\s+be\s+punished\s+with\s*[—–:]"
    )
    definitions, victims, roles, abuse = _sustained_abuse_definitions(graph, glossary)
    life, term = _list_wording(items, join="or")
    penalty = main.slice(
        life.start - main.start, term.start + len(term.text) - main.start
    )
    routes = [
        graph.group(
            "all",
            graph.mention(
                graph.atom(wording["actor"]), wording["role"], target=roles[category]
            ),
            graph.mention(
                graph.atom(wording["death"], wording[category]),
                wording[category],
                target=definition,
            ),
        )
        for category, definition in victims.items()
    ]
    requirement = graph.rule(
        graph.group(
            "all",
            graph.group("any", *routes),
            graph.mention(graph.atom(wording["cause"]), wording["abuse"], target=abuse),
        ),
        _alternative_prison_terms(graph, penalty, life, term),
        wording=main,
    )
    return [requirement, *definitions]


_DEATH_OR_LIFE_WITH_ADDITIONAL = (
    r"shall\s+be\s+punished\s+with\s+(?P<choices>(?P<death>death)\s+or\s+"
    r"(?:with\s+)?(?P<life>imprisonment\s+for\s+life)),?\s+and\s+"
    r"(?:(?P<prior_modal>shall),\s*)?"
    rf"(?P<condition>if\s+{_COMPARATIVE_PRONOUN}\s+is\s+not\s+"
    r"(?:punished\s+with|sentenced\s+to)\s+(?P<excluded>death)),\s*"
    r"(?:(?P<later_modal>shall)\s+)?"
    r"(?P<additional>also\s+be\s+(?:(?P<liability>liable\s+to)|punished\s+with)\s+"
    r"caning(?:\s+with\s+not\s+less\s+than\s+[1-9]\d{0,2}\s+strokes?)?)\."
)


def _death_or_life_with_additional(
    graph: _Graph, wording: _Capture, condition: Callable[[], Test], scope: _Passage
) -> list[Test]:
    modals = [
        wording[name] for name in ("prior_modal", "later_modal") if wording.match[name]
    ]
    if len(modals) != 1:
        raise _Unmatched
    death = graph.effect("require", wording["death"])
    sentence = graph.sanction_group(
        "one_of", wording["choices"], death, graph.effect("require", wording["life"])
    )
    without_death = graph.mention(
        graph.atom(wording["condition"]), wording["excluded"], target=death
    )
    mode: Literal["state", "require"] = (
        "state" if wording.match["liability"] else "require"
    )
    return [
        graph.rule(condition(), sentence, wording=scope),
        graph.rule(
            graph.group("all", condition(), without_death),
            graph.effect(mode, modals[0], wording["additional"]),
        ),
    ]


_OFFENCE_BY_CITED_PARAGRAPH = (
    r"(?P<offence>Whoever\s+commits\s+(?P<name>[^;,.:!?\r\n]+?))\s+"
    r"(?P<relation>within\s+the\s+meaning\s+of)\s+"
    rf"(?P<section>section\s+(?P<number>{_SECTION_NUMBER}))(?P<first>\([a-z]\))"
)


def _offence_penalty_by_cited_paragraph(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    mandatory, alternative = _require_sections(sections, "1", "2")
    first = mandatory.match(
        _OFFENCE_BY_CITED_PARAGRAPH
        + r"\s+(?P<sentence>shall\s+be\s+punished\s+with\s+death)\."
    )
    other = alternative.match(
        _OFFENCE_BY_CITED_PARAGRAPH
        + r"(?P<rest>(?:,\s*\([a-z]\))*(?:,\s*|\s+)or\s+\([a-z]\))\s+"
        + _DEATH_OR_LIFE_WITH_ADDITIONAL
    )
    if (
        first["number"].text.casefold() != other["number"].text.casefold()
        or first["name"].text.casefold().split()
        != other["name"].text.casefold().split()
    ):
        raise _Unmatched
    rest = other["rest"]
    alternatives = [
        other["first"],
        *(
            rest.slice(mark.start(), mark.end())
            for mark in re.finditer(r"\([a-z]\)", rest.text, re.I)
        ),
    ]
    all_labels = [
        first["first"].text.casefold(),
        *(part.text.casefold() for part in alternatives),
    ]
    if len(all_labels) != len(set(all_labels)):
        raise _Unmatched

    def offence(wording: _Capture, paragraph: _Passage) -> Test:
        return graph.mention(
            graph.atom(
                wording["offence"], wording["relation"], wording["section"], paragraph
            ),
            wording["section"],
            paragraph,
        )

    return [
        graph.rule(
            offence(first, first["first"]),
            graph.effect("require", first["sentence"]),
            wording=mandatory,
        ),
        *_death_or_life_with_additional(
            graph,
            other,
            lambda: graph.group(
                "any", *(offence(other, part) for part in alternatives)
            ),
            alternative,
        ),
    ]


def _joint_offence_death_or_life(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<actors>If\s+any\s+one\s+of\s+[1-9]\d{0,2}\s+or\s+more\s+persons\s+who\s+are\s+"
        r"conjointly\s+committing\s+(?P<joint>[^,.!?;\r\n]+)),\s*"
        r"(?P<acts>commits\s+(?P<offence>[^,.!?;\r\n]+?)\s+in\s+so\s+committing\s+"
        r"(?P<same>[^,.!?;\r\n]+)),\s*"
        r"(?P<liable>every\s+one\s+of\s+those\s+persons)\s+"
        + _DEATH_OR_LIFE_WITH_ADDITIONAL
    )
    if (
        re.sub(r"[-‐‑]", "-", wording["joint"].text.casefold()).split()
        != re.sub(r"[-‐‑]", "-", wording["same"].text.casefold()).split()
    ):
        raise _Unmatched

    def condition() -> Test:
        return graph.group(
            "all",
            graph.mention(graph.atom(wording["actors"]), wording["joint"]),
            graph.mention(graph.atom(wording["acts"]), wording["offence"]),
            graph.atom(wording["liable"]),
        )

    return _death_or_life_with_additional(graph, wording, condition, passage)


def _attempted_murder_with_life_sentence(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    operative, already_sentenced = _require_sections(sections, "1", "2")
    head, choices, _ = _list_parts(operative, ("a", "b"))
    wording = head.match(_ATTEMPTED_HOMICIDE + r"\s*[—–:]")
    if wording["offence"].text.casefold() != "murder":
        raise _Unmatched
    life, term = _list_wording(choices, join="or")
    span = operative.slice(
        life.start - operative.start, term.start + len(term.text) - operative.start
    )
    rules = _attempted_homicide_rules(
        graph, wording, _alternative_prison_terms(graph, span, life, term)
    )
    raised = already_sentenced.match(
        r"(?P<actor>When\s+any\s+person\s+offending\s+under\s+(?P<scope>this\s+section))\s+"
        r"(?P<life>is\s+under\s+sentence\s+of\s+imprisonment\s+for\s+life),\s*"
        rf"{_COMPARATIVE_PRONOUN}\s+(?P<modal>may),\s*(?P<hurt>if\s+hurt\s+is\s+caused),\s*"
        r"(?P<death>be\s+punished\s+with\s+death)\."
    )
    rules.insert(
        2,
        graph.rule(
            graph.group(
                "all",
                graph.mention(
                    graph.atom(raised["actor"]), raised["scope"], target=rules[0]
                ),
                graph.atom(raised["life"]),
                graph.atom(raised["hurt"]),
            ),
            graph.effect("permit", raised["modal"], raised["death"]),
            wording=already_sentenced,
        ),
    )
    return rules


def _unlawful_household_act(graph: _Graph, passage: _Passage, actor: str) -> Test:
    preamble, eligible, _ = _list_parts(
        passage, ("i", "ii", "iii", "iv", "v"), marker=_ROMAN
    )
    terms = preamble.match(
        r'(?P<scope>an\s+(?P<term>[“"]unlawful[”"])\s+act),\s*(?P<except>other\s+than)\s+'
        rf"(?P<own>an\s+act\s+by\s+{actor}),\s*is\s+(?P<ordinary>one\s+that\s+constitutes\s+an\s+offence)"
        r"\s+or\s+(?P<deemed>would\s+constitute\s+an\s+offence\s+but\s+for\s+being\s+the\s+act\s+of)\s*[—–:]"
    )
    return _unlawful_act_from_alternatives(graph, terms, eligible, final=";")


def _unlawful_act_from_alternatives(
    graph: _Graph, terms: _Capture, eligible: tuple[_Passage, ...], *, final: str
) -> Test:
    below, maturity, unsound, intoxication, mistake = _list_wording(
        eligible, join="or", final=final
    )
    youth = below.match(
        rf"a\s+person\s+below\s+the\s+age\s+specified\s+in\s+(?P<age>section\s+{_SECTION_NUMBER})"
    )
    immaturity = maturity.match(
        rf"a\s+person\s+of\s+the\s+age\s+specified\s+in\s+(?P<age>section\s+{_SECTION_NUMBER})\s+"
        r"who\s+had\s+not\s+attained\s+sufficient\s+maturity\s+of\s+understanding\s+to\s+judge\s+of\s+"
        r"the\s+nature\s+and\s+consequence\s+of\s+the\s+act"
    )
    variations = [
        graph.mention(graph.atom(terms["deemed"], below), youth["age"]),
        graph.mention(graph.atom(terms["deemed"], maturity), immaturity["age"]),
    ]
    for part, basis in (
        (unsound, r"unsoundness\s+of\s+mind"),
        (intoxication, "intoxication"),
        (mistake, r"mistake\s+of\s+fact"),
    ):
        wording = part.match(
            rf"a\s+person\s+entitled\s+to\s+rely\s+on\s+(?P<basis>a\s+defence\s+of\s+{basis})"
        )
        variations.append(
            graph.mention(graph.atom(terms["deemed"], part), wording["basis"])
        )
    definition = graph.rule(
        graph.group(
            "any", graph.atom(terms["ordinary"]), graph.group("any", *variations)
        ),
        graph.definition(
            terms["scope"], terms["term"], terms["ordinary"], terms["deemed"]
        ),
    )
    return graph.exception(
        definition,
        terms["except"],
        graph.mention(graph.atom(terms["own"]), terms["own"]),
    )


def _same_household_definitions(
    graph: _Graph, glossary: _Passage, actor: str, victim: str
) -> tuple[list[Test], dict[str, Test], _Capture]:
    heading, (membership, household, unlawful, external, background), _ = _list_parts(
        glossary, ("a", "b", "c", "d", "e"), nested=True
    )
    heading.match(r"For\s+the\s+purposes\s+of\s+this\s+section\s*[—–:]")
    member = membership.match(
        r'(?P<deeming>a\s+person\s+is\s+to\s+be\s+regarded\s+as\s+a\s+[“"]member[”"]\s+of\s+a\s+particular\s+household),\s*'
        r"(?P<concession>even\s+if\s+that\s+person\s+does\s+not\s+live\s+in\s+that\s+household),\s*"
        r"(?P<condition>if\s+that\s+person\s+visits\s+it\s+so\s+often\s+and\s+for\s+such\s+periods\s+of\s+time\s+that\s+"
        r"it\s+is\s+reasonable\s+to\s+regard\s+(?:him|her|them|that\s+person)\s+as\s+a\s+member\s+of\s+the\s+particular\s+household);"
    )
    same = household.match(
        rf"(?P<when>where\s+{victim}\s+lived\s+in\s+different\s+households\s+at\s+different\s+times),\s*"
        rf'(?P<term>[“"]the\s+same\s+household\s+as\s+{victim}[”"])\s+refers\s+to\s+'
        rf"(?P<meaning>the\s+household\s+in\s+which\s+{victim}\s+was\s+living\s+"
        rf"at\s+the\s+time\s+of\s+the\s+act\s+that\s+caused\s+{victim}[’']s\s+death);"
    )
    references = external.match(
        r'(?P<domestic>[“"]domestic\s+worker[”"])\s+and\s+(?P<vulnerable>[“"]vulnerable\s+person[”"])\s+'
        r"(?P<meanings>have\s+the\s+meanings\s+given\s+by)\s+"
        rf"(?P<first>sections\s+{_PROVISION_CITATION})\s+and\s+(?P<second>{_PROVISION_CITATION}),\s*respectively;\s+and"
    )
    circumstances = background.match(
        r"(?P<term>the\s+circumstances\s+mentioned\s+in\s+(?P<reference>subsection\s+\(3\)))\s+include\s+but\s+is\s+not\s+limited\s+to\s+"
        rf"(?P<meaning>{actor}[’']s\s+past\s+or\s+present\s+experiences\s+of\s+suffering\s+[^.;!?]+?\s+as\s+a\s+result\s+of\s+"
        rf"an\s+unlawful\s+act\s+by\s+any\s+member\s+of\s+the\s+same\s+household\s+as\s+{actor})\."
    )
    deeming = graph.rule(
        graph.atom(member["condition"]), graph.effect("state", member["deeming"])
    )
    residence = graph.mention(
        graph.effect("state", member["concession"]),
        member["concession"],
        target=deeming,
    )
    definitions = {
        "member": deeming,
        "household": graph.rule(
            graph.atom(same["when"]),
            graph.definition(heading, same["term"], same["meaning"]),
        ),
        "unlawful": _unlawful_household_act(graph, unlawful, actor),
    }
    for term, citation in (("domestic", "first"), ("vulnerable", "second")):
        definitions[term] = graph.mention(
            graph.definition(
                heading, references[term], references["meanings"], references[citation]
            ),
            references[citation],
        )
    return [*definitions.values(), residence], definitions, circumstances


def _death_in_same_household(graph: _Graph, sections: _Sections) -> list[Test]:
    offence, proof, protection, punishment, glossary = _require_sections(
        sections, "1", "2", "3", "4", "5"
    )
    lead, (death, relative, risk, responsibility), _ = _list_parts(
        offence, ("a", "b", "c", "d"), nested=True
    )
    role = lead.match(
        r"(?P<actor>A\s+person\s+\((?P<letter>[A-Z])\))\s+(?P<offence>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+(?P<if>if)\s*[—–:]"
    )
    cause, relationships, _ = _list_parts(death, ("i", "ii"), marker=_ROMAN)
    child = cause.match(
        r"(?P<age>a\s+person\s+below\s+[1-9]\d{0,2}\s+years\s+of\s+age),\s*"
        r"(?P<domestic>a\s+domestic\s+worker)\s+or\s+(?P<vulnerable>a\s+vulnerable\s+person)\s+"
        r"(?P<death>\((?P<victim>[A-Z])\)\s+dies\s+as\s+a\s+result\s+of\s+(?P<unlawful>the\s+unlawful\s+act)\s+"
        r"of\s+a\s+person\s+who)\s*[—–:]"
    )
    actor, victim = role["letter"].text, child["victim"].text
    if actor == victim:
        raise _Unmatched
    peer, contact = _list_wording(relationships, join="and", final=";")
    peer.match(rf"was\s+a\s+member\s+of\s+the\s+same\s+household\s+as\s+{victim}")
    contact.match(rf"had\s+frequent\s+contact\s+with\s+{victim}")
    relation = relative.match(
        rf"(?P<relationship>{actor}\s+was\s+a\s+member\s+of\s+the\s+same\s+household\s+as\s+{victim},?\s+and\s+"
        rf"had\s+frequent\s+contact\s+with\s+{victim}\s+at\s+the\s+time\s+of\s+that\s+act);"
    )
    danger = risk.match(
        rf"(?P<risk>at\s+that\s+time\s+there\s+was\s+a\s+significant\s+risk\s+of\s+(?P<grievous>grievous\s+hurt)\s+being\s+caused\s+to\s+{victim}\s+"
        r"by\s+the\s+unlawful\s+act\s+of\s+such\s+a\s+person);\s+and"
    )
    action, omissions, _ = _list_parts(
        responsibility, ("i", "ii", "iii"), marker=_ROMAN
    )
    direct = action.match(
        rf"either\s+(?P<caused>{actor}\s+was\s+the\s+person\s+whose\s+act\s+caused\s+{victim}[’']s\s+death)\s+or\s*[—–:]"
    )
    aware, steps, foresight = _list_wording(omissions, join="and")
    knowledge = aware.match(
        rf"(?P<actor>{actor})\s+(?P<actual>was),?\s+or\s+(?P<expected>ought\s+to\s+have\s+been),?\s+"
        r"(?P<notice>aware\s+of\s+the\s+significant\s+risk\s+mentioned\s+in\s+(?P<risk>paragraph\s+\(c\)))"
    )
    measures = steps.match(
        rf"{actor}\s+failed\s+to\s+take\s+such\s+steps\s+as\s+{actor}\s+could\s+reasonably\s+have\s+been\s+expected\s+"
        rf"to\s+take\s+to\s+protect\s+{victim}\s+from\s+(?P<risk>the\s+significant\s+risk)"
    )
    foresight.match(
        rf"the\s+unlawful\s+act\s+occurred\s+in\s+circumstances\s+of\s+the\s+kind\s+that\s+{actor}\s+foresaw\s+or\s+ought\s+to\s+have\s+foreseen"
    )

    definitions, terms, background = _same_household_definitions(
        graph, glossary, actor, victim
    )
    death_caused = graph.mention(
        graph.atom(child["death"]), child["unlawful"], target=terms["unlawful"]
    )
    household_member = graph.mention(
        graph.mention(graph.atom(peer), peer, target=terms["member"]),
        peer,
        target=terms["household"],
    )
    accused_contact = graph.mention(
        graph.atom(relation["relationship"]),
        relation["relationship"],
        target=terms["household"],
    )
    risk_test = graph.mention(graph.atom(danger["risk"]), danger["grievous"])
    lack_of_steps = graph.mention(graph.atom(steps), measures["risk"], target=risk_test)
    direct_cause = graph.atom(direct["caused"])
    omission = graph.group(
        "all",
        graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(
                        knowledge["actor"], knowledge[state], knowledge["notice"]
                    ),
                    knowledge["risk"],
                    target=risk_test,
                )
                for state in ("actual", "expected")
            ),
        ),
        lack_of_steps,
        graph.atom(foresight),
    )
    finding = graph.rule(
        graph.group(
            "all",
            graph.atom(role["actor"]),
            graph.group(
                "any",
                graph.atom(child["age"]),
                *(
                    graph.mention(
                        graph.atom(child[name]), child[name], target=terms[name]
                    )
                    for name in ("domestic", "vulnerable")
                ),
            ),
            death_caused,
            household_member,
            graph.atom(contact),
            accused_contact,
            risk_test,
            graph.group("any", direct_cause, omission),
        ),
        graph.effect("state", role["offence"]),
        wording=offence,
        cue=role["if"],
    )
    wording = proof.match(
        r"The\s+prosecution\s+does\s+not\s+have\s+to\s+prove\s+whether\s+it\s+is\s+"
        r"(?P<first>the\s+first\s+alternative\s+element\s+in\s+subsection\s+\(1\)\(d\))\s+or\s+"
        r"(?P<second>the\s+second\s+alternative\s+element\s+\(sub[-‐‑]paragraphs\s+\(i\),\s*\(ii\)\s+and\s+\(iii\)\s+of\s+"
        r"subsection\s+\(1\)\(d\)\))\s+that\s+applies\."
    )
    burden = graph.mention(
        graph.mention(
            graph.effect("state", proof), wording["first"], target=direct_cause
        ),
        wording["second"],
        target=omission,
    )
    relief = protection.match(
        rf"(?P<negation>{actor}\s+is\s+not\s+guilty\s+of\s+an\s+offence\s+under\s+this\s+section)\s+"
        rf"(?P<condition>if\s+{actor}\s+could\s+not\s+have\s+been\s+expected\s+in\s+{actor}[’']s\s+circumstances"
        r"\s+to\s+take\s+any\s+such\s+step\s+as\s+is\s+mentioned\s+in\s+(?P<step>subsection\s+\(1\)\(d\)\(ii\)))\."
    )
    defence = graph.mention(
        graph.atom(relief["condition"]), relief["step"], target=lack_of_steps
    )
    qualified = graph.exception(finding, relief["negation"], defence)
    details = graph.mention(
        graph.definition(
            glossary, background["term"], background["meaning"], mode="includes"
        ),
        background["reference"],
        target=defence,
    )
    intro, options, _ = _list_parts(punishment, ("a", "b"))
    guilt = intro.match(
        r"(?P<guilty>Any\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<scope>this\s+section))\s+"
        r"shall\s+be\s+punished\s+with\s*[—–:]"
    )
    life, term = _list_wording(options, join="or")
    sanction = punishment.slice(
        life.start - punishment.start, term.start + len(term.text) - punishment.start
    )
    consequences = graph.rule(
        graph.mention(graph.atom(guilt["guilty"]), guilt["scope"], target=qualified),
        _alternative_prison_terms(graph, sanction, life, term),
        wording=punishment,
    )
    return [qualified, burden, consequences, *definitions, details]


def _forms_of_abetment(graph: _Graph, sections: _Sections) -> list[Test]:
    definition, continued = _require_sections(sections, "1", "2")
    lead, (instigation, conspiracy, aid), _ = _list_parts(definition, ("a", "b", "c"))
    head = lead.match(
        r"(?P<effect>A\s+person\s+abets\s+the\s+doing\s+of\s+a\s+thing)\s+who\s*[—–:]"
    )
    urging, agreement, assistance = _list_wording(
        (instigation, conspiracy, aid), join="or"
    )
    urging.match(r"instigates\s+any\s+person\s+to\s+do\s+that\s+thing")
    concert = agreement.match(
        r"(?P<agreement>engages\s+with\s+one\s+or\s+more\s+other\s+person\s+or\s+persons\s+in\s+"
        r"any\s+conspiracy\s+for\s+the\s+doing\s+of\s+that\s+thing),\s*"
        r"(?P<execution>if\s+an\s+act\s+or\s+illegal\s+omission\s+takes\s+place\s+in\s+pursuance\s+of\s+that\s+conspiracy),\s*"
        r"and\s+(?P<purpose>in\s+order\s+to\s+the\s+doing\s+of\s+that\s+thing)"
    )
    assistance.match(
        r"intentionally\s+aids,\s*by\s+any\s+act\s+or\s+illegal\s+omission,\s*the\s+doing\s+of\s+that\s+thing"
    )
    occurrence, notes = _numbered_explanations(continued)
    if len(notes) != 2:
        raise _Unmatched
    possibility = occurrence.match(
        r"(?P<rule>A\s+person\s+may\s+abet\s+the\s+doing\s+of\s+a\s+thing)\s+despite\s+"
        r"the\s+existence\s+of\s+facts\s+of\s+which\s+(?:he|she|the\s+person)\s+is\s+unaware\s+"
        r"which\s+make\s+the\s+doing\s+of\s+the\s+thing\s+impossible\."
    )
    falsehood = (
        notes[0]
        .slice(0)
        .match(
            r"Explanation\s+1\.[—–]\s*A\s+person\s+who,\s*(?P<statement>by\s+intentional\s+misrepresentation),?\s+or\s+"
            r"(?P<concealment>by\s+intentional\s+concealment\s+of\s+a\s+material\s+fact\s+"
            r"(?P<duty>which\s+(?:he|she|the\s+person)\s+is\s+bound\s+to\s+disclose)),\s*"
            r"(?P<result>voluntarily\s+causes\s+or\s+procures,?\s+or\s+attempts\s+to\s+cause\s+or\s+procure,\s*"
            r"a\s+thing\s+to\s+be\s+done),\s*(?P<effect>is\s+said\s+to\s+(?P<instigate>instigate\s+the\s+doing\s+of\s+that\s+thing))\."
        )
    )
    facilitation = (
        notes[1]
        .slice(0)
        .match(
            r"Explanation\s+2\.[—–]\s*Whoever,\s*(?P<timing>either\s+prior\s+to\s+or\s+at\s+the\s+time\s+of\s+"
            r"the\s+commission\s+of\s+an\s+act),\s*(?P<purpose>does\s+anything\s+in\s+order\s+to\s+facilitate\s+"
            r"the\s+commission\s+of\s+that\s+act),\s*and\s+(?P<effected>thereby\s+facilitates\s+the\s+commission\s+thereof),\s*"
            r"(?P<effect>is\s+said\s+to\s+(?P<aid>aid\s+the\s+doing\s+of\s+that\s+act))\."
        )
    )
    instigate, aiding = graph.atom(urging), graph.atom(assistance)
    rule = graph.rule(
        graph.group(
            "any",
            instigate,
            graph.group(
                "all",
                *(
                    graph.atom(concert[part])
                    for part in ("agreement", "execution", "purpose")
                ),
            ),
            aiding,
        ),
        graph.effect("state", head["effect"]),
        wording=definition,
    )
    return [
        rule,
        graph.mention(
            graph.effect("state", occurrence), possibility["rule"], target=rule
        ),
        graph.rule(
            graph.group(
                "all",
                graph.group(
                    "any",
                    graph.atom(falsehood["statement"]),
                    graph.mention(
                        graph.atom(falsehood["concealment"]), falsehood["duty"]
                    ),
                ),
                graph.atom(falsehood["result"]),
            ),
            graph.mention(
                graph.effect("state", falsehood["effect"]),
                falsehood["instigate"],
                target=instigate,
                target_excerpt=urging,
            ),
        ),
        graph.rule(
            graph.group(
                "all",
                *(
                    graph.atom(facilitation[part])
                    for part in ("timing", "purpose", "effected")
                ),
            ),
            graph.mention(
                graph.effect("state", facilitation["effect"]),
                facilitation["aid"],
                target=aiding,
                target_excerpt=assistance,
            ),
        ),
    ]


def _criminal_conspiracy(graph: _Graph, sections: _Sections) -> list[Test]:
    base, impossible, other_party, abroad, domestic = _require_sections(
        sections, "1", "2", "3", "4", "5"
    )
    core = base.match(
        r"(?P<agreement>When\s+a\s+person\s+agrees\s+with\s+another\s+person)\s+"
        r"(?P<commit>to\s+commit\s+an\s+offence)\s+or\s+"
        r"(?P<cause>cause\s+an\s+offence\s+to\s+be\s+committed),\s*"
        r"(?P<effect>such\s+an\s+agreement\s+is\s+designated\s+a\s+(?P<term>criminal\s+conspiracy))\."
    )
    party = (
        r"A\s+person\s+may\s+be\s+a\s+party\s+to\s+a\s+(?P<term>criminal\s+conspiracy)"
    )
    possibility = impossible.match(
        rf"{party}\s+despite\s+the\s+existence\s+of\s+facts\s+of\s+which\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+(?:is|are)\s+unaware\s+"
        r"which\s+make\s+the\s+commission\s+of\s+the\s+offence\s+impossible\."
    )
    intention = other_party.match(
        rf"{party}\s+even\s+though\s+any\s+other\s+person\s+who\s+agrees\s+to\s+"
        r"commit\s+the\s+offence\s+that\s+is\s+the\s+subject\s+of\s+the\s+conspiracy\s+or\s+to\s+cause\s+"
        r"that\s+offence\s+to\s+be\s+committed\s+does\s+not\s+intend\s+to\s+carry\s+out\s+that\s+agreement\."
    )
    foreign = abroad.match(
        rf"(?P<effect>{party}\s+in\s+(?P<territory>{_TERRITORY}))\s+"
        r"(?P<object>to\s+commit\s+an\s+offence\s+outside\s+(?P=territory)),?\s+"
        r"(?P<comparison>which\s+(?P<qualifies>would\s+constitute\s+an\s+offence)"
        r"\s+if\s+committed\s+in\s+(?P=territory))\."
    )
    marker = _EXPLANATION_SUFFIX.search(domestic.text)
    if marker is None:
        raise _Unmatched
    local = domestic.slice(0, marker.start())
    domestic_object = local.match(
        rf"(?P<participation>{party})\s+to\s+commit\s+an\s+offence\s+in\s+(?P<territory>{_TERRITORY})\s+"
        r"even\s+though\s+(?:all\s+or\s+any|any\s+or\s+all)\s+of\s+the\s+acts\s+constituting\s+"
        r"the\s+criminal\s+conspiracy\s+were\s+done\s+outside\s+(?P=territory)\."
    )
    explanation = domestic.slice(marker.start()).match(
        rf"{_EXPLANATION_LABEL}It\s+is\s+immaterial\s+whether\s+the\s+offence\s+is\s+the\s+ultimate\s+"
        r"object\s+of\s+(?P<agreement>such\s+agreement),?\s+or\s+is\s+merely\s+incidental\s+to\s+that\s+object\."
    )
    definition = graph.rule(
        graph.group(
            "any",
            *(graph.atom(core["agreement"], core[way]) for way in ("commit", "cause")),
        ),
        graph.effect("state", core["effect"]),
        wording=base,
    )

    def clarification(passage: _Passage, phrase: _Passage) -> Test:
        return graph.mention(
            graph.effect("state", passage),
            phrase,
            target=definition,
            target_excerpt=core["effect"],
        )

    return [
        definition,
        clarification(impossible, possibility["term"]),
        clarification(other_party, intention["term"]),
        graph.rule(
            graph.group(
                "all",
                graph.atom(foreign["object"]),
                graph.mention(graph.atom(foreign["comparison"]), foreign["qualifies"]),
            ),
            clarification(foreign["effect"], foreign["term"]),
            wording=abroad,
        ),
        clarification(local, domestic_object["participation"]),
        clarification(explanation.passage, explanation["agreement"]),
    ]


_WRITTEN_OFFENCE_LAW = (
    r"(?P<punishable>punishable)\s+by\s+(?P<code>this\s+(?:Code|Act))\s+or\s+by\s+"
    r"(?P<written>any\s+other\s+written\s+law)"
)


def _substantial_step_example(graph: _Graph, passage: _Passage, attempt: Test) -> Test:
    materials = (
        r"(?P<act>possession\s+of\s+materials\s+to\s+be\s+employed\s+in\s+the\s+commission\s+of\s+the\s+offence),\s*"
        r"(?P<design>that\s+are\s+specially\s+designed\s+for\s+such\s+unlawful\s+use)\s+or\s+"
        r"(?P<purpose>that\s+can\s+serve\s+no\s+lawful\s+purpose\s+of\s+the\s+person\s+in\s+such\s+possession\s+"
        r"under\s+the\s+circumstances)"
    )
    if match := re.fullmatch(materials, passage.text, re.I):
        words = _Capture(passage, match)
        return graph.group(
            "all",
            graph.atom(words["act"]),
            graph.group(
                "any", graph.atom(words["design"]), graph.atom(words["purpose"])
            ),
        )
    near_location = (
        r"(?P<act>possession,\s*collection\s+or\s+fabrication\s+of\s+materials\s+to\s+be\s+employed\s+in\s+the\s+commission\s+of\s+the\s+offence),\s*"
        r"(?P<location>at\s+or\s+near\s+the\s+place\s+contemplated\s+for\s+its\s+commission),\s*"
        r"(?P<test>if\s+such\s+possession,\s*collection\s+or\s+fabrication\s+serves\s+no\s+lawful\s+purpose\s+of\s+"
        r"the\s+person\s+mentioned\s+in\s+(?P<reference>subsection\s+\(1\))\s+under\s+the\s+circumstances)"
    )
    if match := re.fullmatch(near_location, passage.text, re.I):
        words = _Capture(passage, match)
        return graph.group(
            "all",
            graph.atom(words["act"]),
            graph.atom(words["location"]),
            graph.mention(
                graph.atom(words["test"]), words["reference"], target=attempt
            ),
        )
    return _external_mentions(graph, graph.atom(passage), passage)


def _attempt_definition(graph: _Graph, sections: _Sections) -> list[Test]:
    base, step, impossibility = _require_sections(sections, "1", "2", "3")
    wording = base.match(
        r"(?P<effect>A\s+person\s+attempts\s+to\s+commit\s+an\s+offence)\s+"
        + _WRITTEN_OFFENCE_LAW
        + r"\s+who,?\s*(?P<intention>with\s+the\s+intention\s+of\s+committing\s+that\s+offence),?\s*"
        r"(?P<conduct>takes\s+a\s+(?P<term>substantial\s+step)\s+towards\s+the\s+commission\s+of\s+that\s+offence)\."
    )
    head, items, _ = _lettered_list(step)
    explanation = head.match(
        r"For\s+the\s+purposes\s+of\s+(?P<scope>subsection\s+\(1\)),\s*"
        r"(?P<finding>an\s+act\s+is\s+a\s+substantial\s+step\s+towards\s+the\s+commission\s+of\s+an\s+offence)\s+"
        r"(?P<test>if\s+it\s+is\s+strongly\s+corroborative\s+of\s+an\s+intention\s+to\s+commit\s+the\s+offence)\s+and\s+"
        r"(?P<examples>the\s+following\s+are\s+examples\s+of\s+acts\s+which\s+in\s+the\s+circumstances\s+of\s+each\s+case\s+may\s+"
        r"constitute\s+(?P<term>taking\s+a\s+substantial\s+step))\s*[—–:]"
    )
    result = impossibility.match(
        rf"(?P<effect>A\s+person\s+may\s+(?P<attempt>attempt)\s+the\s+doing\s+of\s+a\s+thing)\s+"
        rf"(?P<facts>despite\s+the\s+existence\s+of\s+facts\s+of\s+which\s+{_COMPARATIVE_PRONOUN}\s+(?:is|are)\s+"
        r"unaware\s+which\s+make\s+the\s+doing\s+of\s+the\s+thing\s+impossible)\."
    )
    step_finding = graph.effect("state", explanation["finding"])
    required = graph.rule(graph.atom(explanation["test"]), step_finding)
    authority = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(wording["punishable"], wording[name]), wording[name]
            )
            for name in ("code", "written")
        ),
    )
    conduct = graph.mention(
        graph.atom(wording["conduct"]), wording["term"], target=required
    )
    attempt = graph.rule(
        graph.group("all", authority, graph.atom(wording["intention"]), conduct),
        graph.effect("state", wording["effect"]),
        wording=base,
    )
    graph.mention(step_finding, explanation["scope"], target=attempt)
    examples = graph.rule(
        graph.group(
            "any",
            *(
                _substantial_step_example(graph, part, attempt)
                for part in _list_wording(items)
            ),
        ),
        graph.mention(
            graph.effect("state", explanation["examples"]),
            explanation["term"],
            target=required,
        ),
    )
    clarification = graph.mention(
        graph.effect("state", result["effect"], result["facts"]),
        result["attempt"],
        target=attempt,
    )
    return [attempt, required, examples, clarification]


def _residual_abetment_discretion(graph: _Graph, sections: _Sections) -> list[Test]:
    base, special, clarification = _require_sections(sections, "1", "2", "3")
    wording = _residual_abetment_sentence(base)
    reference = wording["sentence"].match(
        r"be\s+punished\s+in\s+the\s+same\s+manner\s+as\s+if\s+"
        r"(?P<basis>the\s+abettor\s+had\s+committed\s+the\s+offence)"
    )
    _, base_condition = _abetment_residual_guard(graph, wording)
    ordinary = graph.rule(
        base_condition,
        graph.mention(
            graph.effect("require", wording["modal"], wording["sentence"]),
            reference["basis"],
        ),
        wording=base,
    )
    return _minimum_sentence_discretion(
        graph, ordinary, special, clarification, "1", "2"
    )


def _minimum_sentence_discretion(
    graph: _Graph,
    ordinary: Test,
    special: _Passage,
    clarification: _Passage,
    base_label: str,
    discretion_label: str,
    *,
    subject: _Capture | None = None,
) -> list[Test]:
    preamble, (fixed, discretion), _ = _list_parts(special, ("a", "b"))
    classes = preamble.match(
        rf"(?P<override>Despite\s+(?P<base>subsection\s+\({base_label}\))),\s*"
        r"Where\s+(?P<sentence>the\s+punishment\s+prescribed\s+for\s+an\s+offence\s+mentioned\s+in\s+that\s+subsection)\s+"
        r"(?P<fixed>is\s+fixed\s+by\s+law)(?:,?\s+or\s+|,\s+)(?P<minimum>(?:is\s+)?a\s+specified\s+minimum\s+sentence\s+"
        r"or\s+a\s+mandatory\s+minimum\s+sentence\s+of\s+imprisonment\s+or\s+fine\s+or\s+caning),\s*"
        r"(?P<court>the\s+court\s+sentencing\s+the\s+person\s+who\s+(?:abetted|attempted\s+to\s+commit)\s+the\s+offence)\s*[—–:]"
    )
    freedom, cap = _list_wording((fixed, discretion), join="and")
    freedom.match(
        r"shall\s+not\s+be\s+bound\s+to\s+impose\s+(?:the|such)\s+fixed,\s*"
        r"specified(?:\s+minimum)?\s+or\s+mandatory\s+minimum\s+sentence"
    )
    permission = cap.match(
        r"may\s+sentence\s+the\s+(?:abettor|offender)\s+to\s+such\s+sentence\s+or\s+combination\s+of\s+"
        r"sentences\s+as\s+the\s+court\s+thinks\s+fit\s+but\s+not\s+exceeding\s+"
        r"(?P<maximum>the\s+maximum\s+punishment\s+prescribed\s+for\s+that\s+offence)"
    )
    limit = clarification.match(
        rf"To\s+avoid\s+doubt,\s*nothing\s+in\s+(?P<discretion>subsection\s+\({discretion_label}\)\(b\))\s+"
        r"empowers\s+a\s+court\s+to\s+impose\s+a\s+type\s+of\s+punishment\s+that\s+is\s+not\s+"
        rf"prescribed\s+for\s+an\s+offence\s+mentioned\s+in\s+(?P<offence>subsection\s+\({base_label}\))\s+"
        r"or\s+otherwise\s+provided\s+by\s+(?P<law>any\s+written\s+law)\s+for\s+that\s+offence\."
    )

    def fixed_or_minimum() -> Test:
        return graph.group(
            "any",
            *(
                graph.atom(classes["sentence"], classes[category])
                for category in ("fixed", "minimum")
            ),
        )

    def discretion_rule(effect: Test) -> Test:
        applicable = graph.mention(
            graph.atom(classes["court"]), classes["base"], target=ordinary
        )
        return graph.rule(graph.group("all", applicable, fixed_or_minimum()), effect)

    no_minimum = discretion_rule(graph.effect("state", classes["court"], freedom))
    bounded = discretion_rule(
        graph.mention(
            graph.effect("permit", classes["court"], cap), permission["maximum"]
        )
    )
    restrictions = graph.mention(
        graph.mention(
            graph.mention(
                graph.effect("state", clarification),
                limit["discretion"],
                target=bounded,
            ),
            limit["offence"],
            target=ordinary,
        ),
        limit["law"],
    )
    qualified = graph.exception(ordinary, classes["override"], fixed_or_minimum())
    if subject is not None:
        qualified = graph.subject_to(
            qualified, subject["subject"], subject["reference"], restriction=bounded
        )
    return [
        qualified,
        no_minimum,
        bounded,
        restrictions,
    ]


_ATTEMPT_WITHOUT_SPECIFIC_PUNISHMENT = (
    r"(?P<modal>shall),\s*(?P<residual>where\s+no\s+express\s+provision\s+is\s+made\s+"
    r"by\s+(?P<attempt_code>this\s+(?:Code|Act))\s+or\s+by\s+"
    r"(?P<attempt_law>such\s+other\s+written\s+law)\s+for\s+the\s+punishment\s+of\s+such\s+attempt),\s*"
)


def _attempt_penalty_guard(
    graph: _Graph, wording: _Capture, offence_class: Test
) -> Test:
    trigger = graph.mention(graph.atom(wording["trigger"]), wording["attempt"])
    source_of_offence = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(wording["punishable"], wording[name]), wording[name]
            )
            for name in ("code", "written")
        ),
    )
    residual = graph.atom(wording["residual"])
    for law in ("attempt_code", "attempt_law"):
        graph.mention(residual, wording[law])
    return graph.group("all", trigger, source_of_offence, offence_class, residual)


def _residual_attempt_penalties(graph: _Graph, sections: _Sections) -> list[Test]:
    capital, general, minimums, clarification = _require_sections(
        sections, "1", "2", "3", "4"
    )
    trigger = r"(?P<trigger>(?:A|any)\s+person\s+who\s+(?P<attempt>attempts\s+to\s+commit)\s+an\s+offence)\s+"
    special = capital.match(
        trigger
        + _WRITTEN_OFFENCE_LAW
        + r"\s+(?P<with>with)\s+(?P<death>death)\s+or\s+(?P<life>imprisonment\s+for\s+life),?\s+"
        + _ATTEMPT_WITHOUT_SPECIFIC_PUNISHMENT
        + r"be\s+punished\s+with\s+(?P<sentence>(?P<custody>imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+"
        r"to\s+[1-9]\d{0,2}\s+years?),?\s+and\s+(?P<additional>shall\s+also\s+be\s+liable\s+"
        r"to\s+(?P<fine>fine)\s+or\s+to\s+(?P<caning>caning)))\."
    )
    normal = general.match(
        r"(?P<subject>Subject\s+to\s+(?P<reference>subsection\s+\(3\))),\s*"
        + trigger
        + _WRITTEN_OFFENCE_LAW
        + r"\s+\((?P<except>other\s+than)\s+(?P<capital>an\s+offence\s+mentioned\s+in\s+(?P<first>subsection\s+\(1\)))\),?\s+"
        + _ATTEMPT_WITHOUT_SPECIFIC_PUNISHMENT
        + r"(?P<sentence>be\s+punished\s+with\s+(?P<basis>such\s+punishment\s+as\s+is\s+prescribed\s+for\s+that\s+offence))\."
    )
    offence_class = graph.group(
        "any",
        *(
            graph.atom(special["punishable"], special["with"], special[name])
            for name in ("death", "life")
        ),
    )
    sentence = graph.sanction_group(
        "all_of",
        special["sentence"],
        graph.effect("require", special["custody"]),
        graph.sanction_group(
            "one_of",
            special["additional"],
            *(graph.effect("state", special[name]) for name in ("fine", "caning")),
        ),
    )
    capped = graph.rule(
        _attempt_penalty_guard(graph, special, offence_class), sentence, wording=capital
    )
    different = graph.negate(
        normal["except"],
        graph.mention(
            graph.atom(normal["capital"]), normal["first"], target=offence_class
        ),
    )
    ordinary = graph.rule(
        _attempt_penalty_guard(graph, normal, different),
        graph.mention(
            graph.effect("require", normal["modal"], normal["sentence"]),
            normal["basis"],
        ),
        wording=general,
    )
    return [
        capped,
        *_minimum_sentence_discretion(
            graph, ordinary, minimums, clarification, "2", "3", subject=normal
        ),
    ]


_DOCUMENT_FAULT = r"(?P<dishonest>dishonestly)\s+or\s+(?P<fraudulent>fraudulently)"


def _document_fault(graph: _Graph, words: _Capture) -> Test:
    return graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[name]), words[name])
            for name in ("dishonest", "fraudulent")
        ),
    )


def _false_record_attribution(
    graph: _Graph, passage: _Passage, indent: str, signature: Test
) -> Test:
    continuation = re.search(
        r"^([ \t]*)with\s+the\s+intention\s+of\s+causing\b", passage.text, re.I | re.M
    )
    if continuation is None or continuation[1] != indent:
        raise _Unmatched
    acts = passage.slice(0, continuation.start())
    preamble, arms, deeper = _list_parts(acts, ("i", "ii", "iii", "iv"), marker=_ROMAN)
    _require_dedent(deeper, indent)
    faults = preamble.match(rf"who\s+{_DOCUMENT_FAULT}\s*[—–:]")
    paper, digital, signed, authenticator = _list_wording(arms, join="or", final=",")
    paper.match(
        r"makes,\s*signs,\s*seals\s+or\s+executes\s+a\s+document\s+or\s+part\s+of\s+a\s+document"
    )
    digital.match(
        r"makes\s+any\s+electronic\s+record\s+or\s+part\s+of\s+any\s+electronic\s+record"
    )
    signed.match(
        r"affixes\s+any\s+electronic\s+signature\s+on\s+any\s+electronic\s+record"
    )
    mark = authenticator.match(
        r"(?P<mark>makes\s+any\s+mark\s+denoting)\s+(?P<paper>the\s+execution\s+of\s+a\s+document)\s+or\s+"
        r"(?P<digital>the\s+authenticity\s+of\s+the\s+electronic\s+signature)"
    )
    operation = r"made,\s*signed,\s*sealed,\s*executed\s+or\s+affixed"
    words = passage.slice(continuation.start()).match(
        r"(?P<intended>with\s+the\s+intention\s+of\s+causing\s+it\s+to\s+be\s+believed\s+that\s+"
        r"such\s+document\s+or\s+electronic\s+record\s+or\s+part\s+of\s+a\s+document\s+or\s+electronic\s+"
        rf"record\s+or\s+electronic\s+signature\s+was\s+{operation})\s+"
        rf"(?P<authority>by\s+or\s+by\s+the\s+authority\s+of\s+a\s+person\s+by\s+whom\s+or\s+by\s+whose\s+"
        rf"authority\s+{_COMPARATIVE_PRONOUN}\s+knows\s+that\s+it\s+was\s+not\s+{operation}),?\s+or\s+"
        rf"(?P<time>at\s+a\s+time\s+at\s+which\s+{_COMPARATIVE_PRONOUN}\s+knows\s+that\s+it\s+was\s+not\s+{operation});"
    )
    alternative_acts = graph.group(
        "any",
        graph.atom(paper),
        graph.atom(digital),
        graph.mention(graph.atom(signed), signed, target=signature),
        graph.group(
            "any",
            graph.atom(mark["mark"], mark["paper"]),
            graph.mention(
                graph.atom(mark["mark"], mark["digital"]),
                mark["digital"],
                target=signature,
            ),
        ),
    )
    belief = graph.group(
        "any",
        *(graph.atom(words["intended"], words[name]) for name in ("authority", "time")),
    )
    return graph.group("all", _document_fault(graph, faults), alternative_acts, belief)


def _false_record_alteration(graph: _Graph, passage: _Passage, signature: Test) -> Test:
    words = passage.match(
        rf"who\s+(?P<authority>without\s+lawful\s+authority),\s*{_DOCUMENT_FAULT},\s*"
        r"(?P<method>by\s+cancellation\s+or\s+otherwise),\s*"
        r"(?P<alteration>alters\s+a\s+document\s+or\s+an\s+electronic\s+record\s+in\s+any\s+material\s+part\s+thereof),\s*"
        r"(?P<after>after\s+it\s+has\s+been)\s+(?P<made>made),\s*(?P<executed>executed)\s+or\s+"
        r"(?P<signed>affixed\s+with\s+an\s+electronic\s+signature),\s*"
        r"(?P<who>either\s+by\s+(?:himself|herself|themself)\s+or\s+by\s+any\s+other\s+person,\s*"
        r"whether\s+that\s+person\s+is\s+living\s+or\s+dead\s+at\s+the\s+time\s+of\s+the\s+alteration);\s*or"
    )
    after = graph.group(
        "any",
        graph.atom(words["after"], words["made"]),
        graph.atom(words["after"], words["executed"]),
        graph.mention(
            graph.atom(words["after"], words["signed"]),
            words["signed"],
            target=signature,
        ),
    )
    return graph.group(
        "all",
        graph.mention(graph.atom(words["authority"]), words["authority"]),
        _document_fault(graph, words),
        graph.atom(words["method"], words["alteration"]),
        after,
        graph.atom(words["who"]),
    )


def _false_record_by_another(graph: _Graph, passage: _Passage, signature: Test) -> Test:
    words = passage.match(
        rf"who\s+{_DOCUMENT_FAULT}\s+(?P<causes>causes\s+any\s+person)\s+"
        r"(?P<document>to\s+sign,\s*seal,\s*execute\s+or\s+alter\s+a\s+document\s+or\s+an\s+electronic\s+record)\s+or\s+"
        r"(?P<signed>to\s+affix\s+(?:his|her|their)\s+electronic\s+signature\s+on\s+an\s+electronic\s+record),\s*"
        r"(?P<knowing>knowing\s+that\s+such\s+person)\s+"
        r"(?P<cannot>by\s+reason\s+of\s+unsoundness\s+of\s+mind\s+or\s+intoxication\s+cannot),?\s+or\s+"
        r"(?P<does_not>that\s+by\s+reason\s+of\s+deception\s+practised\s+upon\s+(?:him|her|them)\s+(?:he|she|they)\s+does\s+not),\s*"
        r"(?P<contents>know\s+the\s+contents\s+of\s+the\s+document\s+or\s+electronic\s+record\s+or\s+the\s+nature\s+of\s+the\s+alteration)\."
    )
    conduct = graph.group(
        "any",
        graph.atom(words["causes"], words["document"]),
        graph.mention(
            graph.atom(words["causes"], words["signed"]),
            words["signed"],
            target=signature,
        ),
    )
    return graph.group(
        "all",
        _document_fault(graph, words),
        conduct,
        graph.group(
            "any",
            *(
                graph.atom(words["knowing"], words[name], words["contents"])
                for name in ("cannot", "does_not")
            ),
        ),
    )


def _false_document_explanations(
    graph: _Graph, passages: tuple[_Passage, ...]
) -> list[Test]:
    if len(passages) != 2:
        raise _Unmatched
    first, second = passages
    signature = first.match(
        r"A\s+(?:man|person)[’']s\s+signature\s+of\s+(?:his|her|their)\s+own\s+name\s+may\s+amount\s+to\s+(?P<forgery>forgery)\."
    )
    names = second.match(
        r"(?P<conduct>The\s+making\s+of\s+a\s+false\s+document)\s+"
        r"(?P<fictitious>in\s+the\s+name\s+of\s+a\s+fictitious\s+person),\s*"
        r"(?P<real>intending\s+it\s+to\s+be\s+believed\s+that\s+the\s+document\s+was\s+made\s+by\s+a\s+real\s+person),?\s+or\s+"
        r"(?P<dead>in\s+the\s+name\s+of\s+a\s+deceased\s+person),\s*"
        r"(?P<lifetime>intending\s+it\s+to\s+be\s+believed\s+that\s+the\s+document\s+was\s+made\s+by\s+"
        r"the\s+person\s+in\s+(?:his|her|their)\s+lifetime),?\s+"
        r"(?P<effect>may\s+amount\s+to\s+(?P<forgery>forgery))\."
    )
    return [
        graph.mention(graph.effect("state", first), signature["forgery"]),
        graph.rule(
            graph.group(
                "all",
                graph.atom(names["conduct"]),
                graph.group(
                    "any",
                    graph.group(
                        "all",
                        graph.atom(names["fictitious"]),
                        graph.atom(names["real"]),
                    ),
                    graph.group(
                        "all", graph.atom(names["dead"]), graph.atom(names["lifetime"])
                    ),
                ),
            ),
            graph.mention(graph.effect("state", names["effect"]), names["forgery"]),
            wording=second,
        ),
    ]


def _making_false_records(graph: _Graph, sections: _Sections) -> list[Test]:
    primary, rest = _require_sections(sections, "1", "2")
    preamble, (attribute, alter, induce), indent = _list_parts(
        primary, ("a", "b", "c"), nested=True
    )
    cover = preamble.match(
        r"(?P<effect>A\s+person\s+is\s+said\s+to\s+make\s+a\s+false\s+document\s+or\s+false\s+electronic\s+record)\s*[—–:]"
    )
    definitions, notes = _explanation_blocks(rest)
    imported = definitions.match(
        r'In\s+this\s+section,\s*(?P<term>[“"]electronic\s+signature[”"])\s+'
        r"has\s+the\s+same\s+meaning\s+as\s+in\s+the\s+(?P<act>[A-Z][^.,;!?\r\n]+?\s+Act\s+\d{4})\."
    )
    signature = graph.mention(
        graph.definition(definitions, imported["term"], imported["act"]),
        imported["act"],
    )
    paths = graph.group(
        "any",
        _false_record_attribution(graph, attribute, indent, signature),
        _false_record_alteration(graph, alter, signature),
        _false_record_by_another(graph, induce, signature),
    )
    main = graph.rule(paths, graph.effect("state", cover["effect"]), wording=primary)
    return [main, signature, *_false_document_explanations(graph, notes)]


_INFORMATION_OFFENCE = r"(?P<laws>any\s+offence\s+under\s+(?P<code>this\s+Code)\s+or\s+(?P<written>any\s+other\s+written\s+law))"
_USE_TO_COMMIT_OR_FACILITATE = (
    r"committing,?\s+or\s+in\s+facilitating\s+the\s+commission\s+of,?\s+"
)


def _personal_information_meaning(
    graph: _Graph, glossary: _Passage
) -> tuple[Test, Test, _Passage]:
    heading, (meaning, expansion), _ = _list_parts(glossary, ("a", "b"))
    heading.match(r"In\s+this\s+section\s*[—–:]")
    clauses = _list_wording((meaning, expansion), join="and")
    definition = clauses[0].match(
        r"(?P<term>personal\s+information)\s+is\s+(?P<subject>any\s+information,\s*whether\s+true\s+or\s+not,\s*about\s+an\s+individual\s+"
        r"of\s+a\s+type\s+that\s+is\s+commonly\s+used\s+alone\s+or\s+in\s+combination\s+with\s+other\s+information\s+"
        r"to\s+identify\s+or\s+purport\s+to\s+identify\s+an\s+individual),\s*"
        r"(?P<examples>including\s+\(but\s+not\s+limited\s+to\)\s+[^.;!?\r\n]+)"
    )
    offences = clauses[1].match(
        r"a\s+reference\s+to\s+(?P<term>an\s+offence\s+under\s+this\s+Code)\s+includes\s+"
        r"(?P<meaning>an\s+offence\s+under\s+(?P<scope>subsection\s+\(1\)))"
    )
    return (
        graph.definition(
            clauses[0],
            definition["term"],
            definition["subject"],
            definition["examples"],
        ),
        graph.definition(
            clauses[1], offences["term"], offences["meaning"], mode="includes"
        ),
        offences["scope"],
    )


def _information_purposes(
    graph: _Graph, wording: _Capture, local_code: Test, *, scope: _Passage | None = None
) -> Test:
    return graph.mention(
        graph.mention(
            graph.atom(scope or wording.passage), wording["code"], target=local_code
        ),
        wording["written"],
    )


def _personal_information_exceptions(
    graph: _Graph, retention: _Passage, sharing: _Passage, local_code: Test
) -> tuple[_Capture, Test, _Capture, Test]:
    lead, options, _ = _list_parts(retention, ("a", "b"))
    first = lead.match(
        r"(?P<exception>It\s+is\s+not\s+an\s+offence\s+under\s+subsection\s+\(1\)\(a\))\s+"
        r"(?P<if>if)\s+the\s+person\s+obtained\s+or\s+retained\s+the\s+personal\s+information\s+"
        r"(?P<negation>for\s+a\s+purpose\s+other\s+than)\s*[—–:]"
    )
    use, pass_on = _list_wording(options, join="or")
    direct = use.match(
        rf"for\s+use\s+in\s+{_USE_TO_COMMIT_OR_FACILITATE}{_INFORMATION_OFFENCE}"
    )
    facilitating = pass_on.match(
        rf"for\s+supply,\s*transmission\s+or\s+making\s+available\s+by\s+any\s+means\s+"
        rf"for\s+the\s+personal\s+information\s+to\s+be\s+used\s+in\s+{_USE_TO_COMMIT_OR_FACILITATE}{_INFORMATION_OFFENCE}"
    )
    keeping_ok = graph.negate(
        first["negation"],
        graph.group(
            "any",
            _information_purposes(graph, direct, local_code),
            _information_purposes(graph, facilitating, local_code),
        ),
    )
    lead, items, _ = _list_parts(sharing, ("a", "b"))
    second = lead.match(
        r"(?P<exception>It\s+is\s+not\s+an\s+offence\s+under\s+subsection\s+\(1\)\(b\))\s+(?P<if>if)\s*[—–:]"
    )
    purpose, awareness = _list_wording(items, join="and")
    exceptions = purpose.match(
        r"the\s+person\s+did\s+the\s+act\s+(?P<negation>for\s+a\s+purpose\s+other\s+than)\s+"
        rf"(?P<test>for\s+the\s+personal\s+information\s+to\s+be\s+used\s+in\s+"
        rf"{_USE_TO_COMMIT_OR_FACILITATE}{_INFORMATION_OFFENCE})"
    )
    knowing = awareness.match(
        r"the\s+person\s+did\s+not\s+know\s+or\s+have\s+reason\s+to\s+believe\s+that\s+the\s+personal\s+information\s+"
        r"will\s+be\s+or\s+is\s+likely\s+to\s+be\s+used\s+to\s+commit,?\s+or\s+facilitate\s+the\s+commission\s+of,?\s+"
        + _INFORMATION_OFFENCE
    )
    delivery_ok = graph.group(
        "all",
        graph.negate(
            exceptions["negation"],
            _information_purposes(
                graph, exceptions, local_code, scope=exceptions["test"]
            ),
        ),
        _information_purposes(graph, knowing, local_code),
    )
    return first, keeping_ok, second, delivery_ok


def _conviction_penalty(
    graph: _Graph, passage: _Passage, offences: tuple[Test, ...]
) -> Test:
    words = passage.match(
        r"(?P<trigger>A\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<scope>subsection\s+\(1\)))\s+"
        r"(?P<sentence_scope>shall\s+(?P<convicted>on\s+conviction)\s+be\s+(?:(?P<liability>liable\s+to)|punished\s+with)\s+"
        r"(?P<sentence>(?P<prison>imprisonment\s+for\s+a\s+term\s+(?:which\s+may\s+extend\s+to|not\s+exceeding)\s+[1-9]\d{0,2}\s+years?),?\s+"
        r"or\s+(?:with|to)\s+(?P<fine>fine(?:\s+which\s+may\s+extend\s+to\s+\$[1-9]\d{0,2}(?:,\d{3})*)?),?\s+"
        r"or\s+(?:with|to)\s+both))\."
    )
    liability = words.match["liability"] is not None
    spans = words["sentence_scope"] if liability else words["sentence"]
    mode: Literal["state", "require"] = "state" if liability else "require"
    common = graph.atom(words["trigger"])
    for rule in offences:
        graph.mention(common, words["scope"], target=rule)
    return graph.rule(
        graph.group("all", common, graph.atom(words["convicted"])),
        graph.sanction_group(
            "one_or_more",
            spans,
            graph.effect(mode, words["prison"]),
            graph.effect(mode, words["fine"]),
        ),
        wording=passage,
    )


def _personal_information_without_consent(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    conduct, keeping, disclosure, facilities, sentence, proof, glossary = (
        _require_sections(sections, "1", "2", "3", "4", "5", "6", "7")
    )
    lead, actions, _ = _list_parts(conduct, ("a", "b"))
    words = lead.match(
        r"(?P<actor>A\s+person\s+\((?P<first>[A-Z])\))\s+(?P<effect>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+"
        r"who,\s*(?P<knowing>knowing)\s+or\s+(?P<reason>having\s+reason\s+to\s+believe)\s+"
        r"(?P<condition>that\s+any\s+(?P<info>personal\s+information)\s+about\s+another\s+person\s+"
        r"\((?P<second>[A-Z])\)\s*\(being\s+an\s+individual\)\s+was\s+obtained\s+without\s+(?P<owner>[A-Z])[’']s\s+consent)\s*[—–:]"
    )
    person = words["second"].text
    if person != words["owner"].text or person == words["first"].text:
        raise _Unmatched
    possession, supply = _list_wording(actions, join="or")
    held = possession.match(
        r"(?P<obtain>obtains)\s+or\s+(?P<retain>retains)\s+(?P<information>the\s+personal\s+information)"
    )
    supplied = supply.match(
        r"(?P<supply>supplies),\s*(?P<offer>offers\s+to\s+supply),\s*(?P<transmit>transmits)\s+or\s+(?P<available>makes\s+available),\s*"
        r"(?P<means>by\s+any\s+means),\s*(?P<information>the\s+personal\s+information)"
    )
    definition, included, inclusion_scope = _personal_information_meaning(
        graph, glossary
    )
    a, a_guard, b, b_guard = _personal_information_exceptions(
        graph, keeping, disclosure, included
    )

    def fault() -> Test:
        return graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(words[part], words["condition"]),
                    words["info"],
                    target=definition,
                )
                for part in ("knowing", "reason")
            ),
        )

    def offence(
        action: Test, knowledge: Test, section: _Capture, exclusion: Test
    ) -> Test:
        finding = graph.rule(
            graph.group("all", graph.atom(words["actor"]), knowledge, action),
            graph.effect("state", words["effect"]),
        )
        condition = exclusion[0], (graph.evidence(section["if"]), *exclusion[1])
        return graph.exception(finding, section["exception"], condition)

    a_knowledge, b_knowledge = fault(), fault()
    a_rule = offence(
        graph.group(
            "any",
            *(
                graph.atom(held[part], held["information"])
                for part in ("obtain", "retain")
            ),
        ),
        a_knowledge,
        a,
        a_guard,
    )
    b_acts = {
        part: graph.atom(supplied[part], supplied["means"], supplied["information"])
        for part in ("supply", "offer", "transmit", "available")
    }
    b_rule = offence(graph.group("any", *b_acts.values()), b_knowledge, b, b_guard)
    function = facilities.match(
        r"For\s+the\s+purposes\s+of\s+(?P<reference>subsection\s+\(1\)\(b\)),\s*"
        r"a\s+person\s+does\s+not\s+(?P<transmit>transmit)\s+or\s+(?P<available>make\s+available)\s+personal\s+information\s+"
        r"merely\s+because\s+the\s+person\s+provides,?\s+or\s+operates\s+facilities\s+for\s+network\s+access,?\s+or\s+provides\s+"
        r"services\s+relating\s+to,?\s+or\s+provides\s+connections\s+for,?\s+the\s+transmission\s+or\s+routing\s+of\s+data\."
    )
    note = graph.effect("state", facilities)
    for key in ("transmit", "available"):
        graph.mention(note, function[key], target=b_acts[key])
    procedure = proof.match(
        r"For\s+the\s+purpose\s+of\s+proving\s+under\s+(?P<scope>subsection\s+\(1\))\s+that\s+a\s+person\s+"
        rf"knows\s+or\s+has\s+reason\s+to\s+believe\s+that\s+any\s+personal\s+information\s+of\s+an\s+individual\s+\({person}\)\s+"
        rf"was\s+obtained\s+without\s+{person}[’']s\s+consent,\s*it\s+is\s+not\s+necessary\s+for\s+the\s+prosecution\s+"
        r"to\s+prove\s+the\s+particulars\s+of\s+the\s+obtaining\s+of\s+the\s+personal\s+information,\s*such\s+as\s+"
        r"who\s+obtained\s+the\s+information\s+and\s+when\s+it\s+took\s+place\."
    )
    evidence = graph.effect("state", proof)
    for knowledge in (a_knowledge, b_knowledge):
        graph.mention(evidence, procedure["scope"], target=knowledge)
    for rule in (a_rule, b_rule):
        graph.mention(included, inclusion_scope, target=rule)
    return [
        a_rule,
        b_rule,
        note,
        _conviction_penalty(graph, sentence, (a_rule, b_rule)),
        evidence,
        definition,
        included,
    ]


def _cheating_inducement_penalties(graph: _Graph, sections: _Sections) -> list[Test]:
    ordinary, remote = _require_sections(sections, "1", "2")
    source = ordinary.match(
        r"(?P<cheating>Whoever\s+(?P<cheats>cheats))\s+and\s+"
        r"(?P<induces>thereby\s+dishonestly\s+induces\s+the\s+person\s+deceived)\s+"
        r"(?P<delivery>to\s+deliver\s+or\s+cause\s+the\s+delivery\s+of\s+any\s+property\s+to\s+any\s+person),?\s+or\s+"
        r"(?P<acts>to\s+make,\s*alter\s+or\s+destroy)\s+"
        r"(?P<security>the\s+whole\s+or\s+any\s+part\s+of\s+a\s+valuable\s+security),?\s+or\s+"
        r"(?P<signed>anything\s+which\s+is\s+signed\s+or\s+sealed),?\s+and\s+"
        r"(?P<convertible>which\s+is\s+capable\s+of\s+being\s+converted\s+into\s+a\s+valuable\s+security),\s*"
        r"shall\s+be\s+punished\s+with\s+(?P<all_penalties>(?P<prison>imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+"
        r"to\s+[1-9]\d{0,2}\s+years?),?\s+and\s+(?P<additional>shall\s+also\s+be\s+liable\s+to\s+"
        r"(?P<fine>fine)\s+or\s+to\s+(?P<caning>caning)\s+or\s+to\s+both))\."
    )
    extended = remote.match(
        r"(?P<cheating>Whoever\s+(?P<cheats>cheats)\s+by\s+(?P<remote>remote\s+communication))\s+and\s+"
        r"(?P<induced>thereby\s+dishonestly\s+induces\s+any\s+of\s+the\s+acts\s+mentioned\s+in\s+(?P<scope>subsection\s+\(1\)))\s+"
        r"shall\s+be\s+punished\s+with\s+(?P<all_penalties>(?P<prison>imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+"
        r"to\s+[1-9]\d{0,2}\s+years?)\s+and\s+(?P<caning>with\s+caning\s+with\s+not\s+less\s+than\s+[1-9]\d{0,2}\s+strokes?),?\s+"
        r"and\s+(?P<fine>shall\s+also\s+be\s+liable\s+to\s+fine))\."
    )
    actions = graph.group(
        "any",
        graph.atom(source["delivery"]),
        graph.mention(
            graph.atom(source["acts"], source["security"]), source["security"]
        ),
        graph.group(
            "all",
            graph.atom(source["acts"], source["signed"]),
            graph.mention(graph.atom(source["convertible"]), source["convertible"]),
        ),
    )
    usual = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(source["cheating"]), source["cheats"]),
            graph.mention(graph.atom(source["induces"]), source["induces"]),
            actions,
        ),
        graph.sanction_group(
            "all_of",
            source["all_penalties"],
            graph.effect("require", source["prison"]),
            graph.sanction_group(
                "one_or_more",
                source["additional"],
                graph.effect("state", source["fine"]),
                graph.effect("state", source["caning"]),
            ),
        ),
        wording=ordinary,
    )
    from_remote = graph.rule(
        graph.group(
            "all",
            graph.mention(
                graph.mention(graph.atom(extended["cheating"]), extended["cheats"]),
                extended["remote"],
            ),
            graph.mention(
                graph.atom(extended["induced"]), extended["scope"], target=actions
            ),
        ),
        graph.sanction_group(
            "all_of",
            extended["all_penalties"],
            graph.effect("require", extended["prison"]),
            graph.effect("require", extended["caning"]),
            graph.effect("state", extended["fine"]),
        ),
        wording=remote,
    )
    marker = re.search(r"(?m)^\(2\)[^\S\r\n]*\Z", graph.source.text[: remote.start])
    if marker is None:
        raise _Unmatched
    label = _Passage(marker.start(), "(2)")
    return [
        usual,
        from_remote,
        graph.ambiguity(
            label,
            "The remote route refers to the ordinary inducement acts. The selection does not say how the two penalties interact when both routes apply.",
        ),
    ]


def _cheating_services_penalty(graph: _Graph, sections: _Sections) -> list[Test]:
    operative, tail = _require_sections(sections, "1", "2")
    penalty, explanations = _explanation_blocks(tail)
    if len(explanations) != 1:
        raise _Unmatched
    preamble, (payment, unpaid, receipt), _ = _list_parts(
        operative, ("a", "b", "c"), nested=True
    )
    words = preamble.match(
        r"(?P<effect>A\s+person\s+shall\s+be\s+guilty\s+of\s+an\s+offence)\s+(?P<if>if)\s+"
        rf"(?P<obtained>{_COMPARATIVE_PRONOUN}\s+obtains\s+services\s+for\s+(?:himself|herself|themself)\s+or\s+another\s+person)\s+"
        r"(?P<dishonest>dishonestly)\s+or\s+(?P<fraudulent>fraudulently)\s+and\s*[—–:]"
    )
    basis = payment.match(
        r"(?P<basis>the\s+services\s+are\s+made\s+available\s+on\s+the\s+basis\s+that\s+payment)\s+"
        r"(?P<past>has\s+been),\s*(?P<being>is\s+being)\s+or\s+(?P<future>will\s+be)\s+"
        r"(?P<making>made\s+for\s+or\s+in\s+respect\s+of\s+them);"
    )
    contravention = unpaid.match(
        r"(?P<receipt>the\s+person\s+obtains\s+the\s+services)\s+"
        r"(?P<none>without\s+any\s+payment\s+having\s+been\s+made\s+for\s+or\s+in\s+respect\s+of\s+them)\s+or\s+"
        r"(?P<part>without\s+payment\s+having\s+been\s+made\s+in\s+full);\s*and"
    )
    when, (knowledge, intention), _ = _list_parts(receipt, ("i", "ii"), marker=_ROMAN)
    timing = when.match(
        r"(?P<when>when\s+the\s+person\s+obtains\s+the\s+services)\s*[—–:]"
    )
    awareness = knowledge.match(
        r"(?P<person>the\s+person\s+knows)\s+(?P<actual>that\s+they\s+are\s+being\s+made\s+available\s+on\s+the\s+basis\s+mentioned\s+in\s+"
        r"(?P<reference>paragraph\s+\(a\)))\s+or\s+(?P<possible>that\s+they\s+might\s+be);\s*and"
    )
    intent = intention.match(
        r"(?P<none>(?P<intent>the\s+person\s+intends\s+that\s+payment)\s+will\s+not\s+be\s+made)\s+"
        r"or\s+(?P<part>will\s+not\s+be\s+made\s+in\s+full)\."
    )
    clarification = explanations[0].match(
        r"The\s+(?P<services>services\s+obtained)\s+are\s+not\s+excluded\s+from\s+this\s+section\s+merely\s+because\s+"
        r"such\s+services\s+also\s+involve\s+the\s+provision\s+of\s+goods\s+or\s+other\s+things\."
    )
    availability = graph.group(
        "any",
        *(
            graph.atom(basis["basis"], basis[name], basis["making"])
            for name in ("past", "being", "future")
        ),
    )
    nonpayment = graph.group(
        "any",
        *(
            graph.atom(contravention["receipt"], contravention[name])
            for name in ("none", "part")
        ),
    )
    knowledge_test = graph.group(
        "any",
        graph.mention(
            graph.atom(awareness["person"], awareness["actual"]),
            awareness["reference"],
            target=availability,
        ),
        graph.mention(
            graph.atom(awareness["person"], awareness["possible"]),
            awareness["reference"],
            target=availability,
        ),
    )
    intention_test = graph.group(
        "any",
        graph.atom(intent["none"]),
        graph.atom(intent["intent"], intent["part"]),
    )
    actor = graph.atom(words["obtained"])
    offence = graph.rule(
        graph.group(
            "all",
            actor,
            _document_fault(graph, words),
            availability,
            nonpayment,
            graph.group(
                "all", graph.atom(timing["when"]), knowledge_test, intention_test
            ),
        ),
        graph.effect("state", words["effect"]),
        wording=operative,
        cue=words["if"],
    )
    note = graph.mention(
        graph.effect("state", clarification.passage),
        clarification["services"],
        target=actor,
    )
    return [offence, _conviction_penalty(graph, penalty, (offence,)), note]


_TRUST_ENTRUSTMENT = (
    r"(?P<entrusted>being\s+in\s+any\s+manner\s+entrusted)"
    r"(?P<capacity>\s+in\s+such\s+capacity)?\s+(?P<property>with\s+property),?\s+or\s+"
    r"(?P<dominion>with\s+any\s+dominion\s+over\s+property)"
)
_TRUST_OFFENCE_TAIL = (
    r"(?P<offence>commits\s+(?P<breach>criminal\s+breach\s+of\s+trust)\s+"
    r"in\s+respect\s+of\s+(?:that|such)\s+property),\s*"
)
_CAPPED_IMPRISONMENT_WITH_FINE = (
    r"(?P<imprisonment>shall\s+be\s+punished\s+with\s+"
    r"(?P<custody>imprisonment\s+for\s+a\s+term\s+which\s+may\s+"
    r"extend\s+to\s+[1-9]\d{0,2}\s+years?)),?\s+and\s+"
    r"(?P<additional>shall\s+also\s+be\s+liable\s+to\s+fine)\."
)


def _entrustment_guard(graph: _Graph, wording: _Capture) -> Test:
    scope = (wording["capacity"],) if wording.match["capacity"] else ()
    return graph.group(
        "any",
        *(
            graph.atom(wording["entrusted"], *scope, wording[branch])
            for branch in ("property", "dominion")
        ),
    )


def _trust_breach_requirement(graph: _Graph, words: _Capture) -> Test:
    return graph.mention(graph.atom(words["offence"]), words["breach"])


def _misappropriation_of_deceased_property(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<fault>dishonestly)\s+(?P<takes>misappropriates)\s+or\s+"
        r"(?P<converts>converts\s+to\s+(?:his|her|their)\s+own\s+use)\s+(?P<object>property),\s*"
        r"(?P<knows>knowing\s+that)\s+(?P<deceased>such\s+property\s+was\s+in\s+the\s+possession\s+of\s+a\s+deceased\s+"
        r"person\s+at\s+the\s+time\s+of\s+that\s+person[’']s\s+decease),?\s+and\s+"
        r"(?P<since>has\s+not\s+since\s+been\s+in\s+the\s+possession\s+of\s+any\s+person\s+(?P<lawful>legally\s+entitled\s+to\s+such\s+possession)),\s*"
        r"(?P<ordinary>shall\s+be\s+punished\s+with\s+imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+to\s+"
        r"(?P<lower>[1-9]\d{0,2})\s+years?),?\s+and\s+(?P<fine>shall\s+also\s+be\s+liable\s+to\s+fine);\s+"
        r"and\s+(?P<exception>if\s+the\s+offender\s+at\s+the\s+time\s+of\s+such\s+person[’']s\s+decease\s+was\s+employed\s+"
        r"by\s+(?:him|her|them)\s+as\s+a\s+clerk\s+or\s+servant),\s*(?P<raised>(?P<reference>the\s+imprisonment)\s+"
        r"may\s+extend\s+to\s+(?P<upper>[1-9]\d{0,2})\s+years?)\."
    )
    if int(words["lower"].text) >= int(words["upper"].text):
        raise _Unmatched

    def conduct() -> Test:
        action = graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(words["fault"], words[route], words["object"]),
                    words["fault"],
                )
                for route in ("takes", "converts")
            ),
        )
        knowledge = graph.group(
            "all",
            graph.atom(words["knows"], words["deceased"]),
            graph.mention(graph.atom(words["knows"], words["since"]), words["lawful"]),
        )
        return graph.group("all", action, knowledge)

    usual = graph.rule(conduct(), graph.effect("require", words["ordinary"]))
    employed = graph.atom(words["exception"])
    adjusted = graph.rule(
        graph.group("all", conduct(), graph.atom(words["exception"])),
        graph.mention(
            graph.effect("state", words["raised"]), words["reference"], target=usual
        ),
    )
    return [
        graph.exception(usual, words["exception"], employed),
        adjusted,
        graph.rule(conduct(), graph.effect("state", words["fine"])),
    ]


def _basic_breach_of_trust(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever,\s*" + _TRUST_ENTRUSTMENT + r",\s*"
        r"(?P<fault>dishonestly)\s+(?P<misappropriates>misappropriates)\s+or\s+"
        r"(?P<converts>converts\s+to\s+(?:his|her|their)\s+own\s+use)\s+(?P<object>that\s+property),?\s+or\s+"
        r"(?P<other_fault>dishonestly)\s+(?P<use>uses)\s+or\s+(?P<dispose>disposes\s+of)\s+(?P<used>that\s+property)\s+"
        r"(?P<violation>in\s+violation\s+of)\s+(?P<law>any\s+direction\s+of\s+law\s+prescribing\s+the\s+mode\s+in\s+"
        r"which\s+such\s+trust\s+is\s+to\s+be\s+discharged),?\s+or\s+of\s+"
        r"(?P<contract>any\s+legal\s+contract,\s*express\s+or\s+implied,\s*which\s+(?:he|she|they)\s+has\s+made\s+"
        r"touching\s+the\s+discharge\s+of\s+such\s+trust),?\s+"
        r"(?P<relative>or\s+intentionally\s+suffers\s+any\s+other\s+person\s+to\s+do\s+so),\s*"
        r'(?P<effect>commits\s+[“"]criminal\s+breach\s+of\s+trust[”"])\.'
    )
    using = graph.group(
        "all",
        graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(words["other_fault"], words[action], words["used"]),
                    words["other_fault"],
                )
                for action in ("use", "dispose")
            ),
        ),
        graph.group(
            "any",
            *(
                graph.mention(graph.atom(words["violation"], words[limb]), words[limb])
                for limb in ("law", "contract")
            ),
        ),
    )
    taking = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(words["fault"], words[act], words["object"]), words["fault"]
            )
            for act in ("misappropriates", "converts")
        ),
    )
    return [
        graph.rule(
            graph.group(
                "all",
                _entrustment_guard(graph, words),
                graph.group("any", taking, using),
            ),
            graph.effect("state", words["effect"]),
        ),
        graph.ambiguity(
            words["relative"],
            "The text makes intentionally allowing another person to act an alternative. It does not expressly say which earlier acts “to do so” refers to.",
        ),
    ]


def _trust_for_transport_or_storage(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever,\s*(?P<entrusted>being\s+entrusted\s+with\s+property\s+for\s+the\s+purpose\s+of)\s+"
        r"(?P<transport>transportation\s+for\s+hire)\s+or\s+"
        r"(?P<storage>storage\s+for\s+rent\s+or\s+charge),\s*"
        + _TRUST_OFFENCE_TAIL
        + _CAPPED_IMPRISONMENT_WITH_FINE
    )

    def condition() -> Test:
        return graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.atom(words["entrusted"], words[branch])
                    for branch in ("transport", "storage")
                ),
            ),
            _trust_breach_requirement(graph, words),
        )

    return _separate_sanctions(graph, words, condition)


def _trust_in_employment(graph: _Graph, sections: _Sections) -> list[Test]:
    core, explanation = _require_sections(sections, "1", "2")
    words = core.match(
        r"Whoever,\s*(?P<role>being\s+an\s+(?P<employee>employee)),\s*and\s+"
        + _TRUST_ENTRUSTMENT
        + r",\s*"
        + _TRUST_OFFENCE_TAIL
        + _CAPPED_IMPRISONMENT_WITH_FINE
    )
    if not words.match["capacity"]:
        raise _Unmatched
    heading, clauses, _ = _list_parts(explanation, ("a", "b"))
    heading.match(r"For\s+the\s+purposes\s+of\s+subsection\s+\(1\)\s*[—–:]")
    meaning, extension = _list_wording(clauses, join="and")
    first = meaning.match(
        r"an\s+(?P<term>employee)\s+includes\s+"
        r"(?P<description>a\s+person\s+who\s+is\s+engaged\s+in\s+a\s+capacity\s+with\s+the\s+same\s+fundamental\s+qualities\s+as\s+an\s+employee)"
    )
    second = extension.match(
        r"A\s+person\s+(?P<ordinary>may\s+be\s+an\s+employee)\s+or\s+engaged\s+in\s+the\s+capacity\s+mentioned\s+in\s+(?P<scope>paragraph\s+\(a\))\s+"
        r"even\s+though\s+that\s+person\s+does\s+not\s+receive\s+any\s+salary\s+or\s+other\s+remuneration\s+"
        r"arising\s+from\s+the\s+person[’']s\s+employment\s+or\s+engagement"
    )
    definition = graph.definition(
        meaning, first["term"], first["description"], mode="includes"
    )
    roles = []

    def condition() -> Test:
        role = graph.mention(
            graph.atom(words["role"]), words["employee"], target=definition
        )
        roles.append(role)
        return graph.group(
            "all",
            role,
            _entrustment_guard(graph, words),
            _trust_breach_requirement(graph, words),
        )

    punishment = _separate_sanctions(graph, words, condition)
    note = graph.mention(
        graph.effect("state", extension), second["scope"], target=definition
    )
    for role in roles:
        graph.mention(note, second["ordinary"], target=role)
    return [*punishment, definition, note]


_QUOTED_DEFINITION = re.compile(
    r'^[^\S\r\n]*(?P<term>“[^”\r\n]+”|"[^"\r\n]+")'
    r"(?=\s+(?:means|includes|has\s+the\s+meaning)\b|,\s*in\s+relation\s+to\b)",
    re.I | re.M,
)


_QUOTED_SECTION_RANGE = rf"In\s+this\s+section\s+and\s+in\s+(?P<range>sections\s+{_SECTION_NUMBER}\s+to\s+{_SECTION_NUMBER})\s*[—–:]"


def _quoted_definition_rows(
    passage: _Passage, heading: str
) -> tuple[_Capture, list[tuple[str, _Passage]]]:
    markers = list(_QUOTED_DEFINITION.finditer(passage.text))
    if not 2 <= len(markers) <= MAX_SCOPE_BLOCKS:
        raise _Unmatched
    scope = passage.slice(0, markers[0].start()).match(heading)
    ends = [*(marker.start() for marker in markers[1:]), len(passage.text)]
    rows = []
    for marker, end in zip(markers, ends, strict=True):
        term = marker["term"][1:-1].casefold()
        block = passage.slice(marker.start(), end)
        ending = "." if end == len(passage.text) else ";"
        if not block.text.endswith(ending) or len(block.text) > MAX_RULE_CHARACTERS:
            raise _Unmatched
        rows.append((term, block))
    return scope, rows


def _quoted_definition_blocks(passage: _Passage) -> dict[str, _Passage]:
    _, rows = _quoted_definition_rows(passage, r"In\s+this\s+section\s*[—–:]")
    blocks = dict(rows)
    if len(blocks) != len(rows):
        raise _Unmatched
    return blocks


def _director_definitions(graph: _Graph, passage: _Passage) -> tuple[Test, ...]:
    heading, clauses, _ = _list_parts(passage, ("a", "b"))
    label = heading.match(r'(?P<term>[“"]director[”"])\s+includes\s*[—–:]')
    officer, member = _list_wording(clauses, join="or", final=";")
    appointed = officer.match(
        r"(?P<position>any\s+person\s+occupying\s+the\s+position\s+of\s+director\s+of\s+a\s+corporation\s+"
        r"by\s+whatever\s+name\s+called),\s*and\s+includes\s+"
        r"(?P<direction>a\s+person\s+in\s+accordance\s+with\s+whose\s+directions\s+or\s+instructions\s+"
        r"the\s+directors\s+or\s+the\s+majority\s+of\s+the\s+directors\s+of\s+a\s+corporation\s+are\s+accustomed\s+to\s+act),\s*and\s+"
        r"(?P<alternates>an\s+alternate\s+or\s+substitute\s+director)"
    )
    collective = member.match(
        r"(?P<member>a\s+member\s+of\s+a\s+corporation)\s+(?P<when>in\s+the\s+case\s+where\s+the\s+affairs\s+"
        r"of\s+the\s+corporation\s+are\s+managed\s+by\s+its\s+members),\s*and\s+includes\s+"
        r"(?P<direction>a\s+person\s+in\s+accordance\s+with\s+whose\s+directions\s+or\s+instructions\s+the\s+members\s+or\s+"
        r"the\s+majority\s+of\s+the\s+members\s+of\s+such\s+corporation\s+are\s+accustomed\s+to\s+act),\s*and\s+"
        r"(?P<alternates>an\s+alternate\s+or\s+substitute\s+member)"
    )
    return (
        graph.definition(
            heading,
            label["term"],
            appointed["position"],
            appointed["direction"],
            appointed["alternates"],
            mode="includes",
        ),
        graph.rule(
            graph.atom(collective["when"]),
            graph.definition(
                heading,
                label["term"],
                collective["member"],
                collective["direction"],
                collective["alternates"],
                mode="includes",
            ),
        ),
    )


def _association_officer_definitions(
    graph: _Graph, passage: _Passage
) -> tuple[Test, ...]:
    head, alternatives, _ = _list_parts(passage, ("a", "b", "c"))
    words = head.match(
        r'(?P<term>[“"]officer[”"]),\s*(?P<scope>in\s+relation\s+to\s+an\s+unincorporated\s+association\s+'
        r"\(other\s+than\s+a\s+partnership\)),\s*means\s+"
        r"(?P<standard>the\s+president,\s*the\s+secretary\s+or\s+any\s+member\s+of\s+the\s+committee\s+of\s+"
        r"the\s+unincorporated\s+association),\s*and\s+includes\s*[—–:]"
    )
    added = _list_wording(alternatives, join="and", final=";")
    return (
        graph.rule(
            graph.atom(words["scope"]),
            graph.definition(head, words["term"], words["standard"]),
        ),
        graph.rule(
            graph.atom(words["scope"]),
            graph.definition(head, words["term"], *added, mode="includes"),
        ),
    )


def _trust_roles_definitions(
    graph: _Graph, passage: _Passage
) -> dict[str, tuple[Test, ...]]:
    blocks = _quoted_definition_blocks(passage)
    if set(blocks) != {
        "director",
        "fiduciary",
        "key executive",
        "officer",
        "partner",
        "partnership",
    }:
        raise _Unmatched
    fiduciary = blocks["fiduciary"].match(
        r'(?P<term>[“"]fiduciary[”"])\s+means\s+(?P<core>a\s+person\s+who\s+has\s+undertaken\s+to\s+act\s+for\s+or\s+'
        r"on\s+behalf\s+of\s+another\s+person\s+in\s+a\s+matter\s+in\s+circumstances\s+which\s+give\s+rise\s+to\s+"
        r"a\s+relationship\s+of\s+trust,\s*confidence\s+and\s+loyalty),\s*and\s+"
        r"(?P<examples>includes\s+but\s+is\s+not\s+limited\s+to\s+an\s+executor,\s*an\s+administrator,\s*a\s+liquidator,\s*"
        r"a\s+receiver\s+and\s+a\s+trustee\s+\(other\s+than\s+the\s+trustee\s+of\s+an\s+implied,\s*a\s+constructive\s+or\s+a\s+resulting\s+trust\));"
    )
    executive = blocks["key executive"].match(
        r'(?P<term>[“"]key\s+executive[”"])\s+means\s+(?P<core>a\s+person\s+who,\s*whether\s+or\s+not\s+an\s+employee\s+'
        r"of\s+the\s+corporation,\s*unincorporated\s+association\s+or\s+partnership,\s*and\s+whether\s+acting\s+alone\s+or\s+together\s+"
        r"with\s+any\s+other\s+person,\s*has\s+general\s+control\s+and\s+management\s+of\s+the\s+administration\s+of\s+"
        r"that\s+corporation,\s*unincorporated\s+association\s+or\s+partnership);"
    )
    partner = blocks["partner"].match(
        r'(?P<term>[“"]partner[”"])\s+includes\s+(?P<core>a\s+person\s+purporting\s+to\s+act\s+as\s+a\s+partner);'
    )
    partnership = blocks["partnership"].match(
        r'(?P<term>[“"]partnership[”"])\s+includes\s+(?P<limited>a\s+limited\s+partnership)\s+and\s+'
        r"(?P<limited_liability>a\s+limited\s+liability\s+partnership\s+within\s+the\s+meaning\s+of\s+"
        rf"(?P<act>section\s+{_PROVISION_CITATION}\s+of\s+the\s+[A-Z][^.;!?\r\n]+?\s+Act\s+\d{{4}}))\."
    )
    return {
        "director": _director_definitions(graph, blocks["director"]),
        "fiduciary": (
            graph.definition(fiduciary.passage, fiduciary["term"], fiduciary["core"]),
            graph.definition(
                fiduciary.passage,
                fiduciary["term"],
                fiduciary["examples"],
                mode="includes",
            ),
        ),
        "key executive": (
            graph.definition(executive.passage, executive["term"], executive["core"]),
        ),
        "officer": _association_officer_definitions(graph, blocks["officer"]),
        "partner": (
            graph.definition(
                partner.passage, partner["term"], partner["core"], mode="includes"
            ),
        ),
        "partnership": (
            graph.mention(
                graph.definition(
                    partnership.passage,
                    partnership["term"],
                    partnership["limited"],
                    partnership["limited_liability"],
                    mode="includes",
                ),
                partnership["act"],
            ),
        ),
    }


def _trust_role_tests(
    graph: _Graph,
    clauses: tuple[_Passage, ...],
    definitions: dict[str, tuple[Test, ...]],
) -> Test:
    public, trades, profession, director, officer, partner, executive, fiduciary = (
        clauses
    )
    positions = trades.match(
        r"(?P<capacity>in\s+the\s+way\s+of\s+(?:his|her|their)\s+trade,\s*profession\s+or\s+business\s+as)\s+"
        r"(?P<positions>a\s+banker,\s*a\s+merchant,\s*a\s+factor,\s*a\s+broker,\s*an\s+attorney\s+or\s+an\s+agent)"
    )
    listings = positions["positions"]
    jobs = [
        listings.slice(*match.span())
        for match in re.finditer(r"an?\s+[^\s,]+", listings.text, re.I)
    ]
    trade_classes = graph.group(
        "any", *(graph.atom(positions["capacity"], job) for job in jobs)
    )
    professional = profession.match(
        r"(?P<role>in\s+(?:his|her|their)\s+professional\s+capacity)\s+\((?P<except>other\s+than)\s+"
        r"(?P<excluded>by\s+way\s+of\s+a\s+trade,\s*profession\s+or\s+business\s+mentioned\s+in\s+(?P<paragraph>paragraph\s+\(b\)))\)"
    )
    independent = graph.group(
        "all",
        graph.atom(professional["role"]),
        graph.negate(
            professional["except"],
            graph.mention(
                graph.atom(professional["excluded"]),
                professional["paragraph"],
                target=trade_classes,
            ),
        ),
    )
    capacity = r"in\s+(?:his|her|their)\s+capacity\s+as\s+"
    servant = public.match(capacity + r"(?P<reference>a\s+public\s+servant)")
    roles = [
        graph.mention(graph.atom(public), servant["reference"]),
        trade_classes,
        independent,
    ]
    for clause, term, entity in (
        (director, "director", r"of\s+a\s+corporation"),
        (officer, "officer", r"of\s+an\s+unincorporated\s+association"),
        (partner, "partner", r"in\s+a\s+partnership"),
        (
            executive,
            "key executive",
            r"of\s+a\s+corporation,\s*an\s+unincorporated\s+association\s+or\s+a\s+partnership",
        ),
        (fiduciary, "fiduciary", ""),
    ):
        clause.match(capacity + rf"an?\s+{term}" + (rf"\s+{entity}" if entity else ""))
        role = graph.atom(clause)
        for target in definitions[term]:
            graph.mention(role, clause, target=target)
        if partnership := re.search(r"\bpartnership$", clause.text, re.I):
            graph.mention(
                role,
                clause.slice(*partnership.span()),
                target=definitions["partnership"][0],
            )
        roles.append(role)
    return graph.group("any", *roles)


def _trust_role_clarifications(
    graph: _Graph, passage: _Passage, definitions: dict[str, tuple[Test, ...]]
) -> list[Test]:
    heading, clauses, _ = _list_parts(passage, ("a", "b"))
    heading.match(
        r"For\s+the\s+purposes\s+of\s+this\s+section\s+and\s+to\s+avoid\s+doubt\s*[—–:]"
    )
    unpaid, agreement = _list_wording(clauses, join="and")
    words = unpaid.match(
        r"a\s+person\s+may\s+be\s+a\s+(?P<director>director\s+of\s+a\s+corporation),\s*"
        r"(?P<officer>officer\s+of\s+an\s+unincorporated\s+association),\s*(?P<partner>partner\s+in\s+a\s+partnership),\s*"
        r"(?P<executive>key\s+executive\s+of\s+a\s+corporation,\s*unincorporated\s+association\s+or\s+partnership)\s+"
        r"even\s+though\s+that\s+person\s+does\s+not\s+receive\s+any\s+salary\s+or\s+other\s+remuneration\s+"
        r"from\s+that\s+corporation,\s*unincorporated\s+association\s+or\s+partnership,\s*as\s+the\s+case\s+may\s+be"
    )
    disclaimer = agreement.match(
        r"a\s+person\s+(?P<fiduciary>may\s+be\s+a\s+fiduciary)\s+even\s+though\s+it\s+is\s+stated\s+in\s+a\s+contract\s+or\s+an\s+"
        r"agreement\s+between\s+the\s+parties\s+that\s+a\s+fiduciary\s+relationship\s+does\s+not\s+arise"
    )
    notes = graph.effect("state", unpaid)
    for label, key in (
        ("director", "director"),
        ("officer", "officer"),
        ("partner", "partner"),
        ("executive", "key executive"),
    ):
        for meaning in definitions[key]:
            graph.mention(notes, words[label], target=meaning)
    fiducial = graph.effect("state", agreement)
    for meaning in definitions["fiduciary"]:
        graph.mention(fiducial, disclaimer["fiduciary"], target=meaning)
    return [notes, fiducial]


def _trust_in_listed_roles(graph: _Graph, sections: _Sections) -> list[Test]:
    operative, terms, notes = _require_sections(sections, "1", "2", "3")
    closing = re.search(
        r"^([ \t]*)commits\s+criminal\s+breach\s+of\s+trust\b",
        operative.text,
        re.I | re.M,
    )
    if closing is None:
        raise _Unmatched
    lead, items, indent = _list_parts(
        operative.slice(0, closing.start()), tuple("abcdefgh")
    )
    _require_dedent(indent, closing[1])
    trigger = lead.match(r"Whoever,\s*" + _TRUST_ENTRUSTMENT + r"\s*[—–:]")
    tail = operative.slice(closing.start())
    sentence = tail.match(_TRUST_OFFENCE_TAIL + _CAPPED_IMPRISONMENT_WITH_FINE)
    definitions = _trust_roles_definitions(graph, terms)
    roles = _trust_role_tests(
        graph, _list_wording(items, join="or", final=","), definitions
    )
    sanctions = tail.slice(
        sentence.match.start("custody"), sentence.match.end("additional")
    )
    outcome = graph.rule(
        graph.group(
            "all",
            _entrustment_guard(graph, trigger),
            roles,
            _trust_breach_requirement(graph, sentence),
        ),
        graph.sanction_group(
            "all_of",
            sanctions,
            graph.effect("require", sentence["custody"]),
            graph.effect("state", sentence["additional"]),
        ),
        wording=operative,
    )
    guidance = _trust_role_clarifications(graph, notes, definitions)
    return [
        outcome,
        *(definition for group in definitions.values() for definition in group),
        *guidance,
    ]


def _bounded_rule_block(passage: _Passage) -> bool:
    if (
        sum(len(line) + 1 for line in passage.text.splitlines() if line.strip()) - 1
        <= MAX_RULE_CHARACTERS
    ):
        return True
    try:
        _quoted_definition_rows(
            passage,
            _QUOTED_SECTION_RANGE
            if re.match(_QUOTED_SECTION_RANGE, passage.text, re.I)
            else r"In\s+this\s+section\s*[—–:]",
        )
    except _Unmatched:
        pass
    else:
        return True
    try:
        body, notes = _explanation_blocks(passage)
        intro, limbs, _ = _lettered_list(body, nested=True)
    except _Unmatched:
        return False
    return intro.text.endswith((":", "—", "–")) and all(
        len(part.text) <= MAX_RULE_CHARACTERS for part in (intro, *limbs, *notes)
    )


def _stolen_property_classification(graph: _Graph, sections: _Sections) -> list[Test]:
    head, tail = _require_sections(sections, "1", "2")
    primary = head.match(
        r"(?P<transfer>Property\s+the\s+possession\s+whereof\s+has\s+been\s+transferred)\s+"
        r"(?P<theft>by\s+theft),?\s+or\s+(?P<extortion>by\s+extortion),?\s+or\s+(?P<robbery>by\s+robbery),?\s+and\s+"
        r"(?P<misappropriation>property\s+which\s+has\s+been\s+criminally\s+misappropriated),?\s+or\s+"
        r"(?P<shared>in\s+respect\s+of\s+which)\s+(?P<breach>criminal\s+breach\s+of\s+trust)\s+or\s+"
        r"(?P<cheating>cheating)\s+(?P<committed>has\s+been\s+committed),\s*"
        r'(?P<effect>is\s+designated\s+as\s+[“"]stolen\s+property[”"]),\s*'
        r"(?P<location>whether\s+the\s+transfer\s+has\s+been\s+made\s+or\s+the\s+misappropriation\s+or\s+"
        r"breach\s+of\s+trust\s+or\s+cheating\s+has\s+been\s+committed\s+within\s+or\s+without\s+[A-Z][^.;!?\r\n]+)\.\s*"
        r"(?P<override>But)\s+(?P<restored>if\s+such\s+property\s+subsequently\s+comes\s+into\s+the\s+possession\s+"
        r"of\s+a\s+person\s+(?P<entitled>legally\s+entitled\s+to\s+the\s+possession\s+thereof)),\s*"
        r"(?P<ceased>it\s+then\s+ceases\s+to\s+be\s+(?P<stolen>stolen\s+property))\."
    )
    expanded, notes = _explanation_blocks(tail)
    meaning = expanded.match(
        r'The\s+expression\s+(?P<term>[“"]stolen\s+property[”"])\s+includes\s+'
        r"(?P<transformed>any\s+property\s+into\s+or\s+for\s+which\s+(?P<source>stolen\s+property\s+has\s+been\s+converted\s+or\s+exchanged))\s+and\s+"
        r"(?P<gains>anything\s+acquired\s+by\s+such\s+conversion\s+or\s+exchange,\s*whether\s+immediately\s+or\s+otherwise)\."
    )
    if len(notes) != 1:
        raise _Unmatched
    proof = notes[0].match(
        r"For\s+the\s+purpose\s+of\s+proving\s+whether\s+the\s+whole\s+or\s+any\s+part\s+of\s+any\s+property\s+constitutes\s+"
        r'(?P<term>[“"]stolen\s+property[”"]),\s*it\s+is\s+not\s+necessary\s+for\s+the\s+prosecution\s+'
        r"to\s+prove\s+the\s+elements\s+or\s+particulars\s+of\s+any\s+offence\s+that\s+caused\s+or\s+contributed\s+"
        r"to\s+the\s+designation\s+of\s+the\s+property\s+as\s+stolen\s+property\."
    )
    designation = graph.rule(
        graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(primary["transfer"], primary[route]), primary[route]
                )
                for route in ("theft", "extortion", "robbery")
            ),
            graph.mention(
                graph.atom(primary["misappropriation"]), primary["misappropriation"]
            ),
            *(
                graph.mention(
                    graph.atom(primary["shared"], primary[route], primary["committed"]),
                    primary[route],
                )
                for route in ("breach", "cheating")
            ),
        ),
        graph.effect("state", primary["effect"], primary["location"]),
    )

    def returned() -> Test:
        return graph.mention(graph.atom(primary["restored"]), primary["entitled"])

    scoped = graph.exception(designation, primary["override"], returned())
    loss = graph.rule(
        returned(),
        graph.mention(
            graph.effect("state", primary["ceased"]), primary["ceased"], target=scoped
        ),
    )
    additional = graph.mention(
        graph.definition(
            expanded,
            meaning["term"],
            meaning["transformed"],
            meaning["gains"],
            mode="includes",
        ),
        meaning["source"],
        target=scoped,
    )
    note = graph.effect("state", proof.passage)
    for target in (scoped, additional):
        graph.mention(note, proof["term"], target=target)
    return [scoped, loss, additional, note]


_STOLEN_PROPERTY_TYPE = (
    r"(?P<stolen>stolen\s+property)\s+or\s+"
    r"(?P<fraud>property\s+obtained\s+in\s+whole\s+or\s+in\s+part\s+through\s+an(?:y)?\s+(?:criminal\s+)?"
    r"offence\s+involving\s+fraud\s+or\s+dishonesty)"
)


def _handling_sentence(passage: _Passage) -> _Capture:
    return passage.match(
        r"Whoever\s+(?:(?P<taking>receives\s+or\s+retains\s+any\s+property),\s*"
        r"(?P<knowing>knowing)\s+or\s+(?P<reason>having\s+reason\s+to\s+believe)\s+(?P<object>the\s+property\s+to\s+be)|"
        r"(?P<handling>(?:habitually\s+receives\s+or\s+deals\s+in|voluntarily\s+assists\s+in\s+concealing\s+"
        r"or\s+disposing\s+of\s+or\s+making\s+away\s+with)\s+property)\s+(?P<which>which\s+(?:he|she|they))\s+"
        r"(?P<knows>knows)\s+or\s+(?P<has>has\s+reason\s+to\s+believe)\s+(?P<to_be>to\s+be))\s+"
        + _STOLEN_PROPERTY_TYPE
        + r",\s*"
        + _PRISON_WITH_OPTIONAL_ADDITIONAL
        + r"\."
    )


def _handling_guard(graph: _Graph, words: _Capture) -> tuple[Test, Test]:
    if words.match["taking"]:
        conduct = graph.atom(words["taking"])
        awareness = ("knowing", "reason")
        actor: tuple[_Passage, ...] = ()
    else:
        conduct = graph.atom(words["handling"])
        awareness = ("knows", "has")
        actor = (words["which"],)

    mental = graph.group(
        "any", *(graph.atom(*actor, words[name]) for name in awareness)
    )
    property_type = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[property_]), words[property_])
            for property_ in ("stolen", "fraud")
        ),
    )
    condition = graph.group("all", mental, property_type)
    return graph.group("all", conduct, condition), condition


def _defence_to_receiving_property(
    graph: _Graph, passage: _Passage, rule: Test, knowledge: tuple[Test, ...]
) -> Test:
    words = passage.match(
        r"(?P<defence>It\s+is\s+a\s+defence\s+for\s+a\s+person\s+charged\s+with\s+an\s+offence\s+under\s+subsection\s+\(1\)\s+to\s+prove)\s+"
        r"(?P<reason>that\s+(?:he|she|the\s+person)\s+has\s+a\s+reasonable\s+excuse\s+to\s+receive\s+or\s+retain\s+the\s+property)\s+and\s+"
        r"(?P<care>that\s+(?:he|she|the\s+person)\s+exercised\s+reasonable\s+care\s+as\s+soon\s+as\s+practicable\s+"
        r"after\s+having\s+the\s+(?P<reference>knowledge\s+or\s+reason\s+to\s+believe\s+mentioned\s+in\s+that\s+subsection))\."
    )
    care = graph.atom(words["care"])
    for test in knowledge:
        graph.mention(care, words["reference"], target=test)
    return graph.exception(
        rule, words["defence"], graph.group("all", graph.atom(words["reason"]), care)
    )


_DRIVING_LICENCE_DISQUALIFICATION = (
    r"be\s+disqualified\s+for\s+such\s+period\s+as\s+the\s+court\s+may\s+order\s+from\s+the\s+date\s+of\s+"
    r"(?:his|her|their)\s+release\s+from\s+imprisonment\s+from\s+holding\s+or\s+obtaining\s+a\s+driving\s+licence\s+under\s+"
    r"the\s+(?P<act>[A-Z][^.;!?\r\n]+?\s+Act\s+\d{4})"
)


def _vehicle_theft_with_licence_disqualification(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    provision, licence, glossary = _require_sections(sections, "1", "2", "3")
    words = provision.match(
        r"Whoever\s+(?P<vehicle>(?P<theft>commits\s+theft\s+of)\s+a\s+motor\s+vehicle)\s+or\s+"
        r"(?P<part>any\s+component\s+part\s+of\s+a\s+motor\s+vehicle)\s+"
        + _PRISON_AND_FINE_LIABILITY
    )
    terms = glossary.match(
        r"(?P<scope>In\s+this\s+section)\s*[—–:]\s*"
        r'(?P<part>[“"]component\s+part[”"]),\s*(?P<relation>in\s+relation\s+to\s+a\s+motor\s+vehicle),\s*'
        r"means\s+(?P<attached>any\s+component\s+part\s+attached\s+to\s+the\s+motor\s+vehicle),\s*"
        r"and\s+(?P<including>includes\s+any\s+tyre,\s*accessory\s+or\s+equipment\s+attached\s+to\s+the\s+motor\s+vehicle);\s*"
        r'(?P<vehicle>[“"]motor\s+vehicle[”"])\s+means\s+'
        r"(?P<mechanical>a\s+mechanically\s+propelled\s+vehicle\s+intended\s+or\s+adapted\s+for\s+use\s+on\s+roads),\s*"
        r"and\s+(?P<trailer>includes\s+a\s+trailer\s+drawn\s+by\s+a\s+motor\s+vehicle)\."
    )
    restriction = licence.match(
        r"(?P<condition>A\s+person\s+convicted\s+of\s+an\s+offence\s+under\s+(?P<scope>this\s+section))\s+"
        r"(?P<modal>shall),\s*(?P<unless>unless\s+(?P<override>the\s+court\s+for\s+special\s+reasons\s+thinks\s+fit\s+to\s+order\s+otherwise)),\s*"
        rf"(?P<licence>{_DRIVING_LICENCE_DISQUALIFICATION})\."
    )
    vehicle = graph.definition(
        terms["scope"], terms["vehicle"], terms["mechanical"], terms["trailer"]
    )
    component = graph.mention(
        graph.definition(
            terms["scope"],
            terms["part"],
            terms["relation"],
            terms["attached"],
            terms["including"],
        ),
        terms["relation"],
        target=vehicle,
    )
    trigger = graph.group(
        "any",
        graph.mention(graph.atom(words["vehicle"]), words["vehicle"], target=vehicle),
        graph.mention(
            graph.atom(words["theft"], words["part"]), words["part"], target=component
        ),
    )
    (offence,) = _prison_and_fine_routes(graph, words, trigger)
    consequence = graph.rule(
        graph.mention(
            graph.atom(restriction["condition"]), restriction["scope"], target=offence
        ),
        graph.mention(
            graph.effect("require", restriction["modal"], restriction["licence"]),
            restriction["act"],
        ),
    )
    return [
        offence,
        graph.exception(
            consequence, restriction["unless"], graph.atom(restriction["override"])
        ),
        component,
        vehicle,
    ]


def _vehicle_property_punishment(graph: _Graph, sections: _Sections) -> list[Test]:
    if tuple(sections) not in (("1", "2"), ("1", "2", "3")):
        raise _Unmatched
    general, vehicle = sections["1"], sections["2"]
    words = _handling_sentence(general)
    if words.match["additional"] or not is_complete_penalty_effect(
        words["imprisonment"].text
    ):
        raise _Unmatched
    if ("3" in sections) != bool(words.match["taking"]):
        raise _Unmatched
    guard, fault = _handling_guard(graph, words)
    ordinary = graph.rule(
        guard, graph.effect("require", words["imprisonment"]), wording=general
    )
    if "3" in sections:
        ordinary = _defence_to_receiving_property(
            graph, sections["3"], ordinary, (fault,)
        )
    entry, options, _ = _list_parts(vehicle, ("a", "b"))
    vehicle_type = (
        r"the\s+stolen\s+property"
        if words.match["taking"]
        else r"the\s+property\s+mentioned\s+in\s+subsection\s+\(1\)"
    )
    criteria = entry.match(
        rf"(?P<cue>If)\s+(?P<vehicle>(?P<subject>{vehicle_type}\s+is)\s+a\s+motor\s+vehicle)\s+or\s+"
        rf"(?P<component>any\s+component\s+part\s+of\s+a\s+motor\s+vehicle)\s+as\s+defined\s+in\s+"
        rf"(?P<citation>section\s+{_PROVISION_CITATION}),\s*"
        r"(?P<convicted>a\s+person\s+convicted\s+of\s+an\s+offence\s+under\s+(?P<here>this\s+section))\s*[—–:]"
    )
    penalty, discretion = _list_wording(options, join="and")
    sanctions = penalty.match(_PRISON_WITH_OPTIONAL_ADDITIONAL)
    if not sanctions.match["additional"]:
        raise _Unmatched
    licence = discretion.match(r"may\s+" + _DRIVING_LICENCE_DISQUALIFICATION)

    def condition() -> Test:
        conv = graph.mention(
            graph.atom(criteria["convicted"]), criteria["here"], target=ordinary
        )
        driving = graph.group(
            "any",
            graph.mention(graph.atom(criteria["vehicle"]), criteria["citation"]),
            graph.mention(
                graph.atom(criteria["subject"], criteria["component"]),
                criteria["citation"],
            ),
        )
        return graph.group("all", conv, driving, wording=(criteria["cue"],))

    mandatory = _separate_sanctions(graph, sanctions, condition)
    disqualification = graph.rule(
        condition(), graph.mention(graph.effect("permit", discretion), licence["act"])
    )
    marker = re.search(r"(?m)^\(2\)[^\S\r\n]*\Z", graph.source.text[: vehicle.start])
    if marker is None:
        raise _Unmatched
    return [
        ordinary,
        *mandatory,
        disqualification,
        graph.ambiguity(
            _Passage(marker.start(), "(2)"),
            "The vehicle clause states its own sentence. The selection does not specify how it interacts with the ordinary punishment.",
        ),
    ]


def _habitual_handling(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = _handling_sentence(passage)
    if not wording.match["handling"] or not wording[
        "handling"
    ].text.casefold().startswith("habitually"):
        raise _Unmatched
    return _separate_sanctions(
        graph, wording, lambda: _handling_guard(graph, wording)[0]
    )


def _receiving_gang_robbery_property(graph: _Graph, sections: _Sections) -> list[Test]:
    operative, exemption = _require_sections(sections, "1", "2")
    words = operative.match(
        r"(?P<holding>Whoever\s+receives\s+or\s+retains\s+any\s+(?P<stolen>stolen\s+property)),\s*"
        r"(?P<transfer>the\s+possession\s+whereof\s+(?:he|she|they))\s+"
        r"(?P<knows>knows)\s+or\s+(?P<reason>has\s+reason\s+to\s+believe)\s+"
        r"(?P<robbery>to\s+have\s+been\s+transferred\s+by\s+the\s+commission\s+of\s+gang[-‐‑]robbery),?\s+or\s+"
        r"(?P<from>receives\s+from\s+a\s+person),\s*(?P<subject>whom\s+(?:he|she|they))\s+"
        r"(?P<known>knows)\s+or\s+(?P<belief>has\s+reason\s+to\s+believe)\s+"
        r"(?P<channel>to\s+belong\s+or\s+to\s+have\s+belonged\s+to\s+gang[-‐‑]robbers),\s*"
        r"(?P<property>property\s+which\s+(?:he|she|they))\s+(?P<property_known>knows)\s+or\s+"
        r"(?P<property_belief>has\s+reason\s+to\s+believe)\s+(?P<property_stolen>to\s+have\s+been\s+stolen),\s*"
        + _CAPPED_IMPRISONMENT_WITH_FINE
    )

    def aware(subject: str, knowing: str, reason: str, predicate: str) -> Test:
        return graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(words[subject], words[mode], words[predicate]),
                    words[predicate],
                )
                for mode in (knowing, reason)
            ),
        )

    transferred = aware("transfer", "knows", "reason", "robbery")
    identity = aware("subject", "known", "belief", "channel")
    stolen = aware("property", "property_known", "property_belief", "property_stolen")
    first = graph.group(
        "all", graph.mention(graph.atom(words["holding"]), words["stolen"]), transferred
    )
    second = graph.group("all", graph.atom(words["from"]), identity, stolen)
    scope = operative.slice(words.match.start("custody"), words.match.end("additional"))
    ordinary = graph.rule(
        graph.group("any", first, second),
        graph.sanction_group(
            "all_of",
            scope,
            graph.effect("require", words["custody"]),
            graph.effect("state", words["additional"]),
        ),
        wording=operative,
    )
    return [
        _defence_to_receiving_property(
            graph, exemption, ordinary, (transferred, identity, stolen)
        )
    ]


def _listed_duties(graph: _Graph, wording: _Passage) -> Test:
    separators = list(re.finditer(r",\s*or\s+(?=to\s+)", wording.text, re.I))
    starts = (0, *(item.end() for item in separators))
    ends = (*(item.start() for item in separators), len(wording.text))
    parts = [wording.slice(start, end) for start, end in zip(starts, ends, strict=True)]
    if not 2 <= len(parts) <= MAX_SCOPE_BLOCKS:
        raise _Unmatched
    for part in parts:
        part.match(r"to\s+[^.;!?\r\n]+")
    return graph.group("any", *(graph.atom(part) for part in parts))


def _court_duties(graph: _Graph, passage: _Passage) -> Test:
    words = passage.match(
        r"(?P<officer>every\s+officer\s+of\s+a\s+(?P<court>court\s+of\s+justice))\s+"
        r"(?P<scope>whose\s+duty\s+it\s+is,\s*as\s+such\s+officer),\s*"
        r"(?P<duties>to\s+[^.;!?\r\n]+?),\s*and\s+"
        r"(?P<authorised>every\s+person\s+specially\s+authorised\s+(?P<authority>by\s+a\s+court\s+of\s+justice)\s+"
        r"to\s+perform\s+any\s+of\s+(?P<refer>such\s+duties))"
    )
    duties = _listed_duties(graph, words["duties"])
    officer = graph.mention(
        graph.atom(words["officer"], words["scope"]), words["court"]
    )
    authorised = graph.mention(graph.atom(words["authorised"]), words["authority"])
    graph.mention(authorised, words["refer"], target=duties)
    return graph.group("any", graph.group("all", officer, duties), authorised)


def _officers_with_public_duties(graph: _Graph, passage: _Passage) -> tuple[Test, Test]:
    header, clauses, _ = _list_parts(
        passage, ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii"), marker=_ROMAN
    )
    words = header.match(
        r"(?P<government>every\s+officer\s+of\s+the\s+Government)\s+and\s+"
        r"(?P<corporate>every\s+officer\s+or\s+employee\s+of\s+a\s+body\s+corporate\s+"
        r"established\s+by\s+a\s+(?P<act>public\s+Act)\s+for\s+the\s+purposes\s+of\s+a\s+public\s+function)\s+"
        r"(?P<scope>whose\s+duty,\s*as\s+such\s+officer\s+or\s+employee,\s*is\s+any\s+of\s+the\s+following):"
    )
    *first_seven, health = _list_wording(clauses, final=";")
    referred_duties = graph.group("any", *(graph.atom(duty) for duty in first_seven))
    duties = graph.group(
        "any", referred_duties, graph.atom(health), wording=(words["scope"],)
    )
    staff = graph.group(
        "any",
        graph.atom(words["government"]),
        graph.mention(graph.atom(words["corporate"]), words["act"]),
    )
    return graph.group("all", staff, duties), referred_duties


def _officers_with_government_functions(graph: _Graph, passage: _Passage) -> Test:
    words = passage.match(
        r"(?P<officer>every\s+officer\s+whose\s+duty\s+it\s+is,\s*as\s+such\s+officer),\s*"
        r"(?P<duties>to\s+[^.;!?\r\n]+?),\s*and\s+"
        r"(?P<employed>(?P<every>every\s+officer)\s+in\s+the\s+service\s+or\s+pay\s+of\s+Government),?\s+or\s+"
        r"(?P<remunerated>remunerated\s+by\s+fees\s+or\s+commission\s+for\s+the\s+performance\s+of\s+any\s+public\s+duty)"
    )
    return graph.group(
        "any",
        graph.group(
            "all", graph.atom(words["officer"]), _listed_duties(graph, words["duties"])
        ),
        graph.atom(words["employed"]),
        graph.atom(words["every"], words["remunerated"]),
    )


def _public_servant_classes(
    graph: _Graph, items: tuple[_Passage, ...]
) -> tuple[Test, Test, _Passage]:
    (
        armed,
        judge,
        justice,
        assessment,
        referral,
        confinement,
        gov,
        finances,
        commission,
        delegate,
    ) = items
    troops = armed.match(
        r"(?P<body>every\s+officer\s+in\s+the\s+Singapore\s+Armed\s+Forces);"
    )
    judges = judge.match(r"(?P<body>every\s+(?P<judge>judge));")
    assessor = assessment.match(
        r"(?P<head>every\s+assessor\s+assisting)\s+(?P<court>a\s+court\s+of\s+justice)\s+or\s+(?P<officer>public\s+servant);"
    )
    referee = referral.match(
        r"(?P<role>every\s+arbitrator\s+or\s+other\s+person)\s+(?P<matters>to\s+whom\s+any\s+cause\s+or\s+matter\s+has\s+been\s+"
        r"referred\s+for\s+decision\s+or\s+report)\s+(?P<court>by\s+any\s+court\s+of\s+justice),?\s*or\s+"
        r"(?P<authority>by\s+any\s+other\s+competent\s+public\s+authority);"
    )
    gaoler = confinement.match(
        r"(?P<body>every\s+person\s+who\s+holds\s+any\s+office\s+by\s+virtue\s+of\s+which\s+(?:he|she|they)\s+"
        r"(?:is|are)\s+empowered\s+to\s+place\s+or\s+keep\s+any\s+person\s+in\s+confinement);"
    )
    members = commission.match(
        r"(?P<member>a\s+member\s+of)\s+(?P<public>the\s+Public\s+Service\s+Commission),\s*"
        r"(?P<judicial>the\s+Judicial\s+Service\s+Commission)\s+or\s+(?P<legal>the\s+Legal\s+Service\s+Commission);"
    )
    outsourced = delegate.match(
        r"(?P<person>every\s+person)\s+\((?P<exclusion>other\s+than)\s+(?P<excluded>a\s+person\s+mentioned\s+in\s+"
        r"(?P<staff>paragraph\s+\(g\)))\)\s+(?P<employment>who\s+is\s+employed\s+to\s+carry\s+out\s+any\s+of\s+the\s+duties),\s*"
        r"mentioned\s+in\s+(?P<duties>paragraph\s+\(g\)\(i\)\s+to\s+\(vii\)),\s*"
        r"(?P<principal>on\s+behalf\s+of\s+the\s+Government\s+or\s+a\s+body\s+corporate\s+established\s+by\s+a\s+"
        r"(?P<act>public\s+Act)\s+for\s+the\s+purposes\s+of\s+a\s+public\s+function),\s*"
        r"(?P<when>when\s+that\s+person\s+is\s+performing\s+such\s+duties)\."
    )
    public_staff, duties = _officers_with_public_duties(graph, gov)
    courts = _court_duties(graph, justice.match(r"(?P<body>[^.;\r\n]+);")["body"])
    treasury = _officers_with_government_functions(
        graph, finances.match(r"(?P<body>[^.;\r\n]+);")["body"]
    )
    contracted = graph.group(
        "all",
        graph.atom(outsourced["person"]),
        graph.negate(
            outsourced["exclusion"],
            graph.mention(
                graph.atom(outsourced["excluded"]),
                outsourced["staff"],
                target=public_staff,
            ),
        ),
        graph.mention(
            graph.atom(outsourced["employment"]), outsourced["duties"], target=duties
        ),
        graph.mention(graph.atom(outsourced["principal"]), outsourced["act"]),
        graph.atom(outsourced["when"]),
    )
    assists_officer = graph.atom(assessor["head"], assessor["officer"])
    catalogue = graph.group(
        "any",
        graph.atom(troops["body"]),
        graph.mention(graph.atom(judges["body"]), judges["judge"]),
        courts,
        graph.group(
            "any",
            graph.mention(
                graph.atom(assessor["head"], assessor["court"]), assessor["court"]
            ),
            assists_officer,
        ),
        graph.group(
            "all",
            graph.atom(referee["role"], referee["matters"]),
            graph.group(
                "any",
                *(
                    graph.mention(graph.atom(referee[k]), referee[k])
                    for k in ("court", "authority")
                ),
            ),
        ),
        graph.atom(gaoler["body"]),
        public_staff,
        treasury,
        graph.group(
            "any",
            *(
                graph.atom(members["member"], members[k])
                for k in ("public", "judicial", "legal")
            ),
        ),
        contracted,
    )
    return catalogue, assists_officer, assessor["officer"]


def _public_servant_definition(graph: _Graph, sections: _Sections) -> list[Test]:
    general, limitation = _require_sections(sections, "1", "2")
    baseline, explanations = _explanation_blocks(general)
    if len(explanations) != 2:
        raise _Unmatched
    header, roles, _ = _list_parts(baseline, tuple("abcdefghij"), nested=True)
    wording = header.match(
        r'(?P<term>The\s+words\s+[“"]public\s+servant[”"])\s+denote\s+a\s+person\s+falling\s+under\s+any\s+of\s+the\s+following\s+descriptions:'
    )
    appointments = explanations[0].match(
        r"(?P<classes>Persons\s+falling\s+under\s+any\s+of\s+the\s+above\s+descriptions)\s+are\s+public\s+servants,\s*"
        r"whether\s+appointed\s+by\s+the\s+Government\s+or\s+not\."
    )
    acting = explanations[1].match(
        r'Wherever\s+the\s+words\s+[“"]public\s+servant[”"]\s+occur,\s*they\s+shall\s+be\s+understood\s+of\s+'
        r"(?P<actual>every\s+person\s+who\s+is\s+in\s+actual\s+possession\s+of\s+the\s+situation\s+of\s+a\s+public\s+servant),\s*"
        r"(?P<defect>whatever\s+legal\s+defect\s+there\s+may\s+be\s+in\s+(?:his|her|their)\s+right\s+to\s+hold\s+that\s+situation)\."
    )
    restricted = limitation.match(
        r"(?P<override>Despite\s+subsection\s+\(1\)),\s*"
        r'(?P<term>the\s+words\s+[“"]public\s+servant[”"])\s+(?P<scope>in\s+(?P<sections>sections\s+\d+[A-Z]*'
        r"(?:,\s*\d+[A-Z]*)*\s+and\s+\d+[A-Z]*))\s+(?:does|do)\s+not\s+include\s+"
        r"(?P<judge>a\s+judge\s+as\s+defined\s+in\s+the\s+(?P<act>[^.;!?\r\n]+?\s+Act\s+\d{4}))\."
    )
    qualification = graph.group(
        "all",
        graph.mention(graph.atom(restricted["scope"]), restricted["sections"]),
        graph.mention(graph.atom(restricted["judge"]), restricted["act"]),
    )
    catalogue, assisting, reference = _public_servant_classes(graph, roles)
    holding = graph.atom(acting["actual"], acting["defect"])
    defined = graph.rule(
        graph.group("any", catalogue, holding),
        graph.effect("state", wording["term"]),
    )
    qualified = graph.exception(defined, restricted["override"], qualification)
    graph.mention(assisting, reference, target=qualified)
    note = graph.mention(
        graph.effect("state", appointments.passage),
        appointments["classes"],
        target=catalogue,
    )
    return [qualified, note]


def _judicial_status_definition(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r'(?P<term>The\s+word\s+[“"]judge[”"])\s+denotes\s+not\s+only\s+'
        r"(?P<designated>every\s+person\s+who\s+is\s+officially\s+designated\s+as\s+a\s+judge),\s*but\s+also\s+"
        r"(?P<empowered>every\s+person\s+who\s+is\s+empowered\s+by\s+law\s+to\s+give,\s*"
        r"in\s+any\s+legal\s+proceeding,\s*civil\s+or\s+criminal),\s*"
        r"(?P<final>a\s+definitive\s+judgment),?\s+or\s+"
        r"(?P<appeal>a\s+judgment\s+which,\s*if\s+not\s+appealed\s+against,\s*would\s+be\s+definitive),?\s+or\s+"
        r"(?P<confirmed>a\s+judgment\s+which,\s*if\s+confirmed\s+by\s+some\s+other\s+authority,\s*would\s+be\s+definitive),?\s+or\s+"
        r"(?P<body>who\s+is\s+one\s+of\s+a\s+body\s+of\s+persons,\s*which\s+body\s+of\s+persons\s+is\s+empowered\s+"
        r"by\s+law\s+to\s+give\s+(?P<reference>such\s+a\s+judgment))\."
    )
    judgments = graph.group(
        "any", *(graph.atom(wording[k]) for k in ("final", "appeal", "confirmed"))
    )
    authority = graph.mention(graph.atom(wording["empowered"]), wording["empowered"])
    board = graph.mention(
        graph.atom(wording["body"]), wording["reference"], target=judgments
    )
    return [
        graph.rule(
            graph.group(
                "any",
                graph.atom(wording["designated"]),
                graph.group("all", authority, judgments),
                board,
            ),
            graph.effect("state", wording["term"]),
            wording=passage,
        )
    ]


def _discipline_law_corresponding_offence(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    wording = passage.match(
        r"(?P<where>Where\s+provision\s+is\s+made\s+in\s+(?P<law>any\s+law\s+relating\s+to\s+the\s+"
        r"discipline\s+of\s+the\s+Singapore\s+Armed\s+Forces)\s+for\s+the\s+punishment\s+of\s+an\s+"
        r"offence\s+corresponding\s+to\s+an\s+offence\s+defined\s+in\s+(?P<chapter>this\s+Chapter)),\s*"
        r"(?P<negative>no\s+person)\s+(?P<subject>who\s+is\s+subject\s+to\s+(?P<reference>such\s+provision))\s+"
        r"(?P<effect>shall\s+be\s+subject\s+to\s+punishment\s+under\s+(?P<code>this\s+Code)\s+for\s+"
        r"the\s+offence\s+defined\s+in\s+this\s+Chapter)\."
    )
    prescribed = graph.mention(
        graph.mention(graph.atom(wording["where"]), wording["law"]), wording["chapter"]
    )
    subject = graph.mention(
        graph.atom(wording["subject"]), wording["reference"], target=prescribed
    )
    effect = graph.mention(
        graph.effect("prohibit", wording["negative"], wording["effect"]),
        wording["code"],
    )
    return [
        graph.rule(graph.group("all", prescribed, subject), effect, wording=passage)
    ]


def _transferred_fault_elements(graph: _Graph, sections: _Sections) -> list[Test]:
    scope, finding, negligence, proof, defences = _require_sections(
        sections, "1", "2", "3", "4", "5"
    )
    coverage = scope.match(
        r"(?P<application>This\s+section\s+applies)\s+(?P<offence>to\s+any\s+offence\s+under)\s+"
        r"(?P<code>this\s+Code)\s+or\s+(?P<other>any\s+other\s+written\s+law)\s+"
        r"(?P<element>where\s+a\s+fault\s+element\s+of\s+the\s+offence\s+is)\s+(?P<intention>intention)\s+or\s+"
        r"(?P<knowledge>knowledge),\s*(?P<exception>except)\s+(?P<outside>where\s+(?P<cite>section\s+"
        rf"{_PROVISION_CITATION})\s+applies\s+to\s+that\s+offence)\."
    )
    head, items, _ = _list_parts(finding, ("a", "b"))
    conditions = head.match(
        r"(?P<made_out>Where\s+all\s+the\s+fault\s+elements\s+and\s+physical\s+elements\s+of\s+the\s+offence\s+have\s+been\s+"
        r"proven\s+in\s+respect\s+of\s+an\s+accused\s+person),?\s+and\s+(?P<no_defence>assuming\s+no\s+defence\s+or\s+"
        r"exception\s+applies),\s*(?P<effect>the\s+accused\s+person\s+shall\s+be\s+guilty\s+of\s+the\s+offence)\s+"
        r"(?P<despite>despite\s+the\s+following\s+circumstances):"
    )
    act_or_effect, mental_relation = _list_wording(items)
    physics = act_or_effect.match(
        r"(?P<physical>the\s+physical\s+elements\s+of\s+the\s+offence\s+included)\s+"
        r"(?P<act>the\s+doing\s+of\s+an\s+act)\s+or\s+(?P<effect>the\s+causing\s+of\s+an\s+effect)\s+"
        r"(?P<target>concerning\s+a\s+person\s+or\s+thing)"
    )
    difference = mental_relation.match(
        r"(?P<time>at\s+the\s+time\s+such\s+act\s+or\s+effect\s+was\s+done\s+or\s+caused,\s*the\s+accused\s+person)\s+"
        r"(?P<belief>believed)\s+or\s+(?P<intent>intended)\s+"
        r"(?P<target>that\s+the\s+act\s+or\s+effect\s+would\s+concern\s+a\s+person\s+or\s+thing\s+different\s+"
        r"from\s+the\s+person\s+or\s+thing\s+mentioned\s+in\s+(?P<reference>paragraph\s+\(a\)))"
    )
    care = negligence.match(
        r"(?P<condition>Subsection\s+\(2\)\s+applies\s+only\s+where\s+the\s+accused\s+person\s+did\s+or\s+caused\s+the\s+physical\s+"
        r"elements\s+in\s+(?P<ref>subsection\s+\(2\)\(a\))\s+negligently\s+in\s+respect\s+of\s+the\s+person\s+"
        r"or\s+thing\s+mentioned\s+in\s+that\s+subsection)\."
    )
    preservation = proof.match(
        r"To\s+avoid\s+doubt,\s*nothing\s+in\s+this\s+section\s+affects\s+the\s+(?P<requirement>requirement\s+to\s+prove\s+"
        r"all\s+the\s+fault\s+elements\s+of\s+an\s+offence)\s+in\s+order\s+for\s+guilt\s+to\s+be\s+established\s+for\s+that\s+offence\."
    )
    permitted = defences.match(
        r"(?P<where>Where\s+the\s+circumstances\s+mentioned\s+in\s+(?P<a>subsection\s+\(2\)\(a\))\s+and\s+(?P<b>\(b\))\s+exist),\s*"
        r"(?P<permission>the\s+accused\s+person\s+may\s+rely\s+on\s+any\s+defence\s+or\s+exception\s+in\s+law)\s+"
        r"(?P<relation>as\s+though\s+the\s+act\s+or\s+effect\s+mentioned\s+in\s+subsection\s+\(2\)\(a\)\s+concerned\s+"
        r"the\s+person\s+or\s+thing\s+the\s+accused\s+person\s+believed\s+or\s+intended\s+that\s+act\s+or\s+effect\s+to\s+concern)\."
    )
    applicability = graph.rule(
        graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.mention(
                        graph.atom(coverage["offence"], coverage[k]), coverage[k]
                    )
                    for k in ("code", "other")
                ),
            ),
            graph.group(
                "any",
                *(
                    graph.mention(
                        graph.atom(coverage["element"], coverage[k]), coverage[k]
                    )
                    for k in ("intention", "knowledge")
                ),
            ),
        ),
        graph.effect("state", coverage["application"]),
    )
    applies = graph.exception(
        applicability,
        coverage["exception"],
        graph.mention(graph.atom(coverage["outside"]), coverage["cite"]),
    )
    elements = graph.group(
        "any",
        *(
            graph.atom(physics["physical"], physics[k], physics["target"])
            for k in ("act", "effect")
        ),
    )
    mismatch = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(difference["time"], difference[k], difference["target"]),
                difference["reference"],
                target=elements,
            )
            for k in ("belief", "intent")
        ),
    )
    proven = graph.atom(conditions["made_out"])
    verdict = graph.rule(
        graph.group(
            "all",
            graph.mention(
                graph.atom(coverage["application"]),
                coverage["application"],
                target=applies,
            ),
            proven,
            graph.atom(conditions["no_defence"]),
            elements,
            mismatch,
            graph.mention(graph.atom(care["condition"]), care["ref"], target=elements),
        ),
        graph.effect("state", conditions["effect"], conditions["despite"]),
    )
    safeguard = graph.mention(
        graph.effect("state", proof),
        preservation["requirement"],
        target=proven,
    )
    cases = graph.mention(
        graph.atom(permitted["where"]), permitted["b"], target=mismatch
    )
    graph.mention(cases, permitted["a"], target=elements)
    defence = graph.rule(
        cases,
        graph.mention(
            graph.effect("permit", permitted["permission"], permitted["relation"]),
            permitted["relation"],
            target=mismatch,
        ),
    )
    return [applies, verdict, safeguard, defence]


def _strict_liability_at_offence_and_element_levels(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    offence, element, label, defence = _require_sections(sections, "1", "2", "3", "4")
    fault = offence.match(
        r"(?P<effect>An\s+offence\s+of\s+strict\s+liability)\s+"
        r"(?P<code>under\s+this\s+Code\s+or\s+any\s+written\s+law)\s+is\s+one\s+where,\s*"
        r"(?P<condition>for\s+every\s+physical\s+element\s+of\s+the\s+offence,\s*there\s+is\s+no\s+corresponding\s+fault\s+element)\."
    )
    individual = element.match(
        r"(?P<effect>Strict\s+liability\s+is\s+said\s+to\s+apply\s+to\s+a\s+particular\s+physical\s+element\s+of\s+an\s+offence)\s+"
        r"(?P<condition>where\s+there\s+is\s+no\s+corresponding\s+fault\s+element\s+for\s+that\s+physical\s+element),\s*"
        r"(?P<concession>regardless\s+of\s+whether\s+or\s+not\s+the\s+offence\s+is\s+one\s+of\s+strict\s+liability)\."
    )
    described = label.match(
        r"To\s+avoid\s+doubt,\s*(?P<offence>an\s+offence\s+may\s+be\s+a\s+(?P<primary>strict\s+liability\s+offence)\s+even\s+though\s+"
        r"it\s+is\s+not\s+so\s+expressly\s+described\s+by\s+any\s+written\s+law);\s+and\s+"
        r"(?P<element>strict\s+liability\s+may\s+apply\s+to\s+a\s+(?P<part>particular\s+physical\s+element\s+of\s+any\s+offence)\s+"
        r"even\s+though\s+it\s+is\s+not\s+so\s+expressly\s+described\s+in\s+any\s+written\s+law)\."
    )
    care = defence.match(
        r"(?P<defence>It\s+is\s+a\s+defence)\s+(?P<accused>for\s+any\s+person\s+charged\s+with\s+a\s+"
        r"(?P<offence>strict\s+liability\s+offence))\s+"
        r"(?P<proof>to\s+prove\s+that\s+in\s+committing\s+all\s+the\s+acts\s+or\s+omissions\s+that\s+are\s+physical\s+"
        r"elements\s+of\s+the\s+offence,\s*(?:he|she|they)\s+exercised\s+reasonable\s+care)\."
    )
    whole_offence = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(fault["code"]), fault["code"]),
            graph.atom(fault["condition"]),
        ),
        graph.effect("state", fault["effect"]),
        wording=offence,
    )
    one_element = graph.rule(
        graph.atom(individual["condition"], individual["concession"]),
        graph.effect("state", individual["effect"]),
        wording=element,
    )
    return [
        whole_offence,
        one_element,
        graph.mention(
            graph.effect("state", described["offence"]),
            described["primary"],
            target=whole_offence,
        ),
        graph.mention(
            graph.effect("state", described["element"]),
            described["part"],
            target=one_element,
        ),
        graph.rule(
            graph.group(
                "all",
                graph.mention(
                    graph.atom(care["accused"]), care["offence"], target=whole_offence
                ),
                graph.atom(care["proof"]),
            ),
            graph.effect("state", care["defence"]),
            wording=defence,
        ),
    ]


def _fraudulent_act_definition(graph: _Graph, passage: _Passage) -> list[Test]:
    main, extras = _explanation_blocks(passage)
    if len(extras) != 2:
        raise _Unmatched
    words = main.match(
        r"(?P<effect>A\s+person\s+\((?P<actor>[A-Z])\)\s+is\s+said\s+to\s+do\s+an\s+act\s+fraudulently)\s+"
        r"(?P<if>if)\s+(?P<action>(?P=actor)\s+does\s+that\s+act\s+with\s+intent\s+to\s+deceive\s+another\s+person\s+\((?P<person>[A-Z])\))\s+"
        r"and\s+(?P<means>by\s+means\s+of\s+such\s+deception),\s*"
        r"(?P<gain>that\s+an\s+advantage\s+should\s+accrue\s+to\s+(?P=actor)\s+or\s+another\s+person)\s+or\s+"
        r"(?P<harm>detriment\s+should\s+befall\s+(?P=person)\s+or\s+another\s+person\s+\(other\s+than\s+(?P=actor)\)),\s*"
        r"(?P<time>regardless\s+of\s+whether\s+such\s+advantage\s+or\s+detriment\s+is\s+temporary\s+or\s+permanent)\."
    )
    if words["person"].text == words["actor"].text:
        raise _Unmatched
    role = words["actor"].text
    slight = extras[0].match(
        rf"(?P<degree>Where\s+the\s+advantage\s+or\s+the\s+detriment\s+{role}\s+intended\s+by\s+means\s+of\s+the\s+"
        r"act\s+done\s+is\s+so\s+slight\s+that\s+no\s+reasonable\s+person\s+of\s+ordinary\s+sense\s+or\s+temper\s+"
        r"would\s+complain\s+of\s+it),\s*(?P<exception>the\s+act\s+is\s+not\s+done\s+fraudulently)\."
    )
    charging = extras[1].match(
        r"It\s+is\s+sufficient\s+in\s+any\s+charge\s+for\s+an\s+offence\s+under\s+(?P<code>this\s+Code)\s+"
        r"involving\s+doing\s+an\s+act\s+fraudulently\s+to\s+allege\s+a\s+(?P<intent>general\s+intent\s+to\s+act\s+fraudulently)\s+"
        r"without\s+naming\s+any\s+particular\s+person\s+intended\s+to\s+be\s+deceived\."
    )
    definition = graph.rule(
        graph.group(
            "all",
            graph.atom(words["action"]),
            graph.group(
                "any", *(graph.atom(words["means"], words[k]) for k in ("gain", "harm"))
            ),
        ),
        graph.effect("state", words["effect"], words["time"]),
        cue=words["if"],
    )
    qualified = graph.exception(
        definition, slight["exception"], graph.atom(slight["degree"])
    )
    note = graph.mention(
        graph.mention(
            graph.effect("state", charging.passage),
            charging["intent"],
            target=qualified,
        ),
        charging["code"],
    )
    return [qualified, note]


def _uncertain_offence_sentencing(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<judgment>In\s+all\s+cases\s+in\s+which\s+judgment\s+is\s+given\s+that\s+a\s+person\s+"
        r"is\s+guilty\s+of\s+one\s+of\s+several\s+offences\s+specified\s+in\s+the\s+judgment),\s*but\s+"
        r"(?P<doubt>that\s+it\s+is\s+doubtful\s+of\s+which\s+of\s+these\s+offences\s+(?:he|she|they)\s+(?:is|are)\s+guilty),\s*"
        r"(?P<effect>the\s+offender\s+shall\s+be\s+punished\s+for\s+the\s+offence\s+for\s+which\s+"
        r"(?P<lowest>the\s+lowest\s+punishment\s+is\s+provided)),\s*"
        r"(?P<different>if\s+the\s+same\s+punishment\s+is\s+not\s+provided\s+for\s+all)\."
    )
    return [
        graph.rule(
            graph.group(
                "all",
                *(graph.atom(wording[k]) for k in ("judgment", "doubt", "different")),
            ),
            graph.mention(
                graph.effect("require", wording["effect"]), wording["lowest"]
            ),
            wording=passage,
        )
    ]


_OFFENCES_TRIABLE = (
    r"(?P<citation>(?:the|any)\s+offences?\s+(?:(?:specified\s+)?in\s+subsection\s+\(\d+[A-Z]?\)"
    r"|to\s+which\s+subsection\s+\(\d+[A-Z]?\)\s+applies))"
)
_COURT_SENTENCE_POWER = (
    r"(?P<effect>has\s+power\s+to\s+impose\s+the\s+full\s+punishment\s+provided\s+"
    r"(?P<reference>under\s+(?:that\s+subsection|subsection\s+\(\d+[A-Z]?\)))\s+in\s+respect\s+of\s+"
    r"(?:the\s+offence|those\s+offences))"
)


def _enhancement_court_branch(
    graph: _Graph,
    wording: _Passage,
    eligibility: Test | None,
    sentencing: Test,
    *,
    magistrate: bool,
) -> tuple[Test, Test]:
    court_name = r"Magistrate[’']s" if magistrate else "District"
    title = rf"(?P<title>a\s+{court_name}\s+Court)"
    if re.match(title + r"\s*[—–:]\s*\r?\n", wording.text, re.I):
        heading, clauses, _ = _list_parts(wording, ("i", "ii"), marker=_ROMAN)
        court = heading.match(title + r"\s*[—–:]")["title"]
        jurisdiction, punishment = _list_wording(clauses, join="and", final="")
    else:
        parts = wording.match(
            title
            + r"\s+(?P<jurisdiction>has\s+jurisdiction\s+to\s+try\s+.+?),?\s+and\s+(?P<punishment>has\s+power\s+to\s+impose\s+.+)"
        )
        court, jurisdiction, punishment = (
            parts["title"],
            parts["jurisdiction"],
            parts["punishment"],
        )
    trial = jurisdiction.match(
        r"(?P<effect>has\s+jurisdiction\s+to\s+try\s+"
        + _OFFENCES_TRIABLE
        + r")"
        + (
            r",\s*(?P<none>where\s+no\s+imprisonment\s+is\s+prescribed)\s+or\s+"
            r"(?P<limit>where\s+twice\s+the\s+maximum\s+term\s+of\s+imprisonment\s+prescribed\s+for\s+the\s+"
            r"offence\s+does\s+not\s+exceed\s+[1-9]\d{0,2}\s+years?)"
            if magistrate
            else ""
        )
    )
    power = punishment.match(_COURT_SENTENCE_POWER)
    eligible = graph.mention(
        graph.atom(trial["citation"]),
        trial["citation"],
        target=eligibility,
        unresolved=eligibility is None,
    )
    requirements = (
        graph.group(
            "all",
            eligible,
            graph.group(
                "any",
                *(
                    graph.mention(graph.atom(trial[k]), trial[k])
                    for k in ("none", "limit")
                ),
            ),
        )
        if magistrate
        else eligible
    )
    try_ = graph.rule(requirements, graph.effect("permit", court, trial["effect"]))
    impose = graph.rule(
        graph.mention(graph.atom(trial["citation"]), trial["citation"], target=try_),
        graph.mention(
            graph.effect("permit", court, power["effect"]),
            power["reference"],
            target=sentencing,
        ),
    )
    return try_, impose


def _enhancement_jurisdiction(
    graph: _Graph, passage: _Passage, eligibility: Test | None, sentencing: Test
) -> list[Test]:
    head, courts, _ = _list_parts(passage, ("a", "b"), nested=True)
    scope = head.match(
        r"(?P<override>Despite\s+anything\s+to\s+the\s+contrary\s+in\s+the\s+"
        r"(?P<act>Criminal\s+Procedure\s+Code\s+\d{4}))(?:†)?\s*[—–:]"
    )
    magistrate = courts[0].match(r"(?P<body>[\s\S]+);\s*and")["body"]
    district = courts[1].match(r"(?P<body>[\s\S]+)\.")["body"]
    orders = [
        *_enhancement_court_branch(
            graph, magistrate, eligibility, sentencing, magistrate=True
        ),
        *_enhancement_court_branch(
            graph, district, eligibility, sentencing, magistrate=False
        ),
    ]
    override = graph.mention(graph.effect("state", scope["override"]), scope["act"])
    for order in orders:
        graph.mention(override, scope["override"], target=order)
    return [*orders, override]


_ENHANCEMENT_MAXIMUM = (
    r"punishment\s+not\s+exceeding\s+twice\s+(?P<maximum>the\s+maximum\s+punishment\s+that\s+the\s+court\s+could,\s*"
    r"but\s+for\s+this\s+section,\s*impose\s+for\s+the\s+offence)"
)
_VICTIM_KNOWLEDGE = (
    r"(?P<cue>if)\s+(?P<timing>at\s+the\s+time\s+of\s+committing\s+the\s+offence)\s+the\s+offender\s+"
    r"(?P<knows>knew)\s+or\s+(?P<ought>ought\s+reasonably\s+to\s+have\s+known)\s+that\s+the\s+victim\s+was\s+"
)
_PROTECTION_PROOF = r"(?P<exception>This\s+section\s+does\s+not\s+apply)\s+(?P<proof>where\s+the\s+offender\s+proves)\s+that\s+"
_COMPARABLE_PROTECTION = (
    r"was\s+capable\s+of\s+protecting\s+(?:himself|herself|themselves)\s+from\s+the\s+offender\s+in\s+respect\s+"
    r"of\s+the\s+harm\s+caused\s+by\s+the\s+offence\s+in\s+the\s+same\s+manner\s+as\s+"
)
_CODE_CITATIONS = rf"sections?\s+{_PROVISION_CITATION}(?:,\s*{_PROVISION_CITATION})*\s+or\s+{_PROVISION_CITATION}"
_DEATH_OR_LIFE = r"punishable\s+with\s+death\s+or\s+imprisonment\s+for\s+life"


def _protection_enhancement_power(
    graph: _Graph,
    words: _Capture,
    eligibility: Test,
    *other_conditions: Test,
    victim_definition: Test | None = None,
) -> Test:
    knowledge = [
        graph.atom(words[kind], words["timing"], words["victim"])
        for kind in ("knows", "ought")
    ]
    if victim_definition is not None:
        for branch in knowledge:
            graph.mention(branch, words["victim"], target=victim_definition)
    return graph.rule(
        graph.group(
            "all",
            graph.mention(
                graph.atom(words["offender"]), words["offender"], target=eligibility
            ),
            *other_conditions,
            graph.group("any", *knowledge),
        ),
        graph.mention(graph.effect("permit", words["effect"]), words["maximum"]),
        cue=words["cue"],
    )


def _imported_definition(graph: _Graph, passage: _Passage) -> Test:
    words = passage.match(
        r'(?P<term>[“"][^”"\r\n]+[”"])\s+(?P<cue>has\s+the\s+meaning\s+given\s+by)\s+'
        rf"(?P<source>section\s+{_PROVISION_CITATION}\s+of\s+the\s+[^.;\r\n]+)[.;]"
    )
    return graph.mention(
        graph.definition(words["cue"], words["term"], words["source"]), words["source"]
    )


def _group_offence_causing_death(graph: _Graph, sections: _Sections) -> list[Test]:
    offence, sentence, glossary = _require_sections(sections, "1", "2", "3")
    intro, branches, _ = _list_parts(offence, ("a", "b", "c"), nested=True)
    wording = intro.match(
        r"Any\s+person\s+(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+who\s+"
        r"(?P<role>is\s+or\s+acts\s+as\s+a\s+member\s+of\s+(?P<group>a\s+group))\s*[—–:]"
    )
    shared_design = branches[0].match(
        r"(?P<awareness>knowing\s+that\s+the\s+common\s+object\s+of\s+the\s+members\s+of\s+the\s+group\s+is\s+to\s+"
        r"commit\s+an\s+offence\s+under\s+(?P<law>this\s+Code\s+or\s+any\s+written\s+law));"
    )
    risk_clause = branches[1].match(r"(?P<body>[\s\S]+);\s*and")["body"]
    head, routes, _ = _list_parts(risk_clause, ("i", "ii"), marker=_ROMAN)
    knowledge = head.match(r"(?P<mental>knowing\s+that)\s*[—–:]")["mental"]
    likely, use = _list_wording(routes, join="or", final="")
    likely.match(
        r"death\s+or\s+grievous\s+hurt\s+is\s+likely\s+to\s+be\s+caused\s+in\s+furtherance\s+of\s+the\s+group[’']s\s+common\s+object"
    )
    use.match(
        r"a\s+deadly\s+weapon,?\s+or\s+anything\s+which,\s*used\s+as\s+a\s+weapon\s+of\s+offence,\s*is\s+likely\s+to\s+"
        r"cause\s+death,\s*is\s+to\s+be\s+used\s+in\s+any\s+manner\s+against\s+another\s+person\s+in\s+the\s+furtherance\s+of\s+that\s+common\s+object"
    )
    death = branches[2].match(
        r"(?P<death>the\s+death\s+of\s+a\s+person\s+was\s+caused\s+in\s+furtherance\s+of\s+the\s+group[’']s\s+common\s+object)\."
    )["death"]
    imported = glossary.match(
        r"In\s+subsection\s+\(1\),\s*(?P<definition>[“\"]group[”\"]\s+[^;\r\n]+\.)"
    )["definition"]
    group = _imported_definition(graph, imported)
    finding = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(wording["role"]), wording["group"], target=group),
            graph.mention(graph.atom(shared_design["awareness"]), shared_design["law"]),
            graph.group(
                "any", graph.atom(knowledge, likely), graph.atom(knowledge, use)
            ),
            graph.atom(death),
        ),
        graph.effect("state", wording["finding"]),
    )
    sanctions = sentence.match(
        r"(?P<guilty>A\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<ref>subsection\s+\(1\)))\s+"
        r"shall\s+be\s+punished\s+with\s+(?P<combined>(?P<choices>(?P<life>imprisonment\s+for\s+life)\s+or\s+"
        r"(?P<term>imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+to\s+[^,.;\r\n]+)),\s*and\s+"
        r"(?P<caning>shall\s+also\s+be\s+liable\s+to\s+caning))\."
    )
    if not is_complete_penalty_effect(
        "shall be punished with " + sanctions["term"].text
    ):
        raise _Unmatched
    alternatives = graph.sanction_group(
        "one_of",
        sanctions["choices"],
        *(graph.effect("require", sanctions[k]) for k in ("life", "term")),
    )
    penalty = graph.rule(
        graph.mention(
            graph.atom(sanctions["guilty"]), sanctions["ref"], target=finding
        ),
        graph.sanction_group(
            "all_of",
            sanctions["combined"],
            alternatives,
            graph.effect("state", sanctions["caning"]),
        ),
    )
    return [finding, penalty, group]


def _protection_failure_definitions(
    graph: _Graph, passage: _Passage
) -> dict[str, Test]:
    term = r'[“"][^”"\r\n]+[”"]'
    imports = (
        r"(?P<import>has\s+the\s+meaning\s+given\s+by)\s+(?P<cite>section\s+"
        + _PROVISION_CITATION
        + ")"
    )
    wording = passage.match(
        r"In\s+this\s+section\s*[—–:]\s*"
        rf"(?P<worker>{term}),\s*(?P<employer>{term}),\s*(?P<agent>{term})\s+and\s+(?P<member>{term})\s+"
        rf"(?P<shared>have\s+the\s+meanings\s+given\s+by)\s+(?P<section>section\s+{_PROVISION_CITATION});\s*"
        rf"(?P<neglect>{term})\s+{imports};\s*"
        rf"(?P<abuse>{term})\s+(?P<means>means)\s+(?P<abuse_body>abuse\s+caused\s+to\s+a\s+victim\s+by\s+the\s+commission\s+of\s+"
        rf"a\s+sexual\s+offence\s+within\s+the\s+meaning\s+of\s+(?P<procedure>section\s+{_PROVISION_CITATION}\s+of\s+the\s+Criminal\s+Procedure\s+Code\s+\d{{4}}));\s*"
        rf"(?P<vulnerable>{term})\s+(?P<import_v>has\s+the\s+meaning\s+given\s+by)\s+(?P<cite_v>section\s+{_PROVISION_CITATION})\."
    )
    terms = (
        ("worker", "domestic worker"),
        ("employer", "employer"),
        ("agent", "employment agent"),
        ("member", "member of the employer’s household"),
        ("neglect", "neglect"),
        ("abuse", "sexual abuse"),
        ("vulnerable", "vulnerable person"),
    )
    if any(
        wording[k].text[1:-1].casefold().replace("'", "’") != label
        for k, label in terms
    ):
        raise _Unmatched
    return {
        key: graph.mention(
            graph.definition(wording[mode], wording[key], wording[meaning]),
            wording[cite],
        )
        for keys, mode, meaning, cite in (
            (("worker", "employer", "agent", "member"), "shared", "section", "section"),
            (("neglect",), "import", "cite", "cite"),
            (("abuse",), "means", "abuse_body", "procedure"),
            (("vulnerable",), "import_v", "cite_v", "cite_v"),
        )
        for key in keys
    }


def _failure_to_protect_route(
    graph: _Graph,
    provision: _Passage,
    *,
    worker: bool,
    parties: tuple[str, str, str],
    definitions: dict[str, Test],
    unlawful: Test,
    circumstances: Test,
) -> tuple[Test, Test]:
    actor, victim, offender = parties
    head, clauses, _ = _list_parts(provision, tuple("abcde"))
    charge = head.match(
        rf"A\s+person\s+\({actor}\)\s+(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+(?P<cue>if)\s*[—–:]"
    )
    harm, risk, role, inaction, foresee = _list_wording(clauses, join="and")
    category = r"domestic\s+worker" if worker else r"vulnerable\s+person"
    injuries = harm.match(
        rf"(?P<victim>a\s+{category})\s+\({victim}\)\s+suffers\s+(?P<neglect>neglect),\s*hurt,\s*grievous\s+hurt,\s*"
        rf"(?P<abuse>sexual\s+abuse)\s+or\s+any\s+injury\s+to\s+{victim}[’']s\s+mental\s+health\s+"
        rf"as\s+a\s+result\s+of\s+(?P<unlawful>the\s+unlawful\s+act)\s+of\s+another\s+person\s+\({offender}\)"
    )
    awareness = risk.match(
        rf"(?P<actor>{actor})\s+(?P<knew>knew)\s+or\s+(?P<reason>had\s+reason\s+to\s+believe)\s+"
        rf"(?P<risk>that\s+{victim}\s+was\s+at\s+risk\s+of\s+(?:such\s+)?neglect,\s*hurt,\s*grievous\s+hurt,\s*"
        rf"sexual\s+abuse\s+or\s+injury\s+caused\s+by\s+{offender})"
    )
    omission = inaction.match(
        rf"{actor}\s+failed\s+to\s+take\s+such\s+steps\s+as\s+{actor}\s+could\s+reasonably\s+have\s+been\s+expected\s+to\s+"
        rf"take\s+in\s+(?P<context>{actor}[’']s\s+circumstances)\s+to\s+protect\s+{victim}\s+from\s+the\s+risk\s+mentioned\s+in\s+(?P<ref>paragraph\s+\(b\))"
    )
    foresight = foresee.match(
        rf"(?P<event>the\s+act\s+occurred\s+in\s+circumstances\s+of\s+the\s+kind\s+that\s+{actor})\s+"
        r"(?P<actual>foresaw)\s+or\s+(?P<constructive>ought\s+to\s+have\s+foreseen)"
    )
    risky = graph.group(
        "any",
        *(
            graph.atom(awareness["actor"], awareness[k], awareness["risk"])
            for k in ("knew", "reason")
        ),
    )
    if worker:
        relationship = role.match(
            rf"(?P<actor>{actor}\s+was)\s+(?P<timing>at\s+the\s+time\s+of\s+the\s+risk\s+mentioned\s+in\s+(?P<ref>paragraph\s+\(b\)))\s+"
            rf"(?P<employer>the\s+employer\s+of\s+{victim}),\s*(?P<member>a\s+member\s+of\s+{victim}[’']s\s+employer[’']s\s+household)\s+"
            rf"or\s+(?P<agent>an\s+employment\s+agent\s+of\s+{victim})"
        )
        roles = graph.group(
            "any",
            *(
                graph.mention(
                    graph.mention(
                        graph.atom(
                            relationship["actor"],
                            relationship["timing"],
                            relationship[k],
                        ),
                        relationship[k],
                        target=definitions[k],
                    ),
                    relationship["ref"],
                    target=risky,
                )
                for k in ("employer", "member", "agent")
            ),
        )
    else:
        relationship = role.match(
            rf"{actor}\s+had,\s*at\s+the\s+time\s+of\s+the\s+risk\s+mentioned\s+in\s+(?P<ref>paragraph\s+\(b\)),\s*"
            rf"the\s+custody,\s*charge\s+or\s+care\s+of\s+{victim}"
        )
        roles = graph.mention(graph.atom(role), relationship["ref"], target=risky)
    result = graph.atom(harm)
    for key, target in (
        ("victim", definitions["worker" if worker else "vulnerable"]),
        ("unlawful", unlawful),
        ("neglect", definitions["neglect"]),
        ("abuse", definitions["abuse"]),
    ):
        graph.mention(result, injuries[key], target=target)
    steps = graph.mention(graph.atom(inaction), omission["ref"], target=risky)
    graph.mention(steps, omission["context"], target=circumstances)
    finding = graph.rule(
        graph.group(
            "all",
            result,
            risky,
            roles,
            steps,
            graph.group(
                "any",
                *(
                    graph.atom(foresight["event"], foresight[k])
                    for k in ("actual", "constructive")
                ),
            ),
        ),
        graph.effect("state", charge["finding"]),
        cue=charge["cue"],
    )
    return finding, steps


def _failure_to_protect_penalty(graph: _Graph, sections: _Sections) -> list[Test]:
    domestic, vulnerable, unlawful, context, punishment, glossary = _require_sections(
        sections, "1", "2", "3", "4", "5", "6"
    )
    opening = re.match(
        r"A\s+person\s+\(([A-Z])\)\s+[^\r\n]+\r?\n[^\r\n]+\(([A-Z])\)\s+suffers[^\r\n]+\(([A-Z])\)",
        domestic.text,
    )
    if opening is None or len(set(opening.groups())) != 3:
        raise _Unmatched
    actor, victim, offender = opening.groups()
    head, branches, _ = _list_parts(unlawful, tuple("abcde"))
    wording = head.match(
        r'For\s+the\s+purposes\s+of\s+this\s+section,\s*(?P<scope>(?P<term>[“"]unlawful\s+act[”"])),\s*'
        rf"(?P<except>other\s+than)\s+(?P<own>an\s+act\s+by\s+{actor}),\s*is\s+"
        rf"(?P<ordinary>one\s+that\s+constitutes\s+an\s+offence\s+that\s+causes\s+neglect,\s*hurt,\s*grievous\s+hurt\s+or\s+"
        rf"sexual\s+abuse\s+to\s+{victim}\s+or\s+injury\s+to\s+{victim}[’']s\s+mental\s+health)\s+or\s+"
        r"(?P<deemed>would\s+constitute\s+such\s+an\s+offence\s+but\s+for\s+being\s+the\s+act\s+of)\s*[—–:]"
    )
    definition = _unlawful_act_from_alternatives(graph, wording, branches, final=r"\.")
    background = context.match(
        rf"(?P<term>{actor}[’']s\s+circumstances)\s+mentioned\s+in\s+(?P<references>subsections\s+\(1\)\(d\)\s+and\s+\(2\)\(d\)),\s*"
        rf"(?P<includes>include\s+but\s+is\s+not\s+limited\s+to)\s+(?P<meaning>{actor}[’']s\s+past\s+or\s+present\s+experiences\s+of\s+suffering\s+"
        rf"neglect,\s*hurt,\s*grievous\s+hurt,\s*sexual\s+abuse\s+or\s+any\s+injury\s+to\s+{actor}[’']s\s+mental\s+health\s+"
        rf"as\s+a\s+result\s+of\s+(?P<act>an\s+unlawful\s+act)\s+by\s+{offender})\."
    )
    context_def = graph.mention(
        graph.definition(
            background["includes"],
            background["term"],
            background["meaning"],
            mode="includes",
        ),
        background["act"],
        target=definition,
    )
    definitions = _protection_failure_definitions(graph, glossary)
    routes = [
        _failure_to_protect_route(
            graph,
            passage,
            worker=worker,
            parties=(actor, victim, offender),
            definitions=definitions,
            unlawful=definition,
            circumstances=context_def,
        )
        for worker, passage in ((True, domestic), (False, vulnerable))
    ]
    lead, penalties, _ = _list_parts(punishment, ("a", "b"))
    convicted = lead.match(
        r"(?P<guilty>Any\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<refs>subsection\s+\(1\)\s+or\s+\(2\)))\s+"
        r"(?P<conviction>shall\s+on\s+conviction)\s*[—–:]"
    )
    death, other = _list_wording(penalties, join="and")
    death_penalty = death.match(
        r"(?P<death>in\s+the\s+case\s+where\s+death\s+is\s+caused\s+to\s+the\s+domestic\s+worker\s+or\s+vulnerable\s+person),\s*"
        r"(?P<term>be\s+punished\s+with\s+.+)"
    )
    other_penalty = other.match(
        r"(?P<other>in\s+any\s+other\s+case),\s*(?P<term>be\s+punished\s+with\s+.+)"
    )
    if any(
        not is_complete_penalty_effect("shall " + branch["term"].text)
        for branch in (death_penalty, other_penalty)
    ):
        raise _Unmatched
    for _, steps in routes:
        graph.mention(context_def, background["references"], target=steps)
    findings = [finding for finding, _ in routes]
    sentences = []
    for terms in (death_penalty, other_penalty):
        offender_found = graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(convicted["guilty"]), convicted["refs"], target=finding
                )
                for finding in findings
            ),
        )
        event = graph.atom(death_penalty["death"])
        if terms is other_penalty:
            event = graph.negate(other_penalty["other"], event)
        sentences.append(
            graph.rule(
                graph.group("all", offender_found, event),
                graph.effect("require", convicted["conviction"], terms["term"]),
            )
        )
    return [*findings, *sentences, definition, context_def, *definitions.values()]


def _relational_definition(graph: _Graph, wording: _Passage) -> tuple[Test, _Capture]:
    words = wording.match(
        r'(?P<term>[“"][^”"\r\n]+[”"])(?:,\s*(?P<relation>in\s+relation\s+to\s+[^,]+),)?\s+'
        r"(?P<mode>means|includes)\s+(?P<body>[^.;\r\n]+)[.;]"
    )
    scope = (
        (words["term"], words["relation"])
        if words.match["relation"]
        else (words["term"],)
    )
    anchor = words["mode"]
    try:
        graph.evidence(anchor)
    except _Unmatched:
        anchor = wording
    definition = graph.definition(
        anchor,
        scope,
        words["body"],
        mode="includes" if words["mode"].text.casefold() == "includes" else "means",
    )
    return definition, words


def _offence_alternative_branches(
    graph: _Graph, clauses: tuple[_Passage, ...], object_definition: Test
) -> dict[str, Test]:
    def object_test(phrase: _Passage, *details: _Passage) -> Test:
        mention = re.search(r"\b(?:any|the)\s+obscene\s+object\b", phrase.text, re.I)
        if mention is None:
            raise _Unmatched
        return graph.mention(
            graph.atom(phrase, *details),
            phrase.slice(*mention.span()),
            target=object_definition,
        )

    branches = {}
    for label, clause in zip("abcdef", clauses, strict=True):
        if label in "cd":
            intro, alternatives, _ = _list_parts(clause, ("i", "ii"), marker=_ROMAN)
            common = intro.match(r"(?P<body>[^\r\n.;]+?)\s*[—–:]")["body"]
            routes = _list_wording(alternatives, join="or", final=";")
            for ordinal, route in zip(("i", "ii"), routes, strict=True):
                branches[f"({label})({ordinal})"] = object_test(common, route)
            branches[f"({label})"] = graph.group(
                "any", *(branches[f"({label})({ordinal})"] for ordinal in ("i", "ii"))
            )
        else:
            ending = {"e": r";\s*or", "f": ","}.get(label, ";")
            body = clause.match(r"(?P<body>[^.;\r\n]+)" + ending)["body"]
            branches[f"({label})"] = (
                graph.atom(body) if label == "f" else object_test(body)
            )
    return branches


def _enhanced_offence_branches(
    graph: _Graph, clauses: tuple[_Passage, ...], bases: dict[str, Test]
) -> Test:
    alternatives: list[Test] = []
    cues: list[Evidence] = []
    for label, clause in zip("abcdefgh", clauses, strict=True):
        terminal = r"\." if label == "h" else ";"
        initial = (
            r"for\s+an\s+offence\s+under\s+(?P<citation>subsection\s+\(1\)(?P<key>\([a-f]\)(?:\(ii?\))?))\s*[—–:]\s*"
            r"(?P<if>if)\s+"
        )
        target: Test
        if label == "g":
            preamble, nested, _ = _list_parts(clause, ("i", "ii"), marker=_ROMAN)
            words = preamble.match(initial + r"(?P<test>[^.;\r\n]+?)\s*[—–:]")
            tests = _list_wording(nested, join="or", final=terminal)
            target = graph.group(
                "any", *(graph.atom(words["test"], test) for test in tests)
            )
        else:
            words = clause.match(initial + r"(?P<test>[^.;\r\n]+)" + terminal)
            target = graph.atom(words["test"])
        if words["key"].text not in bases:
            raise _Unmatched
        alternatives.append(
            graph.group(
                "all",
                graph.mention(
                    graph.atom(words["citation"]),
                    words["citation"],
                    target=bases[words["key"].text],
                ),
                target,
            )
        )
        cues.append(graph.evidence(words["if"]))
    condition, evidence = graph.group("any", *alternatives)
    return condition, (*cues, *evidence)


def _obscene_object_definitions(
    graph: _Graph, provision: _Passage, scope: _Passage
) -> tuple[Test, Test, Test, _Capture]:
    scopes = r"For\s+the\s+purposes\s+of\s+this\s+section\s+and\s+(?P<citations>sections\s+{number}\s+and\s+{number})".format(
        number=_SECTION_NUMBER
    )
    glossary = provision.match(
        scopes
        + r'\s*[—–:]\s*(?P<object>[“"]object[”"])\s+(?P<includes>includes)\s+(?P<object_body>[^.;\r\n]+);\s*'
        r'(?P<obscene>[“"]obscene\s+object[”"])\s+(?P<means>means)\s+(?P<obscene_body>[^.;\r\n]+)\.'
    )
    rule, exception = _split_unnumbered_tail(scope, r"Exception\.[^\S\r\n]*[—–]")
    authorisation = rule.match(
        scopes
        + r",\s*(?P<result>an\s+object\s+shall\s+be\s+deemed\s+not\s+to\s+be\s+obscene)\s+(?P<if>if)\s+"
        r"(?P<authority>the\s+sale,\s*letting\s+to\s+hire,\s*distribution,\s*exhibition,\s*circulation,\s*import,\s*export\s+or\s+conveyance\s+of,\s*"
        r"or\s+any\s+other\s+dealing\s+in,\s*the\s+object\s+is\s+authorised\s+by\s+or\s+under\s+(?P<law>any\s+written\s+law))\."
    )
    limit = exception.match(
        rf"(?P<cue>Exception\.[^\S\r\n]*[—–])\s*This\s+section\s+and\s+(?P<related>section\s+{_SECTION_NUMBER})\s+do\s+not\s+extend\s+to\s+"
        r"(?P<religious>any\s+book,\s*pamphlet,\s*writing,\s*drawing\s+or\s+painting\s+kept\s+or\s+used\s+bona\s+fide\s+for\s+religious\s+purposes),\s*or\s+"
        r"(?P<representation>any\s+representation\s+sculptured,\s*engraved,\s*painted\s+or\s+otherwise\s+represented\s+on\s+or\s+in\s+any\s+temple,\s*"
        r"or\s+on\s+any\s+car\s+used\s+for\s+the\s+conveyance\s+of\s+idols,\s*or\s+kept\s+or\s+used\s+for\s+any\s+religious\s+purpose)\."
    )
    obj = graph.mention(
        graph.definition(
            glossary["includes"],
            glossary["object"],
            glossary["object_body"],
            mode="includes",
        ),
        glossary["citations"],
    )
    qualified = graph.rule(
        graph.mention(graph.atom(authorisation["authority"]), authorisation["law"]),
        graph.mention(
            graph.effect("state", authorisation["result"]), authorisation["citations"]
        ),
        cue=authorisation["if"],
    )
    obscene = graph.mention(
        graph.definition(
            glossary["means"], glossary["obscene"], glossary["obscene_body"]
        ),
        glossary["citations"],
    )
    graph.mention(obscene, glossary["obscene"], target=obj)
    graph.mention(obscene, glossary["obscene"], target=qualified)
    return obj, obscene, qualified, limit


def _split_unnumbered_tail(passage: _Passage, label: str) -> tuple[_Passage, _Passage]:
    marker = re.search(r"(?m)^[^\S\r\n]*(?=" + label + ")", passage.text)
    if marker is None:
        raise _Unmatched
    return passage.slice(0, marker.start()), passage.slice(marker.end())


_OBSCENE_UNDERAGE_IMAGE = (
    r"the\s+obscene\s+object(?:\s+mentioned\s+in\s+that\s+subsection)?\s+depicts\s+an\s+image\s+of\s+a\s+person\s+"
    r"who\s+is,\s*or\s+who\s+appears\s+to\s+a\s+reasonable\s+observer\s+to\s+be,\s*or\s+(?:who\s+)?is\s+implied\s+to\s+be,\s*below\s+[1-9]\d?\s+years\s+of\s+age"
)


def _obscene_enhanced_punishment(graph: _Graph, wording: _Passage) -> Test:
    if is_complete_penalty_effect(wording.text):
        return graph.effect("require", wording)
    words = wording.match(
        r"(?P<prison>shall\s+be\s+punished\s+with\s+imprisonment\s+for\s+a\s+term\s+[^,.;]+),\s*and\s+"
        r"(?P<fine>shall\s+also\s+be\s+liable\s+to\s+(?:a\s+)?fine)"
    )
    if not is_complete_penalty_effect(words["prison"].text):
        raise _Unmatched
    return graph.sanction_group(
        "all_of",
        wording,
        graph.effect("require", words["prison"]),
        graph.effect("state", words["fine"]),
    )


def _obscene_object_offences(graph: _Graph, sections: _Sections) -> list[Test]:
    ordinary, electronic, underage, repeated, glossary, scope = _require_sections(
        sections, "1", "1A", "1B", "1C", "2", "3"
    )
    obj, obscene, qualified, limits = _obscene_object_definitions(
        graph, glossary, scope
    )

    def religious_qualifier(rule: Test) -> Test:
        return graph.exception(
            rule,
            limits["cue"],
            graph.group(
                "any",
                graph.mention(graph.atom(limits["religious"]), limits["related"]),
                graph.atom(limits["representation"]),
            ),
        )

    lead, branches, _ = _list_parts(ordinary, tuple("abcdef"), nested=True)
    lead.match(r"Whoever\s*[—–:]")
    finale = branches[-1].match(
        r"(?P<branch>[^\r\n]+,)\s*\r?\n\s*(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+and\s+"
        r"(?P<penalty>shall\s+(?P<conviction>on\s+conviction)\s+be\s+punished\s+with\s+[^.;\r\n]+)\."
    )
    bases = _offence_alternative_branches(
        graph, (*branches[:-1], finale["branch"]), obscene
    )
    arms = graph.group("any", *(bases[f"({key})"] for key in "abcdef"))
    finding = religious_qualifier(
        graph.rule(arms, graph.effect("state", finale["finding"]))
    )

    lead, clauses, _ = _list_parts(electronic, tuple("abcdefgh"), nested=True)
    e = lead.match(
        r"(?P<subject>Subject\s+to\s+(?P<override>subsection\s+\(1B\)\(a\))),\s*(?P<guilty>a\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<ref>subsection\s+\(1\)))\s+"
        r"(?P<modal>shall),\s*(?P<cases>in\s+the\s+following\s+cases)\s+(?P<penalty>be\s+punished\s+with\s+[^.;\r\n]+):"
    )
    electronic_arms = _enhanced_offence_branches(graph, clauses, bases)

    lead, cases, _ = _list_parts(underage, ("a", "b"))
    age = lead.match(
        r"(?P<guilty>A\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<ref>subsection\s+\(1\)))\s+"
        r"(?P<case>in\s+the\s+case\s+where)\s+(?P<image>"
        + _OBSCENE_UNDERAGE_IMAGE
        + r")\s*[—–:]"
    )
    special, ordinary_image = _list_wording(cases, join="or")
    elevated = special.match(
        r"(?P<condition>in\s+the\s+case\s+of\s+any\s+offence\s+under\s+subsection\s+\(1\)[^\r\n]+?\s+for\s+any\s+act\s+mentioned\s+in\s+"
        r"(?P<ref>paragraph\s+\(a\)[^\r\n]+?\s+of\s+subsection\s+\(1A\)))\s*[—–:]\s*(?P<penalty>shall\s+be\s+punished\s+with\s+.+)"
    )
    standard = ordinary_image.match(
        r"(?P<otherwise>in\s+any\s+other\s+case)\s*[—–:]\s*(?P<penalty>shall\s+be\s+punished\s+with\s+.+)"
    )
    age_rules = []
    for words in (elevated, standard):
        special_case = graph.mention(
            graph.atom(elevated["condition"]), elevated["ref"], target=electronic_arms
        )
        age_rules.append(
            graph.rule(
                graph.group(
                    "all",
                    graph.mention(
                        graph.atom(age["guilty"]), age["ref"], target=finding
                    ),
                    graph.mention(
                        graph.atom(age["image"]), age["image"], target=obscene
                    ),
                    special_case
                    if words is elevated
                    else graph.negate(words["otherwise"], special_case),
                ),
                _obscene_enhanced_punishment(graph, words["penalty"]),
            )
        )
    if not is_complete_penalty_effect("shall " + e["penalty"].text):
        raise _Unmatched
    electronic_sentence = graph.subject_to(
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(e["guilty"]), e["ref"], target=finding),
                electronic_arms,
            ),
            graph.effect("require", e["modal"], e["penalty"]),
        ),
        e["subject"],
        e["override"],
        restriction=age_rules[0],
    )
    exceptional_image = graph.mention(
        graph.atom(age["image"]), age["case"], target=age_rules[0]
    )
    graph.mention(exceptional_image, age["case"], target=age_rules[1])
    general_penalty = graph.rule(
        graph.group(
            "all",
            graph.mention(
                graph.atom(finale["conviction"]), finale["finding"], target=finding
            ),
            graph.negate(
                e["cases"],
                graph.mention(
                    graph.atom(e["cases"]), e["cases"], target=electronic_sentence
                ),
            ),
            graph.negate(age["case"], exceptional_image),
        ),
        graph.effect("require", finale["penalty"]),
    )

    lead, cases, _ = _list_parts(repeated, ("a", "b"))
    repeats = lead.match(
        r"Whoever,\s*(?P<occasions>on\s+[1-9]\d*\s+or\s+more\s+occasions),\s*"
        r"(?P<act>sells,\s*lets\s+to\s+hire,\s*distributes,\s*publicly\s+exhibits\s+or\s+puts\s+into\s+circulation,\s*by\s+electronic\s+means,\s*"
        r"(?P<object>any\s+obscene\s+object)),\s*(?P<people>to\s+a\s+total\s+number\s+of\s+[1-9]\d*\s+or\s+more\s+individuals),\s*"
        r"(?P<offence>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+and\s+(?P<on>on\s+conviction)\s*[—–:]"
    )
    first, remainder = _list_wording(cases, join="or")
    image = first.match(
        r"(?P<if>if)\s+(?P<image>"
        + _OBSCENE_UNDERAGE_IMAGE
        + r")\s*[—–:]\s*(?P<penalty>shall\s+be\s+punished\s+with\s+.+)"
    )
    residual = remainder.match(
        r"(?P<otherwise>in\s+any\s+other\s+case)\s*[—–:]\s*(?P<penalty>shall\s+be\s+punished\s+with\s+.+)"
    )
    repeat_finding = religious_qualifier(
        graph.rule(
            graph.group(
                "all",
                graph.atom(repeats["occasions"]),
                graph.mention(
                    graph.atom(repeats["act"]), repeats["object"], target=obscene
                ),
                graph.atom(repeats["people"]),
            ),
            graph.effect("state", repeats["offence"]),
        )
    )
    for label, clause in (("e", branches[-2]), ("f", finale["branch"])):
        citation = re.search(
            r"\ban\s+offence\s+under\s+this\s+section\b", clause.text, re.I
        )
        if citation is None:
            raise _Unmatched
        for root in (finding, repeat_finding):
            graph.mention(
                bases[f"({label})"], clause.slice(*citation.span()), target=root
            )
    repeat_rules = []
    for words in (image, residual):
        depicts = graph.mention(
            graph.atom(image["image"]), image["image"], target=obscene
        )
        repeat_rules.append(
            graph.rule(
                graph.group(
                    "all",
                    graph.mention(
                        graph.atom(repeats["on"]), repeats["on"], target=repeat_finding
                    ),
                    depicts
                    if words is image
                    else graph.negate(words["otherwise"], depicts),
                ),
                _obscene_enhanced_punishment(graph, words["penalty"]),
                cue=image["if"] if words is image else None,
            )
        )
    return [
        finding,
        general_penalty,
        electronic_sentence,
        *age_rules,
        repeat_finding,
        *repeat_rules,
        obj,
        obscene,
        qualified,
    ]


def _penalties_by_outcome(
    graph: _Graph,
    punishment: _Passage,
    outcomes: dict[str, Test],
    *,
    act_extension: Test | None = None,
) -> list[Test]:
    lead, branches, _ = _lettered_list(punishment)
    opening = lead.match(
        r"(?P<guilty>Any\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<ref>subsection\s+\(1\))"
        r"(?:\s+or\s+(?P<extension>\(2\)))?)\s+(?P<conviction>shall\s+on\s+conviction\s+be\s+punished)\s*[—–:]"
    )
    if opening.match["extension"] and act_extension is None:
        raise _Unmatched
    covered = set()
    sentences = []
    for branch in _list_wording(branches, join="and"):
        words = branch.match(
            r"(?P<scope>in\s+the\s+case\s+of\s+an\s+offence\s+under\s+(?P<primary>subsection\s+\(1\)\((?P<first>[a-z])\))"
            r"(?:\s+or\s+(?P<alternative>\((?P<second>[a-z])\)))?),\s*(?P<sentence>with\s+[^.;\r\n]+)"
        )
        if not is_complete_penalty_effect(
            "shall be punished " + words["sentence"].text
        ):
            raise _Unmatched
        routes = []
        for label, mention in (("first", "primary"), ("second", "alternative")):
            if not words.match[label]:
                continue
            key = words[label].text
            if key not in outcomes or key in covered:
                raise _Unmatched
            covered.add(key)
            routes.append(
                graph.mention(
                    graph.atom(words[mention]), words[mention], target=outcomes[key]
                )
            )
        guilty = graph.atom(opening["guilty"])
        if opening.match["extension"]:
            graph.mention(guilty, opening["extension"], target=act_extension)
        sentences.append(
            graph.rule(
                graph.group(
                    "all",
                    guilty,
                    graph.group("any", *routes) if len(routes) > 1 else routes[0],
                ),
                graph.effect("require", opening["conviction"], words["sentence"]),
            )
        )
    if covered != outcomes.keys():
        raise _Unmatched
    return sentences


def _consequence_findings(
    graph: _Graph,
    head: _Capture,
    outcomes: tuple[_Passage, ...],
    condition: Callable[[], list[Test]],
    *,
    explicit_if: bool = False,
) -> dict[str, Test]:
    return {
        chr(ord("a") + index): graph.rule(
            graph.group("all", *condition(), graph.atom(outcome)),
            graph.effect("state", head["finding"]),
            cue=head["cue"] if explicit_if else None,
        )
        for index, outcome in enumerate(outcomes)
    }


def _rash_act_consequence_tiers(graph: _Graph, sections: _Sections) -> list[Test]:
    if tuple(sections) not in (("1", "2", "3"), ("1", "2", "3", "4")):
        raise _Unmatched
    provision, inclusion, punishment, *glossary = sections.values()
    intro, outcomes, _ = _list_parts(provision, tuple("abcde"))
    substance = r"dangerous\s+or\s+harmful\s+substance"
    machine = r"machinery\s+in\s+the\s+person[’']s\s+possession\s+or\s+under\s+the\s+person[’']s\s+care"
    wording = intro.match(
        r"A\s+person\s+(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+who\s+(?P<does>does),\s*"
        rf"(?P<with>with\s+any\s+(?P<material>{substance}|{machine})),\s*(?P<act>any\s+act)\s+so\s+"
        r"(?P<rash>rashly)\s+or\s+(?P<negligent>negligently)\s+as\s*[—–:]"
    )
    material = wording["material"]
    if bool(glossary) != bool(re.fullmatch(substance, material.text, re.I)):
        raise _Unmatched
    caught = inclusion.match(
        r"In\s+(?P<scope>subsection\s+\(1\)),\s*(?P<term>an\s+act)\s+(?P<includes>includes)\s+"
        rf"(?P<meaning>an\s+omission\s+to\s+take\s+such\s+measure\s+with\s+any\s+(?P<object>{substance}|{machine})"
        r"(?:\s+in\s+a\s+person[’']s\s+possession)?\s+as\s+is\s+sufficient\s+to\s+guard\s+against\s+any\s+probable\s+danger\s+"
        r"to\s+human\s+life,\s*grievous\s+hurt\s+or\s+hurt\s+from\s+such\s+(?:substance|machinery))\."
    )
    if material.text.casefold().split() != caught["object"].text.casefold().split():
        raise _Unmatched
    omission = graph.definition(
        caught["includes"], caught["term"], caught["meaning"], mode="includes"
    )
    definitions = [omission]
    material_definition = None
    if glossary:
        words = glossary[0].match(
            rf'In\s+this\s+section,\s*(?P<term>[“"]{substance}[”"])\s+(?P<includes>includes)\s+'
            r"(?P<scope>fire\s+or\s+any\s+thing\s+or\s+matter\s+that\s+is\s+likely\s+to\s+cause\s+fire)\."
        )
        material_definition = graph.definition(
            words["includes"], words["term"], words["scope"], mode="includes"
        )
        graph.mention(omission, caught["object"], target=material_definition)
        definitions.append(material_definition)

    def conditions() -> list[Test]:
        with_ = graph.atom(wording["with"])
        if material_definition is not None:
            graph.mention(with_, material, target=material_definition)
        return [
            with_,
            graph.mention(
                graph.atom(wording["does"], wording["act"]),
                wording["act"],
                target=omission,
            ),
            graph.group(
                "any", graph.atom(wording["rash"]), graph.atom(wording["negligent"])
            ),
        ]

    facts = _list_wording(outcomes, join="or")
    if any(
        not re.match(
            r"to\s+(?:be\s+likely\s+to\s+cause|endanger|cause)\b", fact.text, re.I
        )
        for fact in facts
    ):
        raise _Unmatched
    findings = _consequence_findings(graph, wording, facts, conditions)
    return [
        *findings.values(),
        *_penalties_by_outcome(graph, punishment, findings, act_extension=omission),
        *definitions,
    ]


def _negligent_omission_consequence_tiers(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    provision, punishment = _require_sections(sections, "1", "2")
    intro, outcomes, _ = _lettered_list(provision)
    if len(outcomes) not in (2, 4):
        raise _Unmatched
    wording = intro.match(
        r"A\s+person\s+(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+who,?\s*"
        r"(?:(?P<building>in\s+pulling\s+down\s+or\s+repairing\s+any\s+building),\s*)?"
        r"(?P<knowing>knowingly)\s+or\s+(?P<negligent>negligently)\s+"
        r"(?P<omits>omits\s+to\s+take\s+such\s+measure)\s+(?:(?P<animal>with\s+any\s+animal)\s+)?"
        r"(?P<protection>as\s+is\s+sufficient\s+to\s+guard\s+against\s+any\s+probable\s+danger\s+to\s+human\s+life"
        r"(?:\s+from\s+the\s+fall\s+of\s+that\s+building\s+or\s+any\s+part\s+of\s+the\s+building|"
        r",\s*or\s+any\s+probable\s+danger\s+of\s+grievous\s+hurt\s+from\s+such\s+animal))\s+and\s+such\s+omission\s*[—–:]"
    )
    if bool(wording.match["building"]) == bool(wording.match["animal"]):
        raise _Unmatched
    context = wording["building"] if wording.match["building"] else wording["animal"]
    if (
        not wording["protection"]
        .text.casefold()
        .endswith("building" if wording.match["building"] else "animal")
    ):
        raise _Unmatched

    def conditions() -> list[Test]:
        return [
            graph.atom(context),
            graph.group(
                "any", graph.atom(wording["knowing"]), graph.atom(wording["negligent"])
            ),
            graph.atom(wording["omits"], wording["protection"]),
        ]

    facts = _list_wording(outcomes, join="or")
    if any(
        not re.match(
            r"(?:is\s+likely\s+to\s+cause|endangers|causes)\b", fact.text, re.I
        )
        for fact in facts
    ):
        raise _Unmatched
    findings = _consequence_findings(graph, wording, facts, conditions)
    return [*findings.values(), *_penalties_by_outcome(graph, punishment, findings)]


def _fire_consequence_tiers(graph: _Graph, sections: _Sections) -> list[Test]:
    provision, punishment = _require_sections(sections, "1", "2")
    intro, outcomes, _ = _list_parts(provision, tuple("abcdef"))
    wording = intro.match(
        r"Whoever,\s*(?P<material>with\s+any\s+fire\s+or\s+any\s+thing\s+that\s+is\s+likely\s+to\s+cause\s+fire),\s*"
        r"(?P<rash>rashly)\s+or\s+(?P<negligent>negligently)\s+(?P<causes>causes)\s+or\s+"
        r"(?P<contributes>substantially\s+contributes\s+to\s+the\s+risk\s+of\s+causing)\s+(?P<fire>a\s+fire),\s*"
        r"(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+(?P<cue>if)\s+(?P<occurred>such\s+fire\s+occurs)\s+"
        r"and\s+any\s+of\s+the\s+following\s+applies:"
    )

    def conditions() -> list[Test]:
        return [
            graph.atom(wording["material"]),
            graph.group(
                "any", graph.atom(wording["rash"]), graph.atom(wording["negligent"])
            ),
            graph.group(
                "any",
                *(
                    graph.atom(wording[way], wording["fire"])
                    for way in ("causes", "contributes")
                ),
            ),
            graph.atom(wording["occurred"]),
        ]

    facts = _list_wording(outcomes)
    if any(
        not re.match(
            r"that\s+fire\s+(?:is\s+likely|endangers|causes)\b", fact.text, re.I
        )
        for fact in facts
    ):
        raise _Unmatched
    findings = _consequence_findings(
        graph, wording, facts, conditions, explicit_if=True
    )
    return [*findings.values(), *_penalties_by_outcome(graph, punishment, findings)]


_GUILT_AND_CONVICTION = (
    r"(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+and\s+"
    r"(?P<penalty>shall\s+(?P<conviction>on\s+conviction)\s+be\s+punished\s+with\s+(?P<sanctions>[^.;\r\n]+))\."
)
_PERCEIVED_HARM = (
    r"likely\s+to\s+cause\s+hurt\s+or\s+damage\s+to\s+property\s+by\s+any\s+means"
)
_OBJECT_LOCATION = r"in\s+any\s+place\s+or\s+location\s+or\s+in\s+any\s+conveyance\s+or\s+means\s+of\s+transportation"


def _sentence_on_conviction(graph: _Graph, words: _Capture, finding: Test) -> Test:
    if not is_complete_penalty_effect(
        "shall be punished with " + words["sanctions"].text
    ):
        raise _Unmatched
    convicted = graph.mention(
        graph.atom(words["conviction"]), words["conviction"], target=finding
    )
    return graph.rule(convicted, graph.effect("require", words["penalty"]))


def _false_danger_report(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, branches, _ = _list_parts(passage, ("a", "b"))
    communication = lead.match(
        r"Any\s+person\s+who\s+(?P<direct>transmits\s+or\s+communicates)\s+or\s+"
        r"(?P<indirect>causes\s+to\s+be\s+transmitted\s+or\s+communicated)\s+(?P<information>information)\s*[—–:]"
    )
    statement = branches[0].match(
        rf"(?P<presence>which\s+contains\s+a\s+reference\s+to\s+the\s+presence\s+{_OBJECT_LOCATION}\s+"
        rf"of\s+any\s+thing\s+that\s+is\s+{_PERCEIVED_HARM});\s*and"
    )
    words = branches[1].match(
        r"(?P<knowledge>that\s+person\s+knows\s+that\s+such\s+reference\s+is)\s+(?P<false>false)\s+or\s+"
        r"(?P<fabricated>fabricated),\s*\r?\n\s*" + _GUILT_AND_CONVICTION
    )
    condition = graph.group(
        "all",
        graph.group(
            "any",
            *(
                graph.atom(communication[role], communication["information"])
                for role in ("direct", "indirect")
            ),
        ),
        graph.atom(statement["presence"]),
        graph.group(
            "any",
            *(
                graph.atom(words["knowledge"], words[form])
                for form in ("false", "fabricated")
            ),
        ),
    )
    finding = graph.rule(condition, graph.effect("state", words["finding"]))
    return [finding, _sentence_on_conviction(graph, words, finding)]


def _induced_danger_belief(graph: _Graph, sections: _Sections) -> list[Test]:
    provision, clarification = _require_sections(sections, "1", "2")
    lead, branches, _ = _list_parts(provision, ("a", "b"))
    scope = lead.match(
        r"Any\s+person(?:\s+\((?P<letter>[A-Z])\))?\s+who\s+(?:(?P<intent>intentionally)\s+and\s+)?"
        r"(?P<without>without\s+(?P<excuse>reasonable\s+excuse))\s*[—–:]"
    )
    place = branches[0].match(
        rf"(?P<place>places\s+any\s+thing\s+{_OBJECT_LOCATION});\s*or"
    )["place"]
    words = branches[1].match(
        r"(?P<send>sends\s+any\s+thing\s+from\s+one\s+place\s+to\s+another\s+place\s+by\s+post,\s*courier\s+or\s+any\s+other\s+means),\s*\r?\n\s*"
        r"(?:(?P<targeted>with\s+the\s+intention\s+\(in\s+either\s+case\)\s+of\s+inducing\s+in\s+one\s+or\s+more\s+other\s+persons\s+a\s+belief)|"
        r"(?P<risk>knowing\s+that\s+there\s+is\s+a\s+real\s+risk\s+\(in\s+either\s+case\)\s+that\s+one\s+or\s+more\s+persons\s+would\s+believe))\s+"
        rf"(?P<belief>that\s+this\s+thing\s+is\s+{_PERCEIVED_HARM}),\s*"
        + _GUILT_AND_CONVICTION
    )
    knowledge = bool(words.match["risk"])
    if knowledge != bool(scope.match["intent"]) or knowledge == bool(
        scope.match["letter"]
    ):
        raise _Unmatched
    mental = graph.atom(words["risk" if knowledge else "targeted"], words["belief"])
    facts = [graph.group("any", graph.atom(place), graph.atom(words["send"])), mental]
    if knowledge:
        facts.insert(0, graph.atom(scope["intent"]))
        note = clarification.match(
            r"To\s+avoid\s+doubt,\s*(?P<clarity>it\s+is\s+not\s+necessary\s+for\s+the\s+accused\s+person\s+to\s+have\s+any\s+particular\s+"
            r"person\s+or\s+persons\s+in\s+mind\s+as\s+being\s+at\s+risk\s+of\s+having\s+the\s+belief\s+mentioned\s+in\s+(?P<cite>subsection\s+\(1\)))\."
        )
    else:
        letter = scope["letter"].text
        note = clarification.match(
            r"For\s+the\s+purposes\s+of\s+subsection\s+\(1\)\s+and\s+to\s+avoid\s+doubt,\s*"
            rf"(?P<clarity>it\s+is\s+not\s+necessary\s+for\s+{letter}\s+to\s+have\s+any\s+particular\s+person\s+or\s+persons\s+in\s+mind\s+as\s+"
            r"being\s+induced\s+to\s+have\s+the\s+belief\s+mentioned\s+in\s+(?P<cite>subsection\s+\(1\)))\."
        )
    finding = graph.exception(
        graph.rule(graph.group("all", *facts), graph.effect("state", words["finding"])),
        scope["without"],
        graph.mention(graph.atom(scope["excuse"]), scope["excuse"]),
    )
    clarification_rule = graph.mention(
        graph.effect("state", note["clarity"]), note["cite"], target=mental
    )
    return [finding, _sentence_on_conviction(graph, words, finding), clarification_rule]


def _public_order_material(graph: _Graph, sections: _Sections) -> list[Test]:
    distribution, production, conviction, definition = _require_sections(
        sections, "1", "2", "3", "4"
    )
    counselling = r"counselling\s+disobedience\s+to\s+the\s+law\s+or\s+to\s+a\s+lawful\s+order\s+of\s+a\s+public\s+servant"
    definition_words = definition.match(
        rf'In\s+subsection\s+\(1\),\s*(?P<term>[“"]{counselling}[”"])\s+(?P<includes>includes\s+\(but\s+is\s+not\s+limited\s+to\))\s+'
        r"(?P<meaning>providing\s+instruction,\s*advice\s+or\s+information\s+that\s+promotes\s+disobedience\s+to\s+the\s+law\s+or\s+such\s+order)\."
    )
    definition_rule = graph.definition(
        definition_words["includes"],
        definition_words["term"],
        definition_words["meaning"],
        mode="includes",
    )
    intro, clauses, _ = _list_parts(distribution, tuple("abcdef"))
    scope = intro.match(
        r"(?P<scope>This\s+section\s+applies)\s+where\s+a\s+person\s*[—–:]"
    )
    speech, object_, document = _list_wording(clauses[:3], final=r";\s*or")
    speech.match(
        r"utters\s+any\s+words,\s*or\s+makes\s+any\s+sign\s+or\s+visible\s+representation"
    )
    object_.match(r"places\s+before\s+a\s+person\s+any\s+object")
    document.match(
        r"posts,\s*publishes,\s*distributes,\s*sells\s+or\s+offers\s+for\s+sale\s+any\s+document"
    )
    rec = clauses[3].match(
        r"(?P<communicates>communicates\s+any\s+electronic\s+record),\s*\r?\n\s*"
        r"(?P<incitement>containing\s+any\s+incitement\s+to\s+violence),\s*"
        rf"(?P<counselling>{counselling}),\s*or\s+(?P<peace>likely\s+to\s+lead\s+to\s+any\s+breach\s+of\s+the\s+peace),\s*"
        r"and\s+the\s+person\s+does\s+so\s*[—–:]"
    )
    intention, knowing = _list_wording(clauses[4:], join="or")
    event = r"violence,\s*disobedience\s+to\s+the\s+law\s+or\s+such\s+lawful\s+order,\s*or\s+breach\s+of\s+the\s+peace"
    intention.match(rf"intending\s+for\s+{event}\s+to\s+occur")
    knowing.match(
        rf"knowing\s+or\s+having\s+reason\s+to\s+believe\s+that\s+{event},?\s+is\s+likely\s+to\s+occur\s+as\s+a\s+result"
    )
    content = graph.group(
        "any",
        graph.atom(rec["incitement"]),
        graph.mention(
            graph.atom(rec["counselling"]), rec["counselling"], target=definition_rule
        ),
        graph.atom(rec["peace"]),
    )
    distributes = graph.rule(
        graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.atom(phrase)
                    for phrase in (speech, object_, document, rec["communicates"])
                ),
            ),
            content,
            graph.group("any", graph.atom(intention), graph.atom(knowing)),
        ),
        graph.effect("state", scope["scope"]),
    )

    lead, clauses, _ = _list_parts(production, tuple("abcd"))
    next_scope = lead.match(
        r"(?P<scope>This\s+section\s+also\s+applies)\s+where\s+a\s+person\s*[—–:]"
    )
    paper = clauses[0].match(
        r"(?P<make>makes,\s*prints\s+or\s+otherwise\s+reproduces,\s*imports,\s*possesses\s+or\s+has\s+under\s+the\s+person[’']s\s+control\s+"
        r"any\s+document\s+mentioned\s+in\s+(?P<cite>subsection\s+\(1\))),\s*"
        r"(?P<purpose>for\s+the\s+purpose\s+of\s+posting,\s*publishing,\s*distributing,\s*selling\s+or\s+offering\s+for\s+sale\s+that\s+document);\s*or"
    )
    digital = clauses[1].match(
        r"(?P<make>makes\s+any\s+electronic\s+record\s+mentioned\s+in\s+(?P<cite>subsection\s+\(1\)))\s+"
        r"(?P<purpose>for\s+the\s+purpose\s+of\s+communicating\s+that\s+electronic\s+record),\s*\r?\n\s*"
        r"and\s+the\s+person\s+does\s+so\s*[—–:]"
    )
    mental, awareness = _list_wording(clauses[2:], join="or")
    mental.match(
        rf"intending\s+for\s+{event}\s+to\s+occur\s+by\s+the\s+carrying\s+out\s+of\s+the\s+purpose\s+mentioned\s+in\s+paragraph\s+\(a\)\s+or\s+\(b\),\s*as\s+the\s+case\s+may\s+be"
    )
    awareness.match(
        rf"knowing\s+or\s+having\s+reason\s+to\s+believe\s+that\s+{event},?\s+is\s+likely\s+to\s+occur\s+by\s+the\s+carrying\s+out\s+of\s+that\s+purpose"
    )
    makes = graph.rule(
        graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.mention(
                        graph.atom(words["make"], words["purpose"]),
                        words["cite"],
                        target=content,
                    )
                    for words in (paper, digital)
                ),
            ),
            graph.group("any", graph.atom(mental), graph.atom(awareness)),
        ),
        graph.effect("state", next_scope["scope"]),
    )
    sentence = conviction.match(
        r"The\s+person\s+in\s+(?P<first>subsection\s+\(1\))\s+or\s+(?P<second>\(2\))\s+"
        r"(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+and\s+"
        r"(?P<penalty>shall\s+be\s+punished\s+(?P<conviction>on\s+conviction)\s+with\s+(?P<sanctions>[^.;\r\n]+))\."
    )
    finding = graph.rule(
        graph.group(
            "any",
            *(
                graph.mention(graph.atom(sentence[name]), sentence[name], target=route)
                for name, route in (("first", distributes), ("second", makes))
            ),
        ),
        graph.effect("state", sentence["finding"]),
    )
    return [
        distributes,
        makes,
        finding,
        _sentence_on_conviction(graph, sentence, finding),
        definition_rule,
    ]


def _counterfeiting_and_statutory_terms(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    provision, glossary = _require_sections(sections, "1", "2")
    marker = _EXPLANATION_SUFFIX.search(provision.text)
    conduct = provision.slice(0, marker.start()) if marker else provision
    words = conduct.match(
        r"Whoever\s+(?P<direct>(?:forges\s+or\s+)?counterfeits),\s*or\s+"
        r"(?P<process>knowingly\s+performs\s+any\s+part\s+of\s+the\s+process\s+of\s+(?:forging\s+or\s+)?counterfeiting),?\s+"
        rf"(?:(?P<stamp>{_REVENUE_STAMP})|any\s+(?P<currency>currency)\s+or\s+(?P<note>bank\s+note)),?\s+"
        + _PRISON_AND_FINE_LIABILITY
    )
    stamp = bool(words.match["stamp"])
    if bool(marker) != stamp:
        raise _Unmatched
    definitions = []
    if stamp:
        wording = glossary.match(
            rf"In\s+this\s+section\s+and\s+(?P<range>sections\s+{_SECTION_NUMBER}\s+to\s+{_SECTION_NUMBER}),\s*a\s+reference\s+to\s+"
            r"(?P<term>a\s+Government\s+stamp\s+or\s+stamp)\s+(?P<includes>includes)\s+a\s+reference\s+to\s+"
            r"(?P<meaning>a\s+stamp\s+certificate\s+issued\s+under\s+the\s+(?P<law>Stamp\s+Duties\s+Act\s+\d{4}))\."
        )
        term = graph.definition(
            wording["includes"], wording["term"], wording["meaning"], mode="includes"
        )
        for ref in ("range", "law"):
            graph.mention(term, wording[ref])
        definitions.append(term)
        target = graph.mention(graph.atom(words["stamp"]), words["stamp"], target=term)
    else:
        wording = glossary.match(
            rf"In\s+this\s+section\s+and\s+(?P<range>sections\s+{_SECTION_NUMBER}\s+to\s+{_SECTION_NUMBER})\s*[—–:]\s*"
            r'(?P<bank>[“"]bank\s+note[”"]\s+means\s+[^.;\r\n]+);\s*'
            r'(?P<coin>[“"]coin[”"])\s+(?P<is>is\s+(?P<coin_body>metal\s+used\s+as\s+money\s+[^.;\r\n]+));\s*'
            r'(?P<currency>[“"]currency[”"])\s+(?P<includes>includes)\s+(?P<currency_body>any\s+currency\s+note\s+or\s+(?P<coin_ref>coin)\s+[^.;\r\n]+)\.'
        )
        wording["bank"].match(
            r'[“"]bank\s+note[”"]\s+means\s+a\s+promissory\s+note\s+or\s+engagement\s+for\s+the\s+payment\s+of\s+money\s+to\s+bearer\s+on\s+demand\s+'
            r"issued\s+by\s+any\s+person\s+carrying\s+on\s+the\s+business\s+of\s+banking\s+in\s+any\s+part\s+of\s+the\s+world,\s*or\s+issued\s+by\s+or\s+under\s+the\s+"
            r"authority\s+of\s+the\s+government\s+of\s+any\s+country\s+or\s+territory\s+and\s+intended\s+to\s+be\s+used\s+as\s+equivalent\s+to,\s*or\s+as\s+a\s+substitute\s+for,\s*money"
        )
        coin = graph.definition(wording["is"], wording["coin"], wording["coin_body"])
        currency = graph.mention(
            graph.definition(
                wording["includes"],
                wording["currency"],
                wording["currency_body"],
                mode="includes",
            ),
            wording["coin_ref"],
            target=coin,
        )
        for item in (coin, currency):
            graph.mention(item, wording["range"])
        issue = graph.ambiguity(
            wording["bank"],
            "The closing intended-use wording leaves open whether it also qualifies notes issued by a banking business.",
        )
        target = graph.group(
            "any",
            graph.mention(
                graph.atom(words["currency"]), words["currency"], target=currency
            ),
            graph.mention(graph.atom(words["note"]), words["note"], unresolved=True),
        )
        definitions.extend((coin, currency, issue))
    action = graph.group(
        "any", graph.atom(words["direct"]), graph.atom(words["process"])
    )
    findings = _prison_and_fine_routes(graph, words, graph.group("all", action, target))
    if marker:
        explanation = provision.slice(marker.start()).match(
            _EXPLANATION_LABEL
            + r"(?P<condition>A\s+person\s+who\s+counterfeits\s+by\s+causing\s+a\s+genuine\s+stamp\s+of\s+one\s+denomination\s+"
            r"to\s+appear\s+like\s+a\s+genuine\s+stamp\s+of\s+a\s+different\s+denomination)\s+(?P<consequence>commits\s+(?P<ref>this\s+offence))\."
        )
        findings.append(
            graph.rule(
                graph.atom(explanation["condition"]),
                graph.mention(
                    graph.effect("state", explanation["consequence"]),
                    explanation["ref"],
                    target=findings[0],
                ),
            )
        )
    return [*findings, *definitions]


def _online_location_offence(graph: _Graph, sections: _Sections) -> list[Test]:
    offence, aggravated, glossary = _require_sections(sections, "1", "2", "3")
    terms = _quoted_definition_blocks(glossary)
    if tuple(terms) != ("online location", "online service"):
        raise _Unmatched
    location, _ = _relational_definition(graph, terms["online location"])
    service, _ = _relational_definition(graph, terms["online service"])
    heading, (role, intent), _ = _list_parts(offence, ("a", "b"), nested=True)
    head = heading.match(
        r"(?P<if>If)\s+(?P<online>(?P<object>any\s+obscene\s+object)\s+is\s+sold,\s*let\s+for\s+hire,\s*distributed,\s*publicly\s+exhibited\s+or\s+"
        r"circulated\s+to\s+[1-9]\d*\s+or\s+more\s+individuals\s+on\s+(?P<location>an\s+online\s+location)),\s*any\s+person\s*[—–:]"
    )
    start, roles, _ = _list_parts(role, ("i", "ii", "iii", "iv"), marker=_ROMAN)
    provider = start.match(
        r"who\s+\((?P<rule>whether\s+or\s+not\s+the\s+person\s+provides\s+(?P<service>an\s+online\s+service)\s+"
        r"on\s+or\s+through\s+which\s+the\s+online\s+location\s+can\s+be\s+accessed)\)\s*[—–:]"
    )
    values = _list_wording(roles, join="or", final=r";\s*and")
    for value, expression in zip(
        values,
        (
            r"develops\s+and\s+maintains\s+the\s+online\s+location",
            r"organises,\s*manages\s+or\s+supervises\s+the\s+use\s+of\s+the\s+online\s+location",
            r"manages\s+or\s+regulates\s+membership\s+of,\s*or\s+access\s+to,\s*the\s+online\s+location",
            r"has\s+the\s+authority\s+to\s+decide\s+whether\s+any\s+material\s+may\s+be\s+included\s+or\s+excluded\s+on\s+the\s+online\s+location,\s*"
            r"or\s+where\s+to\s+place\s+the\s+material\s+on\s+the\s+online\s+location\s+or\s+otherwise\s+exercise\s+editorial\s+control\s+over\s+the\s+online\s+location",
        ),
        strict=True,
    ):
        value.match(expression)
    capacities = graph.group("any", *(graph.atom(value) for value in values))
    words = intent.match(
        r"(?P<intends>who,\s*in\s+doing\s+the\s+act\s+mentioned\s+in\s+(?P<ref>paragraph\s+\(a\)),\s*intended\s+that\s+the\s+online\s+location\s+be\s+used\s+"
        r"to\s+enable\s+or\s+facilitate\s+the\s+sale,\s*hire,\s*distribution,\s*public\s+exhibition\s+or\s+circulation\s+of\s+obscene\s+objects\s+generally),\s*\r?\n\s*"
        r"(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+and\s+(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;\r\n]+)\."
    )
    online = graph.mention(
        graph.mention(graph.atom(head["online"]), head["object"]),
        head["location"],
        target=location,
    )
    verdict = graph.rule(
        graph.group(
            "all",
            online,
            capacities,
            graph.mention(
                graph.atom(words["intends"]), words["ref"], target=capacities
            ),
        ),
        graph.effect("state", words["guilt"]),
        cue=head["if"],
    )
    note = graph.mention(
        graph.effect("state", provider["rule"]), provider["service"], target=service
    )
    graph.mention(note, provider["rule"], target=capacities)
    special = aggravated.match(
        r"(?P<guilty>A\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<ref>subsection\s+\(1\)))\s+"
        r"(?P<case>in\s+the\s+case\s+where)\s+(?P<image>"
        + _OBSCENE_UNDERAGE_IMAGE
        + r")\s+"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;\r\n]+)\."
    )
    applies = graph.rule(
        graph.group(
            "all",
            graph.mention(
                graph.atom(special["guilty"]), special["ref"], target=verdict
            ),
            graph.atom(special["image"]),
        ),
        _obscene_enhanced_punishment(graph, special["penalty"]),
    )
    general = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(words["guilt"]), words["guilt"], target=verdict),
            graph.negate(
                special["case"],
                graph.mention(
                    graph.atom(special["image"]), special["case"], target=applies
                ),
            ),
        ),
        _obscene_enhanced_punishment(graph, words["penalty"]),
    )
    return [verdict, general, applies, note, location, service]


def _dealing_in_defined_article(graph: _Graph, sections: _Sections) -> list[Test]:
    offence, glossary = _require_sections(sections, "1", "2")
    wording = offence.match(
        r"Any\s+person\s+who\s+(?P<transfers>imports,\s*exports,\s*conveys,\s*sells,\s*lets\s+to\s+hire,\s*distributes,\s*puts\s+into\s+circulation),\s*"
        r"(?P<produces>makes,\s*produces)\s+or\s+(?P<possesses>is\s+in\s+possession\s+of)\s+(?P<article>a\s+child\s+sex[-‐‑]doll)\s+"
        + _GUILT_AND_CONVICTION
    )
    terms = glossary.match(
        r'In\s+subsection\s+\(1\),\s*(?P<term>[“"]child\s+sex[-‐‑]doll[”"])\s+(?P<means>means)\s+'
        r"(?P<type>an\s+anatomically\s+correct\s+doll,\s*mannequin\s+or\s+robot),\s*"
        r"(?P<features>with\s+the\s+features\s+of,\s*or\s+with\s+features\s+that\s+appear\s+to\s+a\s+reasonable\s+observer\s+to\s+resemble\s+"
        r"a\s+person\s+below\s+[1-9]\d?\s+years\s+of\s+age)\s+and\s+(?P<purpose>intended\s+for\s+use\s+in\s+sexual\s+activities)\."
    )
    definition = graph.definition(
        terms["means"],
        terms["term"],
        terms["type"],
        terms["features"],
        terms["purpose"],
    )
    verdict = graph.rule(
        graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(wording[k], wording["article"]),
                    wording["article"],
                    target=definition,
                )
                for k in ("transfers", "produces", "possesses")
            ),
        ),
        graph.effect("state", wording["finding"]),
    )
    return [verdict, _sentence_on_conviction(graph, wording, verdict), definition]


def _distribution_to_underage_recipient(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<direct>sells,\s*lets\s+to\s+hire,\s*distributes,\s*exhibits\s+or\s+circulates\s+"
        r"to\s+any\s+person\s+below\s+[1-9]\d?\s+years\s+of\s+age\s+any\s+obscene\s+object\s+as\s+defined\s+in\s+"
        rf"(?P<definition>section\s+{_PROVISION_CITATION})),\s*or\s+(?P<offer>offers)\s+or\s+(?P<attempt>attempts)\s+"
        r"(?P<referent>to\s+do\s+so),\s*" + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    distribution = graph.mention(graph.atom(words["direct"]), words["definition"])
    return [
        graph.rule(
            graph.group(
                "any",
                distribution,
                *(
                    graph.mention(
                        graph.atom(words[arm], words["referent"]),
                        words["referent"],
                        target=distribution,
                    )
                    for arm in ("offer", "attempt")
                ),
            ),
            graph.effect("require", words["penalty"]),
        )
    ]


def _link_offence_routes(
    graph: _Graph, owner: Test, cite: _Passage, routes: list[Test]
) -> Test:
    for route in routes:
        graph.mention(owner, cite, target=route)
    return owner


def _age_or_nonconsent_sentence(
    graph: _Graph,
    general: _Passage,
    enhanced: _Passage,
    exemption: _Passage,
    offences: list[Test],
    *,
    offence_labels: str,
    enhanced_label: str,
    person: str,
) -> list[Test]:
    base = general.match(
        rf"(?P<subject>Subject\s+to\s+(?P<ref>subsection\s+\({enhanced_label}\))),\s*"
        rf"(?P<guilty>a\s+{person}\s+who\s+is\s+guilty\s+of\s+(?P<offence>an\s+offence\s+under\s+this\s+section))\s+"
        + _PRISON_AND_FINE_OR_CANING
        + r"\."
    )
    excluded = exemption.match(
        rf"(?P<prohibit>No\s+{person}\s+shall\s+be\s+punished\s+under\s+(?P<ref>subsection\s+\({enhanced_label}\)\(b\)))\s+(?P<if>if)\s+"
        rf"(?P<proof>(?:he|the\s+person)\s+proves\s+that\s+by\s+reason\s+of\s+mistake\s+of\s+fact\s+in\s+good\s+faith,\s*"
        rf"(?:he|the\s+person)\s+believed\s+that\s+the\s+act\s+of\s+penetration\s+against\s+a\s+person\s+below\s+[1-9]\d?\s+years\s+of\s+age\s+was\s+done\s+with\s+consent)\."
    )
    intro, arms, _ = _list_parts(enhanced, ("a", "b", "c"), nested=True)
    intro.match(r"Whoever\s*[—–:]")
    purpose, actions, _ = _list_parts(arms[0], ("i", "ii"), marker=_ROMAN)
    t = purpose.match(
        rf"(?P<purpose>in\s+order\s+to\s+commit\s+or\s+to\s+facilitate\s+the\s+commission\s+of\s+an\s+offence\s+under\s+(?P<ref>subsection\s+{offence_labels}))\s*[—–:]"
    )
    injury, fear = _list_wording(actions, join="or", final=";")
    injury.match(r"voluntarily\s+causes\s+hurt\s+to\s+any\s+person")
    fear.match(
        r"puts\s+(?:a|any)\s+person\s+in\s+fear\s+of\s+death\s+or\s+hurt\s+to\s+(?:that\s+person|himself)\s+or\s+any\s+other\s+person"
    )
    victim = rf"commits\s+an\s+offence\s+under\s+(?P<ref>subsection\s+{offence_labels})\s+against\s+a\s+person\s+below\s+[1-9]\d?\s+years\s+of\s+age"
    lacks_consent = arms[1].match(
        rf"(?P<route>{victim}\s+without\s+that\s+person[’']s\s+consent);\s*or"
    )
    conviction = arms[2].match(
        rf"(?P<route>{victim}\s+with\s+whom\s+the\s+offender\s+is\s+in\s+a\s+relationship\s+that\s+is\s+exploitative\s+of\s+that\s+person),\s*\r?\n\s*"
        r"(?P<combined>(?P<prison>shall\s+be\s+punished\s+with\s+imprisonment\s+for\s+a\s+term\s+of\s+not\s+less\s+than\s+[^,.;\r\n]+?)\s+and\s+"
        r"(?P<caning>shall\s+also\s+be\s+punished\s+with\s+caning\s+(?:of|with)\s+not\s+less\s+than\s+[1-9]\d*\s+strokes))\."
    )
    if match_imprisonment_range(conviction["prison"].text) is None:
        raise _Unmatched
    preparatory = graph.group(
        "all",
        _link_offence_routes(graph, graph.atom(t["purpose"]), t["ref"], offences),
        graph.group("any", graph.atom(injury), graph.atom(fear)),
    )
    consent_route = _link_offence_routes(
        graph, graph.atom(lacks_consent["route"]), lacks_consent["ref"], offences
    )
    testimony = graph.rule(
        graph.atom(excluded["proof"]),
        graph.mention(
            graph.effect("prohibit", excluded["prohibit"]),
            excluded["ref"],
            target=consent_route,
        ),
        cue=excluded["if"],
    )
    no_proven_belief = graph.negate(
        excluded["prohibit"],
        graph.mention(graph.atom(excluded["proof"]), excluded["ref"], target=testimony),
    )
    aggravated = graph.rule(
        graph.group(
            "any",
            preparatory,
            graph.group("all", consent_route, no_proven_belief),
            _link_offence_routes(
                graph, graph.atom(conviction["route"]), conviction["ref"], offences
            ),
        ),
        graph.sanction_group(
            "all_of",
            conviction["combined"],
            graph.effect("require", conviction["prison"]),
            graph.effect("require", conviction["caning"]),
        ),
    )
    penalty = graph.rule(
        _link_offence_routes(
            graph, graph.atom(base["guilty"]), base["offence"], offences
        ),
        graph.sanction_group(
            "all_of", base["combination"], *_prison_and_fine_or_caning(graph, base)
        ),
    )
    return [
        graph.subject_to(penalty, base["subject"], base["ref"], restriction=aggravated),
        aggravated,
        testimony,
    ]


def _parallel_consent_age_offences(graph: _Graph, sections: _Sections) -> list[Test]:
    route1, route2, ordinary, aggravated, spouse, belief, punishment_exclusion = (
        _require_sections(sections, "1", "1A", "2", "3", "4", "5", "6")
    )
    exclusion = spouse.match(
        r"(?P<excluded>No\s+man\s+shall\s+be\s+guilty\s+of\s+an\s+offence\s+under\s+subsection\s+\(1\)\(b\)\s+or\s+\(1A\)\(b\))\s+"
        r"(?P<test>for\s+an\s+act\s+of\s+penetration\s+against\s+his\s+wife\s+with\s+her\s+consent)\."
    )
    mistake = belief.match(
        rf"Despite\s+(?P<override>section\s+{_SECTION_NUMBER}),\s*"
        r"(?P<excluded>No\s+man\s+shall\s+be\s+guilty\s+of\s+an\s+offence\s+under\s+subsection\s+\(1\)\(a\)\s+or\s+\(1A\)\(a\))\s+(?P<if>if)\s+"
        r"(?P<proof>he\s+proves\s+that\s+by\s+reason\s+of\s+mistake\s+of\s+fact\s+in\s+good\s+faith,\s*he\s+believed\s+that\s+the\s+act\s+of\s+penetration\s+against\s+a\s+person\s+was\s+done\s+with\s+consent)\."
    )
    findings: list[Test] = []
    for selection in (route1, route2):
        opening, conditions, _ = _list_parts(selection, ("a", "b"))
        scope = opening.match(
            r"(?P<act>Any\s+man(?:\s+\([A-Z]\))?\s+who\s+penetrates\b[^.;\r\n]+?)\s*[—–:]"
        )
        nonconsent = conditions[0].match(
            r"(?P<test>without\s+(?:her|[A-Z][’']s)\s+consent);\s*or"
        )["test"]
        age = conditions[1].match(
            r"(?P<test>with\s+or\s+without\s+(?:her|[A-Z][’']s)\s+consent,\s*when\s+(?:she\s+is|[A-Z]\s+is)\s+below\s+[1-9]\d?\s+years\s+of\s+age),\s*\r?\n\s*"
            r"(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\."
        )
        a = graph.rule(
            graph.group("all", graph.atom(scope["act"]), graph.atom(nonconsent)),
            graph.effect("state", age["finding"]),
        )
        b = graph.rule(
            graph.group("all", graph.atom(scope["act"]), graph.atom(age["test"])),
            graph.effect("state", age["finding"]),
        )
        findings.extend(
            (
                graph.exception(
                    a,
                    mistake["excluded"],
                    graph.mention(graph.atom(mistake["proof"]), mistake["override"]),
                ),
                graph.exception(
                    b, exclusion["excluded"], graph.atom(exclusion["test"])
                ),
            )
        )
    # The two non-consent routes use the same proof of mistake in subsection (5).
    confirmation = graph.rule(
        graph.mention(graph.atom(mistake["proof"]), mistake["override"]),
        _link_offence_routes(
            graph,
            graph.effect("prohibit", mistake["excluded"]),
            mistake["excluded"],
            findings[::2],
        ),
        cue=mistake["if"],
    )
    return [
        *findings,
        *_age_or_nonconsent_sentence(
            graph,
            ordinary,
            aggravated,
            punishment_exclusion,
            findings,
            offence_labels=r"\(1\)\s+or\s+\(1A\)",
            enhanced_label="3",
            person="man",
        ),
        confirmation,
    ]


def _multiple_act_consent_age_offence(graph: _Graph, sections: _Sections) -> list[Test]:
    deletion, operative, ordinary, aggravated, exceptions, punishment_exclusion = (
        _require_sections(sections, "1", "2", "3", "4", "5", "6")
    )
    if not DELETED_SUBSECTION.fullmatch(deletion.text):
        raise _Unmatched
    lead, actions, _ = _list_parts(operative, ("a", "b", "c"))
    lead.match(r"Any\s+person\s+\([A-Z]\)\s+who\s*[—–:]")
    tail = actions[-1].match(
        r"(?P<act>causes\s+another\s+person\s+[^.;\r\n]+),\s*\r?\n\s*"
        r"(?P<effect>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+(?P<if1>if\s+(?P<without>[A-Z]\s+did\s+not\s+consent\s+to\s+the\s+penetration))\s+or\s+"
        r"(?P<if2>if\s+(?P<age>[A-Z]\s+is\s+below\s+[1-9]\d?\s+years\s+of\s+age,\s*whether\s+[A-Z]\s+did\s+or\s+did\s+not\s+consent\s+to\s+the\s+penetration))\."
    )
    acts = _list_wording(actions[:2], final=r";\s*or")
    if not re.match(r"sexually\s+penetrates\b", acts[0].text) or not re.match(
        r"causes\s+a\s+man\b", acts[1].text
    ):
        raise _Unmatched
    guard = graph.group(
        "all",
        graph.group("any", *(graph.atom(a) for a in (*acts, tail["act"]))),
        graph.group("any", graph.atom(tail["without"]), graph.atom(tail["age"])),
    )
    premise = guard[0], (*guard[1], graph.evidence(tail["if2"]))
    finding = graph.rule(
        premise, graph.effect("state", tail["effect"]), cue=tail["if1"]
    )
    lead, options, _ = _list_parts(exceptions, ("a", "b"))
    scope = lead.match(
        r"(?P<exception>No\s+person\s+shall\s+be\s+guilty\s+of\s+an\s+offence\s+under\s+subsection\s+\(2\))\s*[—–:]"
    )
    spouse, belief = _list_wording(options, join="or")
    spouse.match(
        r"for\s+an\s+act\s+of\s+penetration\s+against\s+his\s+or\s+her\s+spouse\s+with\s+the\s+consent\s+of\s+that\s+spouse"
    )
    words = belief.match(
        rf"(?P<if>if)\s+despite\s+(?P<override>section\s+{_SECTION_NUMBER}),\s*"
        r"(?P<proof>that\s+person\s+proves\s+that\s+by\s+reason\s+of\s+mistake\s+of\s+fact\s+in\s+good\s+faith,\s*"
        r"the\s+person\s+believed\s+that\s+[A-Z]\s+mentioned\s+in\s+those\s+subsections\s+did\s+consent\s+to\s+the\s+penetration)\s+and\s+"
        r"(?P<age>[A-Z]\s+was\s+not\s+below\s+[1-9]\d?\s+years\s+of\s+age)"
    )

    def proof() -> Test:
        return graph.group(
            "all",
            graph.mention(graph.atom(words["proof"]), words["override"]),
            graph.atom(words["age"]),
        )

    qualified = graph.exception(
        finding, scope["exception"], graph.group("any", graph.atom(spouse), proof())
    )
    explanation = graph.rule(
        proof(),
        graph.mention(
            graph.effect("prohibit", scope["exception"]),
            scope["exception"],
            target=qualified,
        ),
        cue=words["if"],
    )
    penalties = _age_or_nonconsent_sentence(
        graph,
        ordinary,
        aggravated,
        punishment_exclusion,
        [qualified],
        offence_labels=r"\(2\)",
        enhanced_label="4",
        person="person",
    )
    return [graph.effect("state", deletion), qualified, *penalties, explanation]


def _listed_conduct_finding(
    provision: _Passage, labels: str
) -> tuple[tuple[_Passage, ...], _Passage]:
    lead, clauses, _ = _list_parts(provision, tuple(labels))
    lead.match(r"(?:A|Any)\s+person\s+\([A-Z]\)\s+who\s*[—–:]")
    ext = clauses[-1].match(
        r"(?P<last>[^.;\r\n]+),\s*\r?\n\s*(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\."
    )
    actions = (*_list_wording(clauses[:-1], final=r";\s*or"), ext["last"])
    return actions, ext["finding"]


def _age_specific_prior_offences(
    graph: _Graph, provision: _Passage
) -> tuple[_Passage, Test]:
    ref = _PROVISION_CITATION
    words = provision.match(
        r"(?P<exclude>This\s+section\s+does\s+not\s+apply)\s+to\s+an\s+act\s+of\s+penetration\s+mentioned\s+in\s+subsection\s+\(1\)\s+"
        rf"(?P<would>which\s+would\s+constitute\s+an\s+offence\s+under)\s+(?P<a>section\s+{ref}),\s*(?P<b>{ref}\s+read\s+with\s+section\s+{ref}),\s*"
        rf"(?P<c>{ref}),\s*(?P<d>{ref}\s+read\s+with\s+section\s+{ref}),\s*"
        rf"(?P<e>{ref}\s+\(if\s+the\s+victim\s+[A-Z]\s+is\s+of\s+or\s+above\s+(?P<age>[1-9]\d?)\s+years\s+of\s+age\))\s+or\s+"
        rf"(?P<f>{ref}\s+\(if\s+the\s+victim\s+[A-Z]\s+is\s+below\s+(?P=age)\s+years\s+of\s+age\))\s+(?P<read>read\s+with\s+section\s+{ref})\."
    )
    other = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words["would"], words[k]), words[k])
            for k in "abcd"
        ),
        graph.mention(graph.atom(words["would"], words["e"]), words["e"]),
        graph.mention(
            graph.atom(words["would"], words["f"], words["read"]),
            words["f"],
            words["read"],
        ),
    )
    return words["exclude"], other


def _underage_act_and_spouse_exclusion(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    acts, other, clarification, older, younger, spouse = _require_sections(
        sections, "1", "1A", "1B", "2", "3", "4"
    )
    routes, guilt = _listed_conduct_finding(acts, "abcd")
    age = r"below\s+(?P<age>[1-9]\d?)\s+years\s+of\s+age"
    limits = [re.search(age, route.text, re.I) for route in routes]
    thresholds = {m["age"] for m in limits if m}
    if len(thresholds) != 1 or any(m is None for m in limits):
        raise _Unmatched
    limit = thresholds.pop()
    exception = spouse.match(
        r"(?P<cue>No\s+person\s+shall\s+be\s+guilty\s+of\s+an\s+offence\s+under\s+this\s+section)\s+"
        r"(?P<with>for\s+an\s+act\s+of\s+penetration\s+against\s+his\s+or\s+her\s+spouse\s+with\s+the\s+consent\s+of\s+that\s+spouse)\."
    )
    exclusion, otherwise_criminal = _age_specific_prior_offences(graph, other)
    finding = graph.exception(
        graph.exception(
            graph.rule(
                graph.group("any", *(graph.atom(route) for route in routes)),
                graph.effect("state", guilt),
            ),
            exclusion,
            otherwise_criminal,
        ),
        exception["cue"],
        graph.atom(exception["with"]),
    )
    lead, options, _ = _list_parts(clarification, ("a", "b"))
    lead.match(r"To\s+avoid\s+doubt\s*[—–:]")
    burden, defence = _list_wording(options, join="and")
    a = burden.match(
        r"it\s+is\s+not\s+necessary\s+for\s+the\s+prosecution\s+to\s+prove\s+that\s+[A-Z]\s+did\s+consent\s+to\s+an\s+act\s+of\s+penetration\s+mentioned\s+in\s+(?P<ref>subsection\s+\(1\))"
    )
    b = defence.match(
        r"it\s+is\s+not\s+a\s+defence\s+that\s+[A-Z]\s+did\s+consent\s+to\s+(?P<ref>that\s+act)"
    )
    notes = [
        graph.mention(graph.effect("state", paragraph), words["ref"], target=finding)
        for paragraph, words in ((burden, a), (defence, b))
    ]
    lead, cases, _ = _list_parts(older, ("a", "b"))
    head = lead.match(
        r"(?P<offence>Whoever\s+commits\s+an\s+offence\s+under\s+(?P<ref>this\s+section))\s+against\s+a\s+person\s+\((?P<b>[A-Z])\)\s+"
        rf"(?P<older>who\s+is\s+of\s+or\s+above\s+(?P<age>[1-9]\d?)\s+years\s+of\s+age\s+but\s+below\s+{limit}\s+years\s+of\s+age)\s*[—–:]"
    )
    s1, s2 = _list_wording(cases, join="and")
    case = s1.match(
        rf"(?P<exploit>in\s+a\s+case\s+where\s+the\s+offender\s+is\s+in\s+a\s+relationship\s+that\s+is\s+exploitative\s+of\s+{head['b'].text}),\s*"
        + _PRISON_AND_FINE_OR_CANING
    )
    other_case = s2.match(
        r"(?P<other>in\s+any\s+other\s+case),\s*(?P<sentence>shall\s+be\s+punished\s+with\s+[^.;\r\n]+)"
    )
    if not is_complete_penalty_effect(other_case["sentence"].text):
        raise _Unmatched
    child = younger.match(
        r"(?P<offence>Whoever\s+commits\s+an\s+offence\s+under\s+(?P<ref>this\s+section))\s+against\s+a\s+person\s+\([A-Z]\)\s+"
        rf"(?P<age>who\s+is\s+below\s+{head['age'].text}\s+years\s+of\s+age)\s+"
        + _PRISON_AND_FINE_OR_CANING
        + r"\."
    )

    def result(
        words: _Capture, condition: Test, age_field: str, punishment: Test
    ) -> Test:
        return graph.rule(
            graph.group(
                "all",
                graph.mention(
                    graph.atom(words["offence"]), words["ref"], target=finding
                ),
                graph.atom(words[age_field]),
                condition,
            ),
            punishment,
        )

    high = result(
        head,
        graph.atom(case["exploit"]),
        "older",
        graph.sanction_group(
            "all_of", case["combination"], *_prison_and_fine_or_caning(graph, case)
        ),
    )
    ordinary = result(
        head,
        graph.negate(other_case["other"], graph.atom(case["exploit"])),
        "older",
        graph.effect("require", other_case["sentence"]),
    )
    lower_age = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(child["offence"]), child["ref"], target=finding),
            graph.atom(child["age"]),
        ),
        graph.sanction_group(
            "all_of", child["combination"], *_prison_and_fine_or_caning(graph, child)
        ),
    )
    return [finding, high, ordinary, lower_age, *notes]


def _offence_by_lettered_conduct_tiers(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    conduct, first, second = _require_sections(sections, "1", "2", "3")
    routes, finding = _listed_conduct_finding(conduct, "abcdefgh")
    if any("human corpse" not in route.text.casefold() for route in routes) or any(
        not re.search(r"without\s+[A-Z][’']s\s+consent$", route.text)
        for route in routes[4:]
    ):
        raise _Unmatched
    branches = {
        letter: graph.atom(route)
        for letter, route in zip("abcdefgh", routes, strict=True)
    }
    offence = graph.rule(
        graph.group("any", *branches.values()), graph.effect("state", finding)
    )
    rules = []
    for selection, labels in ((first, "abcd"), (second, "efgh")):
        a, b, c, d = tuple(labels)
        words = selection.match(
            rf"(?P<guilty>A\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<ref>subsection\s+\(1\)\({a}\),\s*\({b}\),\s*\({c}\)\s+or\s+\({d}\)))\s+"
            r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;\r\n]+)\."
        )
        guards = _link_offence_routes(
            graph,
            graph.atom(words["guilty"]),
            words["ref"],
            [branches[k] for k in labels],
        )
        graph.mention(guards, words["ref"], target=offence)
        if labels == "abcd":
            if not is_complete_penalty_effect(words["penalty"].text, that_term=True):
                raise _Unmatched
            punishment = graph.effect("require", words["penalty"])
        else:
            tail = words["penalty"].match(_PRISON_AND_FINE_OR_CANING)
            punishment = graph.sanction_group(
                "all_of", tail["combination"], *_prison_and_fine_or_caning(graph, tail)
            )
        rules.append(graph.rule(guards, punishment))
    return [offence, *rules]


def _meaning_by_cited_offences(graph: _Graph, passage: _Passage) -> Test:
    lead, items, _ = _lettered_list(passage)
    scope = lead.match(
        r'In\s+subsection\s+\(1\),\s*(?P<term>[“"]relevant\s+offence[”"])\s+(?P<means>means)\s+an\s+offence\s+under\s*[—–:]'
    )
    code, *acts = _list_wording(items, join="or")
    code.match(
        rf"sections?\s+{_PROVISION_CITATION}(?:,\s*[0-9A-Za-z()]+|\s+or\s+[0-9A-Za-z()]+)+"
    )
    for act in acts:
        act.match(
            rf"section\s+{_PROVISION_CITATION}\s+of\s+the\s+[^,.;\r\n]+?\s+(?:Act|Charter|Code)\s+\d{{4}}"
        )
    term = graph.definition(scope["means"], scope["term"], code, *acts)
    for citation in (code, *acts):
        graph.mention(term, citation)
    return term


def _age_scoped_meeting_sentence(
    graph: _Graph, passage: _Passage, offence: Test, actor: str, child: str
) -> list[Test]:
    if not _LETTER.search(passage.text):
        words = passage.match(
            r"(?P<convicted>A\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<here>this\s+section))\s+"
            + _DIRECT_PENALTY
        )
        if not is_complete_penalty_effect(words["penalty"].text):
            raise _Unmatched
        return [
            graph.rule(
                graph.mention(
                    graph.atom(words["convicted"]), words["here"], target=offence
                ),
                graph.effect("require", words["penalty"]),
            )
        ]
    lead, clauses, _ = _list_parts(passage, ("a", "b"))
    words = lead.match(
        r"(?P<convicted>A\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<here>this\s+section))\s+"
        r"(?P<conviction>shall\s+on\s+conviction)\s*[—–:]"
    )
    first, otherwise = _list_wording(clauses, join="or")
    increased = first.match(
        r"in\s+the\s+case\s+where\s+(?P<age>the\s+offence\s+is\s+committed\s+against\s+a\s+victim\s+who\s+is\s+below\s+[1-9]\d?\s+years\s+of\s+age)\s+and\s+"
        rf"(?P<belief>{actor}\s+does\s+not\s+reasonably\s+believe\s+that\s+{child}\s+is\s+of\s+or\s+above\s+that\s+age),\s*(?P<sentence>be\s+punished\s+with\s+[^.;\r\n]+)"
    )
    residual = otherwise.match(
        r"(?P<other>in\s+any\s+other\s+case),\s*(?P<sentence>be\s+punished\s+with\s+[^.;\r\n]+)"
    )
    roots = []
    for branch in (increased, residual):
        if not is_complete_penalty_effect("shall " + branch["sentence"].text):
            raise _Unmatched
        requirement = graph.group(
            "all", graph.atom(increased["age"]), graph.atom(increased["belief"])
        )
        if branch is residual:
            requirement = graph.negate(residual["other"], requirement)
        roots.append(
            graph.rule(
                graph.group(
                    "all",
                    graph.mention(
                        graph.atom(words["convicted"]), words["here"], target=offence
                    ),
                    requirement,
                ),
                graph.effect("require", words["conviction"], branch["sentence"]),
            )
        )
    return roots


def _meeting_after_prior_contact(graph: _Graph, sections: _Sections) -> list[Test]:
    provision, glossary, clarification, sentence = _require_sections(
        sections, "1", "2", "3", "4"
    )
    lead, clauses, _ = _list_parts(provision, ("a", "b"), nested=True)
    words = lead.match(
        r"(?P<actor>Any\s+person\s+of\s+or\s+above\s+[1-9]\d?\s+years\s+of\s+age\s+\((?P<a>[A-Z])\))\s+"
        r"(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+(?P<cue>if)\s+"
        r"(?P<previous>having\s+met\s+or\s+communicated\s+with\s+another\s+person\s+\((?P<b>[A-Z])\)\s+on\s+at\s+least\s+one\s+previous\s+occasion)\s*[—–:]"
    )
    a, b = words["a"].text, words["b"].text
    if a == b:
        raise _Unmatched
    intro, travel, _ = _list_parts(
        clauses[0], ("i", "ii", "iii", "iv", "v"), marker=_ROMAN
    )
    intro.match(r"any\s+of\s+the\s+following\s+acts\s+takes\s+place:")
    direct, inside, outside, attendee, abroad = _list_wording(travel, final=r";\s*and")
    territory = direct.match(
        rf"{a}\s+intentionally\s+meets\s+{b}\s+in\s+(?P<place>{_TERRITORY})"
    )["place"].text
    place = r"\s+".join(map(re.escape, territory.split()))
    inside.match(
        rf"{a}\s+travels\s+in\s+{place}\s+with\s+the\s+intention\s+of\s+meeting\s+{b}\s+in\s+{place}"
    )
    outside.match(
        rf"{a}\s+travels\s+from\s+a\s+location\s+in\s+{place}\s+with\s+the\s+intention\s+of\s+meeting\s+{b}\s+outside\s+{place}"
    )
    agreement = rf"which\s+{a}\s+has\s+either\s+initiated\s+or\s+agreed\s+to\s+whether\s+expressly\s+or\s+by\s+implication"
    attendee.match(
        rf"{b}\s+travels\s+in\s+{place}\s+to\s+attend\s+a\s+meeting\s+with\s+{a}\s+in\s+{place}\s+{agreement}"
    )
    abroad.match(
        rf"{b}\s+travels\s+from\s+a\s+location\s+in\s+{place}\s+to\s+attend\s+a\s+meeting\s+with\s+{a}\s+outside\s+{place}\s+{agreement}"
    )
    age_tier = _ROMAN.search(clauses[1].text)
    if age_tier is None:
        raise _Unmatched
    matching = tuple(
        m[2] for m in _ROMAN.finditer(clauses[1].text) if m[1] == age_tier[1]
    )
    if matching not in (("i", "ii", "iii"), ("i", "ii", "iii", "iv")):
        raise _Unmatched
    intro, (goal, *criteria), _ = _list_parts(clauses[1], matching, marker=_ROMAN)
    timing = intro.match(
        r"(?P<when>at\s+the\s+time\s+of\s+the\s+acts\s+(?:referred\s+to|mentioned)\s+in\s+(?P<ref>paragraph\s+\(a\)))\s*[—–:]"
    )
    preamble, aims, _ = _list_parts(goal, ("A", "B"), marker=_CAPITAL_LETTER)
    purpose = preamble.match(
        rf"(?P<intent>{a}\s+intends,\s*during\s+or\s+after\s+the\s+meeting)\s*[—–:]"
    )
    here, there = _list_wording(aims, join="or", final=";")
    local = here.match(
        rf"to\s+do\s+\(in\s+{place}\)\s+anything\s+to\s+or\s+in\s+respect\s+of\s+{b}\s+which\s+will\s+involve\s+the\s+commission\s+by\s+{a}\s+of\s+(?P<ref>a\s+relevant\s+offence)"
    )
    external = there.match(
        rf"to\s+do\s+\(outside\s+{place}\)\s+anything\s+to\s+or\s+in\s+respect\s+of\s+{b}\s+which\s+would,\s*if\s+done\s+in\s+{place},\s*"
        rf"involve\s+the\s+commission\s+by\s+{a}\s+of\s+(?P<ref>a\s+relevant\s+offence)"
    )
    age, belief, *relationship = _list_wording(tuple(criteria), join="and")
    qualifier = age.match(
        rf"{b}\s+is\s+(?:of\s+or\s+above\s+(?P<from>[1-9]\d?)\s+but\s+)?below\s+(?P<age>[1-9]\d?)\s+years\s+of\s+age"
    )
    if bool(qualifier.match["from"]) != bool(relationship):
        raise _Unmatched
    threshold = qualifier["age"].text
    belief.match(
        rf"{a}\s+does\s+not\s+reasonably\s+believe\s+that\s+{b}\s+is\s+of\s+or\s+above\s+{threshold}\s+years\s+of\s+age"
    )
    if relationship:
        relationship[0].match(
            rf"{a}\s+is\s+in\s+a\s+relationship\s+that\s+is\s+exploitative\s+of\s+{b}"
        )
    term = _meaning_by_cited_offences(graph, glossary)
    prior = graph.atom(words["previous"])
    meetings = graph.group(
        "any",
        *(graph.atom(item) for item in (direct, inside, outside, attendee, abroad)),
    )
    intent = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(purpose["intent"], detail), cite["ref"], target=term
            )
            for detail, cite in ((here, local), (there, external))
        ),
    )
    offence = graph.rule(
        graph.group(
            "all",
            graph.atom(words["actor"]),
            prior,
            meetings,
            graph.mention(graph.atom(timing["when"]), timing["ref"], target=meetings),
            intent,
            graph.atom(age),
            graph.atom(belief),
            *(graph.atom(fact) for fact in relationship),
        ),
        graph.effect("state", words["finding"]),
        cue=words["cue"],
    )
    note = clarification.match(
        rf"For\s+the\s+purposes\s+of\s+this\s+section,\s*(?P<effect>it\s+is\s+immaterial\s+whether\s+the\s+previous\s+occasion\s+of\s+{a}\s+having\s+met\s+or\s+communicated\s+with\s+{b}\s+"
        rf"(?:referred\s+to|mentioned)\s+in\s+(?P<ref>subsection\s+\(1\))\s+took\s+place\s+in\s+or\s+outside\s+{place})\."
    )
    historical_scope = graph.mention(
        graph.effect("state", note["effect"]), note["ref"], target=prior
    )
    return [
        offence,
        *_age_scoped_meeting_sentence(graph, sentence, offence, a, b),
        term,
        historical_scope,
    ]


_JURISDICTION_OFFENCES = rf"section\s+{_PROVISION_CITATION}(?:(?:,\s*|\s+or\s+)(?:{_PROVISION_CITATION}|\(\d+[A-Z]?\)))*"


def _territorial_result(graph: _Graph, words: _Capture) -> Test:
    if (
        words["basis"].text.casefold().split()
        != words["result"].text.casefold().split()
    ):
        raise _Unmatched
    return graph.mention(graph.effect("state", words["finding"]), words["finding"])


def _extraterritorial_citizen_offence(
    graph: _Graph, passage: _Passage
) -> tuple[str, Test]:
    words = passage.match(
        r"Any\s+person,\s*being\s+(?P<citizen>a\s+citizen)\s+or\s+(?P<resident>a\s+permanent\s+resident)\s+"
        rf"(?P<home>of\s+(?P<place>{_TERRITORY})),\s*(?P<act>who\s+does,\s*outside\s+(?P=place),\s*any\s+act)\s+"
        r"that\s+would,\s*(?P<if>if\s+done\s+in\s+(?P=place)),\s*"
        rf"(?P<constitute>constitute\s+an\s+offence\s+under\s+(?P<basis>{_JURISDICTION_OFFENCES})),\s*"
        rf"(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<result>{_JURISDICTION_OFFENCES})),\s*as\s+the\s+case\s+may\s+be\."
    )
    status = graph.group(
        "any", *(graph.atom(words[k], words["home"]) for k in ("citizen", "resident"))
    )
    comparison = graph.mention(
        graph.atom(words["if"], words["constitute"]), words["constitute"]
    )
    rule = graph.rule(
        graph.group("all", status, graph.atom(words["act"]), comparison),
        _territorial_result(graph, words),
        cue=words["if"],
    )
    return words["place"].text, rule


def _opposite_territories_offence(
    graph: _Graph,
    passage: _Passage,
    territory: str,
    relationship: tuple[_Passage, Test] | None = None,
) -> Test:
    place = r"\s+".join(map(re.escape, territory.split()))
    words = passage.match(
        rf"(?:To\s+avoid\s+doubt,\s*)?Any\s+person(?:\s+\([A-Z]\))?\s+who\s+(?P<locality>does\s+(?P<where>in|outside)\s+{place}),\s*"
        r"(?P<act>any\s+act\s+involving\s+a\s+person\s+(?P<age>(?:who\s+is\s+of\s+or\s+above\s+[1-9]\d?\s+but\s+)?below\s+[1-9]\d?\s+years\s+of\s+age)\s+\((?P<child>[A-Z])\))\s+"
        rf"and\s+(?P<other>(?P=child)\s+is\s+(?P<opp>in|outside)\s+{place}),\s*"
        rf"that\s+would\s+(?P<if>if\s+(?P<test>(?P=child)\s+were|done)\s+in\s+{place})\s+"
        rf"(?P<constitute>constitute\s+an\s+offence\s+under\s+(?P<basis>{_JURISDICTION_OFFENCES})),\s*"
        rf"(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<result>{_JURISDICTION_OFFENCES})),\s*as\s+the\s+case\s+may\s+be\."
    )
    located_here = words["where"].text.casefold() == "in"
    if located_here == (words["opp"].text.casefold() == "in") or located_here == (
        words["test"].text.casefold() == "done"
    ):
        raise _Unmatched
    if (relationship is not None) != words["age"].text.casefold().startswith("who"):
        raise _Unmatched
    facts = [
        graph.atom(words["locality"], words["act"]),
        graph.atom(words["other"]),
        graph.mention(
            graph.atom(words["if"], words["constitute"]), words["constitute"]
        ),
    ]
    if relationship:
        citation, restriction = relationship
        facts.append(graph.mention(graph.atom(citation), citation, target=restriction))
    return graph.rule(
        graph.group("all", *facts), _territorial_result(graph, words), cue=words["if"]
    )


def _physical_element_in_territory(
    graph: _Graph, passage: _Passage, territory: str
) -> list[Test]:
    place = r"\s+".join(map(re.escape, territory.split()))
    words = passage.match(
        rf"To\s+avoid\s+doubt,\s*(?P<at>any\s+person\s+who\s+does\s+in\s+{place}\s+an\s+act)\s+"
        rf"(?P<physical>which\s+is\s+a\s+physical\s+element\s+of\s+an\s+offence\s+under\s+(?P<basis>{_JURISDICTION_OFFENCES}))\s+"
        rf"(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<result>{_JURISDICTION_OFFENCES})),\s*as\s+the\s+case\s+may\s+be,\s*"
        r"(?P<if>if)\s+(?P<proof>all\s+the\s+fault\s+elements\s+and\s+physical\s+elements\s+of\s+the\s+offence\s+are\s+proven)\s+"
        rf"(?P<regardless>even\s+though\s+other\s+physical\s+elements\s+of\s+the\s+same\s+offence\s+occurred\s+outside\s+{place})\."
    )
    offence = graph.rule(
        graph.group(
            "all",
            graph.atom(words["at"]),
            graph.mention(graph.atom(words["physical"]), words["physical"]),
            graph.atom(words["proof"]),
        ),
        _territorial_result(graph, words),
        cue=words["if"],
    )
    return [
        offence,
        graph.mention(
            graph.effect("state", words["regardless"]),
            words["regardless"],
            target=offence,
        ),
    ]


def _crossborder_offence_families(graph: _Graph, sections: _Sections) -> list[Test]:
    citizen, from_home, to_home, exploit, young_from_home, young_to_home, physical = (
        _require_sections(sections, "1", "2", "3", "4", "5", "6", "7")
    )
    territory, first = _extraterritorial_citizen_offence(graph, citizen)
    wording = exploit.match(
        r"(?P<scope>Subsections\s+\(5\)\s+and\s+\(6\)\s+apply\s+only)\s+where\s+"
        r"(?P<relation>[A-Z]\s+is\s+in\s+a\s+relationship\s+that\s+is\s+exploitative\s+of\s+[A-Z])\."
    )
    relationship = graph.rule(
        graph.atom(wording["relation"]), graph.effect("state", wording["scope"])
    )
    return [
        first,
        *(
            _opposite_territories_offence(graph, clause, territory)
            for clause in (from_home, to_home)
        ),
        relationship,
        *(
            _opposite_territories_offence(
                graph, clause, territory, (wording["relation"], relationship)
            )
            for clause in (young_from_home, young_to_home)
        ),
        *_physical_element_in_territory(graph, physical, territory),
    ]


def _production_and_use_meanings(graph: _Graph, passage: _Passage) -> tuple[Test, Test]:
    lead, items, _ = _list_parts(passage, ("a", "b"), nested=True)
    lead.match(r"For\s+the\s+purposes\s+of\s+this\s+section\s*[—–:]")
    return (
        _material_production_meaning(graph, items[0], nested=True),
        _material_use_meaning(graph, items[1]),
    )


def _material_use_meaning(graph: _Graph, passage: _Passage) -> Test:
    use = passage.match(
        r"(?P<term>the\s+ways\s+in\s+which\s+a\s+person\s+may\s+be\s+used\s+in\s+the\s+production\s+of\s+material)\s+"
        r"(?P<includes>include)\s+(?P<forms>inviting\s+or\s+encouraging\s+the\s+person\s+to\s+be\s+involved,\s*or\s+offering\s+the\s+person\s+"
        r"to\s+be\s+involved,\s*in\s+the\s+production\s+of\s+the\s+material)\."
    )
    return graph.definition(
        use["includes"],
        use["term"],
        use["forms"],
        mode="includes",
    )


_MATERIAL_KNOWLEDGE = (
    r"(?P<know>knows|knowing)\s+or\s+(?P<reason>(?:has|having)\s+reason\s+to\s+believe)\s+"
    r"(?P<classification>that\s+the\s+material\s+is\s+child\s+abuse\s+material)"
)


def _material_knowledge(graph: _Graph, words: _Capture) -> Test:
    classification = words["classification"]
    return graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[key], classification), classification)
            for key in ("know", "reason")
        ),
    )


def _material_conviction_sentence(
    graph: _Graph, passage: _Passage, verdicts: dict[str, Test]
) -> Test:
    words = passage.match(
        r"(?P<guilt>A\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+"
        r"(?P<scope>subsection\s+\(\d+[A-Z]?\)(?:\s+or\s+\(\d+[A-Z]?\))*))\s+"
        + _PRISON_AND_FINE_OR_CANING
        + r"\."
    )
    labels = re.findall(r"\((\d+[A-Z]?)\)", words["scope"].text)
    if not words.match["sentence_conviction"] or tuple(labels) != tuple(verdicts):
        raise _Unmatched
    guilt = _link_offence_routes(
        graph, graph.atom(words["guilt"]), words["scope"], list(verdicts.values())
    )
    return graph.rule(
        graph.group("all", guilt, graph.atom(words["sentence_conviction"])),
        graph.sanction_group(
            "all_of", words["combination"], *_prison_and_fine_or_caning(graph, words)
        ),
    )


def _material_production_meaning(
    graph: _Graph, passage: _Passage, *, nested: bool
) -> Test:
    labels, marker, final = (
        (("i", "ii", "iii"), _ROMAN, r";\s*and")
        if nested
        else (("a", "b", "c"), _LETTER, r"\.")
    )
    introduction, forms, _ = _list_parts(passage, labels, marker=marker)
    lead = introduction.match(
        r"(?:(?P<scope>For\s+the\s+purposes\s+of\s+subsection\s+\(1\)),\s*)?"
        r"(?P<term>the\s+ways\s+in\s+which\s+material\s+is\s+produced)\s+(?P<includes>may\s+include)\s*[—–:]"
    )
    return graph.definition(
        lead["scope"] if lead.match["scope"] else lead["includes"],
        lead["term"],
        *_list_wording(forms, join="or", final=final),
        mode="includes",
    )


def _using_person_in_material_production(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    conduct, punishment, meanings = _require_sections(sections, "1", "2", "3")
    lead, (use, procurement, responsibility), _ = _list_parts(conduct, ("a", "b", "c"))
    opening = lead.match(
        r"Any\s+person\s+(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+who\s*[—–:]"
    )
    direct = use.match(
        r"(?P<uses>uses\s+a\s+person)\s+(?P<age>who\s+is\s+below\s+(?P<limit>[1-9]\d?)\s+years\s+of\s+age)\s+"
        r"(?P<production>for\s+the\s+production\s+of\s+material)\s+which\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+(?P<know>knows)\s+or\s+(?P<reason>has\s+reason\s+to\s+believe)\s+"
        r"(?P<classification>is\s+child\s+abuse\s+material);"
    )
    causes = procurement.match(
        r"(?P<conduct>causes\s+or\s+procures\s+a\s+person\s+of\s+that\s+age\s+to\s+be\s+(?P<same>so\s+used));\s*or"
    )
    permits = responsibility.match(
        r"(?P<responsibility>having\s+the\s+care\s+or\s+custody\s+of\s+a\s+person\s+of\s+that\s+age),\s*"
        r"(?P<agrees>consents\s+to\s+the\s+person\s+being\s+so\s+used)\s+or\s+"
        r"(?P<allows>allows\s+the\s+person\s+to\s+be\s+so\s+used)\."
    )
    head, (care, ways, invited), _ = _list_parts(meanings, ("a", "b", "c"), nested=True)
    scope = head.match(
        r"For\s+the\s+purposes\s+of\s+(?P<scope>subsection\s+\(1\))\s*[—–:]"
    )
    care_words = care.match(
        rf"(?P<finding>a\s+person\s+may\s+have\s+the\s+care\s+of\s+a\s+person\s+below\s+{direct['limit'].text}\s+years\s+of\s+age\s+"
        r"without\s+necessarily\s+being\s+entitled\s+by\s+law\s+to\s+have\s+the\s+custody\s+of\s+the\s+child);"
    )
    care_rule = graph.effect("state", care_words["finding"])
    production = _material_production_meaning(graph, ways, nested=True)
    involvement = _material_use_meaning(graph, invited)
    use_act = graph.mention(
        graph.atom(direct["uses"], direct["age"], direct["production"]),
        direct["uses"],
        target=involvement,
    )
    graph.mention(use_act, direct["production"], target=production)
    direct_route = graph.group("all", use_act, _material_knowledge(graph, direct))
    responsible = graph.mention(
        graph.atom(permits["responsibility"]),
        permits["responsibility"],
        target=care_rule,
    )
    verdict = graph.rule(
        graph.group(
            "any",
            direct_route,
            graph.mention(
                graph.atom(causes["conduct"]), causes["same"], target=direct_route
            ),
            graph.group(
                "all",
                responsible,
                graph.group(
                    "any",
                    *(
                        graph.mention(
                            graph.atom(permits[key]), permits[key], target=direct_route
                        )
                        for key in ("agrees", "allows")
                    ),
                ),
            ),
        ),
        graph.effect("state", opening["guilt"]),
    )
    scoped = graph.mention(graph.effect("state", head), scope["scope"], target=verdict)
    return [
        verdict,
        _material_conviction_sentence(graph, punishment, {"1": verdict}),
        scoped,
        care_rule,
        production,
        involvement,
    ]


def _intentional_material_production(graph: _Graph, sections: _Sections) -> list[Test]:
    conduct, punishment, interpretation = _require_sections(sections, "1", "2", "3")
    words = conduct.match(
        r"Any\s+person\s+who\s+(?P<act>intentionally\s+(?P<produces>produces)\s+"
        r"child\s+abuse\s+material)\s+"
        + _MATERIAL_KNOWLEDGE
        + r"\s+(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\."
    )
    production = _material_production_meaning(graph, interpretation, nested=False)
    act = graph.atom(words["act"])
    graph.mention(act, words["produces"], target=production)
    verdict = graph.rule(
        graph.group("all", act, _material_knowledge(graph, words)),
        graph.effect("state", words["guilt"]),
    )
    return [
        verdict,
        _material_conviction_sentence(graph, punishment, {"1": verdict}),
        production,
    ]


def _listed_material_offence(
    graph: _Graph, passage: _Passage, conduct: Callable[[_Passage], Test]
) -> Test:
    opening, (action, knowledge), _ = _list_parts(passage, ("a", "b"))
    lead = opening.match(
        r"Any\s+person\s+(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+who\s*[—–:]"
    )
    item = action.match(r"(?P<act>[^.;\r\n]+);\s*and")["act"]
    words = knowledge.match(_MATERIAL_KNOWLEDGE + r"\.")
    return graph.rule(
        graph.group("all", conduct(item), _material_knowledge(graph, words)),
        graph.effect("state", lead["guilt"]),
    )


def _material_distribution_and_possession(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    conduct, punishment = _require_sections(sections, "1", "2")

    def distribution(item: _Passage) -> Test:
        words = item.match(
            r"(?P<direct>distributes\s+or\s+sells\s+or\s+offers\s+for\s+sale\s+child\s+abuse\s+material)\s+"
            r"or\s+(?P<possession>has\s+in\s+the\s+person[’']s\s+possession\s+"
            r"child\s+abuse\s+material)\s+(?P<purpose>for\s+the\s+purpose\s+of\s+"
            r"(?P<same>such\s+distribution,\s*sale\s+or\s+offer\s+for\s+sale))"
        )
        direct = graph.atom(words["direct"])
        possessed = graph.mention(
            graph.atom(words["possession"], words["purpose"]),
            words["same"],
            target=direct,
        )
        return graph.group("any", direct, possessed)

    verdict = _listed_material_offence(graph, conduct, distribution)
    return [verdict, _material_conviction_sentence(graph, punishment, {"1": verdict})]


def _material_advertising_routes(graph: _Graph, sections: _Sections) -> list[Test]:
    supply, acquisition, punishment, meaning = _require_sections(
        sections, "1", "2", "3", "4"
    )
    header, items, _ = _list_parts(meaning, ("a", "b", "c"))
    words = header.match(
        r'In\s+(?P<scope>subsection\s+\(1\)),\s*(?P<term>[“"]advertise[”"]),\s*'
        r"(?P<relation>in\s+relation\s+to\s+child\s+abuse\s+material),\s*(?P<includes>includes)\s*[—–:]"
    )
    definition = graph.definition(
        words["includes"],
        (words["term"], words["relation"]),
        *_list_wording(items, join="or"),
        mode="includes",
    )

    def advertisements(item: _Passage) -> Test:
        action = item.match(
            r"(?P<purpose>for\s+the\s+purposes\s+of\s+distributing\s+or\s+selling\s+or\s+offering\s+for\s+sale\s+"
            r"any\s+(?P<material>child\s+abuse\s+material))\s+(?P<advertises>advertises\s+the\s+material)"
        )
        return graph.group(
            "all",
            graph.mention(graph.atom(action["purpose"]), action["material"]),
            graph.mention(
                graph.atom(action["advertises"]),
                action["advertises"],
                target=definition,
            ),
        )

    def offers(item: _Passage) -> Test:
        action = item.match(
            r"(?P<announces>announces\s+or\s+otherwise\s+makes\s+known\s+by\s+any\s+means)\s+"
            r"(?P<offer>any\s+offer)\s+or\s+(?P<purported>purported\s+offer)\s+"
            r"(?P<acquires>to\s+acquire,\s*buy\s+or\s+gain\s+access\s+to\s+any\s+(?P<material>child\s+abuse\s+material))"
        )
        return graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(action["announces"], action[key], action["acquires"]),
                    action["material"],
                )
                for key in ("offer", "purported")
            ),
        )

    advertised = _listed_material_offence(graph, supply, advertisements)
    announced = _listed_material_offence(graph, acquisition, offers)
    graph.mention(definition, words["scope"], target=advertised)
    return [
        advertised,
        announced,
        _material_conviction_sentence(
            graph, punishment, {"1": advertised, "2": announced}
        ),
        definition,
    ]


def _material_possession_or_access(graph: _Graph, sections: _Sections) -> list[Test]:
    conduct, punishment, meaning = _require_sections(sections, "1", "2", "3")
    lead, (possession, access), _ = _list_parts(meaning, ("a", "b"))
    words = lead.match(
        r"For\s+the\s+purposes\s+of\s+(?P<scope>subsection\s+\(1\))\s*[—–:]"
    )
    possession_words = possession.match(
        r"(?P<finding>a\s+person\s+has\s+in\s+the\s+person[’']s\s+possession\s+child\s+abuse\s+material)\s+"
        r"(?P<electronic>that\s+is\s+electronic\s+material)\s+(?P<if>if)\s+"
        r"(?P<control>the\s+person\s+controls\s+access\s+to\s+the\s+material)\s+"
        r"(?P<regardless>whether\s+or\s+not\s+the\s+person\s+has\s+physical\s+possession\s+of\s+the\s+electronic\s+material);\s*and"
    )
    possession_rule = graph.rule(
        graph.group(
            "all",
            graph.atom(possession_words["electronic"]),
            graph.atom(possession_words["control"], possession_words["regardless"]),
        ),
        graph.effect("state", possession_words["finding"]),
        cue=possession_words["if"],
    )
    access_words = access.match(
        r"(?P<term>the\s+ways\s+in\s+which\s+a\s+person\s+gains\s+access\s+to\s+material)\s+"
        r"(?P<includes>may\s+include)\s+(?P<examples>[^;.\r\n]+)\."
    )
    access_rule = graph.definition(
        access_words["includes"],
        access_words["term"],
        access_words["examples"],
        mode="includes",
    )

    def access_or_possession(item: _Passage) -> Test:
        actions = item.match(
            r"(?P<possession>has\s+in\s+the\s+person[’']s\s+possession)\s+or\s+"
            r"(?P<access>has\s+gained\s+access\s+to)\s+(?P<material>child\s+abuse\s+material)"
        )
        branches = []
        for key, expansion in (
            ("possession", possession_rule),
            ("access", access_rule),
        ):
            branch = graph.mention(
                graph.atom(actions[key], actions["material"]), actions["material"]
            )
            branches.append(graph.mention(branch, actions[key], target=expansion))
        return graph.group("any", *branches)

    verdict = _listed_material_offence(graph, conduct, access_or_possession)
    scope = graph.mention(graph.effect("state", lead), words["scope"], target=verdict)
    return [
        verdict,
        _material_conviction_sentence(graph, punishment, {"1": verdict}),
        scope,
        possession_rule,
        access_rule,
    ]


def _abusive_material_meaning(graph: _Graph, passage: _Passage, person: str) -> Test:
    lead, items, _ = _list_parts(passage, ("a", "b", "c"), nested=True)
    definition = lead.match(
        rf'In\s+this\s+section,\s*(?P<term>[“"]abusive\s+material[”"]),\s*(?P<relation>in\s+relation\s+to\s+{person}),\s*'
        r"(?P<means>means)\s+(?P<body>material\s+that\s+depicts)\s*[—–:]"
    )
    image_head, alternatives, _ = _list_parts(
        items[0], ("i", "ii", "iii", "iv"), marker=_ROMAN
    )
    image = image_head.match(rf"(?P<image>an\s+image\s+of\s+{person})\s*[—–:]")["image"]
    types = _list_wording(alternatives, join="or", final=";")
    if any(
        not re.match(
            r"(?:as a victim of|engaged in|in the presence of)\b", term.text, re.I
        )
        for term in types
    ):
        raise _Unmatched
    sexual = (
        r"where\s+the\s+depiction\s+is\s+sexual\s+and\s+in\s+circumstances\s+\(whether\s+or\s+not\s+apparent\s+from\s+the\s+depiction\)\s+"
        r"which\s+reasonable\s+persons\s+would\s+regard\s+as\s+being\s+offensive"
    )
    other, limited = _list_wording(items[1:], join="or")
    other.match(
        rf"the\s+genital\s+region\s+or\s+buttocks\s+\(whether\s+exposed\s+or\s+covered\)\s+of\s+{person},\s*{sexual}"
    )
    limitation = limited.match(
        rf"the\s+breasts\s+\(whether\s+exposed\s+or\s+covered\)\s+of\s+{person}\s+(?P<qualifier>if\s+{person}\s+is\s+female),\s*{sexual}"
    )
    illustrated = graph.group(
        "any", *(graph.atom(definition["body"], image, kind) for kind in types)
    )
    condition = graph.group(
        "any",
        illustrated,
        graph.atom(definition["body"], other),
        graph.atom(definition["body"], limited),
    )
    return graph.rule(
        condition,
        graph.definition(
            definition["means"],
            (definition["term"], definition["relation"]),
            image,
            *types,
            other,
            limited,
        ),
        cue=limitation["qualifier"],
    )


def _exploitative_material_offences(graph: _Graph, sections: _Sections) -> list[Test]:
    applicability, use, produce, deal, inclusions, glossary = _require_sections(
        sections, "1", "2", "3", "4", "5", "6"
    )
    start = applicability.match(
        r"(?P<scope>This\s+section\s+applies\s+only)\s+where\s+(?P<relation>a\s+person\s+\((?P<a>[A-Z])\)\s+is\s+in\s+a\s+relationship\s+"
        r"with\s+another\s+person\s+\((?P<b>[A-Z])\)\s+who\s+is\s+of\s+or\s+above\s+[1-9]\d?\s+but\s+below\s+[1-9]\d?\s+years\s+of\s+age,\s*"
        r"that\s+is\s+exploitative\s+of\s+(?P=b))\."
    )
    a, b = start["a"].text, start["b"].text
    if a == b:
        raise _Unmatched
    scope = graph.rule(
        graph.atom(start["relation"]), graph.effect("state", start["scope"])
    )
    production, involvement = _production_and_use_meanings(graph, inclusions)
    material = _abusive_material_meaning(graph, glossary, b)
    ending = (
        r"\s+(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+and\s+"
        + _PRISON_AND_FINE_OR_CANING
        + r"\."
    )
    heading = rf"A\s+person\s+\({a}\)\s+who\s+"
    use_words = use.match(
        heading
        + rf"(?P<uses>uses\s+{b})\s+(?P<production>for\s+the\s+production\s+of\s+material)\s+which\s+"
        rf"(?P<knows>{a}\s+knows\s+or\s+has\s+reason\s+to\s+believe\s+is\s+(?P<material>abusive\s+material))\s+or\s+"
        rf"(?P<causes>causes\s+or\s+procures\s+{b}\s+to\s+be\s+(?P<ref>so\s+used))"
        + ending
    )
    direct = graph.atom(use_words["uses"], use_words["production"], use_words["knows"])
    for phrase, target in (
        ("uses", involvement),
        ("production", production),
        ("material", material),
    ):
        graph.mention(direct, use_words[phrase], target=target)
    use_routes = graph.group(
        "any",
        direct,
        graph.mention(graph.atom(use_words["causes"]), use_words["ref"], target=direct),
    )
    production_words = produce.match(
        heading
        + rf"(?P<production>intentionally\s+produces\s+(?P<material>abusive\s+material\s+of\s+{b}))"
        + ending
    )
    producing = graph.mention(
        graph.atom(production_words["production"]),
        production_words["production"],
        target=production,
    )
    graph.mention(producing, production_words["material"], target=material)
    dealing = deal.match(
        heading
        + rf"(?P<transfer>distributes\s+or\s+sells\s+or\s+offers\s+for\s+sale\s+abusive\s+material\s+of\s+{b})\s+or\s+"
        rf"(?P<possession>has\s+in\s+{a}[’']s\s+possession\s+abusive\s+material\s+of\s+{b}\s+for\s+the\s+purpose\s+of\s+such\s+distribution,\s*sale\s+or\s+offer\s+for\s+sale);\s*and\s+"
        rf"(?P<knows>knowing)\s+or\s+(?P<reason>having\s+reason\s+to\s+believe)\s+(?P<content>that\s+the\s+material\s+is\s+abusive\s+material\s+of\s+{b})"
        + ending
    )
    transfers = graph.group(
        "any", graph.atom(dealing["transfer"]), graph.atom(dealing["possession"])
    )
    knowing = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(dealing[word], dealing["content"]),
                dealing["content"],
                target=material,
            )
            for word in ("knows", "reason")
        ),
    )
    rules: list[Test] = []
    for words, condition in (
        (use_words, use_routes),
        (production_words, producing),
        (dealing, graph.group("all", transfers, knowing)),
    ):
        applies = graph.mention(
            graph.atom(start["relation"]), start["scope"], target=scope
        )
        verdict = graph.rule(
            graph.group("all", applies, condition),
            graph.effect("state", words["finding"]),
        )
        penalty = graph.rule(
            graph.mention(
                graph.atom(words["sentence_conviction"]),
                words["sentence_conviction"],
                target=verdict,
            ),
            graph.sanction_group(
                "all_of",
                words["combination"],
                *_prison_and_fine_or_caning(graph, words),
            ),
        )
        rules.extend((verdict, penalty))
    return [scope, *rules, production, involvement, material]


_DEFENCE_UNDER_SECTIONS = (
    r"(?P<defence>It\s+is\s+a\s+defence\s+to\s+a\s+charge\s+for\s+an\s+offence\s+under\s+"
    rf"(?P<cite>sections\s+{_SECTION_NUMBER}\s+to\s+{_SECTION_NUMBER}))"
)


def _unintentional_acquisition_defence(graph: _Graph, passage: _Passage) -> Test:
    lead, arms, _ = _list_parts(passage, ("a", "b"))
    provision = lead.match(
        r"(?P<defence>It\s+is\s+a\s+defence\s+to\s+a\s+charge\s+for\s+an\s+offence\s+of\s+having\s+possession\s+of\s+or\s+gaining\s+access\s+to\s+child\s+abuse\s+material\s+under\s+"
        rf"(?P<cite>section\s+{_SECTION_NUMBER}))\s+(?P<burden>for\s+the\s+accused\s+person\s+to\s+prove\s+that)\s+"
        r"the\s+accused\s+person\s*[—–:]"
    )
    accidental, response = _list_wording(arms, join="and")
    accidental.match(
        r"did\s+not\s+intentionally\s+come\s+into\s+possession\s+of\s+or\s+gain\s+access\s+to\s+child\s+abuse\s+material"
    )
    wording = response.match(
        r"(?P<awareness>on\s+becoming\s+aware\s+of\s+having\s+come\s+into\s+possession\s+of\s+or\s+gaining\s+access\s+to\s+child\s+abuse\s+material),\s*"
        r"(?P<time>as\s+soon\s+as\s+it\s+was\s+practicable\s+to\s+do\s+so),\s*"
        r"(?P<steps>took\s+all\s+reasonable\s+steps\s+in\s+the\s+circumstances\s+to\s+cease\s+possession\s+of\s+or\s+access\s+to\s+the\s+material)"
    )
    return graph.rule(
        graph.group(
            "all",
            graph.atom(accidental),
            graph.atom(wording["awareness"], wording["time"], wording["steps"]),
        ),
        graph.mention(
            graph.effect("state", provision["defence"], provision["burden"]),
            provision["cite"],
        ),
    )


def _required_retention_defence(graph: _Graph, passage: _Passage) -> Test:
    lead, arms, _ = _list_parts(passage, ("a", "b"), nested=True)
    provision = lead.match(_DEFENCE_UNDER_SECTIONS + r"\s+(?P<cue>if)\s*[—–:]")
    premise, purposes, _ = _list_parts(arms[0], ("i", "ii", "iii"), marker=_ROMAN)
    qualifiers = premise.match(
        r"the\s+act\s+that\s+is\s+alleged\s+to\s+constitute\s+the\s+offence\s+was\s+done\s+for\s+any\s+of\s+the\s+following\s+purposes\s+"
        r"(?P<harm>without\s+intent\s+to\s+cause\s+injury\s+to\s+the\s+person\s+depicted\s+in\s+the\s+child\s+abuse\s+material)\s+and\s+"
        r"(?P<cause>with\s+reasonable\s+cause):"
    )
    permitted = _list_wording(purposes, final=r";\s*and")
    duration = arms[1].match(
        r"(?P<limit>the\s+child\s+abuse\s+material\s+was\s+not\s+kept\s+for\s+a\s+period\s+longer\s+than\s+what\s+was\s+reasonably\s+"
        r"necessary\s+or\s+required\s+for\s+the\s+purposes\s+mentioned\s+in\s+(?P<ref>paragraph\s+\(a\)))\."
    )
    alternatives = graph.group("any", *(graph.atom(p) for p in permitted))
    return graph.rule(
        graph.group(
            "all",
            graph.atom(qualifiers["harm"]),
            graph.atom(qualifiers["cause"]),
            alternatives,
            graph.mention(
                graph.atom(duration["limit"]), duration["ref"], target=alternatives
            ),
        ),
        graph.mention(graph.effect("state", provision["defence"]), provision["cite"]),
        cue=provision["cue"],
    )


def _legitimate_purpose_defence(graph: _Graph, passage: _Passage) -> list[Test]:
    body, explanation = _split_unnumbered_tail(passage, r"Explanation\.[^\S\r\n]*[—–]")
    opening, arms, _ = _list_parts(body, ("a", "b"))
    provision = opening.match(
        _DEFENCE_UNDER_SECTIONS
        + r"\s+(?P<cue>if)\s+the\s+act\s+that\s+is\s+alleged\s+to\s+constitute\s+the\s+offence\s*[—–:]"
    )
    purpose, risk = _list_wording(arms, join="and")
    criteria = purpose.match(
        r"has\s+a\s+legitimate\s+purpose\s+related\s+to\s+science,\s*medicine,\s*education\s+or\s+(?P<art>art)"
    )
    risk.match(
        r"did\s+not\s+pose\s+an\s+undue\s+risk\s+of\s+harm\s+to\s+any\s+person\s+below\s+[1-9]\d?\s+years\s+of\s+age"
    )
    note = explanation.match(
        _EXPLANATION_LABEL
        + r"(?P<finding>An\s+act\s+has\s+a\s+legitimate\s+purpose\s+related\s+to\s+art)\s+"
        + r"(?P<art>which\s+reasonable\s+persons\s+would\s+regard\s+as\s+art)\."
    )
    art = graph.rule(graph.atom(note["art"]), graph.effect("state", note["finding"]))
    rule = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(purpose), criteria["art"], target=art),
            graph.atom(risk),
        ),
        graph.mention(graph.effect("state", provision["defence"]), provision["cite"]),
        cue=provision["cue"],
    )
    return [rule, art]


def _identity_material_defence(graph: _Graph, passage: _Passage) -> Test:
    opening, arms, _ = _list_parts(passage, ("a", "b"))
    provision = opening.match(_DEFENCE_UNDER_SECTIONS + r"\s+(?P<cue>if)\s*[—–:]")
    age, identity = _list_wording(arms, join="and")
    a = age.match(
        r"the\s+accused\s+person\s+\((?P<a>[A-Z])\)\s+is\s+below\s+[1-9]\d?\s+years\s+of\s+age"
    )["a"].text
    identity.match(
        rf"the\s+child\s+abuse\s+material\s+that\s+is\s+alleged\s+to\s+constitute\s+the\s+offence\s+is\s+an\s+image\s+of\s+{a}\s+alone"
    )
    return graph.rule(
        graph.group("all", graph.atom(age), graph.atom(identity)),
        graph.mention(graph.effect("state", provision["defence"]), provision["cite"]),
        cue=provision["cue"],
    )


def _defences_by_cited_route(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, arms, _ = _list_parts(passage, ("a", "b", "c", "d"), nested=True)
    wording = lead.match(
        r"(?P<defence>It\s+is\s+a\s+defence\s+to\s+a\s+charge\s+for\s+the\s+following\s+offences)\s+"
        r"in\s+circumstances\s+where\s+(?P<marriage>the\s+offender\s+\([A-Z]\)\s+and\s+the\s+person\s+below\s+[1-9]\d?\s+years\s+of\s+age\s+\([A-Z]\)\s+are\s+married)\s+"
        r"and\s+(?P<subject>subject\s+to\s+(?P<ref>the\s+following\s+respective\s+conditions)):"
    )
    basis = rf"(?P<case>an\s+offence\s+under\s+(?P<cite>section\s+{_PROVISION_CITATION}(?:\s+or\s+{_PROVISION_CITATION})?))\s+(?P<cue>if)\s+"
    results = []

    def scoped(words: _Capture, *criteria: Test) -> Test:
        restriction = graph.group("all", *criteria)
        rule = graph.rule(
            graph.group("all", graph.atom(wording["marriage"]), restriction),
            graph.mention(
                graph.effect("state", wording["defence"], words["case"]), words["cite"]
            ),
            cue=words["cue"],
        )
        return graph.subject_to(
            rule, wording["subject"], wording["ref"], restriction=restriction
        )

    for clause, labels in zip(
        arms[:3], (("i", "ii", "iii"), ("i", "ii", "iii"), ("i", "ii")), strict=True
    ):
        intro, required, _ = _list_parts(clause, labels, marker=_ROMAN)
        words = intro.match(basis + r"(?P<test>the\s+[^.;\r\n]+?)\s*[—–:]")
        conditions = _list_wording(required, join="and", final=";")
        results.append(
            scoped(words, *(graph.atom(words["test"], item) for item in conditions))
        )
    words = arms[-1].match(
        basis
        + r"(?P<consent>the\s+possession\s+of\s+the\s+child\s+abuse\s+material\s+was\s+with\s+[A-Z][’']s\s+consent)\s+and\s+"
        + r"(?P<depiction>the\s+material\s+depicts\s+[A-Z]\s+only,\s*[A-Z]\s+and\s+[A-Z]\s+only,\s*or\s+[A-Z]\s+only\s+if\s+[A-Z]\s+is\s+below\s+[1-9]\d?\s+years\s+of\s+age)\."
    )
    results.append(
        scoped(words, graph.atom(words["consent"]), graph.atom(words["depiction"]))
    )
    return results


def _material_offence_defences(graph: _Graph, sections: _Sections) -> list[Test]:
    unintentional, official, legitimate, identity, nondefence, by_route = (
        _require_sections(sections, "1", "2", "3", "4", "5", "6")
    )
    words = nondefence.match(
        r"To\s+avoid\s+doubt,\s*(?P<nondefence>it\s+is\s+not\s+a\s+defence\s+to\s+a\s+charge\s+for\s+an\s+offence\s+relating\s+to\s+child\s+abuse\s+material\s+or\s+"
        rf"abusive\s+material\s+\(as\s+the\s+case\s+may\s+be\)\s+under\s+(?P<cite>sections\s+{_SECTION_NUMBER}\s+to\s+{_SECTION_NUMBER}))\s+"
        r"that,\s*(?P<condition>at\s+the\s+time\s+of\s+the\s+conduct\s+constituting\s+the\s+offence,\s*the\s+accused\s+was\s+under\s+a\s+mistaken\s+but\s+honest\s+and\s+reasonable\s+belief\s+"
        r"that\s+reasonable\s+persons\s+would\s+not\s+regard\s+the\s+child\s+abuse\s+material\s+or\s+abusive\s+material\s+\(as\s+the\s+case\s+may\s+be\)\s+as\s+being,\s*in\s+the\s+circumstances,\s*offensive)\."
    )
    return [
        _unintentional_acquisition_defence(graph, unintentional),
        _required_retention_defence(graph, official),
        *_legitimate_purpose_defence(graph, legitimate),
        _identity_material_defence(graph, identity),
        graph.rule(
            graph.atom(words["condition"]),
            graph.mention(graph.effect("state", words["nondefence"]), words["cite"]),
        ),
        *_defences_by_cited_route(graph, by_route),
    ]


_RECORDING_OFFENCE_SCOPE = (
    r"(?:this\s+section|subsection\s+\(\d+[A-Z]?\)(?:\s+or\s+\(\d+[A-Z]?\))?)"
)


def _recording_offence_penalties(
    graph: _Graph,
    ordinary: _Passage,
    higher: _Passage,
    verdicts: list[Test],
    higher_label: str,
) -> list[Test]:
    words = ordinary.match(
        rf"(?P<subject>Subject\s+to\s+(?P<ref>subsection\s+\({higher_label}\))),\s*"
        rf"(?P<guilt>a\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<offence>{_RECORDING_OFFENCE_SCOPE}))\s+"
        r"(?P<conviction>shall\s+on\s+conviction)\s+be\s+punished\s+with\s+(?P<sentence>[^.;\r\n]+)\."
    )
    if re.match(r"(?:Where|If)\s+", higher.text, re.I):
        choice = higher.match(
            r"(?P<cue>Where|If)\s+(?P<age>the\s+(?:intimate\s+)?image\s+or\s+recording\s+mentioned\s+in\s+subsection\s+\(\d+\)"
            r"(?:\(a\)\s+or\s+\(b\))?\s+is\s+of\s+a\s+person\s+below\s+[1-9]\d?\s+years\s+of\s+age),\s*"
            rf"(?P<guilty>a\s+person\s+who\s+is\s+guilty\s+of\s+an\s+offence\s+under\s+(?P<scope>{_RECORDING_OFFENCE_SCOPE}))\s+"
            + _PRISON_AND_FINE_OR_CANING
            + r"\."
        )
    else:
        choice = higher.match(
            rf"(?P<guilty>A\s+person\s+who\s+commits\s+an\s+offence\s+under\s+(?P<scope>{_RECORDING_OFFENCE_SCOPE}))\s+"
            r"(?P<age>against\s+a\s+person(?:\s+\([A-Z]\))?\s+who\s+is\s+below\s+[1-9]\d?\s+years\s+of\s+age)\s+"
            + _PRISON_AND_FINE_OR_CANING
            + r"\."
        )
    if choice.match["sentence_conviction"] is None:
        raise _Unmatched
    increased = graph.rule(
        graph.group(
            "all",
            _link_offence_routes(
                graph, graph.atom(choice["guilty"]), choice["scope"], verdicts
            ),
            graph.atom(choice["age"]),
        ),
        graph.sanction_group(
            "all_of", choice["combination"], *_prison_and_fine_or_caning(graph, choice)
        ),
        cue=choice["cue"] if "cue" in choice.match.re.groupindex else None,
    )
    if is_complete_penalty_effect("shall be punished with " + words["sentence"].text):
        sanction = graph.effect("require", words["conviction"], words["sentence"])
    else:
        sanction = _combined_sanctions(graph, words["sentence"])
    ordinary_rule = graph.rule(
        graph.group(
            "all",
            _link_offence_routes(
                graph, graph.atom(words["guilt"]), words["offence"], verdicts
            ),
            graph.atom(words["conviction"]),
        ),
        sanction,
    )
    return [
        graph.subject_to(
            ordinary_rule, words["subject"], words["ref"], restriction=increased
        ),
        increased,
    ]


def _intimate_image_meanings(graph: _Graph, passage: _Passage) -> tuple[Test, Test]:
    lead, clauses, _ = _list_parts(passage, ("a", "b"), nested=True)
    words = lead.match(
        r'In\s+this\s+section,\s*(?P<term>[“"]intimate\s+image\s+or\s+recording[”"]),\s*(?P<person>in\s+relation\s+to\s+a\s+person\s+\([A-Z]\))\s*[—–:]'
    )
    scope, kinds, _ = _list_parts(clauses[0], ("i", "ii", "iii"), marker=_ROMAN)
    base = scope.match(r"(?P<means>means)\s+an\s+image\s+or\s+recording\s*[—–:]")
    shapes = _list_wording(kinds, join="or", final=r";\s*and")
    if any(not item.text.casefold().startswith("of ") for item in shapes):
        raise _Unmatched
    defined = graph.definition(base["means"], (words["term"], words["person"]), *shapes)
    add = clauses[1].match(
        r"(?P<includes>includes)\s+(?P<meaning>an\s+image\s+or\s+recording,\s*in\s+any\s+form,\s*that\s+has\s+been\s+altered\s+or\s+generated\s+"
        r"to\s+appear\s+to\s+show\s+any\s+of\s+the\s+things\s+mentioned\s+in\s+(?P<reference>paragraph\s+\(a\)))\s+"
        r"(?P<exclude>but\s+excludes)\s+(?P<unreal>an\s+image\s+so\s+altered\s+or\s+generated\s+that\s+no\s+reasonable\s+person\s+would\s+believe\s+that\s+it\s+depicts\s+[A-Z])\."
    )
    synthetic = graph.mention(
        graph.definition(
            add["includes"],
            (words["term"], words["person"]),
            add["meaning"],
            mode="includes",
        ),
        add["reference"],
        target=defined,
    )
    return defined, graph.exception(
        synthetic, add["exclude"], graph.atom(add["unreal"])
    )


def _intimate_image_distribution_and_threat(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    distribution, threat, normal, aggravated, definition, proof = _require_sections(
        sections, "1", "2", "3", "4", "5", "6"
    )
    definitions = list(_intimate_image_meanings(graph, definition))
    verdicts = []
    for provision, definition_verb in (
        (distribution, r"intentionally\s+or\s+knowingly\s+distributes"),
        (threat, r"knowingly\s+threatens\s+the\s+distribution\s+of"),
    ):
        lead, arms, _ = _list_parts(provision, ("a", "b", "c"))
        head = lead.match(
            r"Any\s+person\s+\([A-Z]\)\s+(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+who\s*[—–:]"
        )
        act, consent, harm = _list_wording(arms, join="and")
        action = act.match(
            rf"{definition_verb}\s+an\s+(?P<ref>intimate\s+image\s+or\s+recording)\s+of\s+another\s+person\s+\((?P<b>[A-Z])\)"
        )
        subject = action["b"].text
        consent.match(rf"without\s+{subject}[’']s\s+consent\s+to\s+the\s+distribution")
        impact = "distribution" if provision is distribution else "threat"
        facts = harm.match(
            rf"(?P<knows>knows)\s+or\s+(?P<reason>has\s+reason\s+to\s+believe)\s+"
            rf"(?P<effect>that\s+the\s+{impact}\s+will\s+or\s+is\s+likely\s+to\s+cause\s+{subject}\s+humiliation,\s*alarm\s+or\s+distress)"
        )
        knowledge = graph.group(
            "any",
            *(graph.atom(facts[part], facts["effect"]) for part in ("knows", "reason")),
        )
        verdicts.append(
            graph.rule(
                graph.group(
                    "all",
                    _link_offence_routes(
                        graph, graph.atom(act), action["ref"], definitions
                    ),
                    graph.atom(consent),
                    knowledge,
                ),
                graph.effect("state", head["guilt"]),
            )
        )
    lead, arms, _ = _list_parts(proof, ("a", "b"))
    limits = lead.match(
        r"For\s+the\s+purposes\s+of\s+(?P<scope>subsection\s+\(2\)),\s*(?P<not>it\s+is\s+not\s+necessary\s+for\s+the\s+prosecution\s+to\s+prove)\s*[—–:]"
    )
    exists, if_exists = _list_wording(arms, join="or")
    exists.match(
        r"that\s+the\s+image\s+or\s+recording\s+mentioned\s+in\s+the\s+threat\s+exists"
    )
    actual = if_exists.match(
        r"(?P<if>if)\s+(?P<condition>the\s+image\s+or\s+recording\s+mentioned\s+in\s+the\s+threat\s+exists),\s*"
        r"(?P<fact>that\s+it\s+is\s+in\s+fact\s+an\s+intimate\s+image\s+or\s+recording)"
    )
    no_need = graph.mention(
        graph.effect("state", limits["not"], exists),
        limits["scope"],
        target=verdicts[1],
    )
    need_if = graph.rule(
        graph.atom(actual["condition"]),
        graph.mention(
            graph.effect("state", limits["not"], actual["fact"]),
            limits["scope"],
            target=verdicts[1],
        ),
        cue=actual["if"],
    )
    return [
        *verdicts,
        *_recording_offence_penalties(graph, normal, aggravated, verdicts, "4"),
        *definitions,
        no_need,
        need_if,
    ]


def _private_observation_and_recording(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    routes = _require_sections(sections, "1", "2", "3", "4", "5", "6", "7", "8", "9")
    verdicts: list[Test] = []
    for passage, beginning in zip(
        routes[:5],
        (
            r"intentionally\s+observes",
            r"operates\s+equipment",
            r"intentionally\s+or\s+knowingly\s+records",
            r"operates\s+equipment",
            r"intentionally\s+or\s+knowingly\s+records",
        ),
        strict=True,
    ):
        lead, clauses, _ = _list_parts(passage, ("a", "b"))
        words = lead.match(
            r"Any\s+person\s+\((?P<a>[A-Z])\)\s+(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+who\s*[—–:]"
        )
        conduct, knowledge = _list_wording(clauses, join="and")
        if not re.match(beginning + r"\b", conduct.text) or not re.search(
            r"\bwithout\s+[^.;]+?\s+consent\b", conduct.text
        ):
            raise _Unmatched
        fault = knowledge.match(
            r"(?P<knows>knows)\s+or\s+(?P<reason>has\s+reason\s+to\s+believe)\s+"
            r"(?P<consent>that\s+[A-Z]\s+(?:\([^.;\r\n]+\)\s+)?does\s+not\s+consent\s+to\s+[^.;\r\n]+)"
        )
        act = graph.atom(conduct)
        if private := re.search(
            r"doing\s+a\s+(?P<term>private\s+act)\b", conduct.text, re.I
        ):
            graph.mention(act, conduct.slice(*private.span("term")))
        mental = graph.group(
            "any",
            *(graph.atom(fault[k], fault["consent"]) for k in ("knows", "reason")),
        )
        verdicts.append(
            graph.rule(
                graph.group("all", act, mental), graph.effect("state", words["guilt"])
            )
        )
    words = routes[5].match(
        r"Any\s+person\s+\((?P<a>[A-Z])\)\s+who\s+(?P<equipment>installs\s+equipment),\s*or\s+"
        r"(?P<structure>constructs\s+or\s+adapts\s+a\s+structure\s+or\s+part\s+of\s+a\s+structure),\s*"
        r"(?P<intent>with\s+the\s+intention\s+of\s+enabling\s+(?P=a)\s+or\s+another\s+person\s+to\s+commit\s+an\s+offence\s+under\s+"
        r"(?P<scope>subsection\s+\(1\),\s*\(2\),\s*\(3\),\s*\(4\)\s+or\s+\(5\)))\s+(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\."
    )
    verdicts.append(
        graph.rule(
            graph.group(
                "all",
                graph.group(
                    "any",
                    graph.atom(words["equipment"]),
                    graph.atom(words["structure"]),
                ),
                _link_offence_routes(
                    graph, graph.atom(words["intent"]), words["scope"], verdicts
                ),
            ),
            graph.effect("state", words["guilt"]),
        )
    )
    presumption = routes[8].match(
        r"(?P<proceedings>In\s+any\s+proceedings\s+for\s+an\s+offence\s+under\s+(?P<here>this\s+section)),\s*where\s+"
        r"(?P<recording>a\s+person\s+\((?P<a>[A-Z])\)\s+has\s+made\s+a\s+recording\s+of\s+another\s+person\s+\((?P<b>[A-Z])\)\s+doing\s+a\s+private\s+act\s+or\s+of\s+"
        r"[^.;\r\n]+?\s+in\s+circumstances\s+where\s+the\s+genital\s+region,\s*breasts\s+or\s+buttocks\s+would\s+not\s+otherwise\s+be\s+visible),\s*"
        r"(?P<state>it\s+is\s+presumed)\s+(?P<until>until)\s+(?P<proof>the\s+contrary\s+is\s+proved)\s+"
        r"(?P<effect>that\s+(?P=b)\s+did\s+not\s+consent\s+to\s+(?P=a)\s+making\s+the\s+recording)\."
    )
    target = graph.rule(
        graph.group(
            "all",
            _link_offence_routes(
                graph,
                graph.atom(presumption["proceedings"]),
                presumption["here"],
                verdicts,
            ),
            graph.atom(presumption["recording"]),
        ),
        graph.effect("state", presumption["state"], presumption["effect"]),
    )
    limitation = graph.exception(
        target, presumption["until"], graph.atom(presumption["proof"])
    )
    return [
        *verdicts,
        *_recording_offence_penalties(graph, routes[6], routes[7], verdicts, "8"),
        limitation,
    ]


def _electronic_possession_and_access_meanings(
    graph: _Graph, passage: _Passage
) -> tuple[Test, Test, Test]:
    lead, clauses, _ = _list_parts(passage, ("a", "b"), nested=True)
    lead.match(r"For\s+the\s+purposes\s+of\s+subsection\s+\(1\)\s*[—–:]")
    possession = clauses[0].match(
        rf"(?P<finding>a\s+person\s+has\s+in\s+{_POSSESSIVE}\s+possession\s+an\s+image\s+or\s+recording\s+of\s+another\s+person\s+that\s+is\s+in\s+electronic\s+form)\s+"
        rf"(?P<if>if)\s+(?P<controls>{_COMPARATIVE_PRONOUN}\s+controls\s+access\s+to\s+the\s+electronic\s+image\s+or\s+recording),\s*"
        rf"(?P<regardless>whether\s+or\s+not\s+{_COMPARATIVE_PRONOUN}\s+has\s+physical\s+possession\s+of\s+the\s+electronic\s+image\s+or\s+recording);\s*and"
    )
    holds = graph.rule(
        graph.atom(possession["controls"]),
        graph.effect("state", possession["finding"]),
        cue=possession["if"],
    )
    note = graph.mention(
        graph.effect("state", possession["regardless"]),
        possession["regardless"],
        target=holds,
    )
    prefix, modes, _ = _list_parts(clauses[1], ("i", "ii"), marker=_ROMAN)
    access = prefix.match(
        r"(?P<term>the\s+ways\s+in\s+which\s+a\s+person\s+gains\s+access\s+to\s+an\s+image\s+or\s+recording)\s+"
        r"(?P<includes>may\s+include)\s*[—–:]"
    )
    return (
        holds,
        note,
        graph.definition(
            access["includes"],
            access["term"],
            *_list_wording(modes, join="or"),
            mode="includes",
        ),
    )


def _intimate_image_possession_or_production(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    (
        possession,
        penalty,
        aggravation,
        kinds,
        production,
        other_penalty,
        other_aggravation,
        production_def,
    ) = _require_sections(sections, "1", "2", "3", "4", "5", "6", "7", "8")
    holds, no_physical_need, access_type = _electronic_possession_and_access_meanings(
        graph, kinds
    )
    head, clauses, _ = _list_parts(production_def, ("a", "b", "c"))
    words = head.match(
        r"For\s+the\s+purposes\s+of\s+subsection\s+\(5\),\s*(?P<term>the\s+ways\s+in\s+which\s+material\s+is\s+produced)\s+"
        r"(?P<include>may\s+include)\s*[—–:]"
    )
    form = graph.definition(
        words["include"],
        words["term"],
        *_list_wording(clauses, join="or"),
        mode="includes",
    )
    head, clauses, _ = _list_parts(possession, ("a", "b"), nested=True)
    words = head.match(
        rf"Any\s+person\s+(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+who\s+(?P<holds>has\s+in\s+{_POSSESSIVE}\s+possession)\s+or\s+"
        r"(?P<access>has\s+gained\s+access\s+to)\s+(?P<subject>an\s+image\s+or\s+recording\s+of\s+another\s+person)\s+and\s*[—–:]"
    )
    action = graph.group(
        "any",
        graph.mention(
            graph.atom(words["holds"], words["subject"]), words["holds"], target=holds
        ),
        graph.mention(
            graph.atom(words["access"], words["subject"]),
            words["access"],
            target=access_type,
        ),
    )
    first = clauses[0].match(
        rf"(?P<knowledge>knows\s+or\s+has\s+reason\s+to\s+believe\s+that\s+the\s+image\s+or\s+recording\s+was\s+obtained\s+through\s+the\s+commission\s+of\s+an\s+offence\s+under\s+(?P<ref>section\s+{_SECTION_NUMBER}));\s*or"
    )
    intro, nested, _ = _list_parts(clauses[1], ("i", "ii", "iii"), marker=_ROMAN)
    wants = intro.match(
        r"(?P<knows>knows\s+or\s+has\s+reason\s+to\s+believe\s+that)\s*[—–:]"
    )
    identity, lack, harm = _list_wording(nested, join="and")
    ref = identity.match(
        rf"the\s+image\s+or\s+recording\s+is\s+an\s+intimate\s+image\s+or\s+recording\s+as\s+defined\s+in\s+(?P<ref>section\s+{_PROVISION_CITATION})"
    )
    share = r"the\s+possession\s+of\s+or\s+access\s+to\s+the\s+image\s+or\s+recording"
    lack.match(
        share
        + r"\s+was\s+without\s+the\s+consent\s+of\s+the\s+person\s+depicted\s+in\s+the\s+image\s+or\s+recording"
    )
    harm.match(
        share
        + r"\s+will\s+or\s+is\s+likely\s+to\s+cause\s+humiliation,\s*alarm\s+or\s+distress\s+to\s+the\s+person\s+depicted\s+in\s+the\s+image\s+or\s+recording"
    )
    kind = graph.group(
        "any",
        graph.mention(graph.atom(first["knowledge"]), first["ref"]),
        graph.group(
            "all",
            graph.atom(wants["knows"]),
            graph.mention(graph.atom(identity), ref["ref"]),
            graph.atom(lack),
            graph.atom(harm),
        ),
    )
    possessing = graph.rule(
        graph.group("all", action, kind), graph.effect("state", words["guilt"])
    )
    head, clauses, _ = _list_parts(production, ("a", "b"))
    words = head.match(
        r"Any\s+person\s+who\s+(?P<act>intentionally\s+produces\s+an\s+intimate\s+image\s+or\s+recording)\s+"
        rf"\(as\s+defined\s+in\s+(?P<ref>section\s+{_PROVISION_CITATION})\)\s+of\s+another\s+person\s+\((?P<b>[A-Z])\)\s*[—–:]"
    )
    b = words["b"].text
    lack = clauses[0].match(rf"(?P<lack>without\s+the\s+consent\s+of\s+{b});\s*and")[
        "lack"
    ]
    outcome = clauses[1].match(
        r"(?P<know>knowing)\s+or\s+(?P<reason>having\s+reason\s+to\s+believe)\s+"
        rf"(?P<impact>that\s+the\s+production\s+of\s+the\s+image\s+or\s+recording\s+will\s+or\s+is\s+likely\s+to\s+cause\s+humiliation,\s*alarm\s+or\s+distress\s+to\s+{b}),\s*"
        r"\r?\n\s*(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\."
    )
    making = graph.mention(
        graph.mention(graph.atom(words["act"]), words["ref"]), words["act"], target=form
    )
    producing = graph.rule(
        graph.group(
            "all",
            making,
            graph.atom(lack),
            graph.group(
                "any",
                *(
                    graph.atom(outcome[k], outcome["impact"])
                    for k in ("know", "reason")
                ),
            ),
        ),
        graph.effect("state", outcome["guilt"]),
    )
    return [
        possessing,
        *_recording_offence_penalties(graph, penalty, aggravation, [possessing], "3"),
        producing,
        *_recording_offence_penalties(
            graph, other_penalty, other_aggravation, [producing], "7"
        ),
        holds,
        no_physical_need,
        access_type,
        form,
    ]


def _referential_image_definition(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r'(?P<term>[“"]image[”"])\s+(?P<means>means\s+(?P<body>a\s+still,\s*moving,\s*recorded\s+or\s+unrecorded\s+image))\s+'
        r"and\s+(?P<includes>includes\s+(?P<methods>an\s+image\s+produced\s+by\s+any\s+means))\s+and,\s*"
        r"(?P<context>where\s+the\s+context\s+requires),\s*(?P<dimension>a\s+three[-‐‑]dimensional\s+image);"
    )
    default = graph.definition(words["means"], words["term"], words["body"])
    media = graph.mention(
        graph.definition(
            words["includes"], words["term"], words["methods"], mode="includes"
        ),
        words["includes"],
        target=default,
    )
    dimensions = graph.rule(
        graph.atom(words["context"]),
        graph.mention(
            graph.definition(
                words["dimension"], words["term"], words["dimension"], mode="includes"
            ),
            words["dimension"],
            target=default,
        ),
    )
    return [default, media, dimensions]


def _material_with_depictees(graph: _Graph, passage: _Passage) -> Test:
    lead, clauses, _ = _list_parts(passage, ("a", "b", "c"), nested=True)
    words = lead.match(
        r'(?P<term>[“"]child\s+abuse\s+material[”"])\s+(?P<means>means\s+(?P<body>material\s+that\s+depicts\s+an\s+image\s+of\s+any\s+of\s+the\s+following))\s+'
        r"\((?P<regardless>whether\s+or\s+not\s+any\s+child\s+was\s+involved\s+in\s+the\s+production\s+of\s+the\s+material)\):"
    )
    prefix, alternatives, _ = _list_parts(
        clauses[0], ("i", "ii", "iii", "iv"), marker=_ROMAN
    )
    apparent = r"a\s+person\s+who\s+is,\s*or\s+who\s+appears\s+to\s+a\s+reasonable\s+observer\s+to\s+be,\s*or\s+who\s+is\s+implied\s+to\s+be,"
    person = prefix.match(
        rf"(?P<age>{apparent}\s*below\s+(?P<limit>[1-9]\d?)\s+years\s+of\s+age)\s*[—–:]"
    )
    a = _list_wording(alternatives, join="or", final=";")
    if any(
        not re.match(
            r"(?:as a victim of|engaged in|in the presence of)\b", part.text, re.I
        )
        for part in a
    ):
        raise _Unmatched
    b, c = _list_wording(clauses[1:], final=";")
    extent = person["limit"].text
    scope = (
        r"where\s+the\s+depiction\s+is\s+sexual\s+and\s+in\s+circumstances\s+\(whether\s+or\s+not\s+apparent\s+from\s+the\s+depiction\)\s+"
        r"which\s+reasonable\s+persons\s+would\s+regard\s+as\s+being\s+offensive"
    )
    b.match(
        rf"the\s+genital\s+region\s+or\s+buttocks\s+\(whether\s+exposed\s+or\s+covered\)\s+of\s+{apparent}\s*a\s+person\s+below\s+{extent}\s+years\s+of\s+age,\s*{scope}"
    )
    c.match(
        rf"the\s+breasts\s+\(whether\s+exposed\s+or\s+covered\)\s+of\s+{apparent}\s*a\s+female\s+below\s+{extent}\s+years\s+of\s+age,\s*{scope}"
    )
    criteria = graph.group(
        "any",
        graph.group(
            "any", *(graph.atom(words["body"], person["age"], child) for child in a)
        ),
        graph.atom(words["body"], b),
        graph.atom(words["body"], c),
    )
    return graph.rule(
        criteria,
        graph.definition(
            words["means"], words["term"], words["regardless"], person["age"], *a, b, c
        ),
    )


def _listed_meaning(
    graph: _Graph, passage: _Passage, labels: tuple[str, ...], *, joined: bool = True
) -> Test:
    lead, items, _ = _list_parts(passage, labels)
    words = lead.match(
        r'(?P<term>[“"][^”"\r\n]+[”"])(?:,\s*(?P<relation>in\s+relation\s+to\s+[^,]+),)?\s+'
        r"(?P<mode>means|includes)(?:\s+(?P<scope>any\s+of\s+the\s+following\s+conduct,\s*whether\s+done\s+in\s+person,\s*"
        r"electronically,\s*digitally\s+or\s+in\s+any\s+other\s+way))?\s*[—–:]"
    )
    term = (
        (words["term"], words["relation"])
        if words.match["relation"]
        else (words["term"],)
    )
    parts = _list_wording(items, join="or" if joined else None, final=";")
    if words.match["scope"]:
        parts = (words["scope"], *parts)
    cue = words["scope"] if words.match["scope"] else lead
    return graph.definition(
        cue,
        term,
        *parts,
        mode="includes" if words["mode"].text.casefold() == "includes" else "means",
    )


def _touching_inclusions(graph: _Graph, passage: _Passage) -> tuple[Test, Test]:
    prefix, modes, _ = _list_parts(passage, ("a", "b", "c"))
    intro = prefix.match(
        r'(?P<term>[“"]touching[”"])\s+(?P<includes>includes\s+touching)\s*[—–:]'
    )
    first, second = _list_wording(modes[:2], final=r";\s*or")
    trailing = modes[-1].match(
        r"(?P<through>through\s+anything),\s*\r?\n\s*(?P<includes>and\s+includes)\s+(?P<additional>penetration\s+[^;\r\n]+);"
    )
    means = graph.definition(
        intro["includes"],
        intro["term"],
        first,
        second,
        trailing["through"],
        mode="includes",
    )
    added = graph.mention(
        graph.definition(
            trailing["includes"], intro["term"], trailing["additional"], mode="includes"
        ),
        trailing["includes"],
        target=means,
    )
    return means, added


def _sex_identification_meanings(graph: _Graph, passage: _Passage) -> list[Test]:
    heading, sources, _ = _list_parts(passage, ("i", "ii"), marker=_ROMAN)
    heading.match(
        r"For\s+the\s+purposes\s+of\s+identifying\s+the\s+sex\s+of\s+a\s+person\s*[—–:]"
    )
    card, changed = _list_wording(sources, join="and", final=";")
    words = card.match(
        r"(?P<condition>the\s+sex\s+of\s+a\s+person\s+as\s+stated\s+in\s+that\s+person[’']s\s+identity\s+card\s+issued\s+under\s+the\s+"
        r"(?P<act>National\s+Registration\s+Act\s+\d{4})\s+at\s+the\s+time\s+the\s+sexual\s+activity\s+took\s+place)\s+"
        r"(?P<proof>is\s+prima\s+facie\s+evidence\s+of\s+the\s+sex\s+of\s+that\s+person)"
    )
    identity = changed.match(
        r"(?P<condition>a\s+person\s+who\s+has\s+undergone\s+a\s+sex\s+reassignment\s+procedure)\s+"
        r"(?P<meaning>is\s+identified\s+as\s+being\s+of\s+the\s+sex\s+to\s+which\s+that\s+person\s+has\s+been\s+reassigned)"
    )
    return [
        graph.rule(
            graph.mention(graph.atom(words["condition"]), words["act"]),
            graph.effect("state", words["proof"]),
        ),
        graph.rule(
            graph.atom(identity["condition"]),
            graph.effect("state", identity["meaning"]),
        ),
    ]


def _scoped_activity_meanings(graph: _Graph, passage: _Passage) -> list[Test]:
    prefix, clauses, _ = _list_parts(passage, tuple("abcdef"), nested=True)
    scope = prefix.match(
        rf"In\s+(?P<sections>sections\s+{_SECTION_NUMBER}\s+to\s+{_SECTION_NUMBER})\s*[—–:]"
    )
    duration = clauses[0].match(
        r"(?P<effect>penetration\s+is\s+a\s+continuing\s+act\s+from\s+entry\s+to\s+withdrawal);"
    )
    extension = clauses[1].match(
        r"(?P<term>a\s+reference\s+to\s+a\s+part\s+of\s+the\s+body)\s+(?P<includes>includes)\s+"
        r"(?P<content>a\s+reference\s+to\s+a\s+part\s+which\s+is\s+surgically\s+constructed\s+\(in\s+particular,\s*through\s+a\s+sex\s+reassignment\s+procedure\));"
    )
    heading, criteria, _ = _list_parts(clauses[3], ("i", "ii"), marker=_ROMAN)
    concept = heading.match(
        r'(?P<activity>penetration,\s*touching,\s*communication\s+or\s+other\s+activity)\s+is\s+(?P<term>[“"]sexual[”"])\s+(?P<if>if)\s*[—–:]'
    )
    nature, potential = _list_wording(criteria, join="or", final=";")
    nature.match(
        r"because\s+of\s+its\s+nature\s+it\s+is\s+sexual,\s*whatever\s+its\s+circumstances\s+or\s+any\s+person[’']s\s+purpose\s+in\s+relation\s+to\s+it\s+may\s+be"
    )
    interpret = potential.match(
        r"(?P<potential>because\s+of\s+its\s+nature\s+it\s+may\s+be\s+sexual)\s+and\s+because\s+of\s+"
        r"(?P<context>its\s+circumstances)\s+or\s+(?P<purpose>the\s+purpose\s+of\s+any\s+person\s+in\s+relation\s+to\s+it)\s+\(or\s+both\)\s+(?P<result>it\s+is\s+sexual)"
    )
    sexual = graph.rule(
        graph.group(
            "any",
            graph.atom(nature),
            graph.group(
                "all",
                graph.atom(interpret["potential"]),
                graph.group(
                    "any",
                    *(
                        graph.atom(interpret[k], interpret["result"])
                        for k in ("context", "purpose")
                    ),
                ),
            ),
        ),
        graph.definition(
            heading, (concept["term"], concept["activity"]), nature, potential
        ),
        cue=concept["if"],
    )
    observation = clauses[4].match(
        r"(?P<effect>references\s+to\s+observation\s+\(however\s+expressed\)\s+are\s+to\s+observation\s+whether\s+direct\s+or\s+by\s+looking\s+at\s+an\s+image);"
    )
    head, acts, _ = _list_parts(clauses[5], ("i", "ii", "iii"), marker=_ROMAN)
    privacy = head.match(
        r"(?P<finding>a\s+person\s+is\s+doing\s+a\s+private\s+act)\s+(?P<if>if)\s+(?P<privacy>under\s+circumstances\s+in\s+which\s+the\s+person\s+has\s+a\s+reasonable\s+expectation\s+of\s+privacy),\s*the\s+person\s*[—–:]"
    )
    conditions = _list_wording(acts, join="or")
    private = graph.rule(
        graph.group(
            "all",
            graph.atom(privacy["privacy"]),
            graph.group("any", *(graph.atom(act) for act in conditions)),
        ),
        graph.effect("state", privacy["finding"]),
        cue=privacy["if"],
    )
    rules = [
        graph.effect("state", duration["effect"]),
        graph.definition(
            extension["includes"],
            extension["term"],
            extension["content"],
            mode="includes",
        ),
        *_sex_identification_meanings(graph, clauses[2]),
        sexual,
        graph.effect("state", observation["effect"]),
        private,
    ]
    applies = graph.mention(graph.effect("state", prefix), scope["sections"])
    for rule in rules:
        graph.mention(applies, scope["sections"], target=rule)
    return [applies, *rules]


def _definitions_with_relational_variants(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    glossary, effect, activity = _require_sections(sections, "1", "2", "3")
    scope, rows = _quoted_definition_rows(glossary, _QUOTED_SECTION_RANGE)
    if tuple(term for term, _ in rows) != (
        "buttocks",
        "child abuse material",
        "distribute",
        "image",
        "image",
        "material",
        "structure",
        "touching",
        "vagina",
    ):
        raise _Unmatched
    parts = [part for _, part in rows]
    distribute = _listed_meaning(graph, parts[2], ("a", "b"), joined=False)
    specialized = _listed_meaning(graph, parts[4], ("a", "b"))
    definitions = [
        _relational_definition(graph, parts[0])[0],
        _material_with_depictees(graph, parts[1]),
        distribute,
        *_referential_image_definition(graph, parts[3]),
        specialized,
        _listed_meaning(graph, parts[5], ("a", "b", "c")),
        _relational_definition(graph, parts[6])[0],
        *_touching_inclusions(graph, parts[7]),
        _relational_definition(graph, parts[8])[0],
    ]
    heading = graph.mention(graph.effect("state", scope.passage), scope["range"])
    for definition in definitions:
        graph.mention(heading, scope["range"], target=definition)
    applies = effect.match(
        r'For\s+the\s+purposes\s+of\s+the\s+definition\s+of\s+(?P<term>[“"]distribute[”"]\s+in\s+subsection\s+\(1\)),\s*'
        r"(?P<effect>a\s+person\s+is\s+treated\s+as\s+having\s+distributed\s+an\s+image\s+or\s+recording\s+whether\s+or\s+not\s+another\s+person\s+views\s+or\s+gains\s+access\s+to\s+the\s+image)\."
    )
    clarification = graph.mention(
        graph.effect("state", applies["effect"]), applies["term"], target=distribute
    )
    return [
        heading,
        *definitions,
        clarification,
        *_scoped_activity_meanings(graph, activity),
    ]


def _domestic_worker_definitions(graph: _Graph, wording: _Passage) -> dict[str, Test]:
    blocks = {
        term.replace("'", "’"): passage
        for term, passage in _quoted_definition_blocks(wording).items()
    }
    if tuple(blocks) != (
        "domestic worker",
        "dwelling house",
        "employer",
        "employment agency personnel",
        "employment agent",
        "excluded offence",
        "member of the employer’s household",
    ):
        raise _Unmatched
    roles = ("employer", "employment agent", "member of the employer’s household")
    worker, worker_words = _relational_definition(graph, blocks["domestic worker"])
    residence, _ = _relational_definition(graph, blocks["dwelling house"])
    personnel = _imported_definition(graph, blocks["employment agency personnel"])
    terms = {role: _relational_definition(graph, blocks[role]) for role in roles}
    for term, words in terms.values():
        graph.mention(term, words["relation"], target=worker)
    resident, resident_words = terms[roles[-1]]
    for owner, evidence, key in (
        (
            worker,
            worker_words["body"],
            r"domestic\s+services\s+of\s+her\s+employer[’']s\s+private\s+dwelling\s+house",
        ),
        (
            resident,
            resident_words["body"],
            r"private\s+dwelling\s+house\s+of\s+the\s+domestic\s+worker[’']s\s+employer",
        ),
    ):
        matched = evidence.match(rf"[^.;]+?(?P<residence>{key})[^.;]+")
        graph.mention(owner, matched["residence"], target=residence)
    agent, agent_words = terms["employment agent"]
    agency = agent_words["body"].match(
        r"[^.;]+\s+(?P<staff>similar\s+to\s+an\s+employment\s+agency\s+personnel),\s*[^.;]+"
    )
    graph.mention(agent, agency["staff"], target=personnel)
    head, branches, _ = _list_parts(blocks["excluded offence"], ("a", "b"))
    label = head.match(
        r'(?P<term>[“"]excluded\s+offence[”"])\s+(?P<cue>means)\s+an\s+offence\s*[—–:]'
    )
    listed, capital = _list_wording(branches, join="or", final=";")
    citations = listed.match(rf"under\s+(?P<cite>{_CODE_CITATIONS})")["cite"]
    code = capital.match(
        r"under\s+(?P<code>this\s+Code)\s+which\s+is\s+" + _DEATH_OR_LIFE
    )["code"]
    excluded = graph.rule(
        graph.group(
            "any",
            graph.mention(graph.atom(listed), citations),
            graph.mention(graph.atom(capital), code),
        ),
        graph.definition(label["cue"], label["term"], listed, capital),
    )
    return {
        "domestic worker": worker,
        "dwelling house": residence,
        "employment agency personnel": personnel,
        **{role: definition for role, (definition, _) in terms.items()},
        "excluded offence": excluded,
    }


def _domestic_worker_sentencing_enhancement(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    punishment, exclusion, court, glossary = _require_sections(
        sections, "1", "2", "3", "4"
    )
    words = punishment.match(
        r"Where\s+(?P<employer>an\s+employer\s+of\s+a\s+domestic\s+worker),\s*"
        r"(?P<member>a\s+member\s+of\s+the\s+employer[’']s\s+household)\s+or\s+"
        r"(?P<agent>an\s+employment\s+agent\s+of\s+a\s+domestic\s+worker)\s+is\s+"
        r"(?P<conviction>convicted\s+of)\s+(?P<offence>an\s+offence\s+under\s+(?P<code>this\s+Code))\s+"
        r"\((?P<except>other\s+than)\s+(?P<excluded>an\s+excluded\s+offence)\)\s+"
        r"(?P<victim>that\s+is\s+committed\s+against\s+that\s+domestic\s+worker),\s*"
        r"(?P<effect>the\s+court\s+may\s+sentence\s+the\s+person\s+convicted\s+to\s+twice\s+"
        r"(?P<maximum>the\s+maximum\s+punishment\s+that\s+the\s+court\s+could,\s*but\s+for\s+this\s+section,\s*"
        r"impose\s+for\s+that\s+offence))\."
    )
    relationship = exclusion.match(
        r"(?P<except>This\s+section\s+does\s+not\s+apply)\s+(?P<offender>where\s+the\s+offender\s+\((?P<a>[A-Z])\)\s+proves\s+that),\s*"
        r"(?P<despite>despite\s+(?P=a)\s+being\s+an\s+employer\s+of\s+the\s+domestic\s+worker\s+\((?P<b>[A-Z])\),\s*"
        r"a\s+member\s+of\s+(?P=b)[’']s\s+employer[’']s\s+household\s+or\s+an\s+employment\s+agent\s+of\s+(?P=b)),\s*"
        r"(?P<proof>the\s+relationship\s+between\s+(?P=a)\s+and\s+(?P=b)\s+did\s+not\s+adversely\s+affect\s+"
        r"(?P=b)[’']s\s+ability\s+to\s+protect\s+(?:herself|himself|themselves)\s+from\s+(?P=a)\s+in\s+respect\s+of\s+"
        r"the\s+harm\s+caused\s+by\s+the\s+offence)\."
    )
    if relationship["a"].text == relationship["b"].text:
        raise _Unmatched
    definitions = _domestic_worker_definitions(graph, glossary)
    roles = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[role]), words[role], target=definitions[key])
            for role, key in (
                ("employer", "employer"),
                ("member", "member of the employer’s household"),
                ("agent", "employment agent"),
            )
        ),
    )
    offence = graph.mention(graph.atom(words["offence"]), words["code"])
    victim = graph.mention(
        graph.atom(words["victim"]),
        words["victim"],
        target=definitions["domestic worker"],
    )
    ordinary_exclusion = graph.mention(
        graph.atom(words["excluded"]),
        words["excluded"],
        target=definitions["excluded offence"],
    )
    eligibility = graph.group(
        "all", roles, offence, victim, graph.negate(words["except"], ordinary_exclusion)
    )
    power = graph.rule(
        graph.group(
            "all", eligibility, graph.atom(words["conviction"], words["offence"])
        ),
        graph.mention(graph.effect("permit", words["effect"]), words["maximum"]),
    )
    sentence = graph.exception(
        power,
        relationship["except"],
        graph.mention(
            graph.atom(relationship["offender"], relationship["proof"]),
            relationship["despite"],
            target=roles,
        ),
    )
    return [
        sentence,
        *_enhancement_jurisdiction(graph, court, eligibility, sentence),
        *definitions.values(),
    ]


def _aggravated_offence_findings(
    graph: _Graph, meaning: _Passage, qualification: _Passage, definitions: _Passage
) -> tuple[Test, ...]:
    lead, clauses, _ = _list_parts(meaning, ("a", "b"))
    intro = lead.match(
        r"For\s+the\s+purposes\s+of\s+this\s+section,\s*(?P<result>an\s+offence\s+is\s+racially\s+or\s+religiously\s+aggravated)\s+"
        r"(?P<if>if)\s*[—–:]"
    )
    display, motive = _list_wording(clauses, join="or")
    hostile = display.match(
        r"(?P<during>at\s+the\s+time\s+of\s+committing\s+the\s+offence),\s*or\s+"
        r"(?P<around>immediately\s+before\s+or\s+after\s+committing\s+such\s+offence),\s*"
        r"(?P<behaviour>the\s+offender\s+demonstrates\s+towards\s+the\s+victim\s+of\s+the\s+offence\s+hostility\s+based\s+on)\s+"
        r"(?P<member>the\s+victim[’']s\s+membership)\s+\(or\s+(?P<assumed>presumed\s+membership)\)\s+"
        r"(?P<group>of\s+a\s+racial\s+or\s+religious\s+group)"
    )
    reason = motive.match(
        r"the\s+offence\s+is\s+motivated\s+\(wholly\s+or\s+partly\)\s+by\s+hostility\s+towards\s+members\s+"
        r"of\s+a\s+racial\s+or\s+religious\s+group\s+based\s+on\s+(?P<membership>their\s+membership\s+of\s+that\s+group)"
    )
    mixed = qualification.match(
        r"(?P<effect>It\s+is\s+immaterial\s+for\s+the\s+purposes\s+of\s+(?P<refs>paragraph\s+\(a\)\s+or\s+\(b\)\s+of\s+subsection\s+\(4\))\s+"
        r"whether\s+or\s+not\s+the\s+offender[’']s\s+hostility\s+is\s+also\s+based,\s*to\s+any\s+extent,\s*on\s+any\s+other\s+factor\s+not\s+"
        r"mentioned\s+in\s+that\s+paragraph)\."
    )
    defs = _quoted_definition_blocks(definitions)
    if tuple(defs) != ("membership", "presumed"):
        raise _Unmatched
    included = defs["membership"].match(
        r'(?P<term>[“"]membership[”"]),\s*(?P<relation>in\s+relation\s+to\s+a\s+racial\s+or\s+religious\s+group),\s*'
        r"(?P<includes>includes)\s+(?P<meaning>association\s+with\s+members\s+of\s+that\s+group);"
    )
    assumption = defs["presumed"].match(
        r'(?P<term>[“"]presumed[”"])\s+(?P<means>means)\s+(?P<meaning>presumed\s+by\s+the\s+offender)\.'
    )
    member = graph.definition(
        included["includes"],
        (included["term"], included["relation"]),
        included["meaning"],
        mode="includes",
    )
    presumed = graph.definition(
        assumption["means"], assumption["term"], assumption["meaning"]
    )
    presumed_membership = graph.atom(hostile["assumed"], hostile["group"])
    for definition in (member, presumed):
        graph.mention(presumed_membership, hostile["assumed"], target=definition)
    displayed = graph.group(
        "all",
        graph.group(
            "any", graph.atom(hostile["during"]), graph.atom(hostile["around"])
        ),
        graph.atom(hostile["behaviour"]),
        graph.group(
            "any",
            graph.mention(
                graph.atom(hostile["member"], hostile["group"]),
                hostile["member"],
                target=member,
            ),
            presumed_membership,
        ),
    )
    motivated = graph.mention(graph.atom(motive), reason["membership"], target=member)
    aggravation = graph.rule(
        graph.group("any", displayed, motivated),
        graph.effect("state", intro["result"]),
        cue=intro["if"],
    )
    other_motives = graph.effect("state", mixed["effect"])
    for branch in (displayed, motivated):
        graph.mention(other_motives, mixed["refs"], target=branch)
    return aggravation, other_motives, member, presumed


def _aggravated_sentence_enhancement(graph: _Graph, sections: _Sections) -> list[Test]:
    penalty, application, jurisdiction, meaning, qualification, definitions = (
        _require_sections(sections, "1", "2", "3", "4", "5", "6")
    )
    sentence = penalty.match(
        r"Where\s+(?P<offender>a\s+person\s+is\s+convicted\s+of\s+(?P<offence>an\s+offence\s+specified\s+in\s+subsection\s+\(2\)))\s+"
        r"(?P<aggravated>which\s+is\s+racially\s+or\s+religiously\s+aggravated),\s*"
        r"(?P<effect>the\s+court\s+may\s+sentence\s+the\s+person\s+to\s+(?:[1-9]\d*\s+times|twice)\s+"
        r"(?P<baseline>the\s+amount\s+of\s+punishment\s+to\s+which\s+(?:he|she|they|the\s+person)\s+would\s+otherwise\s+"
        r"have\s+been\s+liable\s+for\s+that\s+offence))\."
    )
    lead, clauses, _ = _list_parts(application, ("a", "b"))
    category = lead.match(
        r"(?P<result>The\s+offence\s+referred\s+to\s+in\s+subsection\s+\(1\))\s+is\s+as\s+follows:"
    )
    base_offence, involvement = _list_wording(clauses)
    base_offence.match(
        r"an\s+offence\s+under\s+this\s+Code,\s*and\s+an\s+offence\s+which\s+is\s+"
        + _DEATH_OR_LIFE
    )
    routes = involvement.match(
        r"an\s+offence\s+of\s+(?P<attempt>attempting\s+to\s+commit),\s*(?P<abet>abetting\s+the\s+commission\s+of),\s*or\s+"
        r"(?P<conspire>being\s+a\s+party\s+to\s+a\s+criminal\s+conspiracy\s+to\s+commit),\s*"
        r"(?P<base>any\s+offence\s+under\s+paragraph\s+\(a\))"
    )
    findings = _aggravated_offence_findings(graph, meaning, qualification, definitions)
    eligible_offence = graph.rule(
        graph.group(
            "any",
            *(
                graph.atom(routes[field], routes["base"])
                for field in ("attempt", "abet", "conspire")
            ),
        ),
        graph.mention(
            graph.effect("state", category["result"]), routes["base"], unresolved=True
        ),
    )
    convicted = graph.mention(
        graph.atom(sentence["offender"]), sentence["offence"], unresolved=True
    )
    graph.mention(convicted, sentence["offence"], target=eligible_offence)
    power = graph.rule(
        graph.group(
            "all",
            convicted,
            graph.mention(
                graph.atom(sentence["aggravated"]),
                sentence["aggravated"],
                target=findings[0],
            ),
        ),
        graph.mention(graph.effect("permit", sentence["effect"]), sentence["baseline"]),
    )
    issue = graph.ambiguity(
        base_offence,
        "Paragraph (2)(a) joins two offence descriptions with ‘and’. The selection leaves open whether they identify "
        "separate classes or cumulative criteria. That scope affects the direct route and the offences referred to by paragraph (2)(b).",
    )
    return [
        power,
        eligible_offence,
        issue,
        *_enhancement_jurisdiction(graph, jurisdiction, None, power),
        *findings,
    ]


def _vulnerable_victim_enhancement(graph: _Graph, sections: _Sections) -> list[Test]:
    scope, penalty, exclusion, class_, jurisdiction, definitions = _require_sections(
        sections, "1", "2", "2A", "3", "4", "5"
    )
    applies = scope.match(
        r"(?P<result>This\s+section\s+applies)\s+where\s+(?P<conviction>a\s+person\s+is\s+convicted\s+of\s+"
        r"(?P<offence>an\s+offence\s+specified\s+in\s+subsection\s+\(3\)))\s+\(called\s+in\s+this\s+section\s+the\s+offender\)\s+"
        r"(?P<against>against\s+(?P<victim>a\s+vulnerable\s+person))\."
    )
    sentence = penalty.match(
        r"(?P<effect>The\s+court\s+may\s+sentence\s+(?P<offender>the\s+offender)\s+to\s+"
        + _ENHANCEMENT_MAXIMUM
        + r"),?\s+"
        + _VICTIM_KNOWLEDGE
        + r"(?P<victim>a\s+vulnerable\s+person)\."
    )
    defence = exclusion.match(
        _PROTECTION_PROOF
        + r"(?P<capacity>despite\s+being\s+a\s+vulnerable\s+person\s+the\s+victim\s+"
        + _COMPARABLE_PROTECTION
        + r"an\s+ordinary\s+person\s+who\s+is\s+not\s+a\s+vulnerable\s+person)\."
    )
    lead, parts, _ = _list_parts(class_, ("a", "b"))
    category = lead.match(
        r"(?P<result>The\s+offence\s+to\s+which\s+this\s+section\s+applies)\s+is\s+(?P<offence>any\s+offence\s+under\s+"
        r"(?P<code>this\s+Code)\s+which\s+may\s+be\s+committed\s+against\s+(?P<victim>a\s+vulnerable\s+person))\s+"
        r"(?P<except>except)\s+an\s+offence\s*[—–:]"
    )
    cited, capital = _list_wording(parts, join="or")
    cites = cited.match(rf"under\s+(?P<cites>{_CODE_CITATIONS})")["cites"]
    capital.match(_DEATH_OR_LIFE)
    defs = _quoted_definition_blocks(definitions)
    if tuple(defs) != ("abuse", "self-neglect", "vulnerable person"):
        raise _Unmatched
    abuse, self_neglect = (
        _imported_definition(graph, defs[key]) for key in ("abuse", "self-neglect")
    )
    meaning = defs["vulnerable person"].match(
        r'(?P<term>[“"]vulnerable\s+person[”"])\s+(?P<means>means)\s+(?P<body>an\s+individual\s+who\s+is,\s*by\s+reason\s+of\s+'
        r"mental\s+or\s+physical\s+infirmity,\s*disability\s+or\s+incapacity,\s*substantially\s+unable\s+to\s+protect\s+"
        r"(?:himself|herself|themselves)\s+from\s+(?P<abuse>abuse),\s*neglect\s+or\s+(?P<neglect>self-neglect))\."
    )
    victim = graph.definition(meaning["means"], meaning["term"], meaning["body"])
    graph.mention(victim, meaning["abuse"], target=abuse)
    graph.mention(victim, meaning["neglect"], target=self_neglect)
    offence = graph.exception(
        graph.rule(
            graph.mention(
                graph.mention(graph.atom(category["offence"]), category["code"]),
                category["victim"],
                target=victim,
            ),
            graph.effect("state", category["result"]),
        ),
        category["except"],
        graph.group(
            "any", graph.mention(graph.atom(cited), cites), graph.atom(capital)
        ),
    )
    eligibility = graph.exception(
        graph.rule(
            graph.group(
                "all",
                graph.mention(
                    graph.atom(applies["conviction"]),
                    applies["offence"],
                    target=offence,
                ),
                graph.mention(
                    graph.atom(applies["against"]), applies["victim"], target=victim
                ),
            ),
            graph.effect("state", applies["result"]),
        ),
        defence["exception"],
        graph.atom(defence["proof"], defence["capacity"]),
    )
    power = _protection_enhancement_power(
        graph, sentence, eligibility, victim_definition=victim
    )
    return [
        offence,
        eligibility,
        power,
        *_enhancement_jurisdiction(graph, jurisdiction, offence, power),
        victim,
        abuse,
        self_neglect,
    ]


def _underage_victim_enhancement(graph: _Graph, sections: _Sections) -> list[Test]:
    application, penalty, exclusion, jurisdiction = _require_sections(
        sections, "1", "2", "3", "4"
    )
    lead, parts, _ = _list_parts(application, ("a", "b", "c"))
    scope = lead.match(
        r"(?P<result>Subsection\s+\(2\)\s+applies)\s+to\s+(?P<offence>any\s+offence\s+under\s+(?P<code>this\s+Code)\s+"
        r"which\s+may\s+be\s+committed\s+against\s+a\s+person\s+below\s+(?P<age>[1-9]\d?)\s+years\s+of\s+age)\s+"
        r"(?P<except>except\s+where)\s*[—–:]"
    )
    age = scope["age"].text
    child = rf"a\s+person\s+below\s+{age}\s+years\s+of\s+age"
    enhanced, listed, capital = _list_wording(parts, join="or")
    enhanced.match(
        r"it\s+is\s+expressly\s+provided\s+that\s+an\s+enhanced\s+or\s+mandatory\s+minimum\s+sentence\s+will\s+apply\s+"
        rf"to\s+the\s+offence\s+when\s+it\s+is\s+committed\s+against\s+{child}"
    )
    cites = listed.match(rf"the\s+offence\s+is\s+under\s+(?P<cites>{_CODE_CITATIONS})")[
        "cites"
    ]
    capital.match(r"the\s+offence\s+is\s+" + _DEATH_OR_LIFE)
    sentence = penalty.match(
        r"(?P<commits>Where\s+any\s+person\s+commits\s+an\s+offence\s+under\s+(?P<code>this\s+Code)\s+"
        rf"against\s+{child}),\s*(?P<effect>the\s+court\s+may\s+sentence\s+"
        r"(?P<offender>the\s+person\s+convicted\s+of\s+the\s+offence)\s+to\s+"
        + _ENHANCEMENT_MAXIMUM
        + r"),?\s+"
        + _VICTIM_KNOWLEDGE
        + rf"(?P<victim>{child})\."
    )
    defence = exclusion.match(
        _PROTECTION_PROOF
        + rf"(?P<capacity>the\s+victim\s+despite\s+being\s+{child},\s*"
        + _COMPARABLE_PROTECTION
        + rf"a\s+person\s+of\s+or\s+above\s+{age}\s+years\s+of\s+age)\."
    )
    offence = graph.exception(
        graph.rule(
            graph.mention(graph.atom(scope["offence"]), scope["code"]),
            graph.effect("state", scope["result"]),
        ),
        scope["except"],
        graph.group(
            "any",
            graph.mention(graph.atom(enhanced), enhanced),
            graph.mention(graph.atom(listed), cites),
            graph.atom(capital),
        ),
    )
    eligibility = graph.exception(
        offence, defence["exception"], graph.atom(defence["proof"], defence["capacity"])
    )
    power = _protection_enhancement_power(
        graph,
        sentence,
        eligibility,
        graph.mention(graph.atom(sentence["commits"]), sentence["code"]),
    )
    return [
        eligibility,
        power,
        *_enhancement_jurisdiction(graph, jurisdiction, offence, power),
    ]


def _matched_relationship_subjects(words: _Capture) -> tuple[str, str]:
    offender, victim = words["offender"].text, words["victim"].text
    if offender == victim:
        raise _Unmatched
    return offender, victim


def _intimate_relationship_factors(
    graph: _Graph, provision: _Passage, a: str, b: str, relation: Test
) -> list[Test]:
    intro, examples, _ = _list_parts(provision, tuple("abcdef"))
    court = intro.match(
        rf"For\s+the\s+purpose\s+of\s+this\s+section,\s*(?P<power>the\s+court\s+may\s+determine\s+whether\s+"
        rf"the\s+offender\s+\({a}\)\s+was\s+or\s+is\s+in\s+(?P<term>an\s+intimate\s+relationship)\s+with\s+"
        rf"the\s+victim\s+\({b}\)\s+having\s+regard\s+to\s+(?P<scope>all\s+the\s+circumstances\s+of\s+the\s+case)),\s*"
        r"(?P<includes>including\s+the\s+following):"
    )
    factors = _list_wording(examples)
    if any(not re.match(r"whether\b", part.text, re.I) for part in factors):
        raise _Unmatched
    evidence = graph.definition(
        court["includes"], court["scope"], *factors, mode="includes"
    )
    power = graph.mention(
        graph.effect("permit", court["power"]), court["scope"], target=evidence
    )
    graph.mention(power, court["term"], target=relation)
    return [power, evidence]


def _close_relationship_conditions(
    graph: _Graph, requirement: _Passage, same_household: _Passage, a: str, b: str
) -> list[Test]:
    lead, clauses, _ = _list_parts(requirement, ("a", "b"))
    words = lead.match(
        rf"In\s+this\s+section,\s*(?P<finding>the\s+offender\s+\({a}\)\s+was\s+or\s+is\s+in\s+a\s+close\s+relationship\s+"
        rf"with\s+the\s+victim\s+\({b}\))\s+where\s*[—–:]"
    )
    member, contact = _list_wording(clauses, join="and")
    shared = member.match(
        rf"{a}\s+is\s+a\s+member\s+of\s+(?P<household>the\s+same\s+household\s+as\s+{b})"
    )
    contact.match(rf"{a}\s+and\s+{b}\s+had\s+frequent\s+contact\s+with\s+each\s+other")
    preamble, cases, _ = _list_parts(same_household, ("a", "b"))
    residents = preamble.match(
        rf"For\s+the\s+purposes\s+of\s+(?P<scope>subsection\s+\(5\)),\s*(?P<finding>{a}\s+and\s+{b}\s+are\s+to\s+be\s+treated\s+"
        r"as\s+members\s+of\s+the\s+same\s+household)\s+(?P<cue>if)\s*[—–:]"
    )
    same, visiting = _list_wording(cases, join="or")
    same.match(r"they\s+live\s+in\s+the\s+same\s+household")
    regular = visiting.match(
        rf"(?P<apart>they\s+do\s+not\s+live\s+in\s+the\s+same\s+household),\s*but\s+"
        rf"(?P<visits>{a}\s+or\s+{b}\s+visits\s+the\s+household\s+to\s+which\s+the\s+other\s+belongs\s+so\s+often\s+and\s+for\s+such\s+"
        rf"periods\s+of\s+time\s+that\s+it\s+is\s+reasonable\s+to\s+regard\s+{a}\s+and\s+{b}\s+as\s+being\s+members\s+of\s+the\s+same\s+household)"
    )
    household = graph.rule(
        graph.group(
            "any",
            graph.atom(same),
            graph.group(
                "all", graph.atom(regular["apart"]), graph.atom(regular["visits"])
            ),
        ),
        graph.effect("state", residents["finding"]),
        cue=residents["cue"],
    )
    relationship = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(member), shared["household"], target=household),
            graph.atom(contact),
        ),
        graph.effect("state", words["finding"]),
    )
    return [relationship, household]


def _relationship_sentencing_enhancement(
    graph: _Graph, sections: _Sections
) -> list[Test]:
    if tuple(sections) not in (
        ("1", "2", "3", "4", "5"),
        ("1", "2", "3", "4", "5", "6"),
    ):
        raise _Unmatched
    applicability, penalty, exclusion, jurisdiction, relationship, *last = (
        sections.values()
    )
    words = applicability.match(
        r"(?P<applies>Subsection\s+\(2\)\s+applies)\s+(?P<conviction>where\s+an\s+offender\s+\((?P<offender>[A-Z])\)\s+is\s+"
        r"convicted\s+of\s+any\s+offence\s+under\s+(?P<chapter>Chapter\s+\d+[A-Z]*))\s+"
        r"\((?P<except>except)\s+(?P<capital>an\s+offence\s+punishable\s+with\s+death\s+or\s+imprisonment\s+for\s+life)\)\s+"
        r"(?P<victim_rule>committed\s+against\s+a\s+person\s+\((?P<victim>[A-Z])\)\s+who\s+was\s+or\s+is\s+in\s+"
        r"(?P<term>an?\s+(?P<kind>intimate|close)\s+relationship)\s+with\s+(?P=offender))\."
    )
    a, b = _matched_relationship_subjects(words)
    category = words["term"].text
    if bool(last) != (words["kind"].text.casefold() == "close"):
        raise _Unmatched
    category_pattern = r"\s+".join(map(re.escape, category.split()))
    power = penalty.match(
        rf"(?P<offence>When\s+the\s+offender\s+\({a}\)\s+commits\s+an\s+offence\s+against\s+{b}),\s*"
        r"(?P<effect>the\s+court\s+may\s+sentence\s+(?P<person>the\s+person\s+convicted\s+of\s+the\s+offence)\s+to\s+"
        r"punishment\s+not\s+exceeding\s+twice\s+(?P<maximum>the\s+maximum\s+punishment\s+that\s+the\s+court\s+could,\s*"
        r"but\s+for\s+this\s+section,\s*impose\s+for\s+the\s+offence))\s+"
        rf"(?P<cue>if)\s+(?P<timing>at\s+the\s+time\s+of\s+committing\s+the\s+offence\s+{a})\s+"
        rf"(?P<knows>knew)\s+or\s+(?P<ought>ought\s+reasonably\s+to\s+have\s+known)\s+"
        rf"(?P<content>that\s+{b}\s+was\s+or\s+is\s+in\s+{category_pattern}\s+with\s+{a})\."
    )
    defence = exclusion.match(
        rf"(?P<exclusion>This\s+section\s+does\s+not\s+apply)\s+(?P<proof>where\s+the\s+offender\s+\({a}\)\s+proves\s+that,\s*"
        rf"despite\s+{a}\s+having\s+been\s+or\s+being\s+in\s+{category_pattern}\s+with\s+{b}),\s*"
        rf"(?P<harm>the\s+relationship\s+between\s+{a}\s+and\s+{b}\s+did\s+not\s+adversely\s+affect\s+"
        rf"{b}[’']s\s+ability\s+to\s+protect\s+{b}\s+from\s+{a}\s+in\s+respect\s+of\s+the\s+harm\s+caused\s+by\s+the\s+offence)\."
    )
    relation = graph.atom(words["victim_rule"])
    details = (
        _close_relationship_conditions(graph, relationship, last[0], a, b)
        if last
        else _intimate_relationship_factors(graph, relationship, a, b, relation)
    )
    if last:
        graph.mention(relation, words["term"], target=details[0])
    conditional = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(words["conviction"]), words["chapter"]),
            relation,
        ),
        graph.effect("state", words["applies"]),
    )
    applicable = graph.exception(
        graph.exception(
            conditional,
            words["except"],
            graph.mention(graph.atom(words["capital"]), words["capital"]),
        ),
        defence["exclusion"],
        graph.atom(defence["proof"], defence["harm"]),
    )
    fault = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(power["timing"], power[stage], power["content"]),
                power["content"],
                target=relation,
            )
            for stage in ("knows", "ought")
        ),
    )
    sentence = graph.rule(
        graph.group(
            "all",
            graph.mention(
                graph.atom(power["person"]), power["person"], target=applicable
            ),
            graph.atom(power["offence"]),
            fault,
        ),
        graph.mention(graph.effect("permit", power["effect"]), power["maximum"]),
        cue=power["cue"],
    )
    return [
        applicable,
        sentence,
        *_enhancement_jurisdiction(graph, jurisdiction, applicable, sentence),
        *details,
    ]


def _limits_on_enhanced_sentences(graph: _Graph, sections: _Sections) -> list[Test]:
    stacking, minimums = _require_sections(sections, "1", "2")
    lead, arms, _ = _list_parts(stacking, ("a", "b"))
    scope = lead.match(
        r"(?P<scope>Where\s+[1-9]\d*\s+or\s+more\s+of\s+the\s+sections\s+from\s+amongst\s+"
        rf"(?P<reference>sections\s+{_SECTION_NUMBER}\s+to\s+{_SECTION_NUMBER})\s+are\s+applicable\s+to\s+"
        r"enhance\s+the\s+punishment\s+for\s+an\s+offence\s+from\s+that\s+which\s+the\s+offender\s+would\s+"
        r"otherwise\s+have\s+been\s+liable\s+for)\s*[—–:]"
    )
    prohibition, choice = _list_wording(arms, join="and")
    prohibition.match(
        r"the\s+punishment\s+for\s+the\s+same\s+offence\s+shall\s+not\s+be\s+enhanced\s+by\s+the\s+application\s+of\s+"
        r"more\s+than\s+one\s+of\s+those\s+sections"
    )
    choice.match(
        r"the\s+court\s+may\s+determine\s+which\s+section\s+should\s+apply\s+to\s+enhance\s+the\s+punishment"
    )
    preamble, clauses, _ = _list_parts(minimums, ("a", "b"))
    start = preamble.match(
        r"(?P<lead>Where\s+any\s+punishment\s+prescribed\s+for\s+an\s+offence\s+is)\s*[—–:]"
    )
    minimum, ceiling = _list_wording(clauses, join="and")
    effects = (
        rf"(?P<effect>(?P<references>sections?\s+{_SECTION_NUMBER}(?:,\s*{_SECTION_NUMBER})*\s+or\s+{_SECTION_NUMBER})\s+"
        r"does\s+not\s+apply\s+to\s+enhance\s+"
    )
    base = minimum.match(
        r"(?P<minimum>a\s+specified\s+minimum\s+sentence\s+or\s+a\s+mandatory\s+minimum\s+sentence\s+"
        r"of\s+imprisonment\s+or\s+caning),\s*" + effects + r"such\s+punishment)"
    )
    count = ceiling.match(
        r"(?P<caning>a\s+sentence\s+of\s+caning),\s*"
        + effects
        + r"the\s+maximum\s+number\s+of\s+strokes\s+of\s+the\s+cane\s+that\s+may\s+be\s+imposed)"
    )
    limits: tuple[tuple[Literal["prohibit", "permit"], _Passage], ...] = (
        ("prohibit", prohibition),
        ("permit", choice),
    )
    return [
        *(
            graph.rule(
                graph.mention(graph.atom(scope["scope"]), scope["reference"]),
                graph.effect(mode, outcome),
            )
            for mode, outcome in limits
        ),
        *(
            graph.rule(
                graph.atom(start["lead"], words[field]),
                graph.mention(
                    graph.effect("state", words["effect"]), words["references"]
                ),
            )
            for words, field in ((base, "minimum"), (count, "caning"))
        ),
    ]


_LONG_RULES: tuple[Callable[[_Graph, _Sections], list[Test]], ...] = (
    _death_in_same_household,
    _group_offence_causing_death,
    _failure_to_protect_penalty,
    _obscene_object_offences,
    _rash_act_consequence_tiers,
    _negligent_omission_consequence_tiers,
    _fire_consequence_tiers,
    _induced_danger_belief,
    _public_order_material,
    _counterfeiting_and_statutory_terms,
    _online_location_offence,
    _dealing_in_defined_article,
    _parallel_consent_age_offences,
    _using_person_in_material_production,
    _intentional_material_production,
    _material_distribution_and_possession,
    _material_advertising_routes,
    _material_possession_or_access,
    _multiple_act_consent_age_offence,
    _underage_act_and_spouse_exclusion,
    _offence_by_lettered_conduct_tiers,
    _meeting_after_prior_contact,
    _crossborder_offence_families,
    _exploitative_material_offences,
    _material_offence_defences,
    _intimate_image_distribution_and_threat,
    _private_observation_and_recording,
    _intimate_image_possession_or_production,
    _definitions_with_relational_variants,
    _attempt_definition,
    _residual_attempt_penalties,
    _making_false_records,
    _personal_information_without_consent,
    _cheating_inducement_penalties,
    _cheating_services_penalty,
    _trust_in_employment,
    _trust_in_listed_roles,
    _public_servant_definition,
    _domestic_worker_sentencing_enhancement,
    _aggravated_sentence_enhancement,
    _vulnerable_victim_enhancement,
    _underage_victim_enhancement,
    _relationship_sentencing_enhancement,
    _limits_on_enhanced_sentences,
    _transferred_fault_elements,
    _strict_liability_at_offence_and_element_levels,
    _stolen_property_classification,
    _vehicle_property_punishment,
    _receiving_gang_robbery_property,
    _enumerated_property_defence,
    _delegated_regulation_rules,
    _financial_penalty_rules,
    _offence_with_alternative_outcome_and_definitions,
    _definitions_beside_unresolved_offences,
)


_RULES: tuple[Callable[[_Graph, _Sections], list[Test]], ...] = (
    _numbered_copular_definitions,
    _award_status,
    _marriage_licensing,
    _conditional_exemption_orders,
    _preliminary_certificate,
    _caveat_registration,
    _restructuring_restrictions,
    _expedited_order,
    _advisory_referral,
    _group_shareholding,
    _incapacity_exception,
    _omission_penalty_tiers,
    _assistance_penalty_tiers,
    _false_information_penalty_tiers,
    _process_interference_penalty_tiers,
    _disobedience_penalty_tiers,
    _obstruction_with_scope_clarification,
    _penalty_for_intended_conviction,
    _interference_with_reporting_or_testimony,
    _robbery_classification,
    _external_piracy_and_sentence,
    _financial_interest_deception,
    _induced_prejudice_classification,
    _remote_communication_finding,
    _vehicle_theft_with_licence_disqualification,
    _harm_to_facilitate_offence,
    _found_equipped_and_burden,
    _attendance_penalty_tiers,
    _intention_definition,
    _fault_definitions_with_substitution,
    _mistake_and_fault,
    _mistake_of_law_and_fault,
    _accident_and_fault,
    _intoxication_defences,
    _effect_of_intoxication,
    _private_defence_and_public_authority,
    _necessary_defence_and_public_authority,
    _defence_belief_duration,
    _property_defence_duration,
    _scheduled_offence,
    _contextual_offence_meanings,
    _definition_with_additional_inclusions,
    _series_of_acts_and_omissions,
    _fault_and_physical_elements,
    _unlawful_exercise_of_custody_powers,
    _harbouring_with_offence_tiers,
    _homicide_of_a_different_person,
    _assault_with_combined_sanctions,
    _death_by_sustained_abuse,
    _offence_penalty_by_cited_paragraph,
    _attempted_murder_with_life_sentence,
    _forms_of_abetment,
    _criminal_conspiracy,
    _residual_abetment_discretion,
    *_LONG_RULES,
)


def _no_offence_for_child(graph: _Graph, grounds: _Passage) -> Test:
    child = r"which\s+is\s+done\s+by\s+a\s+child"
    age = r"[1-9][0-9]{0,2}"
    if re.fullmatch(rf"{child}\s+below\s+{age}\s+years\s+of\s+age", grounds.text, re.I):
        return graph.atom(grounds)
    wording = grounds.match(
        rf"(?P<age>{child}\s+of\s+or\s+above\s+(?P<minimum>{age})\s+years\s+and\s+below\s+(?P<maximum>{age})),\s*"
        r"(?P<maturity>who\s+has\s+not\s+attained\s+sufficient\s+maturity\s+of\s+understanding\s+"
        r"to\s+judge\s+of\s+the\s+nature\s+and\s+consequence\s+of\s+(?:his|her|their)\s+conduct\s+on\s+that\s+occasion)"
    )
    if int(wording["minimum"].text) >= int(wording["maximum"].text):
        raise _Unmatched
    return graph.group(
        "all", graph.atom(wording["age"]), graph.atom(wording["maturity"])
    )


def _no_offence_for_judge(graph: _Graph, grounds: _Passage) -> Test:
    wording = grounds.match(
        r"(?P<actor>which\s+is\s+done\s+by\s+a\s+judge\s+when\s+acting\s+judicially)\s+"
        r"(?P<actual>(?P<exercise>in\s+the\s+exercise\s+of\s+any\s+power)\s+which\s+is),\s*or\s+"
        r"(?P<belief>which\s+in\s+good\s+faith\s+(?:he|she|the\s+judge)\s+believes\s+to\s+be),\s*"
        r"(?P<grant>given\s+to\s+(?:him|her|the\s+judge)\s+by\s+law)"
    )
    grant = wording["grant"]
    routes = graph.group(
        "any",
        graph.atom(wording["actual"], grant),
        graph.atom(wording["exercise"], wording["belief"], grant),
    )
    return graph.group("all", graph.atom(wording["actor"]), routes)


def _declaration_of_no_offence(graph: _Graph, passage: _Passage) -> list[Test]:
    statement = passage.match(r"(Nothing\s+is\s+an\s+offence)\s+([^.!?;:\r\n]+)\.")
    grounds = statement[2]
    start = re.match(
        r"which\s+is\s+done\s+by\s+a\s+(child|judge|person)\b", grounds.text, re.I
    )
    actor = start[1].casefold() if start else ""
    if actor == "child":
        condition = _no_offence_for_child(graph, grounds)
    elif actor == "judge":
        condition = _no_offence_for_judge(graph, grounds)
    elif actor == "person":
        wording = grounds.match(
            r"(which\s+is\s+done\s+by\s+a\s+person\s+who\s+is)\s+"
            r"(bound\s+by\s+law\s+to\s+do\s+it)\s+or\s+(justified\s+by\s+law\s+in\s+doing\s+it)"
        )
        condition = graph.group(
            "any",
            graph.atom(wording[1], wording[2]),
            graph.atom(wording[1], wording[3]),
        )
    else:
        right = grounds.match(
            r"which\s+is\s+done\s+in\s+the\s+exercise\s+of\s+the\s+(right\s+of\s+private\s+defence)"
        )[1]
        condition = graph.mention(graph.atom(grounds), right)
    return [graph.rule(condition, graph.effect("state", statement[1]), wording=passage)]


def _reason_limited_no_offence(graph: _Graph, passage: _Passage) -> list[Test]:
    statement = passage.match(
        r"(Nothing\s+is\s+an\s+offence\s+by\s+reason\s+that\s+it\s+causes,\s*or\s+that\s+it\s+is\s+"
        r"intended\s+to\s+cause,\s*or\s+that\s+it\s+is\s+known\s+to\s+be\s+likely\s+to\s+cause,\s*any\s+harm),\s*"
        r"(if\s+that\s+harm\s+is\s+so\s+slight\s+that\s+no\s+person\s+of\s+ordinary\s+sense\s+and\s+"
        r"temper\s+would\s+complain\s+of\s+such\s+harm)\."
    )
    return [
        graph.rule(
            graph.atom(statement[2]),
            graph.effect("state", statement[1]),
            wording=passage,
        )
    ]


def _court_order_protection(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<subject>Nothing)\s+(?P<pursuant>which\s+is\s+done\s+in\s+pursuance\s+of),?\s+or\s+"
        r"(?P<warranted>which\s+is\s+warranted\s+by),?\s+"
        r"(?P<order>the\s+judgment\s+or\s+order\s+of\s+a\s+court\s+of\s+justice),\s*"
        r"(?P<current>if\s+done\s+while\s+the\s+judgment\s+or\s+order\s+remains\s+in\s+force),\s*"
        r"(?P<effect>is\s+an\s+offence),\s*"
        r"(?P<jurisdiction>notwithstanding\s+the\s+court\s+may\s+have\s+had\s+no\s+jurisdiction\s+"
        r"to\s+pass\s+the\s+judgment\s+or\s+order),\s*"
        r"(?P<belief>provided\s+(?:that\s+)?the\s+person\s+doing\s+the\s+act\s+"
        r"(?P<good_faith>in\s+good\s+faith)\s+believes\s+that\s+the\s+court\s+had\s+such\s+jurisdiction)\."
    )
    authority = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(wording[route], wording["order"]), wording["order"]
            )
            for route in ("pursuant", "warranted")
        ),
    )
    protected = graph.rule(
        graph.group(
            "all",
            authority,
            graph.atom(wording["current"]),
            graph.mention(graph.atom(wording["belief"]), wording["good_faith"]),
        ),
        graph.effect("state", wording["subject"], wording["effect"]),
    )
    return [
        protected,
        graph.mention(
            graph.effect("state", wording["jurisdiction"]),
            wording["jurisdiction"],
            target=protected,
            target_excerpt=wording["belief"],
        ),
    ]


def _good_faith_harm_prevention(graph: _Graph, passage: _Passage) -> list[Test]:
    marker = _EXPLANATION_SUFFIX.search(passage.text)
    body = passage.slice(0, marker.start()) if marker else passage
    wording = body.match(
        r"(?P<effect>Nothing\s+is\s+an\s+offence\s+merely\s+by\s+reason\s+of\s+its\s+being\s+done\s+"
        r"with\s+the\s+knowledge\s+that\s+it\s+is\s+likely\s+to\s+cause\s+harm),\s*"
        r"(?P<faith>if\s+it\s+(?:be|is)\s+done\s+(?P<faith_term>in\s+good\s+faith))\s+"
        r"(?P<purpose>for\s+the\s+purpose\s+of\s+preventing\s+or\s+avoiding\s+other\s+harm\s+to\s+person\s+or\s+property)\."
    )
    protected = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(wording["faith"]), wording["faith_term"]),
            graph.atom(wording["purpose"]),
        ),
        graph.effect("state", wording["effect"]),
        wording=body,
    )
    if not marker:
        return [protected]
    explanation = passage.slice(marker.start()).match(
        rf"{_EXPLANATION_LABEL}(?P<question>It\s+is\s+a\s+question\s+of\s+fact\s+(?P<here>in\s+such\s+a\s+case)\s+"
        r"whether\s+the\s+harm\s+to\s+be\s+prevented\s+or\s+avoided\s+was\s+of\s+such\s+a\s+nature\s+and\s+so\s+imminent\s+"
        r"as\s+to\s+justify\s+or\s+excuse\s+the\s+risk\s+of\s+doing\s+the\s+act\s+with\s+the\s+knowledge\s+"
        r"that\s+it\s+was\s+likely\s+to\s+cause\s+harm)\."
    )
    return [
        protected,
        graph.mention(
            graph.effect("state", explanation["question"]),
            explanation["here"],
            target=protected,
            target_excerpt=wording["purpose"],
        ),
    ]


def _good_faith_communication(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<effect>No\s+communication\s+made\s+(?P<faith>in\s+good\s+faith)\s+is\s+an\s+offence\s+by\s+"
        r"reason\s+of\s+any\s+harm\s+to\s+the\s+person\s+to\s+whom\s+it\s+is\s+made),\s*"
        r"(?P<condition>if\s+it\s+is\s+made\s+for\s+the\s+benefit\s+of\s+that\s+person)\."
    )
    return [
        graph.rule(
            graph.atom(wording["condition"]),
            graph.mention(graph.effect("state", wording["effect"]), wording["faith"]),
            wording=passage,
        )
    ]


def _consent_to_harm_or_risk(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<subject>Nothing),\s*"
        r"(?P<intended>which\s+is\s+not\s+intended\s+to\s+cause\s+death\s+or\s+grievous\s+hurt),\s*and\s+"
        r"(?P<known>which\s+is\s+not\s+known\s+by\s+the\s+doer\s+to\s+be\s+likely\s+to\s+cause\s+death\s+or\s+grievous\s+hurt),\s*"
        r"(?P<first>(?P<effect>is\s+an\s+offence)\s+by\s+reason\s+of\s+any\s+harm\s+which\s+it\s+may\s+cause,?\s+"
        r"or\s+be\s+intended\s+by\s+the\s+doer\s+to\s+cause),\s*"
        r"(?P<age>to\s+any\s+person\s+above\s+[1-9]\d{0,2}\s+years\s+of\s+age),\s*"
        r"(?P<consent>who\s+has\s+given\s+consent,\s*whether\s+express\s+or\s+implied,\s*to\s+suffer\s+that\s+harm);\s*or\s+"
        r"(?P<second>by\s+reason\s+of\s+any\s+harm\s+which\s+it\s+may\s+be\s+known\s+by\s+the\s+doer\s+to\s+be\s+likely\s+to\s+cause)\s+"
        r"(?P<risk>to\s+any\s+such\s+person\s+who\s+has\s+consented\s+to\s+take\s+the\s+risk\s+of\s+that\s+harm)\."
    )

    def eligible(consent: Test) -> Test:
        return graph.group(
            "all",
            *(graph.atom(wording[part]) for part in ("intended", "known", "age")),
            consent,
        )

    return [
        graph.rule(
            eligible(graph.atom(wording["consent"])),
            graph.effect("state", wording["subject"], wording["first"]),
        ),
        graph.rule(
            eligible(graph.atom(wording["risk"])),
            graph.effect(
                "state", wording["subject"], wording["effect"], wording["second"]
            ),
        ),
    ]


_HARM_FOR_PERSON = (
    r"is\s+an\s+offence\s+by\s+reason\s+of\s+any\s+harm\s+which\s+it\s+may\s+cause,?\s+"
    r"or\s+be\s+intended\s+by\s+the\s+doer\s+to\s+cause,?\s+"
    r"or\s+be\s+known\s+by\s+the\s+doer\s+to\s+be\s+likely\s+to\s+cause"
)


def _good_faith_benefit_with_consent(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<subject>Nothing),\s*(?P<intent>which\s+is\s+not\s+intended\s+to\s+cause\s+death),\s*"
        rf"(?P<effect>{_HARM_FOR_PERSON}),\s*"
        r"(?P<benefit>to\s+any\s+person\s+for\s+whose\s+benefit\s+it\s+is\s+done\s+(?P<faith>in\s+good\s+faith)),\s*and\s+"
        r"(?P<consent>who\s+has\s+given\s+a\s+consent,\s*whether\s+express\s+or\s+implied),\s*"
        r"(?P<suffer>to\s+suffer\s+that\s+harm),?\s+or\s+(?P<risk>to\s+take\s+the\s+risk\s+of\s+that\s+harm)\."
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(wording["intent"]),
                graph.mention(graph.atom(wording["benefit"]), wording["faith"]),
                graph.group(
                    "any",
                    *(
                        graph.atom(wording["consent"], wording[route])
                        for route in ("suffer", "risk")
                    ),
                ),
            ),
            graph.effect("state", wording["subject"], wording["effect"]),
            wording=passage,
        )
    ]


def _independently_prohibited_act(graph: _Graph, passage: _Passage) -> list[Test]:
    section = _SECTION_NUMBER
    wording = passage.match(
        rf"(?P<effect>The\s+exceptions\s+in\s+(?P<sections>sections\s+{section},\s*{section},?\s+and\s+{section})"
        r"\s+do\s+not\s+extend)\s+to\s+"
        r"(?P<independent>acts\s+which\s+are\s+offences\s+independently\s+of\s+any\s+harm\s+which\s+they\s+may\s+cause,?\s+"
        r"or\s+be\s+intended\s+to\s+cause,?\s+or\s+be\s+known\s+to\s+be\s+likely\s+to\s+cause),\s*"
        r"(?P<consent>to\s+the\s+person\s+giving\s+the\s+consent,?\s+or\s+on\s+whose\s+behalf\s+the\s+consent\s+is\s+given)\."
    )
    effect = graph.effect("state", wording["effect"])
    citations = wording["sections"]
    start = 0
    for match in re.finditer(section, citations.text):
        graph.mention(effect, citations.slice(start, match.end()))
        start = match.end()
    return [
        graph.rule(
            graph.atom(wording["independent"], wording["consent"]),
            effect,
            wording=passage,
        )
    ]


def _invalid_consent(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, (coercion, incapacity, age), indent = _list_parts(
        passage, ("a", "b", "c"), nested=True
    )
    wording = lead.match(
        r"(?P<finding>A\s+consent\s+is\s+not\s+such\s+a\s+consent\s+as\s+is\s+intended\s+by"
        r"\s+(?P<scope>any\s+section\s+of\s+this\s+(?:Act|Code)))\s*[—–:]"
    )
    introduction, (fear, misconception), nested_indent = _list_parts(
        coercion, ("i", "ii"), marker=_ROMAN
    )
    introduction.match(r"if\s+the\s+consent\s+is\s+given\s+by\s+a\s+person\s*[—–:]")
    intimidation = fear.match(
        r"(?P<grounds>under\s+fear\s+of\s+injury\s+or\s+wrongful\s+restraint\s+"
        r"to\s+the\s+person\s+or\s+to\s+some\s+other\s+person);\s*or"
    )
    mistake = misconception.match(
        r"(?P<grounds>under\s+a\s+misconception\s+of\s+fact),\s*\r?\n"
        r"(?P<indent>[^\S\r\n]*)and\s+(?P<actor>the\s+person\s+doing\s+the\s+act)\s+"
        r"(?P<knows>knows),?\s+or\s+(?P<believes>has\s+reason\s+to\s+believe),?\s+"
        r"(?P<cause>that\s+the\s+consent\s+was\s+given\s+in\s+consequence\s+of\s+such\s+fear\s+or\s+misconception);"
    )
    _require_dedent(nested_indent, mistake.match["indent"])
    if mistake.match["indent"] != indent:
        raise _Unmatched
    capacity = incapacity.match(
        r"(?P<lead>if\s+the\s+consent\s+is\s+given\s+by\s+a\s+person\s+who),\s*(?P<from>from)\s+"
        r"(?P<mind>unsoundness\s+of\s+mind),\s*(?P<mental>mental\s+incapacity),\s*"
        r"(?P<intoxication>intoxication),?\s+or\s+(?P<substance>the\s+influence\s+of\s+any\s+drug\s+or\s+other\s+substance),\s*"
        r"(?P<understanding>is\s+unable\s+to\s+understand\s+the\s+nature\s+and\s+consequence\s+"
        r"of\s+that\s+to\s+which\s+(?:he|she|the\s+person)\s+gives\s+(?:his|her|their)\s+consent);\s*or"
    )
    minor = age.match(
        r"(?P<unless>unless)\s+(?P<context>the\s+contrary\s+appears\s+from\s+the\s+context),\s*"
        r"(?P<age>if\s+the\s+consent\s+is\s+given\s+by\s+a\s+person\s+who\s+is\s+below\s+[1-9][0-9]{0,2}\s+years\s+of\s+age)\."
    )

    def finding() -> Test:
        return graph.mention(
            graph.effect("state", wording["finding"]), wording["scope"]
        )

    inducement = graph.rule(
        graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.atom(introduction, part["grounds"])
                    for part in (intimidation, mistake)
                ),
            ),
            graph.group(
                "any",
                *(
                    graph.atom(mistake["actor"], mistake[mental], mistake["cause"])
                    for mental in ("knows", "believes")
                ),
            ),
        ),
        finding(),
    )
    cannot_understand = graph.rule(
        graph.group(
            "any",
            *(
                graph.atom(
                    capacity["lead"],
                    capacity["from"],
                    capacity[cause],
                    capacity["understanding"],
                )
                for cause in ("mind", "mental", "intoxication", "substance")
            ),
        ),
        finding(),
    )
    below_age = graph.rule(graph.atom(minor["age"]), finding())
    return [
        inducement,
        cannot_understand,
        graph.exception(
            below_age,
            minor["unless"],
            graph.mention(graph.atom(minor["context"]), minor["context"]),
        ),
    ]


def _guarded_benefit(graph: _Graph, lead: _Passage) -> Test:
    wording = lead.match(
        r"(?P<subject>Nothing),\s*(?P<benefit>which\s+is\s+done\s+(?P<faith>in\s+good\s+faith)\s+for\s+the\s+benefit\s+of)\s+"
        r"(?P<age>a\s+person\s+below\s+[1-9][0-9]{0,2}\s+years\s+of\s+age),?\s+or\s+(?P<mind>of\s+unsound\s+mind),\s*"
        r"(?P<authority>by\s+or\s+by\s+consent,\s*(?:either\s+)?express\s+or\s+implied,\s*"
        r"of\s+the\s+guardian\s+or\s+other\s+person\s+having\s+lawful\s+charge\s+of\s+that\s+person),\s*"
        rf"(?P<effect>{_HARM_FOR_PERSON},\s*to\s+that\s+person):"
    )
    return graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(wording["benefit"]), wording["faith"]),
            graph.group("any", graph.atom(wording["age"]), graph.atom(wording["mind"])),
            graph.atom(wording["authority"]),
        ),
        graph.effect("state", wording["subject"], wording["effect"]),
        wording=lead,
    )


def _benefit_without_consent(graph: _Graph, lead: _Passage) -> Test:
    wording = lead.match(
        r"(?P<subject>Nothing\s+is\s+an\s+offence\s+by\s+reason\s+of\s+any\s+harm\s+which\s+it\s+may\s+cause)\s+"
        r"(?P<faith>to\s+a\s+person\s+for\s+whose\s+benefit\s+it\s+is\s+done\s+(?P<good_faith>in\s+good\s+faith)),\s*"
        r"(?P<without>even\s+without\s+that\s+person['’]s\s+consent),\s*"
        r"(?P<impossible>if\s+the\s+circumstances\s+are\s+such\s+that\s+it\s+is\s+impossible\s+"
        r"for\s+that\s+person\s+to\s+signify\s+consent),?\s+or\s+"
        r"(?P<incapable>if\s+that\s+person\s+is\s+incapable\s+of\s+giving\s+consent),?\s+and\s+"
        r"(?P<no_consent>has\s+no\s+guardian\s+or\s+other\s+person\s+in\s+lawful\s+charge\s+of\s+"
        r"(?:him|her|them|that\s+person)\s+from\s+whom\s+it\s+is\s+possible\s+to\s+obtain\s+consent\s+in\s+"
        r"time\s+for\s+the\s+thing\s+to\s+be\s+done\s+with\s+benefit):"
    )
    return graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(wording["faith"]), wording["good_faith"]),
            graph.group(
                "any",
                graph.atom(wording["impossible"]),
                graph.group(
                    "all",
                    graph.atom(wording["incapable"]),
                    graph.atom(wording["no_consent"]),
                ),
            ),
        ),
        graph.effect("state", wording["subject"], wording["without"]),
        wording=lead,
    )


_PREVENT_OR_CURE = (
    r"(?P<prevent>(?:the\s+)?preventing\s+(?:of\s+)?death\s+or\s+grievous\s+hurt),?\s+or\s+"
    r"(?P<cure>the\s+curing\s+of\s+any\s+grievous\s+disease\s+or\s+infirmity)"
)


def _benefit_proviso(graph: _Graph, passage: _Passage) -> list[Test]:
    marker = _EXPLANATION_SUFFIX.search(passage.text)
    text = passage.slice(0, marker.start()) if marker else passage
    lead, items, _ = _list_parts(text, ("a", "b", "c", "d"))
    introduction = lead.match(
        r"(?P<rule>Nothing\b[^:]+:)\s*"
        r"(?P<proviso>Provided\s+that\s+this\s+exception\s+shall\s+not\s+extend\s+to)\s*[—–:]"
    )
    guardian = re.match(
        r"Nothing,\s*which\s+is\s+done", introduction["rule"].text, re.I
    )
    base = (_guarded_benefit if guardian else _benefit_without_consent)(
        graph, introduction["rule"]
    )
    a, b, c, d = _list_wording(items)
    death = a.match(
        r"(?P<cause>the\s+intentional\s+causing\s+of\s+death),?\s+or\s+"
        r"(?P<attempt>to\s+the\s+attempting\s+to\s+cause\s+death)"
    )
    risk = b.match(
        r"(?P<known>the\s+doing\s+of\s+anything\s+which\s+the\s+person\s+doing\s+it\s+"
        r"knows\s+to\s+be\s+likely\s+to\s+cause\s+death),?\s+"
        rf"(?P<other>for\s+any\s+purpose\s+other\s+than)\s+{_PREVENT_OR_CURE}"
    )
    injury = c.match(
        r"(?P<cause>the\s+voluntary\s+causing\s+of\s+(?P<harm>(?:grievous\s+)?hurt)),?\s+or\s+"
        r"(?P<attempt>to\s+the\s+attempting\s+to\s+cause\s+(?P=harm)),?\s+"
        + (
            rf"(?P<other>unless\s+it\s+(?:be|is)\s+for\s+the\s+purpose\s+of)\s+{_PREVENT_OR_CURE}"
            if guardian
            else r"(?P<other>for\s+any\s+purpose\s+other\s+than)\s+(?P<prevent>the\s+preventing\s+of\s+death\s+or\s+hurt)"
        )
    )
    if bool(guardian) != (len(injury["harm"].text.split()) == 2):
        raise _Unmatched
    abetment = d.match(
        r"the\s+abetment\s+of\s+any\s+offence,?\s+to\s+the\s+committing\s+of\s+which\s+offence\s+"
        r"(?P<extends>it\s+would\s+not\s+extend)"
    )

    def actions(clause: _Capture) -> Test:
        return graph.group(
            "any", graph.atom(clause["cause"]), graph.atom(clause["attempt"])
        )

    def outside_purposes(clause: _Capture) -> Test:
        prevention = graph.atom(clause["prevent"])
        purpose = (
            graph.group("any", prevention, graph.atom(clause["cure"]))
            if clause.match.groupdict().get("cure")
            else prevention
        )
        return graph.negate(clause["other"], purpose)

    qualified = graph.exception(
        base,
        introduction["proviso"],
        graph.group(
            "any",
            actions(death),
            graph.group("all", graph.atom(risk["known"]), outside_purposes(risk)),
            graph.group("all", actions(injury), outside_purposes(injury)),
            graph.mention(graph.atom(d), abetment["extends"], target=base),
        ),
    )
    if marker is None:
        return [qualified]
    section = _SECTION_NUMBER
    definition = passage.slice(marker.start()).match(
        rf"{_EXPLANATION_LABEL}(?P<excluded>Mere\s+pecuniary\s+benefit)\s+is\s+not\s+(?P<term>benefit)\s+"
        rf"within\s+the\s+meaning\s+of\s+(?P<sections>sections\s+{section},\s*{section},?\s+and\s+{section})\."
    )
    benefit = graph.effect("state", definition.passage)
    header = _HEADING.match(graph.source.text.lstrip().removeprefix("\ufeff").lstrip())
    current = header["section"].upper() if header else None
    citations = definition["sections"]
    start = 0
    for match in re.finditer(section, citations.text):
        graph.mention(
            benefit,
            citations.slice(start, match.end()),
            target=qualified if match[0] == current else None,
            unresolved=current is None,
        )
        start = match.end()
    return [qualified, benefit]


def _defence_of_body_and_property(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, (body, property_), _ = _list_parts(passage, ("a", "b"))
    sections = rf"sections\s+{_SECTION_NUMBER}\s+and\s+{_SECTION_NUMBER}"
    wording = lead.match(
        r"(?P<right>Every\s+person\s+has\s+a\s+right),\s*(?P<qualification>subject\s+to\s+"
        rf"(?P<restrictions>the\s+restrictions\s+contained\s+in\s+{sections})),\s*(?P<defend>to\s+defend)\s*[—–:]"
    )
    human = body.match(
        r"(?P<scope>(?:his|her|their)\s+own\s+body,?\s+and\s+the\s+body\s+of\s+any\s+other\s+person),\s*"
        r"(?P<against>against\s+any\s+offence\s+affecting\s+the\s+human\s+body);"
    )
    offences = r"theft,\s*robbery,\s*mischief\s+or\s+criminal\s+trespass"
    possessions = property_.match(
        r"(?P<scope>the\s+property,\s*whether\s+movable\s+or\s+immovable,\s*of\s+"
        r"(?:himself|herself|themselves)\s+or\s+of\s+any\s+other\s+person),\s*"
        r"(?P<against>against\s+any\s+act)\s+"
        rf"(?P<offence>which\s+is\s+an\s+offence\s+falling\s+under\s+the\s+definition\s+of\s+{offences}),?\s+or\s+"
        rf"(?P<attempt>which\s+is\s+an\s+attempt\s+to\s+commit\s+{offences})\."
    )
    return [
        graph.subject_to(
            graph.rule(
                guard,
                graph.effect("permit", wording["right"], wording["defend"], scope),
            ),
            wording["qualification"],
            wording["restrictions"],
        )
        for scope, guard in (
            (human["scope"], graph.atom(human["against"])),
            (
                possessions["scope"],
                graph.group(
                    "any",
                    *(
                        graph.atom(possessions["against"], possessions[mode])
                        for mode in ("offence", "attempt")
                    ),
                ),
            ),
        )
    ]


def _defence_against_act_without_offence(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    wording = passage.match(
        r"(?P<act>When\s+an\s+act,\s*which\s+would\s+otherwise\s+be\s+a\s+certain\s+offence,\s*is\s+not\s+that\s+offence),\s*"
        r"(?P<person>by\s+reason\s+of\s+the\s+youth,\s*the\s+want\s+of\s+maturity\s+of\s+understanding,\s*"
        r"the\s+unsoundness\s+of\s+mind,?\s+or\s+the\s+intoxication\s+of\s+the\s+person\s+doing\s+that\s+act),?\s+or\s+"
        r"(?P<fact>by\s+reason\s+of\s+any\s+misconception\s+on\s+the\s+part\s+of\s+that\s+person),\s*"
        r"(?P<effect>every\s+person\s+has\s+the\s+same\s+(?P<right>right\s+of\s+private\s+defence)\s+against\s+that\s+act\s+"
        r"which\s+(?:he|she|they|the\s+person)\s+would\s+have\s+if\s+the\s+act\s+were\s+that\s+offence)\."
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(wording["act"]),
                graph.group(
                    "any", graph.atom(wording["person"]), graph.atom(wording["fact"])
                ),
            ),
            graph.mention(graph.effect("state", wording["effect"]), wording["right"]),
            wording=passage,
        )
    ]


def _defence_risk_to_innocent_person(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<exercise>If,\s*in\s+the\s+exercise\s+of\s+the\s+(?P<right>right\s+of\s+private\s+defence))\s+"
        r"(?P<assault>against\s+an\s+assault\s+which\s+causes\s+the\s+defender\s+to\s+reasonably\s+"
        r"believe\s+that\s+death\s+would\s+be\s+caused\s+to\s+(?:him|her|them)\s+or\s+to\s+any\s+other\s+person)\s+and\s+"
        r"(?P<necessity>the\s+defender\s+is\s+so\s+situated\s+that\s+(?:he|she|they)\s+cannot\s+effectually\s+"
        r"exercise\s+that\s+right\s+without\s+risk\s+of\s+harm\s+to\s+an\s+innocent\s+person),\s*"
        r"(?P<extent>(?:his|her|their)\s+right\s+of\s+private\s+defence\s+extends\s+to\s+the\s+running\s+of\s+that\s+risk)\."
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(wording["exercise"]), wording["right"]),
                graph.atom(wording["assault"]),
                graph.atom(wording["necessity"]),
            ),
            graph.effect("state", wording["extent"]),
            wording=passage,
        )
    ]


def _defence_limited_to_nonfatal_harm(graph: _Graph, passage: _Passage) -> list[Test]:
    number = _SECTION_NUMBER
    wording = passage.match(
        r"(?P<criterion>If\s+the\s+offence"
        r"(?:,\s*the\s+committing\s+or\s+the\s+attempt\s+to\s+commit\s+of\s+which\s+occasions\s+the\s+exercise\s+"
        r"of\s+the\s+right\s+of\s+private\s+defence,\s+is\s+theft,\s*mischief,?\s+or\s+criminal\s+trespass,\s+not"
        r"|\s+is\s+not)\s+of\s+any\s+of\s+the\s+descriptions\s+mentioned\s+in\s+"
        rf"(?P<reference>section\s+{number})),\s*"
        r"(?P<limit>(?P<right>the\s+right\s+of\s+private\s+defence\s+of\s+the\s+body|that\s+right)\s+"
        r"does\s+not\s+extend\s+to\s+the\s+voluntary\s+causing\s+of\s+death(?:\s+to\s+the\s+assailant)?),\s*"
        r"but\s+(?P<allow>does\s+extend),\s*(?P<qualification>(?:under|subject\s+to)\s+"
        rf"(?P<restrictions>the\s+restrictions\s+mentioned\s+in\s+sections\s+{number}\s+and\s+{number})),\s*"
        r"(?P<nonfatal>to\s+the\s+voluntary\s+causing\s+to\s+the\s+(?:assailant|wrongdoer)\s+of\s+any\s+harm\s+other\s+than\s+death)\."
    )

    def criterion() -> Test:
        return graph.mention(graph.atom(wording["criterion"]), wording["reference"])

    return [
        graph.rule(criterion(), graph.effect("state", wording["limit"])),
        graph.subject_to(
            graph.rule(
                criterion(),
                graph.effect(
                    "state", wording["right"], wording["allow"], wording["nonfatal"]
                ),
            ),
            wording["qualification"],
            wording["restrictions"],
        ),
    ]


_DEFENCE_LIMIT = (
    r"(?P<right>The\s+right\s+of\s+private\s+defence\s+of\s+(?:the\s+body|property)\s+extends),\s*"
    r"(?P<qualification>under\s+(?P<restrictions>the\s+restrictions\s+mentioned\s+in\s+"
    r"sections\s+[1-9]\d{0,3}[A-Z]*\s+and\s+[1-9]\d{0,3}[A-Z]*)),\s*"
    r"(?P<extent>to\s+the\s+voluntary\s+causing\s+of\s+death\s+to\s+the\s+(?:assailant|wrongdoer)),?\s+"
)


def _defence_under_restrictions(graph: _Graph, head: _Capture, trigger: Test) -> Test:
    return graph.subject_to(
        graph.rule(trigger, graph.effect("state", head["right"], head["extent"])),
        head["qualification"],
        head["restrictions"],
    )


def _enumerated_bodily_defence(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, items, _ = _lettered_list(passage)
    wording = lead.match(
        _DEFENCE_LIMIT
        + r"(?P<catalogue>if\s+the\s+offence\s+which\s+gives\s+rise\s+to\s+the\s+exercise\s+of\s+"
        r"the\s+right\s+is\s+of\s+any\s+of\s+the\s+following\s+descriptions):"
    )
    guards = []
    for occurrence in _list_wording(items):
        occurrence.match(
            r"an\s+assault\s+(?:where|that)\s+the\s+defender\s+reasonably\s+believes\s+[^;.?!]+"
        )
        guards.append(_external_mentions(graph, graph.atom(occurrence), occurrence))
    return [
        _defence_under_restrictions(
            graph, wording, graph.group("any", *guards, wording=(wording["catalogue"],))
        )
    ]


def _compulsion_exception(graph: _Graph, passage: _Passage) -> list[Test]:
    rule, explanations = _numbered_explanations(passage)
    wording = rule.match(
        r"(?P<exclusion>Except\s+(?P<murder>murder)\s+and\s+"
        r"(?P<state>offences\s+against\s+the\s+State\s+punishable\s+with\s+death)),\s*"
        r"(?P<effect>nothing\s+is\s+an\s+offence)\s+"
        r"(?P<threat>which\s+is\s+done\s+by\s+a\s+person\s+who\s+is\s+compelled\s+to\s+do\s+it\s+by\s+threats,\s*"
        r"which,\s*at\s+the\s+time\s+of\s+doing\s+it,\s*reasonably\s+cause\s+the\s+apprehension\s+"
        r"that\s+instant\s+death\s+to\s+that\s+person\s+or\s+any\s+other\s+person\s+will\s+otherwise\s+be\s+the\s+consequence):\s*"
        r"(?P<proviso>Provided\s+that\s+the\s+person\s+doing\s+the\s+act\s+did\s+not\s+of\s+(?:his|her|their)\s+own\s+accord,\s*"
        r"or\s+from\s+a\s+reasonable\s+apprehension\s+of\s+harm\s+to\s+(?:himself|herself|themself)\s+short\s+of\s+instant\s+death,\s*"
        r"place\s+(?:himself|herself|themself)\s+in\s+the\s+situation\s+by\s+which\s+(?:he|she|they)\s+became\s+subject\s+to\s+such\s+constraint)\."
    )
    rule_test = graph.group(
        "all", graph.atom(wording["threat"]), graph.atom(wording["proviso"])
    )
    core = graph.rule(rule_test, graph.effect("state", wording["effect"]))
    exclusions = graph.group(
        "any", graph.atom(wording["murder"]), graph.atom(wording["state"])
    )
    qualified = graph.exception(core, wording["exclusion"], exclusions)
    if not explanations:
        return [qualified]
    return [qualified, *_compulsion_explanations(graph, explanations, qualified)]


def _compulsion_explanations(
    graph: _Graph, explanations: list[_Passage], target: Test
) -> list[Test]:
    if len(explanations) != 2:
        raise _Unmatched
    first, second = explanations
    voluntary = first.slice(0).match(
        r"Explanation\s+1\.[—–]\s*(A\s+person\s+who,\s*of\s+his\s+own\s+accord,\s*or\s+by\s+reason\s+of\s+a\s+threat\s+"
        r"of\s+being\s+beaten,\s*joins\s+gang[‑-]robbers\s+knowing\s+their\s+character),\s*"
        r"(is\s+not\s+entitled\s+to\s+the\s+benefit\s+of\s+(this\s+exception)\s+on\s+the\s+ground\s+of\s+"
        r"his\s+having\s+been\s+compelled\s+by\s+his\s+associates\s+to\s+do\s+anything\s+that\s+is\s+an\s+offence\s+by\s+law)\."
    )
    seized = second.slice(0).match(
        r"Explanation\s+2\.[—–]\s*(A\s+person\s+seized\s+by\s+gang[‑-]robbers,\s*and\s+forced\s+by\s+threat\s+of\s+"
        r"instant\s+death\s+to\s+do\s+a\s+thing\s+which\s+is\s+an\s+offence\s+by\s+law)\s+[—–]\s+"
        r"for\s+example,\s+[^—–\r\n]+[—–]\s+"
        r"(is\s+entitled\s+to\s+the\s+benefit\s+of\s+(this\s+exception))\."
    )
    return [
        graph.rule(
            graph.atom(parts[1]),
            graph.mention(graph.effect("state", parts[2]), parts[3], target=target),
            wording=passage,
        )
        for parts, passage in ((voluntary, first), (seized, second))
    ]


def _separate_sanctions(
    graph: _Graph, terms: _Capture, condition: Callable[[], Test]
) -> list[Test]:
    imprisonment = terms["imprisonment"]
    ranged = match_imprisonment_range(imprisonment.text) is not None
    if terms.match["additional"] is None:
        if not ranged:
            raise _Unmatched
        return [graph.rule(condition(), graph.effect("require", imprisonment))]
    additional = terms["additional"]
    sanction = match_additional_sanction(additional.text)
    if (
        not (
            ranged
            or is_complete_penalty_effect(imprisonment.text)
            or match_life_or_term(imprisonment.text) is not None
        )
        or sanction is None
    ):
        raise _Unmatched
    mode: Literal["state", "require"] = (
        "state"
        if " ".join(sanction["mode"].casefold().split()) == "be liable to"
        else "require"
    )
    return [
        graph.rule(condition(), graph.effect("require", imprisonment)),
        graph.rule(condition(), graph.effect(mode, additional)),
    ]


def _mischief_definition(graph: _Graph, passage: _Passage) -> list[Test]:
    sentence, explanations = _numbered_explanations(passage)
    if len(explanations) != 2:
        raise _Unmatched
    term = r'(?:"mischief"|“mischief”)'
    wrong = r"wrongful\s+loss\s+or\s+damage\s+to\s+"
    body = sentence.match(
        r"Whoever,\s*(?P<intent>with\s+intent\s+to\s+cause),?\s+or\s+"
        r"(?P<knowledge>knowing\s+that\s+(?:he|she|the\s+person)\s+is\s+likely\s+to\s+cause),?\s+"
        rf"(?P<wrong>{wrong}the\s+public\s+or\s+any\s+person),\s*"
        r"(?P<destruction>(?P<causes>causes)\s+the\s+destruction\s+of\s+any\s+property),\s*or\s+"
        r"(?P<change>any\s+such\s+change)\s+(?P<property>in\s+any\s+property),?\s+or\s+"
        r"(?P<situation>in\s+the\s+situation\s+thereof),?\s+"
        r"as\s+(?P<destroy>destroys)\s+or\s+(?P<diminish>diminishes)\s+"
        r"(?P<worth>its\s+value\s+or\s+utility),?\s+or\s+(?P<injure>affects\s+it\s+injuriously),\s*"
        rf"(?P<offence>commits\s+{term})\."
    )
    fault = graph.group(
        "any",
        graph.atom(body["intent"], body["wrong"]),
        graph.atom(body["knowledge"], body["wrong"]),
    )
    change = graph.group(
        "all",
        graph.group(
            "any",
            graph.atom(body["causes"], body["change"], body["property"]),
            graph.atom(body["causes"], body["change"], body["situation"]),
        ),
        graph.group(
            "any",
            graph.atom(body["destroy"], body["worth"]),
            graph.atom(body["diminish"], body["worth"]),
            graph.atom(body["injure"]),
        ),
    )
    conduct = graph.group("any", graph.atom(body["destruction"]), change)
    offence = graph.effect("state", body["offence"])
    rule = graph.rule(graph.group("all", fault, conduct), offence, wording=sentence)

    owner, own_property = explanations
    fault_scope = owner.slice(0).match(
        r"Explanation\s+1\.[—–]\s*(?P<owner>It\s+is\s+not\s+essential\s+to\s+"
        r"(?P<offence>the\s+offence\s+of\s+mischief)\s+that\s+the\s+offender\s+should\s+intend\s+"
        r"to\s+cause\s+loss\s+or\s+damage\s+to\s+the\s+owner\s+of\s+the\s+property\s+injured\s+or\s+destroyed)\.\s*"
        r"(?P<sufficient>It\s+is\s+sufficient)\s+(?P<if>if)\s+"
        r"(?P<intent>(?P<actor>he|she|the\s+person)\s+intends\s+to\s+cause),?\s+or\s+"
        r"(?P<knowledge>knows\s+that\s+(?P=actor)\s+is\s+likely\s+to\s+cause),?\s+"
        rf"(?P<wrong>{wrong}any\s+person)\s+(?P<injury>by\s+injuring\s+any\s+property),\s*"
        r"(?P<ownership>whether\s+it\s+belongs\s+to\s+that\s+person\s+or\s+not)\."
    )
    owner_clarification = graph.mention(
        graph.effect("state", fault_scope["owner"]),
        fault_scope["offence"],
        target=fault,
        target_excerpt=body["wrong"],
    )
    sufficient = graph.rule(
        graph.group(
            "any",
            *(
                graph.atom(
                    fault_scope[mode],
                    fault_scope["wrong"],
                    fault_scope["injury"],
                    fault_scope["ownership"],
                )
                for mode in ("intent", "knowledge")
            ),
        ),
        graph.mention(
            graph.effect("state", fault_scope["sufficient"]),
            fault_scope["sufficient"],
            target=fault,
            target_excerpt=body["wrong"],
        ),
        cue=fault_scope["if"],
    )
    ownership = own_property.slice(0).match(
        r"Explanation\s+2\.[—–]\s*(?P<finding>(?P<offence>Mischief)\s+may\s+be\s+committed\s+"
        r"by\s+an\s+act\s+affecting\s+property\s+belonging\s+"
        r"to\s+the\s+person\s+who\s+commits\s+the\s+act,?\s+or\s+"
        r"to\s+that\s+person\s+and\s+others\s+jointly)\."
    )
    # The second explanation confirms scope without making ownership sufficient.
    included = graph.mention(
        graph.effect("state", ownership["finding"]),
        ownership["offence"],
        target=offence,
        target_excerpt=body["offence"],
    )
    return [rule, owner_clarification, sufficient, included]


_PRISON_WITH_OPTIONAL_ADDITIONAL = (
    r"(?P<imprisonment>shall\s+be\s+punished\s+with\s+imprisonment\b[^;]*?)"
    r"(?:,?\s+and\s+(?P<additional>shall\s+also\s+[^;]+))?"
)


def _named_offence_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    source = passage.match(r"(?P<general>[^;]+)(?:;\s*and\s+(?P<special>[^;]+))?\.")
    name = r"[^\W\d_]+(?:-[^\W\d_]+)*"
    general = source["general"].match(
        rf"(?P<trigger>Whoever\s+(?P<offence>commits\s+(?P<name>{name})))\s+{_PRISON_WITH_OPTIONAL_ADDITIONAL}"
    )

    def offence_guard() -> Test:
        citation = (
            general["name"] if source.match["special"] is None else general["offence"]
        )
        return graph.mention(graph.atom(general["trigger"]), citation)

    rules = _separate_sanctions(graph, general, offence_guard)
    if source.match["special"] is None:
        return rules
    special = source["special"].match(
        rf"(?P<trigger>if\s+(?P<offence>the\s+(?P<name>{name})\s+is\s+committed)\s+"
        r"after\s+(?:[1-9]|1[0-2])\s+p\.m\.\s+and\s+before\s+(?:[1-9]|1[0-2])\s+a\.m\.)[,]?\s+"
        rf"the\s+offender\s+{_PRISON_WITH_OPTIONAL_ADDITIONAL}"
    )
    if special["name"].text.casefold() != general["name"].text.casefold():
        raise _Unmatched

    def timed_guard() -> Test:
        return graph.mention(graph.atom(special["trigger"]), special["offence"])

    return [*rules, *_separate_sanctions(graph, special, timed_guard)]


_COMPARATIVE_NOUN = r"[^\W\d_]+(?:-[^\W\d_]+)*"
_COMPARATIVE_RECORD = rf"(?:electronic\s+)?{_COMPARATIVE_NOUN}"
_TERRITORY = rf"{_COMPARATIVE_NOUN}(?:\s+{_COMPARATIVE_NOUN}){{0,2}}"
_EXPLANATION_LABEL = r"Explanations?\.[^\S\r\n]*[—–]\s*"
_EXPLANATION_SUFFIX = re.compile(rf"(?<=\.)\s+{_EXPLANATION_LABEL}", re.I)


def _offence_sentence_for_named_trigger(graph: _Graph, passage: _Passage) -> list[Test]:
    word = r"[^\W\d_]+(?:[-‐‑][^\W\d_]+)*"
    name = rf"{word}(?:\s+(?!(?:in|for|if|when|unless|except|and|or|nor|shall|must|may)\b){word}){{0,3}}?"
    words = passage.match(
        r"(?P<trigger>Whoever\s+"
        r"(?P<verb>is\s+guilty\s+of|attempts\s+to\s+commit|"
        r"makes\s+(?:any\s+)?preparation\s+for\s+committing|commits)\s+"
        rf"(?P<offence>{name}))"
        r"(?:\s+(?P<purpose>in\s+order\s+to\s+commit\s+any\s+offence\s+"
        r"(?P<qualification>punishable\s+with\s+imprisonment(?:\s+for\s+life)?)))?,?\s+"
        + _PRISON_WITH_OPTIONAL_ADDITIONAL
        + r"\."
    )
    purpose = words.match["purpose"] is not None
    if purpose != (words["verb"].text.casefold() == "commits"):
        raise _Unmatched
    if re.search(
        r"\b(?:who|which|that|under|by|and|or)\b", words["offence"].text, re.I
    ):
        raise _Unmatched

    def condition() -> Test:
        trigger = graph.mention(graph.atom(words["trigger"]), words["offence"])
        if not purpose:
            return trigger
        offence = graph.mention(graph.atom(words["purpose"]), words["qualification"])
        return graph.group("all", trigger, offence)

    return _separate_sanctions(graph, words, condition)


def _use_with_fault(graph: _Graph, trigger: _Passage) -> tuple[Test, _Passage | None]:
    use = trigger.match(
        r"(?P<actor>Whoever\s+(?:corruptly|fraudulently\s+or\s+dishonestly))\s+"
        r"(?P<use>uses)(?:\s+or\s+(?P<attempt>attempts\s+to\s+use))?\s+"
        r"(?P<object>[^,.;]+?),?\s+(?P<fault>knowing\s+[^.;]+|which\s+[^.;]+)"
    )
    subject = use["object"]
    kind = rf"{_COMPARATIVE_RECORD}(?:\s+or\s+{_COMPARATIVE_RECORD})?"
    subject.match(
        rf"as\s+(?:true\s+or\s+genuine\s+evidence|true|genuine)\s+any\s+(?:such\s+)?{kind}"
        rf"|any\s+(?:such\s+)?(?P<kind>{_COMPARATIVE_NOUN})\s+as\s+a\s+true\s+(?P=kind)"
    )
    cited = re.search(rf"\bany\s+such\s+{kind}", subject.text, re.I)
    antecedent = subject.slice(*cited.span()) if cited else None

    def action(*parts: _Passage) -> Test:
        node = graph.atom(*parts)
        if antecedent:
            graph.mention(node, antecedent)
        return node

    if use.match["attempt"]:
        conduct = graph.group(
            "any",
            *(action(use["actor"], use[verb], subject) for verb in ("use", "attempt")),
        )
    else:
        conduct = action(trigger.slice(0, use.match.end("object")))

    fault = use["fault"]
    predicate = (
        rf"false(?:\s+or\s+fabricated)?(?:\s+in\s+(?:any|a)\s+material\s+point)?"
        rf"|a\s+forged\s+{_COMPARATIVE_RECORD}(?:\s+or\s+forged\s+{_COMPARATIVE_RECORD})?"
    )
    knowledge = fault.match(
        rf"(?:knowing\s+(?:the\s+same|it)\s+|which\s+{_COMPARATIVE_PRONOUN}\s+"
        r"(?P<knows>knows)(?:\s+or\s+(?P<belief>has\s+reason\s+to\s+believe))?\s+)"
        rf"(?P<predicate>to\s+be\s+(?:{predicate}))"
    )
    if knowledge.match["belief"]:
        condition = graph.group(
            "any",
            *(
                graph.atom(knowledge[verb], knowledge["predicate"])
                for verb in ("knows", "belief")
            ),
            wording=(fault,),
        )
    else:
        condition = graph.atom(fault)
    return graph.group("all", conduct, condition), antecedent


def _issue_or_sign_false_record(graph: _Graph, trigger: _Passage) -> Test:
    clause = trigger.match(
        r"(?P<actor>Whoever)\s+(?P<issue>issues)\s+or\s+(?P<sign>signs)\s+"
        rf"(?P<record>any\s+(?P<kind>{_COMPARATIVE_RECORD}))\s+"
        r"(?P<required>(?P<requirement_law>required\s+by\s+law)\s+to\s+be\s+given\s+or\s+signed),?\s+or\s+"
        r"(?P<admissible>relating\s+to\s+any\s+fact\s+of\s+which\s+such\s+(?P=kind)\s+"
        r"is\s+(?P<admission_law>by\s+law\s+admissible\s+in\s+evidence)),\s+"
        r"(?P<knowing>knowing)\s+or\s+(?P<believing>believing)\s+"
        r"(?P<falsehood>that\s+such\s+(?P=kind)\s+is\s+false\s+in\s+(?:any|a)\s+material\s+point)"
    )
    record = clause["record"]
    action = graph.group(
        "any",
        *(
            graph.atom(clause["actor"], clause[verb], record)
            for verb in ("issue", "sign")
        ),
    )
    eligibility = graph.group(
        "any",
        graph.mention(
            graph.atom(record, clause["required"]), clause["requirement_law"]
        ),
        graph.mention(
            graph.atom(record, clause["admissible"]), clause["admission_law"]
        ),
    )
    fault = graph.group(
        "any",
        *(
            graph.atom(clause[belief], clause["falsehood"])
            for belief in ("knowing", "believing")
        ),
    )
    return graph.group("all", action, eligibility, fault)


def _make_false_declaration(graph: _Graph, trigger: _Passage) -> Test:
    clause = trigger.match(
        rf"(?P<actor>Whoever),\s+(?P<declaration>in\s+any\s+(?P<kind>{_COMPARATIVE_RECORD})\s+"
        r"made\s+or\s+(?:subscribed|signed)\s+by\s+(?:him|her|them|(?:that|the)\s+person)),\s+"
        r"which\s+(?P=kind)\s+(?P<court>any\s+(?:court(?:\s+of\s+justice)?|tribunal)),?\s+"
        r"or\s+(?P<officer>any\s+public\s+(?:servant|officer))\s+or\s+(?P<other>other\s+person),?\s+"
        r"(?P<receipt>is\s+bound\s+or\s+authorised\s+(?P<authority>by\s+law)\s+"
        r"to\s+receive\s+as\s+evidence\s+of\s+any\s+fact),\s+"
        rf"(?P<statement>makes\s+any\s+{_COMPARATIVE_NOUN}\s+which\s+is\s+false),?\s+"
        rf"and\s+which\s+{_COMPARATIVE_PRONOUN}\s+either\s+(?P<knows>knows)\s+or\s+"
        r"(?P<believes>believes)\s+(?P<falsehood>to\s+be\s+false)\s+or\s+"
        r"(?P<not_true>does\s+not\s+believe\s+to\s+be\s+true),\s+"
        r"(?P<materiality>touching\s+any\s+point\s+material\s+to\s+the\s+object\s+"
        r"for\s+which\s+the\s+(?P=kind)\s+is\s+made\s+or\s+used)"
    )
    recipients = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(clause[role], clause["receipt"]), clause["authority"]
            )
            for role in ("court", "officer", "other")
        ),
    )
    fault = graph.group(
        "any",
        graph.atom(clause["knows"], clause["falsehood"]),
        graph.atom(clause["believes"], clause["falsehood"]),
        graph.atom(clause["not_true"]),
    )
    return graph.group(
        "all",
        graph.atom(clause["actor"], clause["declaration"], clause["statement"]),
        recipients,
        fault,
        graph.atom(clause["materiality"]),
    )


def _residual_punishment_guard(
    graph: _Graph, trigger: _Passage, scope: _Passage
) -> Test:
    role = trigger.match(
        rf"Whoever\s+is\s+a\s+party\s+to\s+an?\s+(?:{_COMPARATIVE_NOUN}\s+){{0,3}}"
        rf"(?P<offence>{_COMPARATIVE_NOUN})"
    )
    offence = role["offence"].text
    condition = scope.match(
        r"(?:if|where)\s+no\s+express\s+provision\s+is\s+made\s+in\s+"
        r"(?P<authority>this\s+(?:Act|Code|Part))\s+for\s+the\s+punishment\s+"
        rf"of\s+such\s+an?\s+{offence}"
    )
    return graph.group(
        "all",
        graph.atom(trigger),
        graph.mention(graph.atom(scope), condition["authority"]),
    )


def _residual_abetment_sentence(sentence: _Passage) -> _Capture:
    return sentence.match(
        r"(?P<trigger>Whoever\s+(?P<abetment>abets\s+(?:any\s+offence|"
        r"an\s+offence\s+punishable\s+with\s+imprisonment|the\s+commission\s+of\s+an\s+offence\s+"
        r"punishable\s+with\s+death\s+or\s+imprisonment\s+for\s+life))),?\s+"
        r"(?P<modal>shall),\s*(?P<result>if\s+(?:the\s+act\s+abetted\s+is\s+committed|"
        r"that\s+offence\s+is\s+not\s+committed)\s+in\s+consequence\s+of\s+the\s+abetment),\s+and\s+"
        r"(?P<residual>no\s+express\s+provision\s+is\s+made\s+(?:in|by)\s+(?P<law>this\s+(?:Code|Act))"
        r"(?:\s+or\s+(?:by\s+)?(?P<other>any\s+other\s+written\s+law))?\s+"
        r"for\s+the\s+punishment\s+of\s+such\s+abetment),\s*"
        r"(?P<sentence>be\s+punished\s+[^.!?\r\n]+)\."
    )


def _abetment_residual_guard(graph: _Graph, wording: _Capture) -> tuple[Test, Test]:
    occurrence = graph.atom(wording["result"])
    residual = graph.mention(graph.atom(wording["residual"]), wording["law"])
    if wording.match["other"]:
        graph.mention(residual, wording["other"])
    return occurrence, graph.group(
        "all",
        graph.mention(graph.atom(wording["trigger"]), wording["abetment"]),
        occurrence,
        residual,
    )


def _residual_abetment_penalty(graph: _Graph, passage: _Passage) -> list[Test]:
    marker = _EXPLANATION_SUFFIX.search(passage.text)
    sentence = passage.slice(0, marker.start()) if marker else passage
    wording = _residual_abetment_sentence(sentence)
    if marker:
        explanation = passage.slice(marker.start()).match(
            rf"{_EXPLANATION_LABEL}(?P<result>An\s+act\s+or\s+offence\s+is\s+said\s+to\s+be\s+committed\s+"
            r"(?P<consequence>in\s+consequence\s+of\s+abetment)),\s*when\s+"
            r"(?P<subject>it\s+is\s+committed)\s+(?P<instigation>in\s+consequence\s+of\s+the\s+instigation),?\s+or\s+"
            r"(?P<conspiracy>in\s+pursuance\s+of\s+the\s+conspiracy),?\s+or\s+"
            r"(?P<aid>with\s+the\s+aid\s+which\s+constitutes\s+the\s+abetment)\."
        )
        basis = wording["sentence"].match(
            r"be\s+punished\s+with\s+(?P<relative>the\s+punishment\s+provided\s+for\s+the\s+offence)"
        )
        occurrence, condition = _abetment_residual_guard(graph, wording)
        penalty = graph.mention(
            graph.effect("require", wording["modal"], wording["sentence"]),
            basis["relative"],
        )
        consequence = graph.mention(
            graph.effect("state", explanation["result"]),
            explanation["consequence"],
            target=occurrence,
            target_excerpt=wording["result"],
        )
        return [
            graph.rule(condition, penalty, wording=sentence),
            graph.rule(
                graph.group(
                    "any",
                    *(
                        graph.atom(explanation["subject"], explanation[route])
                        for route in ("instigation", "conspiracy", "aid")
                    ),
                ),
                consequence,
            ),
        ]
    sanctions = wording["sentence"].match(
        r"(?P<base>be\s+punished\s+with\s+imprisonment[^,;.!?\r\n]+),\s*"
        r"and\s+(?P<additional>shall\s+also\s+be\s+liable\s+to\s+[^;.!?\r\n]+)"
    )
    choice = ADDITIONAL_SANCTION_CHOICE.fullmatch(sanctions["additional"].text)
    base = re.sub(
        r"\bthat(?=\s+may\s+extend\s+to\b)", "which", sanctions["base"].text, flags=re.I
    )
    if (
        not is_complete_penalty_effect("shall " + base)
        or choice is None
        or choice["condition"] is not None
    ):
        raise _Unmatched
    return [
        graph.rule(
            _abetment_residual_guard(graph, wording)[1],
            graph.effect("require", wording["modal"], sanctions["base"]),
        ),
        graph.rule(
            _abetment_residual_guard(graph, wording)[1],
            graph.effect("state", sanctions["additional"]),
        ),
    ]


def _counterfactual_abetment_penalty(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<trigger>Whoever\s+(?P<offence>abets\s+the\s+commission\s+of\s+an\s+offence))\s+"
        r"(?P<modal>shall),\s*(?P<difference>if\s+the\s+person\s+abetted\s+does\s+the\s+act\s+with\s+"
        r"a\s+different\s+intention\s+or\s+knowledge\s+from\s+that\s+of\s+the\s+abettor),\s*"
        r"(?P<sentence>be\s+punished\s+with\s+(?P<reference>the\s+punishment\s+provided\s+for\s+the\s+offence\s+"
        r"which\s+would\s+have\s+been\s+committed\s+if\s+the\s+act\s+had\s+been\s+done\s+with\s+"
        r"the\s+intention\s+or\s+knowledge\s+of\s+the\s+abettor\s+and\s+with\s+no\s+other))\."
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(wording["trigger"]), wording["offence"]),
                graph.atom(wording["difference"]),
            ),
            graph.mention(
                graph.effect("require", wording["modal"], wording["sentence"]),
                wording["reference"],
            ),
            wording=passage,
        )
    ]


def _war_offence_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"Whoever\s+(?P<commission>wages\s+war\s+against\s+the\s+Government),\s*or\s+"
        r"(?P<attempt>attempts\s+to\s+wage\s+such\s+war),\s*or\s+"
        r"(?P<abetment>abets\s+the\s+waging\s+of\s+such\s+war),\s*"
        r"shall\s+be\s+punished\s+with\s+(?P<choices>(?P<death>death),?\s+or\s+"
        r"(?:with\s+)?(?P<life>imprisonment\s+for\s+life))\."
    )
    commission = graph.atom(wording["commission"])
    alternatives = graph.group(
        "any",
        commission,
        *(
            graph.mention(graph.atom(wording[name]), wording[name], target=commission)
            for name in ("attempt", "abetment")
        ),
    )
    sentence = graph.sanction_group(
        "one_of",
        wording["choices"],
        *(graph.effect("require", wording[name]) for name in ("death", "life")),
    )
    return [graph.rule(alternatives, sentence, wording=passage)]


def _presumption_of_fire_risk_contribution(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        rf"(?P<proceedings>In\s+any\s+proceedings\s+for\s+an\s+offence\s+under\s+(?P<cite>section\s+{_SECTION_NUMBER})),\s*"
        r"where\s+(?P<act>any\s+person\s+deposits,\s*drops,\s*places\s+or\s+throws\s+[^.;\r\n]+?\s+in\s+any\s+place),\s*and\s+"
        r"(?P<occurred>a\s+fire\s+occurs)\s+(?P<place>at\s+that\s+place)\s+or\s+(?P<vicinity>in\s+the\s+vicinity\s+of\s+that\s+place)\s+"
        r"(?P<time>within\s+[1-9]\d{0,3}\s+minutes?\s+from\s+the\s+time\s+of\s+that\s+act),\s*"
        r"(?P<person>that\s+person\s+is),\s*(?P<until>until)\s+(?P<proof>the\s+contrary\s+is\s+proved),\s*"
        r"(?P<presumption>presumed\s+to\s+have\s+substantially\s+contributed\s+to\s+the\s+risk\s+of\s+causing\s+that\s+fire)\."
    )
    result = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(words["proceedings"]), words["cite"]),
            graph.atom(words["act"]),
            graph.group(
                "any",
                *(
                    graph.atom(words["occurred"], words[k], words["time"])
                    for k in ("place", "vicinity")
                ),
            ),
        ),
        graph.effect("state", words["person"], words["presumption"]),
    )
    return [graph.exception(result, words["until"], graph.atom(words["proof"]))]


def _hazardous_travel_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?:(?P<drive>drives\s+any\s+vehicle),\s*or\s+(?P<ride>rides),\s*(?P<public>on\s+any\s+public\s+way),|"
        r"(?P<navigate>navigates\s+any\s+vessel))\s+in\s+a\s+manner\s+so\s+"
        r"(?P<rash>rash)\s+or\s+(?P<negligent>negligent)\s+as\s+(?P<life>to\s+endanger\s+human\s+life),\s*or\s+"
        r"(?P<harm>to\s+be\s+likely\s+to\s+cause\s+hurt\s+or\s+injury\s+to\s+any\s+other\s+person),\s*"
        r"(?P<sentence>shall\s+be\s+punished\s+with\s+[^.;\r\n]+)\."
    )
    if not is_complete_penalty_effect(words["sentence"].text):
        raise _Unmatched
    if words.match["drive"]:
        travel = graph.group(
            "all",
            graph.group("any", graph.atom(words["drive"]), graph.atom(words["ride"])),
            graph.atom(words["public"]),
        )
    else:
        travel = graph.atom(words["navigate"])
    return [
        graph.rule(
            graph.group(
                "all",
                travel,
                graph.group(
                    "any", graph.atom(words["rash"]), graph.atom(words["negligent"])
                ),
                graph.group(
                    "any", graph.atom(words["life"]), graph.atom(words["harm"])
                ),
            ),
            graph.effect("require", words["sentence"]),
        )
    ]


def _dangerous_disease_risk_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?:(?P<unlawful>unlawfully)\s+or\s+(?P<negligent>negligently)|(?P<intent>intentionally)\s+or\s+(?P<rash>rashly))\s+"
        r"(?P<act>does\s+any\s+act)\s+(?P<fact>which\s+is),\s*and\s+which\s+"
        rf"(?P<person>{_COMPARATIVE_PRONOUN})\s+(?P<knows>knows)\s+or\s+(?P<reason>has\s+reason\s+to\s+believe)\s+to\s+be,\s*"
        r"(?P<risk>likely\s+to\s+spread\s+the\s+infection\s+of\s+any\s+disease\s+dangerous\s+to\s+life),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;\r\n]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    faults = (
        (
            graph.mention(graph.atom(words["unlawful"]), words["unlawful"]),
            graph.atom(words["negligent"]),
        )
        if words.match["unlawful"]
        else (graph.atom(words["intent"]), graph.atom(words["rash"]))
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["act"], words["fact"], words["risk"]),
                graph.group("any", *faults),
                graph.group(
                    "any",
                    *(
                        graph.atom(words["person"], words[k], words["risk"])
                        for k in ("knows", "reason")
                    ),
                ),
            ),
            graph.effect("require", words["penalty"]),
            wording=passage,
        )
    ]


_DIRECT_PENALTY = r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;\r\n]+)\."
_DRUG_OR_PREPARATION = r"drug\s+or\s+medical\s+preparation"


def _explicit_intention_or_likelihood(
    graph: _Graph, words: _Capture, *common: _Passage
) -> Test:
    return graph.group(
        "any", *(graph.atom(words[k], *common) for k in ("intention", "likelihood"))
    )


def _adulterated_article_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    if re.match(r"Whoever\s+adulterates\s+any\s+article\b", passage.text, re.I):
        words = passage.match(
            r"Whoever\s+(?P<act>adulterates\s+any\s+article\s+of\s+food\s+or\s+drink),\s*"
            r"(?P<result>so\s+as\s+to\s+make\s+such\s+article\s+noxious\s+as\s+food\s+or\s+drink),\s*"
            r"(?P<intention>intending\s+to\s+sell\s+such\s+article\s+as\s+food\s+or\s+drink),\s*or\s+"
            r"(?P<likelihood>knowing\s+it\s+to\s+be\s+likely\s+that\s+the\s+same\s+will\s+be\s+sold\s+as\s+food\s+or\s+drink),\s*"
            + _DIRECT_PENALTY
        )
        result = graph.atom(words["result"])
        purpose = _explicit_intention_or_likelihood(graph, words)
    else:
        words = passage.match(
            rf"Whoever\s+(?P<act>adulterates\s+any\s+{_DRUG_OR_PREPARATION})\s+in\s+such\s+a\s+manner\s+as\s+to\s+"
            r"(?P<efficacy>lessen\s+the\s+efficacy),?\s+or\s+(?P<operation>change\s+the\s+operation),?\s+"
            rf"(?P<object>of\s+such\s+{_DRUG_OR_PREPARATION}),?\s+or\s+(?P<harm>to\s+make\s+it\s+noxious),\s*"
            r"(?P<intention>intending\s+that\s+it\s+shall\s+be\s+sold\s+or\s+used\s+for),\s*or\s+"
            r"(?P<likelihood>knowing\s+it\s+to\s+be\s+likely\s+that\s+it\s+will\s+be\s+sold\s+or\s+used\s+for)\s+"
            r"(?P<purpose>any\s+medicinal\s+purpose,\s*as\s+if\s+it\s+had\s+not\s+undergone\s+such\s+adulteration),\s*"
            + _DIRECT_PENALTY
        )
        result = graph.group(
            "any",
            graph.atom(words["efficacy"], words["object"]),
            graph.atom(words["operation"], words["object"]),
            graph.atom(words["harm"]),
        )
        purpose = _explicit_intention_or_likelihood(graph, words, words["purpose"])
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    return [
        graph.rule(
            graph.group("all", graph.atom(words["act"]), result, purpose),
            graph.effect("require", words["penalty"]),
        )
    ]


def _sale_of_noxious_article_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<sell>sells),?\s+or\s+(?P<offer>offers)\s+or\s+(?P<expose>exposes)\s+(?P<sale>for\s+sale),\s*"
        r"(?P<as>as\s+food\s+or\s+drink),\s*(?P<item>any\s+article)\s+which\s+(?P<rendered>has\s+been\s+rendered)\s+or\s+"
        r"(?P<become>has\s+become)\s+(?P<noxious>noxious),?\s+or\s+(?P<unfit>is\s+in\s+a\s+state\s+unfit\s+for\s+food\s+or\s+drink),\s*"
        r"(?P<knowing>knowing)\s+or\s+(?P<reason>having\s+reason\s+to\s+believe)\s+"
        r"(?P<awareness>that\s+the\s+same\s+is\s+noxious\s+as\s+food\s+or\s+drink),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    sale = graph.group(
        "any",
        graph.atom(words["sell"], words["as"], words["item"]),
        *(
            graph.atom(words[k], words["sale"], words["as"], words["item"])
            for k in ("offer", "expose")
        ),
    )
    state = graph.group(
        "any",
        graph.atom(words["rendered"], words["noxious"]),
        graph.atom(words["become"], words["noxious"]),
        graph.atom(words["unfit"]),
    )
    knowledge = graph.group(
        "any",
        *(graph.atom(words[k], words["awareness"]) for k in ("knowing", "reason")),
    )
    return [
        graph.rule(
            graph.group("all", sale, state, knowledge),
            graph.effect("require", words["penalty"]),
        )
    ]


def _misidentified_medical_article_sentence(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<knowledge>knowingly)\s+(?P<sell>sells),?\s+or\s+(?P<offer>offers)\s+or\s+"
        r"(?P<expose>exposes)\s+(?P<sale>for\s+sale),?\s+or\s+(?P<issue>issues\s+from\s+a\s+dispensary\s+for\s+medicinal\s+purposes),\s*"
        rf"(?P<item>any\s+{_DRUG_OR_PREPARATION}),\s*(?P<comparison>as\s+a\s+different\s+{_DRUG_OR_PREPARATION}),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    branches = [
        graph.atom(
            words["knowledge"],
            words[key],
            *((words["sale"],) if key in ("offer", "expose") else ()),
            words["item"],
            words["comparison"],
        )
        for key in ("sell", "offer", "expose", "issue")
    ]
    return [
        graph.rule(
            graph.group("any", *branches), graph.effect("require", words["penalty"])
        )
    ]


def _knowing_dealing_with_adulterated_preparation(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        rf"Whoever,\s*(?P<knowledge>knowing\s+any\s+{_DRUG_OR_PREPARATION}\s+to\s+have\s+been\s+adulterated\s+in\s+such\s+a\s+manner\s+"
        r"as\s+to\s+lessen\s+its\s+efficacy,\s*to\s+change\s+its\s+operation,\s*or\s+to\s+render\s+it\s+noxious),\s*"
        r"(?P<sale>sells\s+the\s+same,\s*or\s+offers\s+or\s+exposes\s+it\s+for\s+sale),\s*or\s+"
        r"(?P<issue>issues\s+it\s+from\s+any\s+dispensary\s+for\s+medicinal\s+purposes\s+as\s+unadulterated),\s*or\s+"
        r"(?P<use>causes\s+it\s+to\s+be\s+used\s+for\s+medicinal\s+purposes\s+by\s+any\s+person)\s+(?P<unaware>not\s+knowing\s+of\s+the\s+adulteration),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    rule = graph.rule(
        graph.group(
            "all",
            graph.atom(words["knowledge"]),
            graph.group(
                "any",
                graph.atom(words["issue"]),
                graph.atom(words["use"], words["unaware"]),
            ),
        ),
        graph.effect("require", words["penalty"]),
    )
    return [
        rule,
        graph.ambiguity(
            words["sale"],
            "The placement of ‘as unadulterated’ leaves open whether it also qualifies selling, offering or exposing for sale.",
        ),
    ]


def _voluntary_environmental_harm_sentence(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<mental>voluntarily)\s+(?:(?P<corrupt>corrupts)\s+or\s+(?P<foul>fouls)\s+"
        r"(?P<water>the\s+water\s+of\s+any\s+public\s+spring\s+or\s+reservoir),?\s+"
        r"(?P<water_result>so\s+as\s+to\s+render\s+it\s+less\s+fit\s+for\s+the\s+purpose\s+for\s+which\s+it\s+is\s+ordinarily\s+used)|"
        r"(?P<air>vitiates\s+the\s+atmosphere\s+in\s+any\s+place)\s+"
        r"(?P<air_result>so\s+as\s+to\s+make\s+it\s+noxious\s+to\s+the\s+health\s+of\s+persons\s+in\s+general\s+"
        r"dwelling\s+or\s+carrying\s+on\s+business\s+in\s+the\s+neighbourhood\s+or\s+passing\s+along\s+a\s+public\s+way)),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    act = (
        graph.group(
            "any", *(graph.atom(words[k], words["water"]) for k in ("corrupt", "foul"))
        )
        if words.match["water"]
        else graph.atom(words["air"])
    )
    result = graph.atom(
        words["water_result"] if words.match["water"] else words["air_result"]
    )
    return [
        graph.rule(
            graph.group("all", graph.atom(words["mental"]), act, result),
            graph.effect("require", words["penalty"]),
        )
    ]


def _quarantine_disobedience_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<breach>knowingly\s+disobeys\s+any\s+rule)\s+(?P<authority>lawfully\s+made\s+and\s+promulgated)\s+"
        r"(?P<quarantine>for\s+putting\s+any\s+vessel\s+into\s+a\s+state\s+of\s+quarantine),\s*or\s+"
        r"(?P<vessels>for\s+regulating\s+the\s+intercourse\s+of\s+vessels\s+in\s+a\s+state\s+of\s+quarantine\s+with\s+the\s+shore\s+or\s+with\s+other\s+vessels),\s*or\s+"
        r"(?P<places>for\s+regulating\s+the\s+intercourse\s+between\s+places\s+where\s+an\s+infectious\s+disease\s+prevails\s+and\s+other\s+places),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    condition = graph.group(
        "all",
        graph.mention(
            graph.atom(words["breach"], words["authority"]), words["authority"]
        ),
        graph.group(
            "any",
            *(graph.atom(words[key]) for key in ("quarantine", "vessels", "places")),
        ),
    )
    return [graph.rule(condition, graph.effect("require", words["penalty"]))]


_NUISANCE_TERM = r"a\s+public\s+nuisance"
_NUISANCE_COMMUNITIES = r"(?P<public>to\s+the\s+public),\s*or\s+(?P<vicinity>to\s+the\s+people\s+in\s+general\s+who\s+dwell\s+or\s+occupy\s+property\s+in\s+the\s+vicinity)"


def _public_nuisance_finding(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"(?P<finding>A\s+person\s+is\s+guilty\s+of\s+a\s+public\s+nuisance),\s*who\s+(?P<act>does\s+any\s+act),\s*or\s+"
        r"(?P<omission>is\s+guilty\s+of\s+an\s+(?P<legal>illegal\s+omission)),\s*"
        r"which\s+(?P<common>causes\s+any\s+common\s+injury,\s*danger\s+or\s+annoyance)\s+"
        + _NUISANCE_COMMUNITIES
        + r",\s*or\s+which\s+(?P<necessary>must\s+necessarily\s+cause\s+injury,\s*obstruction,\s*danger\s+or\s+annoyance\s+"
        r"to\s+persons\s+who\s+may\s+have\s+occasion\s+to\s+use\s+any\s+(?P<right>public\s+right))\.\s*"
        + _EXPLANATION_LABEL
        + r"(?P<note>A\s+common\s+nuisance\s+is\s+not\s+excused\s+on\s+the\s+ground\s+that\s+it\s+causes\s+some\s+convenience\s+or\s+advantage)\."
    )
    effects = graph.group(
        "any",
        *(graph.atom(words["common"], words[k]) for k in ("public", "vicinity")),
        graph.mention(graph.atom(words["necessary"]), words["right"]),
    )
    act = graph.group(
        "any",
        graph.atom(words["act"]),
        graph.mention(graph.atom(words["omission"]), words["legal"]),
    )
    finding = graph.rule(
        graph.group("all", act, effects), graph.effect("state", words["finding"])
    )
    return [
        finding,
        graph.mention(
            graph.effect("state", words["note"]), words["note"], target=finding
        ),
    ]


def _residual_public_nuisance_penalty(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, branches, _ = _list_parts(passage, ("a", "b", "c"))
    words = lead.match(
        rf"Whoever\s+(?P<act>commits\s+(?P<nuisance>{_NUISANCE_TERM}))\s+in\s+any\s+case\s+(?P<except>not)\s+"
        r"(?P<other>otherwise\s+punishable\s+by\s+(?P<code>this\s+Code)),\s*"
        r"(?P<finding>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+and\s+(?P<modal>shall\s+be\s+punished)\s*[—–:]"
    )
    base, aware_penalty, subsequent = _list_wording(branches, join="or")
    aware = aware_penalty.match(
        r"(?P<knows>in\s+the\s+case\s+where\s+the\s+offender\s+knew\s+that\s+the\s+act\s+or\s+omission\s+constituting\s+the\s+public\s+nuisance\s+"
        r"will\s+cause\s+or\s+will\s+probably\s+cause\s+any\s+common\s+injury,\s*danger\s+or\s+annoyance)\s+"
        + _NUISANCE_COMMUNITIES
        + r",\s*(?P<sentence>with\s+.+)"
    )
    repeated = subsequent.match(
        r"(?P<recidivism>on\s+a\s+second\s+or\s+subsequent\s+conviction),\s*(?P<sentence>with\s+.+)"
    )
    if any(
        not is_complete_penalty_effect("shall be punished " + part.text)
        for part in (base, aware["sentence"], repeated["sentence"])
    ):
        raise _Unmatched
    finding = graph.exception(
        graph.rule(
            graph.mention(graph.atom(words["act"]), words["nuisance"]),
            graph.effect("state", words["finding"]),
        ),
        words["except"],
        graph.mention(graph.atom(words["other"]), words["code"]),
    )

    def knowledge() -> Test:
        return graph.group(
            "any",
            *(
                graph.atom(aware["knows"], aware[where])
                for where in ("public", "vicinity")
            ),
        )

    def conviction() -> Test:
        return graph.mention(
            graph.atom(words["finding"]), words["finding"], target=finding
        )

    extended = [
        graph.rule(
            graph.group("all", conviction(), condition),
            graph.effect("require", words["modal"], sentence),
        )
        for condition, sentence in (
            (knowledge(), aware["sentence"]),
            (graph.atom(repeated["recidivism"]), repeated["sentence"]),
        )
    ]
    fine = graph.rule(
        graph.group(
            "all",
            conviction(),
            graph.negate(aware["knows"], knowledge()),
            graph.negate(repeated["recidivism"], graph.atom(repeated["recidivism"])),
        ),
        graph.effect("require", words["modal"], base),
    )
    return [finding, fine, *extended]


def _repeated_public_nuisance_penalty(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        rf"Whoever\s+(?P<repeats>repeats)\s+or\s+(?P<continues>continues)\s+(?P<offence>{_NUISANCE_TERM}),\s*"
        r"(?P<enjoined>having\s+been\s+enjoined\s+by\s+any\s+public\s+servant\s+who\s+has\s+"
        r"(?P<authority>lawful\s+authority\s+to\s+issue\s+such\s+injunction)\s+not\s+to\s+repeat\s+or\s+continue\s+such\s+nuisance),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    conduct = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[k], words["offence"]), words["offence"])
            for k in ("repeats", "continues")
        ),
    )
    injunction = graph.mention(graph.atom(words["enjoined"]), words["authority"])
    return [
        graph.rule(
            graph.group("all", conduct, injunction),
            graph.effect("require", words["penalty"]),
        )
    ]


def _unsafe_paid_passage_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<knowing>knowingly)\s+or\s+(?P<negligent>negligently)\s+(?P<direct>conveys),\s*or\s+"
        r"(?P<indirect>causes\s+to\s+be\s+conveyed),\s*(?P<passage>for\s+hire\s+any\s+person\s+by\s+water\s+in\s+any\s+vessel),\s*"
        r"when\s+(?P<vessel>that\s+vessel\s+is)\s+(?P<condition>in\s+such\s+a\s+state)\s+or\s+(?P<loaded>so\s+loaded)\s+"
        r"(?P<effect>as\s+to\s+endanger\s+the\s+life\s+of\s+that\s+person),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    return [
        graph.rule(
            graph.group(
                "all",
                graph.group(
                    "any", graph.atom(words["knowing"]), graph.atom(words["negligent"])
                ),
                graph.group(
                    "any",
                    *(
                        graph.atom(words[k], words["passage"])
                        for k in ("direct", "indirect")
                    ),
                ),
                graph.group(
                    "any",
                    *(
                        graph.atom(words["vessel"], words[k], words["effect"])
                        for k in ("condition", "loaded")
                    ),
                ),
            ),
            graph.effect("require", words["penalty"]),
        )
    ]


def _public_way_harm_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever,\s*(?P<act>by\s+doing\s+any\s+act),\s*or\s+(?P<omission>by\s+omitting\s+to\s+take\s+order\s+with\s+any\s+property)\s+"
        r"(?P<possession>in\s+(?:his|her|their|that\s+person[’']s)\s+possession)\s+or\s+(?P<charge>under\s+(?:his|her|their|that\s+person[’']s)\s+charge),\s*"
        r"(?P<result>causes\s+danger,\s*obstruction\s+or\s+injury\s+to\s+any\s+person)\s+"
        r"(?P<where>in\s+any\s+public\s+way\s+or\s+public\s+line\s+of\s+navigation),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    means = graph.group(
        "any",
        graph.atom(words["act"]),
        graph.group(
            "all",
            graph.atom(words["omission"]),
            graph.group(
                "any", graph.atom(words["possession"]), graph.atom(words["charge"])
            ),
        ),
    )
    return [
        graph.rule(
            graph.group("all", means, graph.atom(words["result"], words["where"])),
            graph.effect("require", words["penalty"]),
        )
    ]


_REVENUE_STAMP = (
    r"any\s+stamp\s+issued\s+by\s+the\s+Government\s+for\s+the\s+purpose\s+of\s+revenue"
)
_CURRENCY_OR_NOTE = r"currency\s+or\s+bank\s+note"
_POSSESSIVE = r"(?:his|her|their|the\s+person[’']s)"
_PRISON_AND_FINE_LIABILITY = (
    r"(?:(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+and\s+)?"
    r"(?P<punishment>(?P<prison>shall\s+(?:(?P<conviction>on\s+conviction)\s+)?be\s+punished\s+with\s+"
    r"(?P<term>imprisonment\s+for\s+a\s+term\s+[^,.;\r\n]+?)),?\s+and\s+"
    r"(?P<fine>shall\s+also\s+be\s+liable\s+to\s+(?:a\s+)?fine))\."
)


def _prison_and_fine_routes(
    graph: _Graph, words: _Capture, condition: Test
) -> list[Test]:
    if not is_complete_penalty_effect("shall be punished with " + words["term"].text):
        raise _Unmatched
    if words.match["guilt"] and not words.match["conviction"]:
        raise _Unmatched
    sanctions = graph.sanction_group(
        "all_of",
        words["punishment"],
        graph.effect("require", words["prison"]),
        graph.effect("state", words["fine"]),
    )
    if not words.match["guilt"]:
        if words.match["conviction"]:
            condition = graph.group("all", condition, graph.atom(words["conviction"]))
        return [graph.rule(condition, sanctions)]
    found = graph.rule(condition, graph.effect("state", words["guilt"]))
    conviction = graph.mention(
        graph.atom(words["conviction"]), words["conviction"], target=found
    )
    return [found, graph.rule(conviction, sanctions)]


def _instrument_for_counterfeiting(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?:(?P<make>makes(?:,\s*mends)?)\s*(?:,|or)\s*(?P<process>performs\s+any\s+part\s+of\s+the\s+process\s+of\s+making(?:\s+or\s+mending)?)"
        r"(?:,|\s+or)\s+(?P<transfer>buys,\s*sells\s+or\s+disposes\s+of),\s*(?:or\s+)?)?"
        rf"(?:(?P<possess>has\s+in\s+{_POSSESSIVE}\s+possession),?\s+)?"
        r"(?P<object>any\s+(?:die,\s*machinery,\s*)?instrument(?:\s+or\s+material)?)\s+"
        r"(?P<intended>for\s+the\s+purpose\s+of\s+being\s+used),\s*or\s+(?P<knowing>knowing)\s+or\s+"
        r"(?P<reason>having\s+reason\s+to\s+believe)\s+(?P<known_intention>that\s+it\s+is\s+intended\s+to\s+be\s+used),\s*"
        rf"(?P<purpose>for\s+(?:the\s+purpose\s+of\s+counterfeiting\s+(?P<stamp>{_REVENUE_STAMP})|"
        rf"forging\s+or\s+counterfeiting\s+(?P<currency>any\s+{_CURRENCY_OR_NOTE}))),\s*"
        + _PRISON_AND_FINE_LIABILITY
    )
    roles = [
        graph.atom(words[k], words["object"])
        for k in ("make", "process", "transfer", "possess")
        if words.match[k]
    ]
    if not roles:
        raise _Unmatched
    target = "stamp" if words.match["stamp"] else "currency"
    use = graph.mention(graph.atom(words["purpose"]), words[target])
    mental = graph.group(
        "any",
        graph.atom(words["intended"]),
        graph.group(
            "any",
            *(
                graph.atom(words[k], words["known_intention"])
                for k in ("knowing", "reason")
            ),
        ),
    )
    actions = roles[0] if len(roles) == 1 else graph.group("any", *roles)
    return _prison_and_fine_routes(
        graph, words, graph.group("all", actions, mental, use)
    )


def _sale_of_counterfeit_stamp(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<sale>sells),?\s+or\s+(?P<offer>offers\s+for\s+sale),\s*(?P<stamp>any\s+stamp\s+which)\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+(?P<knows>knows)\s+or\s+(?P<reason>has\s+reason\s+to\s+believe)\s+"
        rf"(?P<counterfeit>to\s+be\s+a\s+counterfeit\s+of\s+(?P<reference>{_REVENUE_STAMP})),\s*"
        + _PRISON_AND_FINE_LIABILITY
    )
    actions = graph.group(
        "any", *(graph.atom(words[k], words["stamp"]) for k in ("sale", "offer"))
    )
    fault = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(words[k], words["counterfeit"]), words["reference"]
            )
            for k in ("knows", "reason")
        ),
    )
    return _prison_and_fine_routes(graph, words, graph.group("all", actions, fault))


def _possession_of_counterfeit_article(graph: _Graph, passage: _Passage) -> list[Test]:
    if re.search(r"\bany\s+stamp\s+which\b", passage.text, re.I):
        words = passage.match(
            rf"Whoever\s+(?P<possession>has\s+in\s+{_POSSESSIVE}\s+possession\s+any\s+stamp)\s+"
            rf"(?P<awareness>which\s+{_COMPARATIVE_PRONOUN}\s+knows\s+to\s+be\s+a\s+counterfeit\s+of\s+(?P<reference>{_REVENUE_STAMP})),\s*"
            r"(?P<use>intending\s+to\s+use\s+or\s+dispose\s+of\s+the\s+same\s+as\s+a\s+genuine\s+stamp),\s*or\s+"
            r"(?P<other>in\s+order\s+that\s+it\s+may\s+be\s+used\s+as\s+a\s+genuine\s+stamp),\s*"
            + _PRISON_AND_FINE_LIABILITY
        )
        awareness = graph.mention(graph.atom(words["awareness"]), words["reference"])
        intent = graph.group(
            "any", graph.atom(words["use"]), graph.atom(words["other"])
        )
    else:
        words = passage.match(
            rf"Whoever\s+(?P<possession>has\s+in\s+{_POSSESSIVE}\s+possession\s+any\s+forged\s+or\s+counterfeit\s+(?P<reference>{_CURRENCY_OR_NOTE})),\s*"
            r"(?P<knows>knowing)\s+or\s+(?P<reason>having\s+reason\s+to\s+believe)\s+(?P<awareness>the\s+same\s+to\s+be\s+forged\s+or\s+counterfeit)\s+and\s+"
            r"(?P<intend>intending)\s+(?P<use>to\s+use\s+the\s+same\s+as\s+genuine)\s+or\s+(?P<other>that\s+it\s+may\s+be\s+used\s+as\s+genuine),\s*"
            + _PRISON_AND_FINE_LIABILITY
        )
        awareness = graph.group(
            "any",
            *(graph.atom(words[k], words["awareness"]) for k in ("knows", "reason")),
        )
        intent = graph.group(
            "any", *(graph.atom(words["intend"], words[k]) for k in ("use", "other"))
        )
    possession = graph.mention(graph.atom(words["possession"]), words["reference"])
    return _prison_and_fine_routes(
        graph, words, graph.group("all", possession, awareness, intent)
    )


def _dealing_in_counterfeit_currency(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<gives>delivers\s+or\s+sells\s+to),\s*or\s+(?P<receives>buys\s+or\s+receives\s+from),\s*"
        r"(?P<other>any\s+other\s+person),\s*(?P<trades>or\s+otherwise\s+imports,\s*exports\s+or\s+traffics\s+in)\s+or\s+"
        rf"(?P<uses>uses\s+as\s+genuine),\s*(?P<article>any\s+forged\s+or\s+counterfeit\s+(?P<currency>{_CURRENCY_OR_NOTE})),\s*"
        r"(?P<knows>knowing)\s+or\s+(?P<reason>having\s+reason\s+to\s+believe)\s+(?P<counterfeit>the\s+same\s+to\s+be\s+forged\s+or\s+counterfeit),\s*"
        + _PRISON_AND_FINE_LIABILITY
    )
    dealings = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(words[k], words["other"], words["article"]),
                words["currency"],
            )
            for k in ("gives", "receives")
        ),
        *(
            graph.mention(graph.atom(words[k], words["article"]), words["currency"])
            for k in ("trades", "uses")
        ),
    )
    mental = graph.group(
        "any",
        *(graph.atom(words[k], words["counterfeit"]) for k in ("knows", "reason")),
    )
    return _prison_and_fine_routes(graph, words, graph.group("all", dealings, mental))


_CURRENCY_OPERATION = r"(?P<operation>performs\s+on\s+(?P<item>any\s+(?:coin|currency))\s+any\s+operation)"


def _coin_weight_or_composition(graph: _Graph, passage: _Passage) -> list[Test]:
    operative, explanation = _split_unnumbered_tail(passage, _EXPLANATION_LABEL)
    terms = operative.match(
        r"Whoever\s+(?P<fraud>fraudulently)\s+or\s+(?P<dishonesty>dishonestly)\s+"
        + _CURRENCY_OPERATION
        + r"\s+which\s+(?P<weight>diminishes\s+the\s+weight)\s+or\s+(?P<composition>alters\s+the\s+composition)"
        r"\s+(?P<coin>of\s+that\s+coin)\s+" + _PRISON_AND_FINE_LIABILITY
    )
    example = explanation.match(
        _EXPLANATION_LABEL
        + r"A\s+person\s+who\s+(?P<removal>scoops\s+out\s+part\s+of\s+the\s+coin)\s+and\s+"
        r"(?P<replacement>puts\s+anything\s+else\s+into\s+the\s+cavity),\s*"
        r"(?P<finding>alters\s+the\s+composition\s+of\s+that\s+coin)\."
    )
    weight = graph.atom(terms["weight"], terms["coin"])
    composition = graph.atom(terms["composition"], terms["coin"])
    finding = _prison_and_fine_routes(
        graph,
        terms,
        graph.group(
            "all",
            graph.group(
                "any", graph.atom(terms["fraud"]), graph.atom(terms["dishonesty"])
            ),
            graph.mention(graph.atom(terms["operation"]), terms["item"]),
            graph.group("any", weight, composition),
        ),
    )
    return [
        *finding,
        graph.rule(
            graph.group(
                "all",
                graph.atom(example["removal"]),
                graph.atom(example["replacement"]),
            ),
            graph.mention(
                graph.effect("state", example["finding"]),
                example["finding"],
                target=composition,
            ),
            wording=explanation,
        ),
    ]


def _altering_currency_description(graph: _Graph, passage: _Passage) -> list[Test]:
    terms = passage.match(
        r"Whoever\s+"
        + _CURRENCY_OPERATION
        + r"\s+which\s+(?P<appearance>alters\s+the\s+appearance\s+of\s+that\s+currency),\s*"
        r"(?P<intention>with\s+the\s+intention\s+that\s+that\s+currency\s+will\s+pass\s+as\s+currency\s+of\s+a\s+different\s+description),\s*"
        + _PRISON_AND_FINE_LIABILITY
    )
    return _prison_and_fine_routes(
        graph,
        terms,
        graph.group(
            "all",
            graph.mention(
                graph.atom(terms["operation"], terms["appearance"]), terms["item"]
            ),
            graph.atom(terms["intention"]),
        ),
    )


_ALTERED_CURRENCY_AWARENESS = rf"{_COMPARATIVE_PRONOUN}\s+(?P<knows>knows)\s+or\s+(?P<reason>has\s+reason\s+to\s+believe)"


def _awareness_of_prior_currency_offence(graph: _Graph, terms: _Capture) -> Test:
    return graph.group(
        "any",
        *(
            graph.mention(graph.atom(terms[key], terms["prior"]), terms["citation"])
            for key in ("knows", "reason")
        ),
    )


def _passing_altered_currency(graph: _Graph, passage: _Passage) -> list[Test]:
    claims = (
        r"(?P<{route}_genuine>as\s+genuine),?\s+or\s+"
        r"(?P<{route}_other>as\s+(?:a\s+)?currency\s+of\s+a\s+different\s+description\s+from\s+what\s+it\s+is)"
    )
    delivery = claims.format(route="delivery")
    inducement = claims.format(route="inducement")
    terms = passage.match(
        r"Whoever\s+(?P<delivery>delivers\s+to\s+any\s+other\s+person)\s+"
        rf"{delivery},\s*or\s+"
        r"(?P<inducement>attempts\s+to\s+induce\s+any\s+person\s+to\s+receive)\s+"
        rf"{inducement},\s*(?P<currency>any\s+currency)\s+"
        rf"in\s+respect\s+of\s+which\s+{_ALTERED_CURRENCY_AWARENESS}\s+"
        r"(?P<prior>that\s+any\s+operation\s+mentioned\s+in\s+"
        rf"(?P<citation>section\s+{_PROVISION_CITATION}\s+or\s+{_PROVISION_CITATION})\s+has\s+been\s+performed),\s*"
        + _PRISON_AND_FINE_LIABILITY
    )
    conduct = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(terms[key], terms[f"{key}_{claim}"], terms["currency"]),
                terms["currency"],
            )
            for key in ("delivery", "inducement")
            for claim in ("genuine", "other")
        ),
    )
    return _prison_and_fine_routes(
        graph,
        terms,
        graph.group("all", conduct, _awareness_of_prior_currency_offence(graph, terms)),
    )


def _possessing_altered_currency(graph: _Graph, passage: _Passage) -> list[Test]:
    terms = passage.match(
        rf"Whoever\s+(?P<possession>has\s+in\s+{_POSSESSIVE}\s+possession\s+(?P<item>any\s+currency))\s+"
        rf"with\s+respect\s+to\s+which\s+{_ALTERED_CURRENCY_AWARENESS}\s+"
        r"(?P<prior>that\s+any\s+offence\s+defined\s+in\s+"
        rf"(?P<citation>section\s+{_PROVISION_CITATION}\s+or\s+{_PROVISION_CITATION})\s+has\s+been\s+committed)\s+and\s+"
        r"(?P<intend>intending)\s+(?P<use>to\s+use\s+such\s+currency\s+as\s+genuine)\s+or\s+"
        r"(?P<other>that\s+it\s+may\s+be\s+used\s+as\s+genuine)\s+"
        + _PRISON_AND_FINE_LIABILITY
    )
    return _prison_and_fine_routes(
        graph,
        terms,
        graph.group(
            "all",
            graph.mention(graph.atom(terms["possession"]), terms["item"]),
            _awareness_of_prior_currency_offence(graph, terms),
            graph.group(
                "any",
                *(graph.atom(terms["intend"], terms[key]) for key in ("use", "other")),
            ),
        ),
    )


_STAMP_FRAUD_OPENING = r"Whoever,\s*(?P<fraud>fraudulently)\s+or\s+(?P<loss>with\s+intent\s+to\s+cause\s+loss\s+to\s+the\s+Government),\s*"
_REVENUE_STAMP_SUBJECT = (
    r"a\s+stamp\s+issued\s+by\s+the\s+Government\s+for\s+the\s+purpose\s+of\s+revenue"
)


def _stamp_fraud_fault(graph: _Graph, words: _Capture) -> Test:
    return graph.group(
        "any",
        graph.mention(graph.atom(words["fraud"]), words["fraud"]),
        graph.atom(words["loss"]),
    )


def _reuse_of_revenue_stamp(graph: _Graph, passage: _Passage) -> list[Test]:
    if re.search(r"\buses\s+for\s+any\s+purpose\b", passage.text, re.I):
        words = passage.match(
            _STAMP_FRAUD_OPENING
            + rf"(?P<conduct>uses\s+for\s+any\s+purpose\s+(?P<stamp>{_REVENUE_STAMP_SUBJECT})),\s*"
            + rf"(?P<knows>which\s+{_COMPARATIVE_PRONOUN}\s+knows\s+to\s+have\s+been\s+before\s+used),\s*"
            + _DIRECT_PENALTY
        )
        conduct = graph.mention(graph.atom(words["conduct"]), words["stamp"])
        detail = graph.atom(words["knows"])
    else:
        words = passage.match(
            _STAMP_FRAUD_OPENING
            + rf"(?P<erasure>removes\s+or\s+effaces\s+from\s+any\s+substance\s+bearing\s+(?P<stamp>{_REVENUE_STAMP})),\s*"
            + r"(?P<writing>any\s+writing\s+or\s+document\s+for\s+which\s+such\s+stamp\s+has\s+been\s+used),\s*or\s+"
            + r"(?P<removes>removes\s+from\s+any\s+writing\s+or\s+document\s+a\s+stamp\s+which\s+has\s+been\s+used\s+for\s+such\s+writing\s+or\s+document),\s*"
            + r"(?P<purpose>in\s+order\s+that\s+such\s+stamp\s+may\s+be\s+used\s+for\s+a\s+different\s+writing\s+or\s+document),\s*"
            + _DIRECT_PENALTY
        )
        conduct = graph.group(
            "any",
            graph.mention(
                graph.atom(words["erasure"], words["writing"]), words["stamp"]
            ),
            graph.atom(words["removes"]),
        )
        detail = graph.atom(words["purpose"])
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    return [
        graph.rule(
            graph.group("all", _stamp_fraud_fault(graph, words), conduct, detail),
            graph.effect("require", words["penalty"]),
        )
    ]


def _erasure_of_revenue_stamp_mark(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        _STAMP_FRAUD_OPENING
        + rf"(?P<erase>erases\s+or\s+removes\s+from\s+(?P<stamp>{_REVENUE_STAMP_SUBJECT})),\s*"
        + r"(?P<marker>any\s+mark\s+put\s+or\s+impressed\s+upon\s+such\s+stamp\s+for\s+the\s+purpose\s+of\s+denoting\s+that\s+the\s+stamp\s+has\s+been\s+used),\s*or\s+"
        + rf"(?P<possession>knowingly\s+has\s+in\s+{_POSSESSIVE}\s+possession),\s*(?P<sale>or\s+sells\s+or\s+disposes\s+of,)\s*"
        + r"(?P<article>any\s+such\s+stamp\s+from\s+which\s+such\s+mark\s+has\s+been\s+erased\s+or\s+removed),\s*or\s+"
        + rf"(?P<known_sale>sells\s+or\s+disposes\s+of\s+any\s+such\s+stamp\s+which\s+{_COMPARATIVE_PRONOUN}\s+knows\s+to\s+have\s+been\s+used),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    conduct = graph.group(
        "any",
        graph.mention(graph.atom(words["erase"], words["marker"]), words["stamp"]),
        graph.atom(words["possession"], words["article"]),
        graph.atom(words["known_sale"]),
    )
    rule = graph.rule(
        graph.group("all", _stamp_fraud_fault(graph, words), conduct),
        graph.effect("require", words["penalty"]),
    )
    issue = graph.ambiguity(
        words["sale"],
        "The selection leaves open whether ‘knowingly’ also qualifies selling or disposing of a stamp with the mark removed.",
    )
    return [rule, issue]


_PRISON_AND_FINE_OR_CANING = (
    r"shall\s+(?:(?P<sentence_conviction>on\s+conviction)\s+)?be\s+punished\s+with\s+(?P<combination>(?P<prison>(?:(?P<life>imprisonment\s+for\s+life),?\s+or\s+)?"
    r"(?P<term>imprisonment\s+for\s+a\s+term\s+[^,.;\r\n]+?)),?\s+and\s+"
    r"(?P<additional>shall\s+also\s+be\s+liable\s+to\s+(?P<fine>fine)\s+or\s+to\s+(?P<caning>caning)))"
)
_EXTORTED_OUTCOME = (
    r"(?:any\s+property\s+or\s+valuable\s+security|any\s+confession\s+or\s+any\s+information\s+which\s+may\s+lead\s+to\s+"
    r"the\s+detection\s+of\s+an\s+offence\s+or\s+misconduct)"
)
_COMPELLED_RESTORATION = (
    r"to\s+restore,?\s+or\s+to\s+cause\s+the\s+restoration\s+of\s+any\s+property\s+or\s+valuable\s+security,\s*or\s+to\s+satisfy\s+any\s+claim\s+or\s+demand,\s*"
    r"or\s+to\s+give\s+information\s+which\s+may\s+lead\s+to\s+the\s+restoration\s+of\s+any\s+property\s+or\s+valuable\s+security"
)


def _prison_and_fine_or_caning(graph: _Graph, words: _Capture) -> tuple[Test, Test]:
    if not is_complete_penalty_effect(
        "shall be punished with " + words["term"].text, that_term=True
    ):
        raise _Unmatched
    prison = graph.effect("require", words["term"])
    if words.match["life"]:
        prison = graph.sanction_group(
            "one_of", words["prison"], graph.effect("require", words["life"]), prison
        )
    additional = graph.sanction_group(
        "one_of",
        words["additional"],
        graph.effect("state", words["fine"]),
        graph.effect("state", words["caning"]),
    )
    return prison, additional


def _hurt_for_extortion_or_compulsion(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<hurt>voluntarily\s+causes\s+(?:grievous\s+)?hurt)\s+"
        r"(?P<extorts>for\s+the\s+purpose\s+of\s+extorting\s+from\s+the\s+sufferer,\s*or\s+from\s+any\s+person\s+interested\s+in\s+the\s+sufferer,\s*"
        rf"{_EXTORTED_OUTCOME}),\s*or\s+"
        r"(?P<compels>(?:for\s+the\s+purpose\s+)?of\s+constraining\s+the\s+sufferer,\s*or\s+any\s+person\s+interested\s+in\s+(?:the|such)\s+sufferer,\s*"
        r"(?:to\s+do\s+anything\s+which\s+is\s+illegal\s+or\s+which\s+may\s+facilitate\s+the\s+commission\s+of\s+an\s+offence|"
        rf"{_COMPELLED_RESTORATION})),\s*" + _PRISON_AND_FINE_OR_CANING + r"\."
    )
    act = graph.mention(graph.atom(words["hurt"]), words["hurt"])
    facts = graph.group(
        "all",
        act,
        graph.group("any", graph.atom(words["extorts"]), graph.atom(words["compels"])),
    )
    sanctions = graph.sanction_group(
        "all_of", words["combination"], *_prison_and_fine_or_caning(graph, words)
    )
    return [graph.rule(facts, sanctions)]


def _confinement_for_extortion_or_compulsion(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<confinement>wrongfully\s+confines\s+any\s+person)\s+"
        rf"(?P<extorts>for\s+the\s+purpose\s+of\s+extorting\s+from\s+the\s+person\s+confined,\s*or\s+from\s+any\s+person\s+interested\s+in\s+the\s+person\s+confined,\s*{_EXTORTED_OUTCOME}),\s*or\s+"
        r"(?P<compels>(?:for\s+the\s+purpose\s+)?of\s+constraining\s+the\s+person\s+confined,\s*or\s+any\s+person\s+interested\s+in\s+(?:such\s+person|the\s+person\s+confined),\s*"
        r"(?:to\s+do\s+anything\s+illegal\s+or\s+to\s+give\s+any\s+information\s+which\s+may\s+facilitate\s+the\s+commission\s+of\s+an\s+offence|"
        rf"{_COMPELLED_RESTORATION})),\s*" + _PRISON_AND_FINE_LIABILITY
    )
    condition = graph.group(
        "all",
        graph.mention(graph.atom(words["confinement"]), words["confinement"]),
        graph.group("any", graph.atom(words["extorts"]), graph.atom(words["compels"])),
    )
    return _prison_and_fine_routes(graph, words, condition)


def _hurt_following_administered_substance(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<administers>administers\s+to),\s*or\s+(?P<taken>causes\s+to\s+be\s+taken\s+by),\s*(?P<actor>any\s+person)\s+"
        r"(?P<substance>any\s+poison\s+or\s+any\s+stupefying\s+or\s+intoxicating\s+substance,\s*or\s+any\s+substance\s+which\s+is\s+harmful\s+to\s+the\s+human\s+body\s+[^.;\r\n]+?),\s*"
        r"(?P<harm>with\s+intent\s+to\s+cause\s+hurt\s+to\s+such\s+person),\s*or\s+"
        r"(?P<offence>with\s+intent\s+to\s+commit\s+or\s+to\s+facilitate\s+the\s+commission\s+of\s+an\s+offence),\s*or\s+"
        rf"(?P<knowledge>knowing\s+it\s+to\s+be\s+likely\s+that\s+{_COMPARATIVE_PRONOUN}\s+will\s+thereby\s+cause\s+hurt),\s*"
        + _PRISON_AND_FINE_OR_CANING
        + r"\."
    )
    facts = graph.group(
        "all",
        graph.group(
            "any",
            *(
                graph.atom(words[name], words["actor"], words["substance"])
                for name in ("administers", "taken")
            ),
        ),
        graph.group(
            "any",
            *(graph.atom(words[name]) for name in ("harm", "offence", "knowledge")),
        ),
    )
    return [
        graph.rule(
            facts,
            graph.sanction_group(
                "all_of",
                words["combination"],
                *_prison_and_fine_or_caning(graph, words),
            ),
        )
    ]


def _hurt_related_to_public_duty(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<hurt>voluntarily\s+causes\s+(?:grievous\s+)?hurt\s+to\s+any\s+person\s+being\s+a\s+public\s+servant)\s+"
        rf"(?P<in>in\s+the\s+discharge\s+of\s+{_POSSESSIVE}\s+duty\s+as\s+such\s+public\s+servant),\s*or\s+"
        rf"(?P<prevent>with\s+intent\s+to\s+prevent\s+or\s+deter\s+that\s+person\s+or\s+any\s+other\s+public\s+servant\s+from\s+discharging\s+{_POSSESSIVE}\s+duty\s+as\s+such\s+public\s+servant),\s*or\s+"
        rf"(?P<after>in\s+consequence\s+of\s+anything\s+done\s+or\s+attempted\s+to\s+be\s+done\s+by\s+that\s+person\s+in\s+the\s+lawful\s+discharge\s+of\s+{_POSSESSIVE}\s+duty\s+as\s+such\s+public\s+servant),\s*"
        + _PRISON_AND_FINE_OR_CANING
        + r"(?:,\s*(?P<except>provided\s+that)\s+(?P<exceptional>in\s+exceptional\s+circumstances)\s+(?P<not>imprisonment\s+need\s+not\s+be\s+imposed))?\."
    )

    def facts() -> Test:
        return graph.group(
            "all",
            graph.mention(graph.atom(words["hurt"]), words["hurt"]),
            graph.group(
                "any", *(graph.atom(words[name]) for name in ("in", "prevent", "after"))
            ),
        )

    prison, additional = _prison_and_fine_or_caning(graph, words)
    if not words.match["except"]:
        return [
            graph.rule(
                facts(),
                graph.sanction_group(
                    "all_of", words["combination"], prison, additional
                ),
            )
        ]
    required = graph.exception(
        graph.rule(facts(), prison), words["except"], graph.atom(words["exceptional"])
    )
    discretion = graph.rule(
        graph.group("all", facts(), graph.atom(words["exceptional"])),
        graph.effect("permit", words["not"]),
    )
    return [required, discretion, graph.rule(facts(), additional)]


def _hurt_on_provocation(graph: _Graph, passage: _Passage) -> list[Test]:
    marker = _EXPLANATION_SUFFIX.search(passage.text)
    operative = passage.slice(0, marker.start()) if marker else passage
    words = operative.match(
        r"Whoever\s+(?P<hurt>voluntarily\s+causes\s+(?P<extent>(?:grievous\s+)?hurt))\s+on\s+(?P<provocation>grave\s+and\s+sudden\s+provocation),\s*"
        rf"(?P<if>if\s+(?P<victim>{_COMPARATIVE_PRONOUN}\s+neither\s+intends\s+nor\s+knows\s+(?:himself|herself|themselves)\s+to\s+be\s+likely\s+to\s+"
        r"cause\s+(?P=extent)\s+to\s+any\s+person\s+other\s+than\s+the\s+person\s+who\s+gave\s+the\s+provocation))"
        rf"(?:\s+and\s+(?P<if2>if\s+(?P<intended>the\s+hurt\s+which\s+{_COMPARATIVE_PRONOUN}\s+intends\s+to\s+cause\s+or\s+knows\s+(?:himself|herself|themselves)\s+"
        r"to\s+be\s+likely\s+to\s+cause\s+is\s+not\s+grievous)),\s*but\s+"
        rf"(?P<actual>the\s+hurt\s+which\s+{_COMPARATIVE_PRONOUN}\s+actually\s+causes\s+is\s+grievous))?,\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text) or (
        words.match["if2"] and words["extent"].text.casefold() != "hurt"
    ):
        raise _Unmatched
    conditions = [
        graph.mention(graph.atom(words["hurt"]), words["hurt"]),
        graph.mention(graph.atom(words["provocation"]), words["provocation"]),
        graph.atom(words["victim"]),
    ]
    if words.match["if2"]:
        conditions.extend((graph.atom(words["intended"]), graph.atom(words["actual"])))
    condition = graph.group("all", *conditions)
    if words.match["if2"]:
        condition = condition[0], (*condition[1], graph.evidence(words["if2"]))
    rule = graph.rule(
        condition, graph.effect("require", words["penalty"]), cue=words["if"]
    )
    if marker is None:
        return [rule]
    notes = passage.slice(marker.start()).match(
        _EXPLANATION_LABEL
        + rf"(?P<statement>(?P<others>Sections\s+{_SECTION_NUMBER},\s*{_SECTION_NUMBER})\s+and\s+{_SECTION_NUMBER}\s+are\s+"
        + rf"(?P<modifier>subject\s+to\s+(?P<cite>the\s+same\s+provisos\s+as\s+exception\s+[1-9]\d?\s+of\s+section\s+{_SECTION_NUMBER})))\."
    )
    adjusted = graph.subject_to(rule, notes["modifier"], notes["cite"])
    propagation = graph.mention(
        graph.effect("state", notes["statement"]), notes["others"]
    )
    graph.mention(propagation, notes["statement"], target=adjusted)
    return [adjusted, propagation]


def _endangerment_with_likely_death(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<act>does\s+any\s+act),?\s*that\s+(?P<danger>endangers\s+human\s+life\s+or\s+the\s+personal\s+safety\s+of\s+others),\s*"
        r"(?P<knows>knowing)\s+or\s+(?P<believes>believing)\s+(?P<death>that\s+such\s+act\s+is\s+likely\s+to\s+cause\s+death),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["act"], words["danger"]),
                graph.group(
                    "any",
                    *(
                        graph.atom(words[k], words["death"])
                        for k in ("knows", "believes")
                    ),
                ),
            ),
            graph.effect("require", words["penalty"]),
        )
    ]


def _grievous_hurt_categories(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, branches, _ = _list_parts(
        passage, ("a", "aa", *tuple("bcdefghi")), marker=_LETTER_WITH_INSERTIONS
    )
    words = lead.match(
        r'(?P<scope>The\s+following\s+kinds\s+of\s+hurt\s+only\s+are\s+designated\s+as\s+(?P<term>[“"]grievous[”"])):'
    )
    *categories, extended, last = _list_wording(branches)
    prolonged = extended.match(
        r"any\s+hurt\s+(?P<danger>which\s+endangers\s+life),\s*or\s+(?P<causes>which\s+causes\s+the\s+sufferer\s+to\s+be),\s*"
        r"(?P<time>during\s+the\s+space\s+of\s+[1-9]\d*\s+days),\s*(?P<pain>in\s+severe\s+bodily\s+pain),\s*or\s+"
        rf"(?P<pursuits>unable\s+to\s+follow\s+{_POSSESSIVE}\s+ordinary\s+pursuits)"
    )
    last.match(
        r"penetration\s+of\s+the\s+vagina\s+or\s+anus,\s*as\s+the\s+case\s+may\s+be,\s*of\s+a\s+person\s+without\s+that\s+person[’']s\s+"
        r"consent,\s*which\s+causes\s+severe\s+bodily\s+pain"
    )
    extended_hurt = graph.group(
        "any",
        graph.atom(prolonged["danger"]),
        *(
            graph.atom(prolonged["causes"], prolonged["time"], prolonged[name])
            for name in ("pain", "pursuits")
        ),
    )
    return [
        graph.rule(
            graph.group(
                "any",
                *(graph.atom(one) for one in categories),
                extended_hurt,
                graph.atom(last),
            ),
            graph.definition(
                words["scope"], words["term"], *categories, extended, last
            ),
        )
    ]


def _intended_or_known_hurt(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<act>does\s+any\s+act)\s+(?P<intends>with\s+the\s+intention\s+of\s+thereby\s+causing\s+hurt\s+to\s+any\s+person),\s*or\s+"
        rf"(?P<knows>with\s+the\s+knowledge\s+that\s+{_COMPARATIVE_PRONOUN}\s+is\s+likely\s+thereby\s+to\s+cause\s+hurt\s+to\s+any\s+person),\s*and\s+"
        r"(?P<result>does\s+thereby\s+cause\s+hurt\s+to\s+any\s+person),\s*(?P<finding>is\s+said\s+[“\"]voluntarily\s+to\s+cause\s+hurt[”\"])\."
    )
    fault = graph.group("any", graph.atom(words["intends"]), graph.atom(words["knows"]))
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["act"]),
                fault,
                graph.mention(graph.atom(words["result"]), words["result"]),
            ),
            graph.effect("state", words["finding"]),
        )
    ]


def _voluntarily_caused_grievous_hurt(graph: _Graph, passage: _Passage) -> list[Test]:
    main, explanation = _split_unnumbered_tail(passage, r"Explanation\.[^\S\r\n]*[—–]")
    words = main.match(
        r"Whoever\s+(?P<act>voluntarily\s+causes\s+hurt),\s*(?P<if1>if\s+(?P<fault>the\s+hurt\s+which\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+intends\s+to\s+cause\s+or\s+knows\s+(?:himself|herself|themselves)\s+to\s+be\s+likely\s+to\s+cause\s+is\s+grievous\s+hurt)),\s*"
        rf"and\s+(?P<if2>if\s+(?P<result>the\s+hurt\s+which\s+{_COMPARATIVE_PRONOUN}\s+causes\s+is\s+grievous\s+hurt)),\s*"
        r"(?P<finding>is\s+said\s+[“\"]voluntarily\s+to\s+cause\s+grievous\s+hurt[”\"])\."
    )
    requires = graph.group(
        "all",
        graph.mention(graph.atom(words["act"]), words["act"]),
        graph.atom(words["fault"]),
        graph.mention(graph.atom(words["result"]), words["result"]),
    )
    condition = requires[0], (*requires[1], graph.evidence(words["if2"]))
    classification = graph.rule(
        condition, graph.effect("state", words["finding"]), cue=words["if1"]
    )
    note = explanation.match(
        _EXPLANATION_LABEL
        + r"(?P<negative>A\s+person\s+is\s+not\s+said\s+voluntarily\s+to\s+cause\s+grievous\s+hurt)\s+(?P<except>except\s+when)\s+"
        + rf"{_COMPARATIVE_PRONOUN}\s+both\s+(?P<actual>causes\s+grievous\s+hurt)\s+and\s+(?P<mental>intends\s+or\s+knows\s+(?:himself|herself|themselves)\s+"
        + r"to\s+be\s+likely\s+to\s+cause\s+grievous\s+hurt)\.\s*But\s+"
        + rf"(?P<other>{_COMPARATIVE_PRONOUN}\s+is\s+said\s+voluntarily\s+to\s+cause\s+grievous\s+hurt)\s+(?P<if>if),\s*"
        + r"(?P<planned>intending\s+or\s+knowing\s+(?:himself|herself|themselves)\s+to\s+be\s+likely\s+to\s+cause\s+grievous\s+hurt\s+of\s+one\s+kind),\s*"
        + rf"(?P<harm>{_COMPARATIVE_PRONOUN}\s+actually\s+causes\s+grievous\s+hurt\s+of\s+another\s+kind)\."
    )
    limitation = graph.exception(
        graph.mention(
            graph.effect("state", note["negative"]),
            note["negative"],
            target=classification,
        ),
        note["except"],
        graph.group("all", graph.atom(note["actual"]), graph.atom(note["mental"])),
    )
    variation = graph.rule(
        graph.group("all", graph.atom(note["planned"]), graph.atom(note["harm"])),
        graph.mention(
            graph.effect("state", note["other"]), note["other"], target=classification
        ),
        cue=note["if"],
    )
    return [classification, limitation, variation]


def _unintended_grievous_hurt_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<hurt>voluntarily\s+causes\s+hurt),\s*(?P<if>if)\s+"
        rf"(?P<intended>the\s+hurt\s+which\s+{_COMPARATIVE_PRONOUN}\s+intends\s+to\s+cause\s+or\s+knows\s+(?:himself|herself|themselves)\s+"
        r"to\s+be\s+likely\s+to\s+cause\s+is\s+not\s+grievous),\s*but\s+"
        rf"(?P<actual>the\s+hurt\s+which\s+{_COMPARATIVE_PRONOUN}\s+actually\s+causes\s+is\s+grievous),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(words["hurt"]), words["hurt"]),
                graph.atom(words["intended"]),
                graph.mention(graph.atom(words["actual"]), words["actual"]),
            ),
            graph.effect("require", words["penalty"]),
            cue=words["if"],
        )
    ]


def _force_classification(graph: _Graph, passage: _Passage) -> list[Test]:
    intro, branches, _ = _list_parts(passage, ("a", "b", "c"))
    words = intro.match(
        r"(?P<finding>A\s+person\s+is\s+said\s+to\s+use\s+force\s+to\s+another)\s+"
        rf"(?P<direct>if\s+{_COMPARATIVE_PRONOUN}\s+causes\s+motion,\s*change\s+of\s+motion,\s*or\s+cessation\s+of\s+motion\s+to\s+that\s+other),\s*or\s+"
        rf"(?P<indirect>if\s+{_COMPARATIVE_PRONOUN}\s+causes\s+to\s+any\s+substance\s+such\s+motion,\s*or\s+change\s+of\s+motion,\s*or\s+cessation\s+of\s+motion\s+"
        r"as\s+brings\s+that\s+substance\s+into\s+contact)\s+"
        r"(?P<body>with\s+any\s+part\s+of\s+that\s+other[’']s\s+body),\s*or\s+(?P<wearing>with\s+anything\s+which\s+that\s+other\s+is\s+wearing\s+or\s+carrying),\s*or\s+"
        r"(?P<feeling>with\s+anything\s+so\s+situated\s+that\s+such\s+contact\s+affects\s+that\s+other[’']s\s+sense\s+of\s+feeling):\s*"
        r"(?P<cue>Provided\s+that)\s+the\s+person\s+causing\s+the\s+motion,\s*or\s+change\s+of\s+motion,\s*or\s+cessation\s+of\s+motion,\s*"
        r"causes\s+that\s+motion,\s*change\s+of\s+motion,\s*or\s+cessation\s+of\s+motion\s+in\s+one\s+of\s+the\s+following\s+3\s+ways:"
    )
    power, placement, animal = _list_wording(branches)
    power.match(rf"by\s+{_POSSESSIVE}\s+own\s+bodily\s+power")
    placement.match(
        rf"by\s+disposing\s+any\s+substance\s+in\s+such\s+a\s+manner\s+that\s+the\s+motion,\s*or\s+change\s+or\s+cessation\s+of\s+motion,\s*"
        rf"takes\s+place\s+without\s+any\s+further\s+act\s+on\s+{_POSSESSIVE}\s+part,\s*or\s+on\s+the\s+part\s+of\s+any\s+other\s+person"
    )
    animal.match(
        r"by\s+inducing\s+any\s+animal\s+to\s+move,\s*to\s+change\s+its\s+motion,\s*or\s+to\s+cease\s+to\s+move"
    )
    effects = graph.group(
        "any",
        graph.atom(words["direct"]),
        graph.group(
            "all",
            graph.atom(words["indirect"]),
            graph.group(
                "any", *(graph.atom(words[k]) for k in ("body", "wearing", "feeling"))
            ),
        ),
    )
    means = graph.group(
        "any", graph.atom(power), graph.atom(placement), graph.atom(animal)
    )
    return [
        graph.rule(
            graph.group("all", effects, means),
            graph.effect("state", words["finding"]),
            cue=words["cue"],
        )
    ]


def _criminal_force_classification(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<use>intentionally\s+uses\s+(?P<force>force\s+to\s+any\s+person)),\s*"
        r"(?P<without>without)\s+(?P<consent>that\s+person[’']s\s+consent),\s*"
        r"(?P<crime>in\s+order\s+to\s+cause\s+the\s+committing\s+of\s+any\s+offence),\s*or\s+"
        r"(?P<intention>intending\s+by\s+the\s+use\s+of\s+such\s+force\s+illegally\s+to\s+cause),\s*or\s+"
        rf"(?P<likelihood>knowing\s+it\s+to\s+be\s+likely\s+that\s+by\s+the\s+use\s+of\s+such\s+force\s+{_COMPARATIVE_PRONOUN}\s+will\s+illegally\s+cause)\s+"
        r"(?P<impact>injury,\s*fear\s+or\s+annoyance\s+to\s+the\s+person\s+to\s+whom\s+the\s+force\s+is\s+used),\s*"
        r"(?P<finding>is\s+said\s+to\s+use\s+criminal\s+force\s+to\s+that\s+other)\."
    )
    condition = graph.group(
        "all",
        graph.mention(graph.atom(words["use"]), words["force"]),
        graph.group(
            "any",
            graph.atom(words["crime"]),
            _explicit_intention_or_likelihood(graph, words, words["impact"]),
        ),
    )
    rule = graph.rule(condition, graph.effect("state", words["finding"]))
    return [graph.exception(rule, words["without"], graph.atom(words["consent"]))]


def _assault_classification(graph: _Graph, passage: _Passage) -> list[Test]:
    operative, explanation = _split_unnumbered_tail(
        passage, r"Explanation\.[^\S\r\n]*[—–]"
    )
    words = operative.match(
        r"Whoever\s+makes\s+(?P<gesture>any\s+gesture)\s+or\s+(?P<preparation>any\s+preparation),\s*"
        r"(?P<intention>intending)\s+or\s+(?P<likelihood>knowing\s+it\s+to\s+be\s+likely)\s+"
        rf"(?P<apprehension>that\s+such\s+gesture\s+or\s+preparation\s+will\s+cause\s+any\s+person\s+present\s+to\s+apprehend\s+that\s+{_COMPARATIVE_PRONOUN}\s+"
        r"who\s+makes\s+that\s+gesture\s+or\s+preparation\s+is\s+about\s+to\s+use\s+(?P<force>criminal\s+force)\s+to\s+that\s+person),\s*"
        r"(?P<finding>is\s+said\s+to\s+commit\s+an\s+assault)\."
    )
    note = explanation.match(
        _EXPLANATION_LABEL
        + r"(?P<words>Mere\s+words\s+do\s+not\s+amount\s+to\s+an\s+assault)\.\s*But\s+"
        + rf"(?P<context>the\s+words\s+which\s+a\s+person\s+uses\s+may\s+give\s+to\s+{_POSSESSIVE}\s+gestures\s+or\s+preparations\s+such\s+a\s+meaning\s+"
        + r"as\s+may\s+make\s+those\s+gestures\s+or\s+preparations\s+amount\s+to\s+an\s+assault)\."
    )
    mental = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[k], words["apprehension"]), words["force"])
            for k in ("intention", "likelihood")
        ),
    )
    finding = graph.rule(
        graph.group(
            "all",
            graph.group(
                "any", graph.atom(words["gesture"]), graph.atom(words["preparation"])
            ),
            mental,
        ),
        graph.effect("state", words["finding"]),
    )
    return [
        finding,
        *(
            graph.mention(graph.effect("state", note[k]), note[k], target=finding)
            for k in ("words", "context")
        ),
    ]


_ASSAULT_OR_FORCE = r"Whoever\s+(?P<assault>assaults)\s+or\s+(?P<force>uses\s+criminal\s+force)\s+(?P<recipient>(?:to|on)\s+any\s+person)"


def _assault_or_force(graph: _Graph, words: _Capture) -> Test:
    return graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[k], words["recipient"]), words[k])
            for k in ("assault", "force")
        ),
    )


def _assault_connected_to_public_duty(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        _ASSAULT_OR_FORCE
        + r"\s+(?P<servant>being\s+a\s+public\s+servant)\s+"
        + rf"(?P<execution>in\s+the\s+execution\s+of\s+{_POSSESSIVE}\s+duty\s+as\s+such\s+public\s+servant),\s*or\s+"
        + rf"(?P<prevents>with\s+intent\s+to\s+prevent\s+or\s+deter\s+that\s+person\s+from\s+discharging\s+{_POSSESSIVE}\s+duty\s+as\s+such\s+public\s+servant),\s*or\s+"
        + rf"(?P<consequence>in\s+consequence\s+of\s+anything\s+done\s+or\s+attempted\s+to\s+be\s+done\s+by\s+such\s+person\s+in\s+the\s+lawful\s+discharge\s+of\s+{_POSSESSIVE}\s+duty\s+as\s+such\s+public\s+servant),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    condition = graph.group(
        "all",
        _assault_or_force(graph, words),
        graph.mention(graph.atom(words["servant"]), words["servant"]),
        graph.group(
            "any",
            *(graph.atom(words[k]) for k in ("execution", "prevents", "consequence")),
        ),
    )
    return [graph.rule(condition, graph.effect("require", words["penalty"]))]


def _assault_during_other_offence(graph: _Graph, passage: _Passage) -> list[Test]:
    if re.search(r"\bin\s+committing\b", passage.text, re.I):
        words = passage.match(
            _ASSAULT_OR_FORCE
            + r",\s*in\s+(?P<commission>committing)\s+or\s+(?P<attempt>attempting\s+to\s+commit)\s+"
            + r"(?P<theft>theft\s+of\s+any\s+property\s+which\s+that\s+person\s+is\s+then\s+wearing\s+or\s+carrying),\s*"
            + _PRISON_WITH_OPTIONAL_ADDITIONAL
            + r"\."
        )

        def condition() -> Test:
            return graph.group(
                "all",
                _assault_or_force(graph, words),
                graph.group(
                    "any",
                    *(
                        graph.mention(
                            graph.atom(words[k], words["theft"]), words["theft"]
                        )
                        for k in ("commission", "attempt")
                    ),
                ),
            )

        return _separate_sanctions(graph, words, condition)
    words = passage.match(
        _ASSAULT_OR_FORCE
        + r",\s*(?P<trying>in\s+attempting\s+(?P<confinement>wrongfully\s+to\s+confine\s+that\s+person)),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    attempt = graph.mention(graph.atom(words["trying"]), words["confinement"])
    return [
        graph.rule(
            graph.group("all", _assault_or_force(graph, words), attempt),
            graph.effect("require", words["penalty"]),
        )
    ]


def _nonmitigating_provocation(
    graph: _Graph, passage: _Passage, penalty: Test
) -> list[Test]:
    words = passage.match(
        _EXPLANATION_LABEL
        + r"(?P<outcome>Grave\s+and\s+sudden\s+provocation\s+will\s+not\s+mitigate\s+the\s+punishment\s+for\s+an\s+offence\s+under\s+(?P<here>this\s+section)),\s*"
        + r"(?P<first>if\s+the\s+provocation\s+is\s+sought\s+or\s+voluntarily\s+provoked\s+by\s+the\s+offender\s+as\s+an\s+excuse\s+for\s+the\s+offence);\s*or\s*"
        + r"(?P<second>if\s+the\s+offender\s+knows\s+or\s+has\s+reason\s+to\s+believe\s+that\s+the\s+provocation\s+is\s+given\s+by\s+anything\s+done\s+in\s+obedience\s+to\s+the\s+law\s+"
        + r"or\s+by\s+a\s+public\s+servant\s+in\s+the\s+lawful\s+exercise\s+of\s+the\s+powers\s+of\s+such\s+public\s+servant);\s*or\s*"
        + r"(?:\[Act\s+\d+\s+of\s+\d{4}\s+wef\s+\d{2}/\d{2}/\d{4}\]\s*)?"
        + r"(?P<third>if\s+the\s+provocation\s+is\s+given\s+by\s+anything\s+done\s+in\s+the\s+lawful\s+exercise\s+of\s+(?P<defence>the\s+right\s+of\s+private\s+defence))\.\s*"
        + r"(?P<fact>Whether\s+the\s+provocation\s+was\s+grave\s+and\s+sudden\s+enough\s+to\s+mitigate\s+the\s+offence,\s*is\s+a\s+question\s+of\s+fact)\."
    )
    scope = graph.group(
        "any",
        graph.atom(words["first"]),
        graph.atom(words["second"]),
        graph.mention(graph.atom(words["third"]), words["defence"]),
    )
    disqualification = graph.rule(
        scope,
        graph.mention(
            graph.effect("state", words["outcome"]), words["here"], target=penalty
        ),
    )
    return [
        disqualification,
        graph.mention(
            graph.effect("state", words["fact"]), words["fact"], target=penalty
        ),
    ]


def _assault_with_provocation_scope(graph: _Graph, passage: _Passage) -> list[Test]:
    body, explanation = _split_unnumbered_tail(passage, r"Explanation\.[^\S\r\n]*[—–]")
    words = body.match(
        _ASSAULT_OR_FORCE
        + r"(?:,\s*(?P<intent>intending\s+thereby\s+to\s+dishonour\s+that\s+person),)?\s+"
        + r"(?P<scope>(?P<except>otherwise\s+than\s+)?on\s+grave\s+and\s+sudden\s+provocation\s+given\s+by\s+that\s+person),\s*"
        + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    premises = [_assault_or_force(graph, words), graph.atom(words["scope"])]
    if words.match["intent"]:
        premises.append(graph.atom(words["intent"]))
    penalty = graph.rule(
        graph.group("all", *premises), graph.effect("require", words["penalty"])
    )
    if words.match["except"] and not words.match["intent"]:
        return [penalty, *_nonmitigating_provocation(graph, explanation, penalty)]
    dependency = explanation.match(
        _EXPLANATION_LABEL
        + rf"This\s+section\s+is\s+(?P<cue>subject\s+to\s+(?P<ref>the\s+same\s+explanation\s+as\s+section\s+{_SECTION_NUMBER}))\."
    )
    return [graph.subject_to(penalty, dependency["cue"], dependency["ref"])]


def _kidnap_from_territory(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        rf"Whoever\s+(?P<conveys>conveys\s+any\s+person\s+beyond\s+the\s+limits\s+of\s+(?P<place>{_TERRITORY}))\s+"
        r"(?P<without>without)\s+(?P<direct>the\s+consent\s+of\s+that\s+person),\s*or\s+"
        r"(?P<appointed>of\s+some\s+person\s+(?P<authority>legally\s+authorised\s+to\s+consent\s+on\s+behalf\s+of\s+that\s+person)),\s*"
        r"(?P<finding>is\s+said\s+to\s+kidnap\s+that\s+person\s+from\s+(?P=place))\."
    )
    rule = graph.rule(
        graph.atom(words["conveys"]), graph.effect("state", words["finding"])
    )
    consent = graph.group(
        "any",
        graph.atom(words["direct"]),
        graph.mention(graph.atom(words["appointed"]), words["authority"]),
    )
    return [graph.exception(rule, words["without"], consent)]


def _kidnap_from_guardianship(graph: _Graph, passage: _Passage) -> list[Test]:
    main, tail = _split_unnumbered_tail(passage, r"Explanation\.[^\S\r\n]*[—–]")
    note, exclusion = _split_unnumbered_tail(tail, r"Exception\.[^\S\r\n]*[—–]")
    words = main.match(
        r"Whoever\s+(?P<takes>takes)\s+or\s+(?P<entices>entices)\s+(?P<minor>any\s+minor\s+below\s+[1-9]\d?\s+years\s+of\s+age),\s*or\s+"
        r"(?P<other>any\s+person\s+of\s+unsound\s+mind),\s*(?P<from>out\s+of\s+the\s+keeping\s+of\s+the\s+(?P<guardian>lawful\s+guardian)\s+"
        r"of\s+such\s+minor\s+or\s+person\s+of\s+unsound\s+mind),\s*(?P<without>without)\s+(?P<consent>the\s+consent\s+of\s+such\s+guardian),\s*"
        r"(?P<finding>is\s+said\s+to\s+kidnap\s+such\s+minor\s+or\s+person\s+from\s+lawful\s+guardianship)\."
    )
    notes = note.match(
        _EXPLANATION_LABEL
        + r'The\s+words\s+(?P<term>[“"]lawful\s+guardian[”"])\s+in\s+this\s+section\s+(?P<include>include)\s+'
        r"(?P<definition>any\s+person\s+lawfully\s+entrusted\s+with\s+the\s+care\s+or\s+custody\s+of\s+such\s+minor\s+or\s+other\s+person)\."
    )
    guardian = graph.definition(
        notes["include"], notes["term"], notes["definition"], mode="includes"
    )
    stage = graph.rule(
        graph.group(
            "all",
            graph.group(
                "any", graph.atom(words["takes"]), graph.atom(words["entices"])
            ),
            graph.group("any", graph.atom(words["minor"]), graph.atom(words["other"])),
            graph.mention(
                graph.atom(words["from"]), words["guardian"], target=guardian
            ),
        ),
        graph.effect("state", words["finding"]),
    )
    stage = graph.exception(stage, words["without"], graph.atom(words["consent"]))
    words = exclusion.match(
        r"(?P<cue>Exception\.[^\S\r\n]*[—–])\s*(?P<scope>This\s+section\s+does\s+not\s+extend\s+to\s+the\s+act\s+of\s+any\s+person)\s+"
        r"who\s+(?P<father>in\s+good\s+faith\s+believes\s+(?:himself|herself|themselves)\s+to\s+be\s+the\s+father\s+of\s+an\s+illegitimate\s+child)\s+or\s+"
        r"who\s+(?P<custody>in\s+good\s+faith\s+believes\s+(?:himself|herself|themselves)\s+to\s+be\s+entitled\s+to\s+the\s+lawful\s+custody\s+of\s+such\s+child),\s*"
        r"(?P<unless>unless)\s+(?P<abuse>such\s+act\s+is\s+committed\s+for\s+an\s+immoral\s+or\s+unlawful\s+purpose)\."
    )

    def belief() -> Test:
        return graph.group(
            "any", *(graph.atom(words[k]) for k in ("father", "custody"))
        )

    exclusion_rule = graph.exception(
        graph.rule(belief(), graph.effect("state", words["scope"])),
        words["unless"],
        graph.atom(words["abuse"]),
    )
    scope = graph.mention(
        graph.atom(words["scope"]), words["scope"], target=exclusion_rule
    )
    exception = graph.group(
        "all",
        belief(),
        graph.negate(words["unless"], graph.atom(words["abuse"])),
        scope,
    )
    return [graph.exception(stage, words["cue"], exception), guardian, exclusion_rule]


_KIDNAPS_OR_ABDUCTS = r"Whoever\s+(?P<kidnaps>kidnaps)\s+or\s+(?P<abducts>abducts)\s+(?P<person>any\s+(?:person|woman))\s+"


def _kidnap_or_abduction(graph: _Graph, words: _Capture) -> Test:
    return graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[k], words["person"]), words[k])
            for k in ("kidnaps", "abducts")
        ),
    )


def _ordinary_kidnap_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        rf"Whoever\s+(?P<kidnaps>kidnaps\s+any\s+person)\s+(?P<territory>from\s+{_TERRITORY})\s+or\s+"
        r"(?P<guardian>from\s+lawful\s+guardianship),\s*"
        + _PRISON_AND_FINE_OR_CANING
        + r"\."
    )
    scope = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words["kidnaps"], words[k]), words[k])
            for k in ("territory", "guardian")
        ),
    )
    return [
        graph.rule(
            scope,
            graph.sanction_group(
                "all_of",
                words["combination"],
                *_prison_and_fine_or_caning(graph, words),
            ),
        )
    ]


def _kidnapping_for_murder(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        _KIDNAPS_OR_ABDUCTS
        + r"(?P<purpose>in\s+order\s+that\s+such\s+person)\s+(?P<murder>may\s+be\s+murdered),\s*or\s+"
        + r"(?P<risk>may\s+be\s+so\s+disposed\s+of\s+as\s+to\s+be\s+put\s+in\s+danger\s+of\s+being\s+murdered),\s*"
        + _DEATH_OR_LIFE_WITH_ADDITIONAL
    )

    def condition() -> Test:
        return graph.group(
            "all",
            _kidnap_or_abduction(graph, words),
            graph.group(
                "any",
                *(graph.atom(words["purpose"], words[k]) for k in ("murder", "risk")),
            ),
        )

    return _death_or_life_with_additional(graph, words, condition, passage)


def _kidnapping_for_confinement_or_coercion(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    prefix = passage.match(_KIDNAPS_OR_ABDUCTS + r"(?P<rest>[^.;\r\n]+\.)")
    if re.match(r"with\s+intent\s+to\s+cause\b", prefix["rest"].text, re.I):
        words = prefix["rest"].match(
            r"(?P<confinement>with\s+intent\s+to\s+cause\s+that\s+person\s+to\s+be\s+secretly\s+and\s+wrongfully\s+confined),\s*"
            + _PRISON_AND_FINE_OR_CANING
            + r"\."
        )
        purpose = graph.mention(graph.atom(words["confinement"]), words["confinement"])
    elif prefix["person"].text.casefold().endswith("woman"):
        words = prefix["rest"].match(
            r"(?P<marriage>with\s+intent\s+that\s+she\s+may\s+be\s+compelled),\s*or\s+"
            r"(?P<knows>knowing\s+it\s+to\s+be\s+likely\s+that\s+she\s+will\s+be\s+compelled)\s+(?P<against>to\s+marry\s+any\s+person\s+against\s+her\s+will),\s*or\s+"
            r"(?P<sexual>in\s+order\s+that\s+she\s+may\s+be\s+forced\s+or\s+seduced\s+to\s+illicit\s+intercourse,\s*or\s+to\s+a\s+life\s+of\s+prostitution),\s*or\s+"
            r"(?P<known_sexual>knowing\s+it\s+to\s+be\s+likely\s+that\s+she\s+will\s+be\s+forced\s+or\s+seduced\s+to\s+illicit\s+intercourse,\s*or\s+to\s+a\s+life\s+of\s+prostitution),\s*"
            + _PRISON_AND_FINE_OR_CANING
            + r"\."
        )
        purpose = graph.group(
            "any",
            *(graph.atom(words[k], words["against"]) for k in ("marriage", "knows")),
            graph.atom(words["sexual"]),
            graph.atom(words["known_sexual"]),
        )
    else:
        words = prefix["rest"].match(
            r"(?P<intent>in\s+order\s+that\s+such\s+person\s+may\s+be\s+subjected,\s*or\s+may\s+be\s+so\s+disposed\s+of\s+as\s+to\s+be\s+put\s+in\s+danger\s+of\s+being\s+subjected\s+"
            r"to\s+grievous\s+hurt\s+or\s+slavery,\s*or\s+to\s+non[-‐‑]consensual\s+penile\s+penetration\s+of\s+the\s+anus\s+or\s+mouth),\s*or\s+"
            r"(?P<knowledge>knowing\s+it\s+to\s+be\s+likely\s+that\s+such\s+person\s+will\s+be\s+so\s+subjected\s+or\s+disposed\s+of),\s*"
            + _PRISON_AND_FINE_OR_CANING
            + r"\."
        )
        purpose = graph.group(
            "any", graph.atom(words["intent"]), graph.atom(words["knowledge"])
        )
    condition = graph.group("all", _kidnap_or_abduction(graph, prefix), purpose)
    return [
        graph.rule(
            condition,
            graph.sanction_group(
                "all_of",
                words["combination"],
                *_prison_and_fine_or_caning(graph, words),
            ),
        )
    ]


def _confinement_of_kidnapped_person(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever,\s*(?P<knowing>knowing\s+that\s+any\s+person)\s+(?P<kidnap>has\s+been\s+kidnapped)\s+or\s+(?P<abduct>has\s+been\s+abducted),\s*"
        r"(?P<wrong>wrongfully)\s+(?P<conceals>conceals)\s+or\s+(?P<keeps>keeps\s+such\s+person\s+in\s+confinement),\s*"
        r"(?P<punished>shall\s+be\s+punished\s+in\s+the\s+same\s+manner\s+as\s+if\s+"
        rf"(?P<basis>{_COMPARATIVE_PRONOUN}\s+had\s+kidnapped\s+or\s+abducted\s+such\s+person\s+with\s+the\s+same\s+intention\s+or\s+knowledge\s+or\s+for\s+the\s+same\s+purpose\s+as\s+"
        rf"that\s+with\s+or\s+for\s+which\s+{_COMPARATIVE_PRONOUN}\s+conceals\s+or\s+detains\s+such\s+person\s+in\s+confinement))\."
    )
    crime = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words["knowing"], words[k]), words[k])
            for k in ("kidnap", "abduct")
        ),
    )
    conceal = graph.group(
        "any", *(graph.atom(words["wrong"], words[k]) for k in ("conceals", "keeps"))
    )
    return [
        graph.rule(
            graph.group("all", crime, conceal),
            graph.mention(graph.effect("require", words["punished"]), words["basis"]),
        )
    ]


def _dealing_with_person_as_slave(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<transaction>imports,\s*exports,\s*removes,\s*buys,\s*sells\s+or\s+disposes\s+of\s+any\s+person\s+as\s+a\s+slave),\s*or\s+"
        r"(?P<open>accepts,\s*receives)\s+or\s+(?P<detained>detains\s+against\s+his\s+will\s+any\s+person\s+as\s+a\s+slave),\s*"
        + _PRISON_AND_FINE_LIABILITY
    )
    conditions = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[k]), words[k])
            for k in ("transaction", "detained")
        ),
    )
    rules = _prison_and_fine_routes(graph, words, conditions)
    issue = graph.ambiguity(
        words["open"],
        "The closing ‘against his will’ wording leaves open whether it also qualifies accepting or receiving.",
    )
    return [*rules, issue]


def _habitual_dealing_with_slaves(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<habit>habitually)\s+(?P<actions>imports,\s*exports,\s*removes,\s*buys,\s*sells,\s*traffics\s+or\s+deals\s+in\s+(?P<slaves>slaves)),\s*"
        r"shall\s+be\s+punished\s+with\s+(?P<combined>(?P<prison>(?P<life>imprisonment\s+for\s+life),?\s+or\s+with\s+"
        r"(?P<term>imprisonment\s+for\s+a\s+term\s+not\s+exceeding\s+[^,.;\r\n]+)),?\s+and\s+"
        r"(?P<fine>shall\s+also\s+be\s+liable\s+to\s+fine))\."
    )
    if not is_complete_penalty_effect("shall be punished with " + words["term"].text):
        raise _Unmatched
    requirement = graph.sanction_group(
        "one_of",
        words["prison"],
        graph.effect("require", words["life"]),
        graph.effect("require", words["term"]),
    )
    penalties = graph.sanction_group(
        "all_of", words["combined"], requirement, graph.effect("state", words["fine"])
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["habit"]),
                graph.mention(graph.atom(words["actions"]), words["slaves"]),
            ),
            penalties,
        )
    ]


def _transfer_for_exploitative_purpose(graph: _Graph, passage: _Passage) -> list[Test]:
    marker = _EXPLANATION_SUFFIX.search(passage.text)
    main = passage.slice(0, marker.start()) if marker else passage
    words = main.match(
        r"Whoever\s+(?:(?P<sell>sells),\s*(?P<hire>lets\s+to\s+hire),?\s+(?P<dispose>or\s+otherwise\s+disposes\s+of)|"
        r"(?P<buy>buys),\s*(?P<hires>hires),?\s+(?P<obtains>or\s+otherwise\s+obtains\s+possession\s+of))\s+"
        r"(?P<subject>any\s+person\s+below\s+[1-9]\d?\s+years\s+of\s+age)\s+"
        r"(?P<intent>with\s+intent\s+that\s+such\s+person\s+shall\s+at\s+any\s+age\s+be\s+employed\s+or\s+used\s+for\s+the\s+purpose\s+of\s+"
        r"prostitution\s+or\s+illicit\s+intercourse\s+with\s+any\s+person\s+or\s+for\s+any\s+unlawful\s+and\s+immoral\s+purpose),\s*or\s+"
        r"(?P<knows>knowing\s+it\s+to\s+be\s+likely\s+that\s+such\s+person\s+will\s+at\s+any\s+age\s+be\s+employed\s+or\s+used\s+for\s+(?P<ref>any\s+such\s+purpose)),\s*"
        + _PRISON_AND_FINE_LIABILITY
    )
    actions = (
        ("sell", "hire", "dispose")
        if words.match["sell"]
        else ("buy", "hires", "obtains")
    )
    intent = graph.atom(words["intent"])
    mental = graph.group(
        "any",
        intent,
        graph.mention(graph.atom(words["knows"]), words["ref"], target=intent),
    )
    condition = graph.group(
        "all",
        graph.group("any", *(graph.atom(words[k], words["subject"]) for k in actions)),
        mental,
    )
    rules = _prison_and_fine_routes(graph, words, condition)
    if marker is None:
        return rules
    explanation = passage.slice(marker.start())
    if words.match["sell"]:
        start = (
            r"(?P<condition>When\s+a\s+female\s+below\s+[1-9]\d?\s+years\s+of\s+age\s+is\s+sold,\s*let\s+for\s+hire,\s*or\s+otherwise\s+disposed\s+of\s+"
            r"to\s+a\s+prostitute\s+or\s+to\s+any\s+person\s+who\s+keeps\s+or\s+manages\s+a\s+brothel),\s*"
            r"(?P<person>the\s+person\s+so\s+disposing\s+of\s+such\s+female\s+shall),\s*"
        )
        consequence = r"disposed\s+of\s+her"
    else:
        start = (
            r"(?P<condition>Any\s+prostitute,\s*or\s+any\s+person\s+keeping\s+or\s+managing\s+a\s+brothel,\s*who\s+buys,\s*hires\s+or\s+otherwise\s+"
            r"obtains\s+possession\s+of\s+a\s+female\s+below\s+[1-9]\d?\s+years\s+of\s+age)\s+(?P<person>shall),\s*"
        )
        consequence = r"obtained\s+possession\s+of\s+such\s+female"
    note = explanation.match(
        _EXPLANATION_LABEL
        + start
        + r"(?P<until>until)\s+(?P<proof>the\s+contrary\s+is\s+proved),\s*"
        + rf"(?P<presume>be\s+presumed\s+to\s+have\s+{consequence}\s+(?P<source>with\s+the\s+intent\s+that\s+she\s+shall\s+be\s+used\s+for\s+the\s+purpose\s+of\s+prostitution))\."
    )
    presumption = graph.rule(
        graph.atom(note["condition"]),
        graph.mention(
            graph.effect("state", note["person"], note["presume"]),
            note["source"],
            target=intent,
        ),
    )
    return [
        *rules,
        graph.exception(presumption, note["until"], graph.atom(note["proof"])),
    ]


def _unlawful_compulsion_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"Whoever\s+(?P<unlawful>unlawfully)\s+"
        r"(?P<conduct>compels\s+(?:any|another)\s+person\s+to\s+[^\W\d_]+)\s+"
        r"(?P<will>against\s+the\s+will\s+of\s+that\s+person),?\s+"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;\r\n]+)\."
    )
    if not is_complete_penalty_effect(wording["penalty"].text):
        raise _Unmatched
    condition = graph.group(
        "all",
        graph.mention(graph.atom(wording["unlawful"]), wording["unlawful"]),
        graph.atom(wording["conduct"], wording["will"]),
    )
    return [
        graph.rule(
            condition, graph.effect("require", wording["penalty"]), wording=passage
        )
    ]


def _confinement_after_liberation_writ(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"Whoever\s+(?P<conduct>keeps\s+any\s+person\s+in\s+(?P<confinement>wrongful\s+confinement)),\s*"
        r"(?P<knowledge>knowing\s+that\s+(?P<writ>a\s+writ\s+for\s+the\s+liberation\s+of\s+that\s+person\s+has\s+been\s+duly\s+issued)),\s*"
        r"(?P<term>shall\s+be\s+punished\s+with\s+imprisonment\s+for\s+a\s+term\s+[^,.;\r\n]+),\s*"
        r"(?P<addition>in\s+addition\s+to\s+(?P<basis>any\s+term\s+of\s+imprisonment\s+to\s+which\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+may\s+be\s+liable\s+under\s+any\s+other\s+section\s+of\s+this\s+Code))\."
    )
    condition = graph.group(
        "all",
        graph.mention(graph.atom(wording["conduct"]), wording["confinement"]),
        graph.mention(graph.atom(wording["knowledge"]), wording["writ"]),
    )
    return _cumulative_penalty_with_reference(graph, wording, condition)


def _cumulative_penalty_with_reference(
    graph: _Graph, words: _Capture, condition: Test
) -> list[Test]:
    if not is_complete_penalty_effect(words["term"].text):
        raise _Unmatched
    penalty = graph.rule(condition, graph.effect("require", words["term"]))
    relation = graph.mention(graph.effect("state", words["addition"]), words["basis"])
    return [penalty, graph.mention(relation, words["addition"], target=penalty)]


def _concealed_wrongful_confinement(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<conduct>wrongfully\s+confines\s+any\s+person)\s+(?P<manner>in\s+such\s+a\s+manner\s+as\s+to\s+indicate\s+an\s+intention)\s+"
        r"(?P<existence>that\s+the\s+confinement\s+of\s+that\s+person\s+may\s+not\s+be\s+known\s+to\s+any\s+person\s+interested\s+in\s+the\s+person\s+so\s+confined,\s*or\s+to\s+any\s+public\s+servant),\s*or\s+"
        r"(?P<location>that\s+the\s+place\s+of\s+such\s+confinement\s+may\s+not\s+be\s+known\s+to\s+or\s+discovered\s+by\s+any\s+such\s+person\s+or\s+public\s+servant\s+as\s+hereinbefore\s+mentioned),\s*"
        r"(?P<term>shall\s+be\s+punished\s+with\s+imprisonment\s+for\s+a\s+term\s+[^,.;\r\n]+),\s*"
        rf"(?P<addition>in\s+addition\s+to\s+(?P<basis>any\s+other\s+punishment\s+to\s+which\s+{_COMPARATIVE_PRONOUN}\s+may\s+be\s+liable\s+for\s+such\s+wrongful\s+confinement))\."
    )
    condition = graph.group(
        "all",
        graph.mention(graph.atom(words["conduct"]), words["conduct"]),
        graph.group(
            "any",
            *(
                graph.atom(words["manner"], words[part])
                for part in ("existence", "location")
            ),
        ),
    )
    return _cumulative_penalty_with_reference(graph, words, condition)


def _wrongful_restraint_finding(graph: _Graph, passage: _Passage) -> list[Test]:
    operative, exclusion = _split_unnumbered_tail(passage, r"Exception\.[^\S\r\n]*[—–]")
    words = operative.match(
        r"Whoever\s+(?P<obstruction>voluntarily\s+obstructs\s+any\s+person),\s*"
        r"(?P<prevents>so\s+as\s+to\s+prevent\s+that\s+person\s+from\s+proceeding\s+in\s+any\s+direction)\s+"
        r"(?P<right>in\s+which\s+that\s+person\s+has\s+a\s+right\s+to\s+proceed),\s*"
        r"(?P<finding>is\s+said\s+wrongfully\s+to\s+restrain\s+that\s+person)\."
    )
    exception = exclusion.match(
        r"(?P<cue>Exception\.[^\S\r\n]*[—–])\s*(?P<way>The\s+obstruction\s+of\s+a\s+private\s+way\s+over\s+land\s+or\s+water)\s+"
        r"(?P<belief>which\s+a\s+person\s+in\s+(?P<faith>good\s+faith)\s+believes\s+(?:himself|herself|themselves)\s+to\s+have\s+a\s+lawful\s+right\s+to\s+obstruct),\s*"
        r"is\s+not\s+an\s+offence\s+within\s+the\s+meaning\s+of\s+this\s+section\."
    )
    finding = graph.rule(
        graph.group(
            "all",
            graph.atom(words["obstruction"]),
            graph.atom(words["prevents"]),
            graph.mention(graph.atom(words["right"]), words["right"]),
        ),
        graph.effect("state", words["finding"]),
    )
    privileged = graph.group(
        "all",
        graph.atom(exception["way"]),
        graph.mention(graph.atom(exception["belief"]), exception["faith"]),
    )
    return [graph.exception(finding, exception["cue"], privileged)]


def _combined_sanctions(graph: _Graph, passage: _Passage) -> Test:
    wording = passage.match(
        r"(?P<prison>imprisonment\s+for\s+a\s+term[^,.;!?]+),?\s+or\s+with\s+"
        r"(?P<fine>fine),?\s+or\s+with\s+(?P<caning>caning),?\s+or\s+"
        r"with\s+any\s+combination\s+of\s+such\s+punishments"
    )
    if not is_complete_penalty_effect(
        "shall be punished with " + wording["prison"].text
    ):
        raise _Unmatched
    return graph.sanction_group(
        "one_or_more",
        passage,
        *(
            graph.effect("require", wording[name])
            for name in ("prison", "fine", "caning")
        ),
    )


def _alternative_prison_terms(
    graph: _Graph, scope: _Passage, life: _Passage, term: _Passage
) -> Test:
    life_sentence = life.match(
        r"(?P<prison>imprisonment\s+for\s+life),?\s+and\s+"
        r"(?P<caning>shall\s+also\s+be\s+liable\s+to\s+caning)"
    )
    capped = term.match(
        r"(?P<prison>imprisonment\s+for\s+a\s+term[^,.;!?]+),?\s+and\s+"
        r"(?P<liability>shall\s+also\s+be\s+liable\s+to\s+(?P<fine>fine),?\s+or\s+"
        r"(?:to\s+)?(?P<caning>caning)(?P<both>,?\s+or\s+(?:to\s+)?both)?)"
    )
    if not is_complete_penalty_effect(
        "shall be punished with " + capped["prison"].text
    ):
        raise _Unmatched
    alongside_life = graph.sanction_group(
        "all_of",
        life,
        graph.effect("require", life_sentence["prison"]),
        graph.effect("state", life_sentence["caning"]),
    )
    liability = graph.sanction_group(
        "one_or_more" if capped.match["both"] else "one_of",
        capped["liability"],
        graph.effect("state", capped["fine"]),
        graph.effect("state", capped["caning"]),
    )
    alongside_term = graph.sanction_group(
        "all_of", term, graph.effect("require", capped["prison"]), liability
    )
    return graph.sanction_group("one_of", scope, alongside_life, alongside_term)


_ATTEMPTED_HOMICIDE = (
    r"(?P<intent>Whoever\s+does\s+any\s+act\s+with\s+the\s+intention\s+(?:of\s+causing|to\s+cause)\s+death)\s+"
    r"and\s+(?P<comparison>under\s+such\s+circumstances\s+that\s+"
    rf"if\s+{_COMPARATIVE_PRONOUN}\s+by\s+that\s+act\s+caused\s+death\s+{_COMPARATIVE_PRONOUN}\s+"
    r"would\s+be\s+guilty\s+of\s+(?P<offence>(?:culpable\s+homicide\s+not\s+amounting\s+to\s+)?murder)),\s*"
    r"(?P<ordinary>shall\s+be\s+punished\s+with\s+[^;.!?]+)"
    r"(?P<connector>;\s*and)\s+(?P<hurt>if\s+hurt\s+is\s+caused\s+to\s+any\s+person\s+by\s+such\s+act),\s*"
    r"the\s+offender\s+shall\s+be\s+punished\s+with"
)


def _attempted_homicide_rules(
    graph: _Graph, wording: _Capture, injured: Test
) -> list[Test]:
    ordinary = wording["ordinary"]
    if re.search(r"\band\s+shall\s+also\s+be\s+liable\b", ordinary.text, re.I):
        sanctions = ordinary.match(
            r"(?P<term>shall\s+be\s+punished\s+with\s+[^,;.!?]+?),?\s+and\s+"
            r"(?P<fine>shall\s+also\s+be\s+liable\s+to\s+fine)"
        )
        if not is_complete_penalty_effect(sanctions["term"].text):
            raise _Unmatched
        base = graph.sanction_group(
            "all_of",
            ordinary,
            graph.effect("require", sanctions["term"]),
            graph.effect("state", sanctions["fine"]),
        )
    else:
        if not is_complete_penalty_effect(ordinary.text):
            raise _Unmatched
        sanctions = ordinary.match(
            r"shall\s+be\s+punished\s+with\s+"
            r"(?P<terms>(?P<term>imprisonment\s+for\s+a\s+term[^,;.!?]+?),?\s+or\s+with\s+"
            r"(?P<fine>fine),?\s+or\s+with\s+both)"
        )
        base = graph.sanction_group(
            "one_or_more",
            sanctions["terms"],
            graph.effect("require", sanctions["term"]),
            graph.effect("require", sanctions["fine"]),
        )

    def attempt() -> tuple[Test, Test]:
        return (
            graph.atom(wording["intent"]),
            graph.mention(graph.atom(wording["comparison"]), wording["offence"]),
        )

    return [
        graph.rule(graph.group("all", *attempt()), base),
        graph.rule(
            graph.group("all", *attempt(), graph.atom(wording["hurt"])),
            injured,
        ),
        graph.ambiguity(
            wording["connector"],
            "The relationship between the ordinary sentence and the hurt-dependent sentence is unresolved in this selection.",
        ),
    ]


def _attempted_culpable_homicide(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(_ATTEMPTED_HOMICIDE + r"\s+(?P<penalties>[^.;!?]+)\.")
    if not re.match(r"culpable\s+homicide", wording["offence"].text, re.I):
        raise _Unmatched
    return _attempted_homicide_rules(
        graph, wording, _combined_sanctions(graph, wording["penalties"])
    )


def _abduction_sentencing(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<offence>Whoever\s+(?P<act>abducts)\s+any\s+person)\s+"
        r"shall\s+be\s+punished\s+with\s+(?P<penalties>[^.;!?]+)\."
    )
    conduct = graph.mention(graph.atom(wording["offence"]), wording["act"])
    return [
        graph.rule(
            conduct, _combined_sanctions(graph, wording["penalties"]), wording=passage
        )
    ]


_PUNISHMENT_FOR_ARMED_CONDUCT = (
    r"(?P<armed>being\s+armed)\s+(?P<deadly>with\s+(?:any|a)\s+deadly\s+weapon),?\s+or\s+"
    r"(?P<capable>with\s+anything\s+which,?\s*used\s+as\s+a\s+weapon\s+of\s+offence,?\s*is\s+likely\s+to\s+cause\s+death)"
)


def _armed_assembly_or_rioting(graph: _Graph, passage: _Passage) -> list[Test]:
    if re.match(r"Whoever,\s*being\s+armed", passage.text, re.I):
        wording = passage.match(
            rf"Whoever,\s*{_PUNISHMENT_FOR_ARMED_CONDUCT},\s*"
            r"(?P<offence>is\s+a\s+member\s+of\s+an\s+(?P<name>unlawful\s+assembly)),?\s+"
            r"shall\s+be\s+punished\s+with\s+(?P<penalties>[^.;!?]+)\."
        )
        effect = _combined_sanctions(graph, wording["penalties"])
    else:
        wording = passage.match(
            r"(?P<offence>Whoever\s+is\s+guilty\s+of\s+(?P<name>rioting)),\s*"
            rf"{_PUNISHMENT_FOR_ARMED_CONDUCT},\s*shall\s+be\s+punished\s+with\s+"
            r"(?P<penalties>(?P<term>imprisonment\s+for\s+a\s+term[^,.;!?]+?),?\s+and\s+"
            r"(?P<liability>shall\s+also\s+be\s+liable\s+to\s+caning))\."
        )
        if not is_complete_penalty_effect(
            "shall be punished with " + wording["term"].text
        ):
            raise _Unmatched
        effect = graph.sanction_group(
            "all_of",
            wording["penalties"],
            graph.effect("require", wording["term"]),
            graph.effect("state", wording["liability"]),
        )
    condition = graph.group(
        "all",
        graph.mention(graph.atom(wording["offence"]), wording["name"]),
        graph.group(
            "any",
            *(
                graph.atom(wording["armed"], wording[key])
                for key in ("deadly", "capable")
            ),
        ),
    )
    return [graph.rule(condition, effect, wording=passage)]


def _hurt_by_dangerous_means(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<actor>Whoever),\s*(?P<exception>except\s+in\s+the\s+case\s+provided\s+for\s+by\s+"
        rf"(?P<section>section\s+{_SECTION_NUMBER})),\s*(?P<hurt>voluntarily\s+causes\s+(?P<name>hurt))\s+"
        r"(?P<means>by\s+means\s+of)\s+(?P<instrument>any\s+instrument\s+for\s+shooting,\s*stabbing\s+or\s+cutting),?\s+or\s+"
        r"(?P<dangerous>any\s+instrument\s+which,?\s*used\s+as\s+a\s+weapon\s+of\s+offence,?\s*is\s+likely\s+to\s+cause\s+death),?\s+or\s+"
        r"(?P<heat>by\s+means\s+of\s+fire\s+or\s+any\s+heated\s+substance),?\s+or\s+"
        r"(?P<corrosive>by\s+means\s+of\s+any\s+poison\s+or\s+any\s+corrosive\s+substance),?\s+or\s+"
        r"(?P<explosive>by\s+means\s+of\s+any\s+explosive\s+substance),?\s+or\s+"
        r"(?P<substance>by\s+means\s+of\s+any\s+substance\s+which\s+it\s+is\s+harmful\s+to\s+the\s+human\s+"
        r"body\s+to\s+inhale,\s*to\s+swallow,?\s+or\s+to\s+receive\s+into\s+the\s+blood),?\s+or\s+"
        r"(?P<animal>by\s+means\s+of\s+any\s+animal),\s*"
        r"shall\s+be\s+punished\s+with\s+(?P<penalties>[^.;!?]+)\."
    )
    cause = graph.mention(
        graph.atom(wording["actor"], wording["hurt"]), wording["name"]
    )
    means = graph.group(
        "any",
        *(
            graph.atom(wording["means"], wording[key])
            for key in ("instrument", "dangerous")
        ),
        *(
            graph.atom(wording[key])
            for key in ("heat", "corrosive", "explosive", "substance", "animal")
        ),
    )
    rule = graph.rule(
        graph.group("all", cause, means),
        _combined_sanctions(graph, wording["penalties"]),
    )
    exception = graph.mention(graph.atom(wording["exception"]), wording["section"])
    return [graph.exception(rule, wording["exception"], exception)]


def _homicide_sentencing(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, (first, second), _ = _list_parts(passage, ("a", "b"), nested=True)
    offence = lead.match(
        r"(?P<conduct>Whoever\s+commits\s+(?P<name>culpable\s+homicide\s+not\s+amounting\s+to\s+murder))"
        r"\s+shall\s*[—–:]"
    )
    preamble, options, _ = _list_parts(first, ("i", "ii"), marker=_ROMAN)
    intended = preamble.match(
        r"(?P<act>if\s+the\s+act\s+by\s+which\s+death\s+is\s+caused\s+is\s+done\s+with\s+the\s+intention)\s+"
        r"(?P<death>of\s+causing\s+death),?\s+or\s+"
        r"(?P<injury>of\s+causing\s+such\s+bodily\s+injury\s+as\s+is\s+likely\s+to\s+cause\s+death),\s*"
        r"be\s+punished\s+with\s*[—–:]"
    )
    life, term = _list_wording(options, join="or", final=r";\s*or")
    option_scope = first.slice(
        life.start - first.start, term.start + len(term.text) - first.start
    )
    known = second.match(
        r"(?P<act>if\s+the\s+act\s+is\s+done\s+with\s+the\s+knowledge\s+that\s+it\s+is\s+likely\s+to\s+cause\s+death),?\s*"
        r"but\s+(?P<without>without)\s+(?P<intention>any\s+intention)\s+"
        r"(?P<death>to\s+cause\s+death),?\s+or\s+"
        r"(?P<injury>to\s+cause\s+such\s+bodily\s+injury\s+as\s+is\s+likely\s+to\s+cause\s+death),\s*"
        r"be\s+punished\s+with\s+(?P<penalties>[^.;!?]+)\."
    )

    def liability() -> Test:
        return graph.mention(graph.atom(offence["conduct"]), offence["name"])

    purpose = graph.group(
        "any",
        *(graph.atom(intended["act"], intended[kind]) for kind in ("death", "injury")),
    )
    knowledge = graph.group(
        "all",
        graph.atom(known["act"]),
        graph.negate(
            known["without"],
            graph.group(
                "any",
                *(
                    graph.atom(known["intention"], known[kind])
                    for kind in ("death", "injury")
                ),
            ),
        ),
    )
    return [
        graph.rule(
            graph.group("all", liability(), purpose),
            _alternative_prison_terms(graph, option_scope, life, term),
        ),
        graph.rule(
            graph.group("all", liability(), knowledge),
            _combined_sanctions(graph, known["penalties"]),
        ),
    ]


def _causing_death_with_fault(graph: _Graph, passage: _Passage) -> list[Test]:
    rule_text, notes = _numbered_explanations(passage)
    wording = rule_text.match(
        r"(?P<cause>Whoever\s+causes\s+death\s+by\s+doing\s+an\s+act)\s+"
        r"(?P<death>with\s+the\s+intention\s+of\s+causing\s+death),?\s+or\s+"
        r"(?P<injury>with\s+the\s+intention\s+of\s+causing\s+such\s+bodily\s+injury\s+as\s+is\s+likely\s+to\s+cause\s+death),?\s+or\s+"
        rf"(?P<knows>with\s+the\s+knowledge\s+that\s+{_COMPARATIVE_PRONOUN}\s+(?:is|are)\s+likely\s+"
        r"by\s+such\s+act\s+to\s+cause\s+death),\s*"
        r"(?P<effect>commits\s+the\s+offence\s+of\s+culpable\s+homicide)\."
    )
    cause = graph.atom(wording["cause"])
    fault = graph.group(
        "any", *(graph.atom(wording[mode]) for mode in ("death", "injury", "knows"))
    )
    offence = graph.rule(
        graph.group("all", cause, fault),
        graph.effect("state", wording["effect"]),
        wording=rule_text,
    )
    if not notes:
        return [offence]
    if len(notes) != 3:
        raise _Unmatched
    acceleration, treatment, birth = (note.slice(0) for note in notes)
    earlier = acceleration.match(
        r"Explanation\s+1\.[—–]\s*(?P<injury>A\s+person\s+who\s+causes\s+bodily\s+injury\s+"
        r"to\s+another\s+who\s+is\s+labouring\s+under\s+a\s+disorder,\s*disease\s+or\s+bodily\s+infirmity),\s*"
        r"and\s+(?P<accelerates>thereby\s+accelerates\s+the\s+death\s+of\s+that\s+other),\s*"
        r"(?P<effect>shall\s+be\s+deemed\s+to\s+have\s+caused\s+(?:his|her|their)\s+death)\."
    )
    preventable = treatment.match(
        r"Explanation\s+2\.[—–]\s*(?P<condition>Where\s+death\s+is\s+caused\s+by\s+bodily\s+injury),\s*"
        r"(?P<deeming>the\s+person\s+who\s+causes\s+such\s+bodily\s+injury\s+shall\s+be\s+deemed\s+"
        r"to\s+have\s+caused\s+the\s+death),\s*"
        r"(?P<concession>although\s+by\s+resorting\s+to\s+proper\s+remedies\s+and\s+skilful\s+treatment\s+"
        r"the\s+death\s+might\s+have\s+been\s+prevented)\."
    )
    child = birth.match(
        r"Explanation\s+3\.[—–]\s*(?P<exclusion>The\s+causing\s+of\s+the\s+death\s+of\s+a\s+child\s+"
        r"in\s+the\s+mother[’']s\s+womb\s+is\s+not\s+homicide)\.\s*"
        r"But\s+(?P<effect>it\s+may\s+amount\s+to\s+(?P<term>culpable\s+homicide))\s+"
        r"(?P<action>to\s+cause\s+the\s+death\s+of\s+a\s+living\s+child),\s*"
        r"(?P<condition>if\s+any\s+part\s+of\s+that\s+child\s+has\s+been\s+brought\s+forth),\s*"
        r"(?P<concession>though\s+the\s+child\s+may\s+not\s+have\s+breathed\s+or\s+been\s+completely\s+born)\."
    )
    accelerated = graph.rule(
        graph.group(
            "all", graph.atom(earlier["injury"]), graph.atom(earlier["accelerates"])
        ),
        graph.mention(
            graph.effect("state", earlier["effect"]), earlier["effect"], target=cause
        ),
        wording=acceleration,
    )
    avoidable = graph.rule(
        graph.atom(preventable["condition"]),
        graph.mention(
            graph.effect("state", preventable["deeming"]),
            preventable["deeming"],
            target=cause,
        ),
        wording=treatment,
    )
    possible = graph.rule(
        graph.group("all", graph.atom(child["action"]), graph.atom(child["condition"])),
        graph.mention(
            graph.effect("state", child["effect"]),
            child["term"],
            target=offence,
        ),
    )
    return [
        offence,
        accelerated,
        avoidable,
        graph.mention(
            graph.effect("state", preventable["concession"]),
            preventable["concession"],
            target=avoidable,
        ),
        graph.mention(
            graph.effect("state", child["exclusion"]), child["exclusion"], target=cause
        ),
        possible,
        graph.mention(
            graph.effect("state", child["concession"]),
            child["concession"],
            target=possible,
        ),
    ]


def _rash_negligent_penalty_tiers(
    graph: _Graph,
    items: tuple[_Passage, ...],
    modal: _Passage,
    conduct: Callable[[str], Test],
) -> list[Test]:
    roots = []
    for item, mode in zip(
        _list_wording(items, join="or"), ("rash", "negligent"), strict=True
    ):
        terms = item.match(
            rf"(?P<test>in\s+the\s+case\s+of\s+a\s+{mode}\s+act),\s*(?P<penalty>with\s+[^.;!?]+)"
        )
        if not is_complete_penalty_effect("shall be punished " + terms["penalty"].text):
            raise _Unmatched
        roots.append(
            graph.rule(
                graph.group("all", conduct(mode), graph.atom(terms["test"])),
                graph.effect("require", modal, terms["penalty"]),
            )
        )
    return roots


def _death_by_rash_or_negligent_act(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, items, _ = _list_parts(passage, ("a", "b"))
    wording = lead.match(
        r"(?P<event>Whoever\s+causes\s+the\s+death\s+of\s+any\s+person\s+by\s+doing\s+any)\s+"
        r"(?P<rash>rash)\s+or\s+(?P<negligent>negligent)\s+"
        r"(?P<act>act\s+not\s+amounting\s+to\s+(?P<offence>culpable\s+homicide)),?\s+"
        r"(?P<modal>shall\s+be\s+punished)\s*[—–:]"
    )

    def conduct(mode: str) -> Test:
        return graph.mention(
            graph.atom(wording["event"], wording[mode], wording["act"]),
            wording["offence"],
        )

    return _rash_negligent_penalty_tiers(graph, items, wording["modal"], conduct)


def _endangerment_or_injury_sentence_tiers(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    lead, items, _ = _list_parts(passage, ("a", "b"))
    words = lead.match(
        r"(?P<act>Whoever\s+(?:does|causes\s+(?P<injury>(?:grievous\s+)?hurt)\s+to\s+any\s+person\s+by\s+doing)\s+any\s+act\s+so)\s+"
        r"(?P<rash>rashly)\s+or\s+(?P<negligent>negligently)\s+"
        r"(?P<danger>as\s+to\s+endanger\s+human\s+life\s+or\s+the\s+personal\s+safety\s+of\s+others),\s*"
        r"(?P<modal>shall\s+be\s+punished)\s*[—–:]"
    )

    def conduct(mode: str) -> Test:
        event = graph.atom(words["act"], words[mode], words["danger"])
        return graph.mention(event, words["injury"]) if words.match["injury"] else event

    return _rash_negligent_penalty_tiers(graph, items, words["modal"], conduct)


def _offence_with_intent_and_listed_acts(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    lead, acts, _ = _lettered_list(passage)
    word = _COMPARATIVE_NOUN
    wording = lead.match(
        rf"(?P<effect>A\s+person\s+commits\s+{word}(?:\s+{word}){{0,3}}?)\s+who,\s*"
        r"(?P<intent>with\s+intent\s+to\s+destroy),\s*(?P<extent>in\s+whole\s+or\s+in\s+part),\s*"
        r"(?P<national>a\s+national),\s*(?P<ethnical>an\s+ethnical),\s*"
        r"(?P<racial>a\s+racial),?\s+or\s+(?P<religious>a\s+religious)\s+(?P<group>group),\s*"
        r"commits\s+any\s+of\s+the\s+following\s+acts\s*[—–:]"
    )
    branches = _list_wording(acts, join="or")
    if any(
        not re.match(r"(?:[^\W\d_]+ly\s+)?[^\W\d_]+ing\s+", branch.text, re.I)
        for branch in branches
    ):
        raise _Unmatched
    condition = graph.group(
        "all",
        graph.group(
            "any",
            *(
                graph.atom(
                    wording["intent"],
                    wording["extent"],
                    wording[category],
                    wording["group"],
                )
                for category in ("national", "ethnical", "racial", "religious")
            ),
        ),
        graph.group("any", *(graph.atom(branch) for branch in branches)),
    )
    return [graph.rule(condition, graph.effect("state", wording["effect"]))]


def _punishment_for_act_and_other_cases(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, paragraphs, _ = _list_parts(passage, ("a", "b"))
    word = _COMPARATIVE_NOUN
    wording = lead.match(
        rf"(?P<offence>Whoever\s+commits\s+(?P<name>{word}(?:\s+{word}){{0,3}}?))\s+"
        r"(?P<modal>shall)\s*[—–:]"
    )
    first, second = _list_wording(paragraphs, join="or")
    aggravated = first.match(
        r"(?P<test>if\s+(?P<class>the\s+offence\s+consists\s+of\s+the\s+killing\s+of\s+any\s+person)),\s*"
        r"(?P<penalty>be\s+punished\s+with\s+death)"
    )
    ordinary = second.match(
        r"(?P<other>in\s+any\s+other\s+case),\s*(?P<penalty>be\s+punished\s+with\s+[^.;!?]+)"
    )
    if match_life_or_term("shall " + ordinary["penalty"].text) is None:
        raise _Unmatched

    def offence() -> Test:
        return graph.mention(graph.atom(wording["offence"]), wording["name"])

    return [
        graph.rule(
            graph.group("all", offence(), graph.atom(aggravated["test"])),
            graph.effect("require", wording["modal"], aggravated["penalty"]),
        ),
        graph.rule(
            graph.group(
                "all",
                offence(),
                graph.negate(ordinary["other"], graph.atom(aggravated["class"])),
            ),
            graph.effect("require", wording["modal"], ordinary["penalty"]),
        ),
    ]


def _public_or_group_abetment_penalty(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<trigger>Whoever\s+(?P<offence>abets\s+the\s+commission\s+of\s+an\s+offence))\s+"
        r"(?P<public>by\s+the\s+public\s+generally),?\s+or\s+"
        r"(?P<group>by\s+any\s+number\s+or\s+class\s+of\s+persons\s+exceeding\s+[1-9]\d{0,3}),?\s+"
        r"(?P<sentence>shall\s+be\s+punished\s+with\s+[^.;!?\r\n]+)\."
    )
    if not is_complete_penalty_effect(wording["sentence"].text):
        raise _Unmatched
    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(wording["trigger"]), wording["offence"]),
                graph.group(
                    "any", graph.atom(wording["public"]), graph.atom(wording["group"])
                ),
            ),
            graph.effect("require", wording["sentence"]),
            wording=passage,
        )
    ]


def _abetment_of_an_offence(graph: _Graph, passage: _Passage) -> list[Test]:
    definition, notes = _numbered_explanations(passage)
    if len(notes) != 5:
        raise _Unmatched
    wording = definition.match(
        r"(?P<effect>A\s+person\s+abets\s+an\s+offence)\s+(?P<abets>who\s+abets)\s+either\s+"
        r"(?P<commission>the\s+commission\s+of\s+an\s+offence),?\s+or\s+"
        r"(?P<counterfactual>the\s+commission\s+of\s+an\s+act\s+which\s+would\s+be\s+an\s+offence),\s*"
        r"(?P<hypothesis>if\s+committed\s+by\s+a\s+person\s+capable\s+by\s+law\s+of\s+committing\s+an\s+offence\s+"
        r"with\s+the\s+same\s+intention\s+or\s+knowledge\s+as\s+that\s+of\s+the\s+abettor)\."
    )
    omission = (
        notes[0]
        .slice(0)
        .match(
            r"Explanation\s+1\.[—–]\s*(?P<effect>The\s+(?P<relevant>abetment\s+of\s+the\s+illegal\s+omission\s+of\s+an\s+act)"
            r"\s+may\s+amount\s+to\s+an\s+offence,\s*although\s+the\s+abettor\s+may\s+not\s+"
            r"(?:himself|herself|themself)\s+be\s+bound\s+to\s+do\s+that\s+act)\."
        )
    )
    completion = (
        notes[1]
        .slice(0)
        .match(
            r"Explanation\s+2\.[—–]\s*(?P<effect>To\s+constitute\s+the\s+(?P<relevant>offence\s+of\s+abetment),\s*"
            r"it\s+is\s+not\s+necessary\s+that\s+the\s+act\s+abetted\s+should\s+be\s+committed,?\s+or\s+"
            r"that\s+the\s+effect\s+requisite\s+to\s+constitute\s+the\s+offence\s+should\s+be\s+caused)\."
        )
    )
    capacity = (
        notes[2]
        .slice(0)
        .match(
            r"Explanation\s+3\.[—–]\s*(?P<effect>It\s+is\s+not\s+necessary\s+that\s+(?P<relevant>the\s+person\s+abetted)"
            r"\s+should\s+be\s+capable\s+by\s+law\s+of\s+committing\s+an\s+offence,?\s+or\s+that\s+(?:he|she|the\s+person)\s+"
            r"should\s+have\s+the\s+same\s+guilty\s+intention\s+or\s+knowledge\s+as\s+that\s+of\s+the\s+abettor,?\s+"
            r"or\s+any\s+guilty\s+intention\s+or\s+knowledge)\."
        )
    )
    recursion = (
        notes[3]
        .slice(0)
        .match(
            r"Explanation\s+4\.[—–]\s*(?P<test>The\s+abetment\s+of\s+an\s+offence\s+being\s+an\s+offence),\s*"
            r"(?P<effect>the\s+abetment\s+of\s+such\s+an\s+abetment\s+is\s+also\s+an\s+offence)\."
        )
    )
    concert = (
        notes[4]
        .slice(0)
        .match(
            r"Explanation\s+5\.[—–]\s*(?P<note>It\s+is\s+not\s+necessary\s+to\s+the\s+commission\s+of\s+the\s+"
            r"(?P<scope>offence\s+of\s+abetment\s+by\s+conspiracy)\s+that\s+the\s+abettor\s+should\s+concert\s+"
            r"the\s+offence\s+with\s+the\s+person\s+who\s+commits\s+it)\.\s*"
            r"(?P<effect>It\s+is\s+sufficient)\s+(?P<test>if\s+(?:he|she|the\s+abettor)\s+engages\s+in\s+the\s+"
            r"conspiracy\s+in\s+pursuance\s+of\s+which\s+the\s+offence\s+is\s+committed)\."
        )
    )
    hypothetical = graph.atom(
        wording["abets"], wording["counterfactual"], wording["hypothesis"]
    )
    rule = graph.rule(
        graph.group(
            "any",
            graph.atom(wording["abets"], wording["commission"]),
            hypothetical,
        ),
        graph.effect("state", wording["effect"]),
        wording=definition,
    )
    crime = graph.rule(
        graph.mention(
            graph.atom(recursion["test"]),
            recursion["test"],
            target=rule,
            target_excerpt=wording["effect"],
        ),
        graph.effect("state", recursion["effect"]),
        wording=notes[3],
    )
    need_not_concert = graph.mention(
        graph.effect("state", concert["note"]), concert["scope"], target=rule
    )
    enough = graph.rule(
        graph.atom(concert["test"]),
        graph.mention(
            graph.effect("state", concert["effect"]),
            concert["scope"],
            target=need_not_concert,
        ),
    )
    return [
        rule,
        *(
            graph.mention(
                graph.effect("state", note["effect"]), note["relevant"], target=rule
            )
            for note in (omission, completion, capacity)
        ),
        crime,
        need_not_concert,
        enough,
    ]


def _abetment_of_a_different_result(graph: _Graph, passage: _Passage) -> list[Test]:
    comparison = (
        r"the\s+abettor\s+is\s+liable\s+for\s+(?:the\s+act\s+done|the\s+effect\s+caused),\s*"
        r"in\s+the\s+same\s+manner,?\s+and\s+to\s+the\s+same\s+extent,?\s+as\s+if\s+"
    )
    if re.match(r"When\s+an\s+act\s+is\s+abetted\s+and\b", passage.text, re.I):
        wording = passage.match(
            r"(?P<abetment>When\s+an\s+act\s+is\s+abetted)\s+and\s+(?P<different>a\s+different\s+act\s+is\s+done),\s*"
            rf"(?P<effect>{comparison}(?:he|she|the\s+abettor)\s+had\s+directly\s+abetted\s+it):\s*"
            r"(?P<probable>Provided\s+(?:that\s+)?the\s+act\s+done\s+was\s+a\s+probable\s+consequence\s+of\s+the\s+abetment),\s*"
            r"and\s+(?P<committed>was\s+committed)\s+"
            r"(?P<influence>under\s+the\s+influence\s+of\s+the\s+instigation),?\s+or\s+(?P<aid>with\s+the\s+aid)\s+or\s+"
            r"(?P<conspiracy>in\s+pursuance\s+of\s+the\s+conspiracy\s+which\s+constituted\s+the\s+abetment)\."
        )
        criteria = graph.group(
            "all",
            *(
                graph.atom(wording[part])
                for part in ("abetment", "different", "probable")
            ),
            graph.group(
                "any",
                *(
                    graph.atom(wording["committed"], wording[way])
                    for way in ("influence", "aid", "conspiracy")
                ),
            ),
        )
    else:
        wording = passage.match(
            r"(?P<intention>When\s+an\s+act\s+is\s+abetted\s+with\s+the\s+intention\s+on\s+the\s+part\s+of\s+"
            r"the\s+abettor\s+of\s+causing\s+a\s+particular\s+effect),\s*and\s+"
            r"(?P<caused>(?P<liability>an\s+act\s+for\s+which\s+the\s+abettor\s+is\s+liable\s+in\s+consequence\s+of\s+"
            r"the\s+abetment)\s+causes\s+a\s+different\s+effect\s+from\s+that\s+intended\s+by\s+the\s+abettor),\s*"
            rf"(?P<effect>{comparison}(?:he|she|the\s+abettor)\s+had\s+abetted\s+the\s+act\s+with\s+the\s+"
            r"intention\s+of\s+causing\s+that\s+effect),\s*"
            r"(?P<knowledge>provided\s+(?:that\s+)?(?:he|she|the\s+abettor)\s+knew\s+that\s+"
            r"the\s+act\s+abetted\s+was\s+likely\s+to\s+cause\s+that\s+effect)\."
        )
        criteria = graph.group(
            "all",
            graph.atom(wording["intention"]),
            graph.mention(graph.atom(wording["caused"]), wording["liability"]),
            graph.atom(wording["knowledge"]),
        )
    return [
        graph.rule(criteria, graph.effect("state", wording["effect"]), wording=passage)
    ]


def _abetment_of_additional_offence(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<addition>If\s+the\s+act\s+for\s+which\s+the\s+abettor\s+is\s+liable\s+under\s+"
        rf"(?P<section>section\s+{_SECTION_NUMBER})\s+is\s+committed\s+in\s+addition\s+to\s+the\s+act\s+abetted),\s*"
        r"and\s+(?P<distinct>constitutes\s+a\s+distinct\s+offence),\s*"
        r"(?P<effect>the\s+abettor\s+is\s+liable\s+to\s+punishment\s+for\s+each\s+of\s+the\s+offences)\."
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(wording["addition"]), wording["section"]),
                graph.atom(wording["distinct"]),
            ),
            graph.effect("state", wording["effect"]),
            wording=passage,
        )
    ]


def _abetment_with_presence(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<absent>Whenever\s+any\s+person\s+who,\s*if\s+absent,\s*would\s+be\s+liable\s+to\s+be\s+"
        r"punished\s+as\s+an\s+abettor),\s*"
        r"(?P<present>is\s+present\s+when\s+the\s+act\s+or\s+offence\s+for\s+which\s+"
        r"(?:he|she|the\s+person)\s+would\s+be\s+punishable\s+in\s+consequence\s+of\s+the\s+abetment\s+is\s+committed),\s*"
        r"(?P<effect>(?:he|she|the\s+person)\s+shall\s+be\s+deemed\s+to\s+have\s+committed\s+such\s+act\s+or\s+offence)\."
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(wording["absent"]), wording["absent"]),
                graph.atom(wording["present"]),
            ),
            graph.effect("state", wording["effect"]),
            wording=passage,
        )
    ]


def _punishment_for_cited_abetment(graph: _Graph, passage: _Passage) -> list[Test]:
    number = _SECTION_NUMBER
    wording = passage.match(
        r"(?P<abetment>Whoever\s+abets\s+the\s+commission\s+of\s+any\s+of\s+the\s+offences\s+punishable\s+by)\s+"
        rf"(?P<first>section\s+{number})\s+or\s+(?P<second>{number})\s+"
        r"(?P<effect>shall\s+be\s+punished\s+with\s+(?P<penalty>the\s+punishment\s+provided\s+for\s+those\s+offences))\."
    )
    if wording["first"].text.split()[-1].upper() == wording["second"].text.upper():
        raise _Unmatched
    return [
        graph.rule(
            graph.group(
                "any",
                *(
                    graph.mention(
                        graph.atom(wording["abetment"], wording[branch]),
                        wording[branch],
                    )
                    for branch in ("first", "second")
                ),
            ),
            graph.mention(
                graph.effect("require", wording["effect"]), wording["penalty"]
            ),
            wording=passage,
        )
    ]


def _territorial_abetment(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<effect>A\s+person\s+abets\s+an\s+offence\s+within\s+the\s+meaning\s+of\s+"
        r"(?P<code>this\s+(?:Code|Act)))\s+who,?\s+(?P<test>[^.;!?\r\n]+)\."
    )
    test = wording["test"]
    effect = graph.mention(graph.effect("state", wording["effect"]), wording["code"])
    if re.match(r"in\s+", test.text, re.I):
        abroad = test.match(
            rf"(?P<local>in\s+(?P<territory>{_TERRITORY})),\s*"
            r"(?P<foreign>abets\s+the\s+commission\s+of\s+any\s+act\s+"
            r"(?:without\s+and\s+beyond|outside)\s+(?P=territory))\s+"
            r"(?P<hypothetical>which\s+(?P<criminal>would\s+constitute\s+an\s+offence)"
            r"\s+if\s+committed\s+in\s+(?P=territory))"
        )
        return [
            graph.rule(
                graph.group(
                    "all",
                    graph.atom(abroad["local"]),
                    graph.atom(abroad["foreign"]),
                    graph.mention(
                        graph.atom(abroad["hypothetical"]), abroad["criminal"]
                    ),
                ),
                effect,
                wording=passage,
            )
        ]
    home = test.match(
        rf"(?P<offence>abets\s+an\s+offence\s+committed\s+in\s+(?P<territory>{_TERRITORY})),?\s+"
        r"(?P<concession>notwithstanding\s+that\s+any\s+or\s+all\s+of\s+the\s+acts\s+constituting\s+"
        r"the\s+abetment\s+were\s+done\s+outside\s+(?P=territory))"
    )
    ordinary = graph.rule(graph.atom(home["offence"]), effect)
    return [
        ordinary,
        graph.mention(
            graph.effect("state", home["concession"]),
            home["concession"],
            target=ordinary,
            target_excerpt=home["offence"],
        ),
    ]


def _concealment_guard(graph: _Graph, trigger: _Passage) -> Test:
    wording = trigger.match(
        r"Whoever,\s*(?:(?P<actor>being\s+a\s+public\s+servant),\s*)?"
        r"(?P<intent>intending\s+to\s+facilitate),?\s+or\s+"
        r"(?P<knowledge>knowing\s+it\s+to\s+be\s+likely\s+that\s+"
        r"(?:he|she|the\s+person)\s+will\s+thereby\s+facilitate),?\s+"
        r"(?P<offence>the\s+commission\s+of\s+an\s+offence"
        r"(?:\s+(?P<limit>punishable\s+with\s+(?:death\s+or\s+imprisonment\s+for\s+life|imprisonment)))?),\s*"
        r"(?:(?P<duty>the\s+commission\s+of\s+which\s+it\s+is\s+(?:his|her|their)\s+duty\s+"
        r"as\s+such\s+public\s+servant\s+to\s+prevent),\s*)?"
        r"(?P<conceal>voluntarily\s+conceals),\s+(?P<means>by\s+any\s+act\s+or\s+illegal\s+omission),\s*"
        r"(?P<design>the\s+existence\s+of\s+a\s+design\s+to\s+commit\s+such\s+offence),?\s+or\s+"
        r"(?P<falsehood>makes\s+any\s+representation\s+which\s+"
        r"(?:he|she|the\s+person)\s+knows\s+to\s+be\s+false\s+respecting\s+such\s+design)"
    )
    service: tuple[Test, ...]
    if wording.match["actor"]:
        if not wording.match["duty"] or wording.match["limit"]:
            raise _Unmatched
        service = (
            graph.atom(wording["actor"]),
            graph.mention(graph.atom(wording["duty"]), wording["duty"]),
        )
    else:
        if wording.match["duty"] or not wording.match["limit"]:
            raise _Unmatched
        service = ()
    return graph.group(
        "all",
        *service,
        graph.group(
            "any",
            *(
                graph.atom(wording[mode], wording["offence"])
                for mode in ("intent", "knowledge")
            ),
        ),
        graph.group(
            "any",
            graph.atom(wording["conceal"], wording["means"], wording["design"]),
            graph.atom(wording["falsehood"]),
        ),
    )


_CUSTODY_DUTY = (
    r"(?P<duty>legally\s+bound\s+as\s+such\s+public\s+servant)\s+"
    r"(?P<apprehend>to\s+apprehend)\s+or\s+(?P<confine>to\s+keep\s+in\s+confinement)\s+"
    r"(?P<person>any\s+person)"
)
_RESIDUAL_CASE = (
    r"(?P<scope>in\s+any\s+case\s+not\s+provided\s+for\s+in\s+"
    rf"(?P<sections>sections?\s+{_SECTION_NUMBER}(?:\s*,\s*{_SECTION_NUMBER})*,?\s+or\s+{_SECTION_NUMBER}),?\s+or\s+"
    r"in\s+(?P<law>any\s+other\s+law\s+for\s+the\s+time\s+being\s+in\s+force))"
)


def _custody_duty(graph: _Graph, base: _Capture) -> Test:
    return graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(base["duty"], base[way], base["person"]), base["duty"]
            )
            for way in ("apprehend", "confine")
        ),
    )


def _residual_case(graph: _Graph, wording: _Capture) -> Test:
    scope = _external_mentions(graph, graph.atom(wording["scope"]), wording["sections"])
    return graph.mention(scope, wording["law"])


def _residual_custody_conduct(graph: _Graph, passage: _Passage) -> list[Test]:
    preamble, items, _ = _list_parts(passage, ("a", "b"))
    base = preamble.match(
        rf"Whoever,\s*(?P<actor>being\s+a\s+public\s+servant),\s*{_CUSTODY_DUTY}\s+"
        rf"{_RESIDUAL_CASE},\s*(?P<omission>omits\s+to\s+apprehend\s+that\s+person),?\s+or\s+"
        rf"(?P<escape>suffers\s+(?:him|her|them|that\s+person)\s+to\s+escape\s+from\s+confinement),\s*"
        r"(?P<modal>shall\s+be\s+punished)\s*[—–:]"
    )
    rules = []
    for item, fault in zip(
        _list_wording(items, join="or"), ("intentionally", "negligently"), strict=True
    ):
        branch = item.match(
            rf"(?P<fault>if\s+{_COMPARATIVE_PRONOUN}\s+(?:does|do)\s+so\s+{fault}),\s*"
            r"(?P<penalty>with\s+[^.;!?]+)"
        )
        if not is_complete_penalty_effect(
            "shall be punished " + branch["penalty"].text
        ):
            raise _Unmatched
        criteria = graph.group(
            "all",
            graph.atom(base["actor"]),
            _custody_duty(graph, base),
            _residual_case(graph, base),
            graph.group(
                "any", graph.atom(base["omission"]), graph.atom(base["escape"])
            ),
            graph.atom(branch["fault"]),
        )
        rules.append(
            graph.rule(
                criteria, graph.effect("require", base["modal"], branch["penalty"])
            )
        )
    return rules


def _intentional_custody_conduct(graph: _Graph, passage: _Passage) -> list[Test]:
    preamble, items, _ = _list_parts(passage, ("a", "b", "c"))
    base = preamble.match(
        rf"Whoever,\s*(?P<actor>being\s+a\s+public\s+servant),\s*{_CUSTODY_DUTY}\s+"
        r"(?P<person_status>[^;.!?]+?),\s*"
        r"(?P<omission>intentionally\s+omits\s+to\s+apprehend\s+such\s+person),?\s+or\s+"
        r"(?P<escape>intentionally\s+suffers\s+such\s+person\s+to\s+escape),?\s+or\s+"
        r"(?P<aid>intentionally\s+aids\s+such\s+person\s+in\s+)"
        r"(?P<escaping>escaping)\s+or\s+(?P<attempt>attempting\s+to\s+escape)\s+"
        r"(?P<from>from\s+such\s+confinement),\s*(?P<modal>shall\s+be\s+punished)\s*[—–:]"
    )
    person_status = base["person_status"]
    sentenced = person_status.text.casefold().startswith("under")
    if sentenced:
        protected = person_status.match(
            r"(?P<first>under\s+sentence\s+of\s+a\s+court\s+of\s+justice\s+for\s+any\s+offence),?\s+or\s+"
            r"(?P<second>lawfully\s+committed\s+to\s+custody)"
        )
    else:
        protected = person_status.match(
            r"(?P<first>charged\s+with)\s+or\s+(?P<second>liable\s+to\s+be\s+apprehended\s+for)\s+"
            r"(?P<offence>an\s+offence)"
        )

    def condition(tier: _Capture) -> Test:
        status = tuple(
            graph.atom(base["person"], protected[key])
            if sentenced
            else graph.atom(base["person"], protected[key], protected["offence"])
            for key in ("first", "second")
        )
        category = graph.mention(graph.atom(tier["condition"]), tier["condition"])
        if tier.match["committed"]:
            category = graph.group(
                "any",
                category,
                graph.mention(graph.atom(tier["committed"]), tier["committed"]),
            )
        return graph.group(
            "all",
            graph.atom(base["actor"]),
            _custody_duty(graph, base),
            graph.group("any", *status),
            graph.group(
                "any",
                graph.atom(base["omission"]),
                graph.atom(base["escape"]),
                *(
                    graph.atom(base["aid"], base[key], base["from"])
                    for key in ("escaping", "attempt")
                ),
            ),
            category,
        )

    rules = []
    for item, case in zip(
        _list_wording(items, join="or"), ("first", "second", "third"), strict=True
    ):
        tier = _custody_sentence_tier(item, case, sentenced=sentenced)
        term = "shall be punished " + tier["terms"].text
        if not is_complete_penalty_effect(term) and match_life_or_term(term) is None:
            raise _Unmatched
        rules.append(
            graph.rule(
                condition(tier), graph.effect("require", base["modal"], tier["terms"])
            )
        )
        if tier.match["fine"]:
            if match_additional_sanction(tier["fine"].text) is None:
                raise _Unmatched
            rules.append(
                graph.rule(condition(tier), graph.effect("state", tier["fine"]))
            )
    return rules


def _custody_sentence_tier(item: _Passage, case: str, *, sentenced: bool) -> _Capture:
    if sentenced:
        court = r"by\s+a\s+sentence\s+of\s+a\s+court\s+of\s+justice"
        test = {
            "first": r"is\s+under\s+sentence\s+of\s+death",
            "second": (
                rf"is\s+subject,\s*{court},?\s+or\s+by\s+virtue\s+of\s+a\s+commutation\s+"
                r"of\s+such\s+sentence,\s*to\s+imprisonment\s+for\s+a\s+term\s+of\s+"
                r"[1-9]\d*\s+years\s+or\s+upwards"
            ),
            "third": rf"is\s+subject,\s*{court},\s*to\s+imprisonment\s+for\s+a\s+term\s+less\s+than\s+[1-9]\d*\s+years",
        }[case]
    else:
        limit = {
            "first": "death",
            "second": (
                r"imprisonment\s+for\s+life,?\s+or\s+(?:with\s+)?imprisonment\s+"
                r"for\s+a\s+term\s+which\s+may\s+extend\s+to\s+[1-9]\d*\s+years"
            ),
            "third": r"imprisonment\s+for\s+a\s+term\s+less\s+than\s+[1-9]\d*\s+years",
        }[case]
        test = (
            r"was\s+charged\s+with\s+or\s+liable\s+to\s+be\s+apprehended\s+for\s+"
            rf"an\s+offence\s+punishable\s+with\s+{limit}"
        )
    tier = item.match(
        r"(?P<terms>with\s+imprisonment[^.;!?]+?)"
        r"(?:,?\s+and\s+(?P<fine>shall\s+also\s+be\s+liable\s+to\s+[^,.;!?]+))?,\s*"
        r"(?P<condition>if\s+the\s+person\s+in\s+confinement,?\s+or\s+"
        rf"who\s+ought\s+to\s+have\s+been\s+apprehended,\s*{test})"
        r"(?:,?\s+or\s+(?P<committed>if\s+the\s+person\s+was\s+lawfully\s+committed\s+to\s+custody))?"
    )
    if tier.match["committed"] and not sentenced:
        raise _Unmatched
    return tier


def _negligent_escape_from_custody(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"Whoever,\s*(?P<actor>being\s+a\s+public\s+servant),\s*"
        r"(?P<custody>[^;.!?]+?),\s*(?P<escape>negligently\s+suffers\s+such\s+"
        r"(?P<person>prisoner|person)\s+to\s+escape\s+from\s+"
        r"(?:any\s+place\s+of\s+confinement\s+in\s+which\s+such\s+(?P=person)\s+is\s+confined|confinement)),\s*"
        r"(?P<imprisonment>shall\s+be\s+punished\s+with\s+imprisonment[^;.!?]+?)"
        r"(?:,?\s+and\s+(?P<additional>shall\s+also\s+[^;.!?]+))?\."
    )
    person = wording["person"].text.casefold()
    custody = wording["custody"]
    if person == "prisoner":
        role = custody.match(
            r"and\s+(?P<relation>having\s+the\s+custody\s+of\s+any)\s+"
            r"(?P<first>prisoner\s+of\s+State)\s+or\s+(?P<second>prisoner\s+of\s+war)"
        )
    else:
        role = custody.match(
            r"(?P<relation>legally\s+bound\s+as\s+such\s+public\s+servant\s+to\s+keep\s+in\s+confinement\s+any\s+person)\s+"
            r"(?P<charged>charged\s+with)\s+or\s+(?P<convicted>convicted\s+of)\s+"
            r"(?P<offence>any\s+offence),?\s+or\s+(?P<committed>lawfully\s+committed\s+to\s+custody)"
        )

    def condition() -> Test:
        relation = role["relation"]
        if person == "prisoner":
            classes = [
                graph.atom(relation, role[category]) for category in ("first", "second")
            ]
        else:
            classes = [
                graph.mention(graph.atom(relation, *category), relation)
                for category in (
                    (role["charged"], role["offence"]),
                    (role["convicted"], role["offence"]),
                    (role["committed"],),
                )
            ]
        return graph.group(
            "all",
            graph.atom(wording["actor"]),
            graph.group("any", *classes),
            graph.atom(wording["escape"]),
        )

    if wording.match["additional"]:
        return _separate_sanctions(graph, wording, condition)
    sanction = wording["imprisonment"]
    if not is_complete_penalty_effect(sanction.text):
        raise _Unmatched
    return [graph.rule(condition(), graph.effect("require", sanction), wording=passage)]


_RESISTANCE_TO_APPREHENSION = (
    r"(?P<intent>intentionally\s+offers)\s+(?P<resistance>any\s+resistance)\s+"
    r"or\s+(?P<obstruction>illegal\s+obstruction)\s+"
    r"(?P<apprehension>to\s+the\s+lawful\s+apprehension)"
)
_REFLEXIVE = r"(?:himself|herself|themselves)"
_RESCUE_FROM_CUSTODY = (
    r"rescues\s+or\s+attempts\s+to\s+rescue\s+any\s+other\s+person\s+from\s+any\s+custody\s+"
    r"in\s+which\s+that\s+person\s+is\s+lawfully\s+detained"
)


def _apprehension_resistance(
    graph: _Graph, wording: _Capture, *subject: _Passage
) -> Test:
    return graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(
                    wording["intent"], wording[kind], wording["apprehension"], *subject
                ),
                wording["apprehension"],
            )
            for kind in ("resistance", "obstruction")
        ),
    )


def _self_or_residual_resistance(graph: _Graph, passage: _Passage) -> list[Test]:
    marker = _EXPLANATION_SUFFIX.search(passage.text)
    sentence = passage.slice(0, marker.start()) if marker else passage
    penalty = r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    escape = (
        r"(?P<escape>or\s+escapes\s+or\s+attempts\s+to\s+escape\s+from\s+any\s+custody\s+"
        rf"in\s+which\s+{_COMPARATIVE_PRONOUN}\s+(?:is|are)\s+lawfully\s+detained)"
    )
    if marker:
        wording = sentence.match(
            rf"Whoever\s+{_RESISTANCE_TO_APPREHENSION}\s+(?P<self>of\s+{_REFLEXIVE})\s+"
            r"(?P<offence>for\s+any\s+offence)\s+"
            rf"(?P<charged>with\s+which\s+{_COMPARATIVE_PRONOUN}\s+(?:is|are)\s+charged),?\s+or\s+"
            rf"(?P<convicted>of\s+which\s+{_COMPARATIVE_PRONOUN}\s+(?:has|have)\s+been\s+convicted),\s*"
            rf"(?P<full_escape>{escape}\s+for\s+any\s+such\s+offence),\s*{penalty}"
        )
        explanation = passage.slice(marker.start()).match(
            rf"{_EXPLANATION_LABEL}(?P<addition>The\s+punishment\s+in\s+(?P<scope>this\s+section)\s+"
            r"is\s+in\s+addition\s+to\s+(?P<underlying>the\s+punishment\s+for\s+which\s+"
            r"the\s+person\s+to\s+be\s+apprehended\s+or\s+detained\s+in\s+custody\s+was\s+liable\s+"
            rf"for\s+the\s+offence\s+with\s+which\s+{_COMPARATIVE_PRONOUN}\s+(?:was|were)\s+charged\s+or\s+"
            rf"of\s+which\s+{_COMPARATIVE_PRONOUN}\s+(?:was|were)\s+convicted))\."
        )
        condition = graph.group(
            "all",
            _apprehension_resistance(graph, wording, wording["self"]),
            graph.group(
                "any",
                *(
                    graph.atom(wording["offence"], wording[status])
                    for status in ("charged", "convicted")
                ),
            ),
        )
        addition = graph.mention(
            graph.effect("state", explanation["addition"]),
            explanation["scope"],
            unresolved=True,
        )
        notes = [
            graph.mention(addition, explanation["underlying"]),
            graph.ambiguity(
                wording["full_escape"],
                "It is unclear whether intentionally also qualifies escape or attempted escape.",
            ),
        ]
    else:
        wording = sentence.match(
            rf"Whoever,\s*{_RESIDUAL_CASE},\s*{_RESISTANCE_TO_APPREHENSION}\s+"
            rf"(?P<self>of\s+{_REFLEXIVE})\s+or\s+(?P<other>of\s+any\s+other\s+person),\s*"
            rf"{escape},\s*(?P<rescue>or\s+{_RESCUE_FROM_CUSTODY}),\s*{penalty}"
        )
        condition = graph.group(
            "all",
            _residual_case(graph, wording),
            graph.group(
                "any",
                *(
                    _apprehension_resistance(graph, wording, wording[subject])
                    for subject in ("self", "other")
                ),
            ),
        )
        notes = [
            graph.ambiguity(
                wording[route],
                f"It is unclear whether intentionally also qualifies {label}. The residual scope applies to this route.",
            )
            for route, label in (
                ("escape", "escape or attempted escape"),
                ("rescue", "rescue or attempted rescue"),
            )
        ]
    if not is_complete_penalty_effect(wording["penalty"].text):
        raise _Unmatched
    return [graph.rule(condition, graph.effect("require", wording["penalty"])), *notes]


_PUBLIC_SERVANT_CONDUCT = r"Whoever,\s*(?P<actor>being\s+a\s+public\s+servant),\s*"
_PUBLIC_SERVANT_PENALTY = r",\s*(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."


def _public_servant_purposes(graph: _Graph, passage: _Passage) -> Test:
    choices: list[Test] = []
    saving = passage
    if re.match(
        r"(?:intending(?:\s+thereby)?\s+to|with\s+intent\s+to)\s+cause\b",
        passage.text,
        re.I,
    ):
        harm = passage.match(
            r"(?P<intent>(?:intending(?:\s+thereby)?\s+to|with\s+intent\s+to)\s+cause),?\s+or\s+"
            rf"(?P<knowledge>knowing\s+it\s+to\s+be\s+likely\s+that\s+{_COMPARATIVE_PRONOUN}\s+"
            r"(?:will,\s*by\s+such\s+disobedience,\s*|(?:will|may)\s+thereby\s+)cause),?\s+"
            r"(?P<result>injury\s+to\s+any\s+person|loss\s+or\s+injury\s+to\s+the\s+public\s+or\s+to\s+any\s+person)"
            r"(?:,?\s+or\s+(?P<saving>with\s+intent\s+thereby\s+to\s+save\b[^.;!?]+))?"
        )
        choices.extend(
            graph.atom(harm[basis], harm["result"]) for basis in ("intent", "knowledge")
        )
        if not harm.match["saving"]:
            return graph.group("any", *choices)
        saving = harm["saving"]
    relief = saving.match(
        r"(?P<person_intent>(?P<intending>(?:intending|with\s+intent)\s+thereby\s+to)\s+save),?\s+or\s+"
        rf"(?P<person_knowledge>(?P<likely>knowing\s+it\s+to\s+be\s+likely\s+that\s+{_COMPARATIVE_PRONOUN}\s+"
        r"will\s+thereby)\s+save),?\s+"
        r"(?P<person>any\s+person\s+from\s+legal\s+punishment)"
        r"(?:,?\s+or\s+(?P<lesser>subject\s+(?:him|her|them|that\s+person)\s+to\s+a\s+lesser\s+"
        r"punishment\s+than\s+that\s+to\s+which\s+(?:he|she|they|that\s+person)\s+(?:is|are)\s+liable))?,?\s+or\s+"
        r"(?P<property_intent>with\s+intent\s+to\s+save),?\s+or\s+"
        rf"(?P<property_knowledge>knowing\s+that\s+{_COMPARATIVE_PRONOUN}\s+(?:is|are)\s+likely\s+thereby\s+to\s+save),?\s+"
        r"(?P<property>any\s+property\s+from\s+forfeiture\s+or\s+(?:any|other)\s+charge\s+to\s+which\s+it\s+is\s+liable\s+by\s+law)"
    )
    choices.extend(
        graph.atom(relief[key], relief[result])
        for result in ("person", "property")
        for key in (f"{result}_intent", f"{result}_knowledge")
    )
    if relief.match["lesser"]:
        choices.extend(
            graph.atom(relief[basis], relief["lesser"])
            for basis in ("intending", "likely")
        )
    return graph.group("any", *choices)


def _knowing_disobedience_by_public_servant(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    wording = passage.match(
        _PUBLIC_SERVANT_CONDUCT
        + r"(?P<disobeys>knowingly\s+disobeys\s+(?P<direction>any\s+direction\s+of\s+the\s+law\s+as\s+to\s+"
        rf"the\s+way\s+in\s+which\s+{_COMPARATIVE_PRONOUN}\s+(?:is|are)\s+to\s+conduct\s+"
        r"(?:himself|herself|themselves)\s+as\s+such\s+public\s+servant)),\s*"
        r"(?P<purpose>[^.;!?]+?)" + _PUBLIC_SERVANT_PENALTY
    )
    if not is_complete_penalty_effect(wording["penalty"].text):
        raise _Unmatched
    criteria = graph.group(
        "all",
        graph.atom(wording["actor"]),
        graph.mention(graph.atom(wording["disobeys"]), wording["direction"]),
        _public_servant_purposes(graph, wording["purpose"]),
    )
    return [
        graph.rule(
            criteria, graph.effect("require", wording["penalty"]), wording=passage
        )
    ]


def _incorrect_record_by_public_servant(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        _PUBLIC_SERVANT_CONDUCT
        + r"and\s+(?P<assignment>being,\s*as\s+such\s+public\s+servant,\s*charged\s+with)\s+"
        r"(?P<duty>the\s+preparation(?:\s+or\s+translation)?)\s+"
        r"(?P<object>of\s+any\s+(?:document\s+or\s+electronic\s+record|record\s+or\s+other\s+writing)),\s*"
        r"(?P<frames>frames)(?:\s+or\s+(?P<translates>translates))?\s+"
        r"(?P<work>that\s+(?:document\s+or\s+electronic\s+record|record\s+or\s+writing))\s+"
        rf"(?P<manner>in\s+a\s+manner\s+which\s+{_COMPARATIVE_PRONOUN})\s+"
        r"(?P<knows>knows|know)(?:\s+or\s+(?P<believes>believes|believe))?\s+"
        r"(?P<incorrect>to\s+be\s+incorrect),\s*(?P<purpose>[^.;!?]+?)"
        + _PUBLIC_SERVANT_PENALTY
    )
    if not is_complete_penalty_effect(wording["penalty"].text) or (
        "document" in wording["object"].text.casefold()
    ) != ("document" in wording["work"].text.casefold()):
        raise _Unmatched
    assignment = graph.mention(
        graph.atom(wording["assignment"], wording["duty"], wording["object"]),
        wording["assignment"],
    )
    acts = [
        graph.mention(
            graph.atom(wording[verb], wording["work"]),
            wording["work"],
            target=assignment,
        )
        for verb in ("frames", "translates")
        if wording.match[verb]
    ]
    fault = [
        graph.atom(wording["manner"], wording[basis], wording["incorrect"])
        for basis in ("knows", "believes")
        if wording.match[basis]
    ]
    criteria = graph.group(
        "all",
        graph.atom(wording["actor"]),
        assignment,
        graph.group("any", *acts) if len(acts) > 1 else acts[0],
        graph.group("any", *fault) if len(fault) > 1 else fault[0],
        _public_servant_purposes(graph, wording["purpose"]),
    )
    return [
        graph.rule(
            criteria, graph.effect("require", wording["penalty"]), wording=passage
        )
    ]


def _unlawful_judicial_determination(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        rf"Whoever,\s*(?P<actor>being\s+a\s+public\s+servant),\s*{_CORRUPTION_OR_INJURY},\s*"
        r"(?P<makes>makes)\s+or\s+(?P<pronounces>pronounces)\s+"
        r"(?P<proceeding>in\s+any\s+stage\s+of\s+a\s+judicial\s+proceeding),?\s+"
        r"(?P<determination>any\s+report,\s*order,\s*verdict,?\s+or\s+decision)\s+"
        rf"(?P<knowledge>which\s+{_COMPARATIVE_PRONOUN}\s+(?:knows|know)\s+to\s+be\s+contrary\s+to\s+law),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(wording["penalty"].text):
        raise _Unmatched
    condition = graph.group(
        "all",
        graph.atom(wording["actor"]),
        _corruption_or_injury(graph, wording),
        graph.group(
            "any",
            *(
                graph.atom(
                    wording[way], wording["proceeding"], wording["determination"]
                )
                for way in ("makes", "pronounces")
            ),
        ),
        graph.mention(graph.atom(wording["knowledge"]), wording["knowledge"]),
    )
    return [
        graph.rule(
            condition, graph.effect("require", wording["penalty"]), wording=passage
        )
    ]


def _resistance_with_penalty_tiers(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, items, _ = _list_parts(passage, ("a", "b", "c", "d", "e"))
    base = lead.match(
        rf"Whoever\s+{_RESISTANCE_TO_APPREHENSION}\s+"
        r"(?P<person>of\s+any\s+other\s+person\s+for\s+an\s+offence),\s+"
        rf"(?P<rescue>or\s+{_RESCUE_FROM_CUSTODY}\s+for\s+an\s+offence)\s*[—–:]"
    )
    basic, *tiers = _list_wording(items, join="or")
    if not is_complete_penalty_effect(basic.text):
        raise _Unmatched
    rules = []
    charge = r"is\s+charged\s+with\s+or\s+liable\s+to\s+be\s+apprehended\s+for\s+an\s+offence\s+punishable\s+with"
    for item, test in zip(
        tiers,
        (
            rf"{charge}\s+imprisonment\s+for\s+life\s+or\s+imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+to\s+[1-9]\d*\s+years",
            rf"{charge}\s+death",
            r"is\s+liable,\s*under\s+the\s+sentence\s+of\s+a\s+court\s+of\s+justice,?\s+or\s+"
            r"by\s+virtue\s+of\s+a\s+commutation\s+of\s+such\s+a\s+sentence,\s*"
            r"to\s+imprisonment\s+for\s+a\s+term\s+of\s+[1-9]\d*\s+years\s+or\s+upwards",
            r"is\s+under\s+sentence\s+of\s+death",
        ),
        strict=True,
    ):
        tier = item.match(
            r"(?P<test>if\s+the\s+person\s+to\s+be\s+apprehended,?\s+or\s+(?:the\s+person\s+)?rescued,?\s+"
            rf"or\s+attempted\s+to\s+be\s+rescued,\s*{test}),\s*"
            r"(?P<imprisonment>shall\s+be\s+punished\s+with\s+[^.;!?]+?),?\s+and\s+"
            r"(?P<additional>shall\s+also\s+be\s+liable\s+to\s+[^.;!?]+)"
        )

        def condition() -> Test:
            return graph.group(
                "all",
                _apprehension_resistance(graph, base, base["person"]),
                graph.mention(graph.atom(tier["test"]), tier["test"]),
            )

        rules.extend(_separate_sanctions(graph, tier, condition))
    return [
        *rules,
        graph.ambiguity(
            base["rescue"],
            "It is unclear whether intentionally also qualifies rescue or attempted rescue.",
        ),
        graph.ambiguity(
            basic,
            "The opening penalty has no separate condition. Its relationship to the later conditional penalties is unresolved.",
        ),
    ]


def _concealment_to_facilitate_design(graph: _Graph, passage: _Passage) -> list[Test]:
    word = _COMPARATIVE_NOUN
    wording = passage.match(
        r"Whoever\s+(?P<act>by\s+any\s+act),?\s+or\s+"
        r"(?P<omission>by\s+any\s+illegal\s+omission),?\s+"
        rf"(?P<conceals>conceals\s+the\s+existence\s+of\s+a\s+design\s+to\s+{word}\s+"
        rf"(?P<object>{word})(?:\s+against\s+the\s+{word}(?:\s+{word}){{0,2}})?),\s*"
        r"(?P<intent>intending\s+by\s+such\s+concealment\s+to\s+facilitate),?\s+or\s+"
        r"(?P<knowledge>knowing\s+it\s+to\s+be\s+likely\s+that\s+such\s+concealment\s+will\s+facilitate),?\s+"
        rf"(?P<outcome>the\s+{word}\s+of\s+such\s+(?P=object)),\s*"
        r"(?P<imprisonment>shall\s+be\s+punished\s+with\s+imprisonment[^;.!?\r\n]+?),\s*"
        r"and\s+(?P<additional>shall\s+also\s+[^;.!?\r\n]+)\."
    )
    if re.search(
        r"\b(?:if|unless|when|and|or|by|without|except)\b",
        wording["conceals"].text,
        re.I,
    ):
        raise _Unmatched

    def condition() -> Test:
        means = graph.group(
            "any",
            graph.atom(wording["act"]),
            graph.mention(graph.atom(wording["omission"]), wording["omission"]),
        )
        fault = graph.group(
            "any",
            *(
                graph.atom(wording[mode], wording["outcome"])
                for mode in ("intent", "knowledge")
            ),
        )
        return graph.group("all", means, graph.atom(wording["conceals"]), fault)

    return _separate_sanctions(graph, wording, condition)


_CONCEALMENT_COMMISSION = (
    r"(?P<trigger>Whoever,\s*[^;.!?\r\n]+?),\s*"
    r"(?P<modal>shall),\s*(?P<committed>if\s+(?:that|the)\s+offence\s+is\s+committed),\s*"
)


def _conditional_custody_and_common_fine(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    wording = passage.match(
        _CONCEALMENT_COMMISSION
        + r"(?P<first>(?P<verb>be\s+punished)\s+with\s+imprisonment[^,;:.!?\r\n]+),?\s+or,\s*"
        r"(?P<not_committed>if\s+the\s+offence\s+is\s+not\s+committed),\s*"
        r"(?P<second>with\s+imprisonment[^,;:.!?\r\n]+)\s*:\s*and,\s*"
        r"(?P<either>in\s+either\s+case),\s*(?P<fine>shall\s+also\s+be\s+liable\s+to\s+[^.;!?\r\n]+)\."
    )
    if (
        not is_complete_penalty_effect("shall " + wording["first"].text)
        or not is_complete_penalty_effect("shall be punished " + wording["second"].text)
        or match_additional_sanction(wording["fine"].text) is None
    ):
        raise _Unmatched

    def guard(*arms: str) -> Test:
        criteria = tuple(graph.atom(wording[arm]) for arm in arms)
        criterion = (
            criteria[0]
            if len(criteria) == 1
            else graph.group("any", *criteria, wording=(wording["either"],))
        )
        return graph.group(
            "all", _concealment_guard(graph, wording["trigger"]), criterion
        )

    return [
        graph.rule(
            guard("committed"),
            graph.effect("require", wording["modal"], wording["first"]),
        ),
        graph.rule(
            guard("not_committed"),
            graph.effect(
                "require", wording["modal"], wording["verb"], wording["second"]
            ),
        ),
        graph.rule(
            guard("committed", "not_committed"),
            graph.effect("state", wording["fine"]),
        ),
    ]


def _conditional_fractions_and_fine(graph: _Graph, passage: _Passage) -> list[Test]:
    fraction = r"one[-‐‑](?:half|third|fourth|fifth|sixth|eighth|tenth)"
    wording = passage.match(
        _CONCEALMENT_COMMISSION
        + r"(?P<verb>be\s+punished\s+with\s+imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend)\s+"
        rf"(?P<first>to\s+{fraction}),\s*and\s+"
        r"(?P<not_committed>if\s+the\s+offence\s+is\s+not\s+committed),\s*"
        rf"(?P<second>to\s+{fraction})\s+"
        r"(?P<term>of\s+the\s+longest\s+term\s+provided\s+for\s+that\s+offence);\s*"
        r"(?P<choice>or\s+with\s+such\s+fine\s+as\s+is\s+provided\s+for\s+the\s+offence,\s*"
        r"or\s+with\s+both)\."
    )
    rules = []
    for criterion, duration in (("committed", "first"), ("not_committed", "second")):
        term = graph.effect(
            "require",
            *(wording[part] for part in ("modal", "verb", duration, "term", "choice")),
        )
        for dependency in ("term", "choice"):
            graph.mention(term, wording[dependency])
        rules.append(
            graph.rule(
                graph.group(
                    "all",
                    _concealment_guard(graph, wording["trigger"]),
                    graph.atom(wording[criterion]),
                ),
                term,
            )
        )
    return rules


def _conditional_sentencing_with_intervening_tier(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    fraction = r"one[-‐‑](?:half|third|fourth|fifth|sixth|eighth|tenth)"
    prison = r"be\s+punished\s+with\s+imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+to\s+"
    related = (
        r"of\s+the\s+longest\s+term\s+provided\s+for\s+that\s+offence"
        r",\s*or\s+with\s+such\s+fine\s+as\s+is\s+provided\s+for\s+(?:the|that)\s+offence,\s*or\s+with\s+both"
    )
    fixed_term = r"[1-9][0-9]{0,2}\s+years?"
    extra = r"also\s+be\s+liable\s+to\s+fine"
    capital = r"punishable\s+with\s+death\s+or\s+imprisonment\s+for\s+life"
    wording = passage.match(
        _CONCEALMENT_COMMISSION + rf"(?P<ordinary>{prison}{fraction}\s+{related});\s*"
        rf"(?P<unresolved>or,?\s+if\s+(?:the|that)\s+offence\s+is\s+{capital},\s*"
        rf"{prison}{fixed_term},\s*and\s+{extra};)\s*"
        r"or,?\s+(?P<not_committed>if\s+(?:the|that)\s+offence\s+is\s+not\s+committed),\s*"
        rf"(?P<otherwise>(?P<modal2>shall)\s+{prison}{fraction}(?:\s+part)?\s+{related});\s*"
        rf"(?P<override>or,?\s+(?P<not_committed_capital>if\s+(?:the|that)\s+offence\s+not\s+committed\s+is\s+{capital})),\s*"
        rf"(?P<fixed>{prison}{fixed_term}),\s*and\s+(?P<fine>{extra})\."
    )
    if not re.match(
        r"Whoever,\s*being\s+a\s+public\s+servant,", wording["trigger"].text, re.I
    ):
        raise _Unmatched

    def schedule(criterion: str, effect: Test) -> Test:
        return graph.rule(
            graph.group(
                "all",
                _concealment_guard(graph, wording["trigger"]),
                graph.atom(wording[criterion]),
            ),
            effect,
        )

    def linked_formula(kind: str, *parts: _Passage) -> Test:
        basis = wording[kind].match(
            rf"(?:shall\s+)?{prison}{fraction}(?:\s+part)?\s+"
            r"(?P<term>of\s+the\s+longest\s+term\s+provided\s+for\s+that\s+offence),\s*"
            r"(?P<choice>or\s+with\s+such\s+fine\s+as\s+is\s+provided\s+for\s+(?:the|that)\s+offence,\s*or\s+with\s+both)"
        )
        effect = graph.effect("require", *parts, wording[kind])
        return graph.mention(graph.mention(effect, basis["term"]), basis["choice"])

    initial = schedule("committed", linked_formula("ordinary", wording["modal"]))
    non_committed = schedule("not_committed", linked_formula("otherwise"))
    return [
        initial,
        graph.ambiguity(
            wording["unresolved"],
            "This alternative gives a fixed term and fine liability. It does not state whether the preceding commission condition also applies, so its relationship to the relative term is unresolved.",
        ),
        graph.exception(
            non_committed,
            wording["override"],
            graph.atom(wording["not_committed_capital"]),
        ),
        schedule(
            "not_committed_capital",
            graph.effect("require", wording["modal2"], wording["fixed"]),
        ),
        schedule(
            "not_committed_capital",
            graph.effect("state", wording["modal2"], wording["fine"]),
        ),
    ]


_ARMED_FORCES = (
    rf"the\s+(?P<territory>{_TERRITORY})\s+Armed\s+Forces\s+or\s+"
    r"any\s+visiting\s+forces\s+lawfully\s+present\s+in\s+(?P=territory)"
)
_COVERED_SERVICEMAN = (
    rf"(?:an|any)\s+officer\s+or\s+(?:a|any)\s+serviceman\s+in\s+{_ARMED_FORCES}"
)


def _military_assault_or_desertion_penalty(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    wording = passage.match(
        r"(?P<conduct>Whoever\s+(?P<act>abets\s+(?:an\s+assault\s+by|the\s+desertion\s+of))\s+"
        rf"{_COVERED_SERVICEMAN}),?\s+"
        r"(?:(?P<officer>on\s+any\s+superior\s+officer\s+being\s+in\s+the\s+execution\s+of\s+(?:his|her|their)\s+office),\s+)?"
        r"(?P<modal>shall)(?:,\s*(?P<result>if\s+such\s+assault\s+(?:be|is)\s+committed\s+"
        r"in\s+consequence\s+of\s+that\s+abetment),)?\s+"
        r"(?P<sentence>be\s+punished\s+with\s+[^.!?;\r\n]+?)"
        r"(?:,\s*and\s+(?P<additional>shall\s+also\s+be\s+liable\s+to\s+[^.!?;\r\n]+))?\."
    )
    assault = re.search(r"\bassault\b", wording["act"].text, re.I) is not None
    if assault != bool(wording.match["officer"]) or (
        wording.match["result"] and not assault
    ):
        raise _Unmatched
    custody = wording["sentence"]
    if not is_complete_penalty_effect("shall " + custody.text):
        raise _Unmatched
    if (
        wording.match["additional"]
        and match_additional_sanction(wording["additional"].text) is None
    ):
        raise _Unmatched

    def guard() -> Test:
        abetment = graph.mention(graph.atom(wording["conduct"]), wording["act"])
        if not assault:
            return abetment
        requirements = [abetment, graph.atom(wording["officer"])]
        if wording.match["result"]:
            requirements.append(graph.atom(wording["result"]))
        return graph.group("all", *requirements)

    penalty = (
        graph.effect("require", wording["modal"], custody)
        if wording.match["result"]
        else graph.effect(
            "require",
            passage.slice(wording.match.start("modal"), wording.match.end("sentence")),
        )
    )
    rules = [graph.rule(guard(), penalty)]
    if wording.match["additional"]:
        rules.append(graph.rule(guard(), graph.effect("state", wording["additional"])))
    return rules


def _resulting_mutiny_penalty(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<conduct>Whoever\s+(?P<act>abets\s+the\s+committing\s+of\s+mutiny)\s+by\s+"
        rf"{_COVERED_SERVICEMAN}),?\s+"
        r"(?P<modal>shall),\s*(?P<result>if\s+mutiny\s+(?:be|is)\s+committed\s+in\s+consequence\s+of\s+that\s+abetment),\s*"
        r"(?P<sentence>be\s+punished\s+with\s+death\s+or\s+with\s+imprisonment\s+for\s+life,\s*"
        r"or\s+with\s+imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+to\s+[1-9]\d{0,2}\s+years?),\s*"
        r"and\s+(?P<additional>shall),\s*(?P<not_capital>if\s+(?:he|she|the\s+person)\s+is\s+not\s+"
        r"sentenced\s+to\s+death\s+or\s+imprisonment\s+for\s+life),\s*"
        r"(?P<fine>also\s+be\s+liable\s+to\s+(?:a\s+)?fine)\."
    )

    def guard() -> tuple[Test, Test]:
        return (
            graph.mention(graph.atom(wording["conduct"]), wording["act"]),
            graph.atom(wording["result"]),
        )

    return [
        graph.rule(
            graph.group("all", *guard()),
            graph.effect("require", wording["modal"], wording["sentence"]),
        ),
        graph.rule(
            graph.group("all", *guard(), graph.atom(wording["not_capital"])),
            graph.effect("state", wording["additional"], wording["fine"]),
        ),
    ]


def _harbouring_with_alternative_purposes(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    marker = _EXPLANATION_SUFFIX.search(passage.text)
    if marker is None:
        raise _Unmatched
    sentence = passage.slice(0, marker.start())
    word = r"[^\W\d_]+(?:[-‐‑][^\W\d_]+)*"
    name = rf"{word}(?:\s+{word}){{0,2}}?"
    offences = rf"{name}\s+or\s+{name}"
    wording = sentence.match(
        r"Whoever,\s*(?P<knowing>knowing)\s+or\s+(?P<belief>having\s+reason\s+to\s+believe)\s+"
        r"(?P<people>that\s+any\s+persons)\s+(?P<future>are\s+about\s+to\s+commit)\s+or\s+"
        rf"(?P<past>have\s+recently\s+committed)\s+(?P<offence>{offences}),\s*"
        r"(?P<conduct>(?P<harbour>harbours)\s+them\s+or\s+any\s+of\s+them)\s+"
        r"(?P<intent>with\s+the\s+intention)\s+"
        rf"(?P<facilitate>of\s+facilitating\s+the\s+commission\s+of\s+such\s+(?P<target>{offences}))\s+or\s+"
        r"(?P<screen>of\s+screening\s+them\s+or\s+any\s+of\s+them\s+from\s+punishment),\s*"
        r"(?P<imprisonment>shall\s+be\s+punished\s+with\s+imprisonment[^.;!?]+?),?\s+and\s+"
        r"(?P<additional>shall\s+also\s+be\s+liable\s+to\s+[^.;!?]+)\."
    )
    note = passage.slice(marker.start()).match(
        rf"{_EXPLANATION_LABEL}(?P<region>For\s+the\s+purpose\s+of\s+(?P<here>this\s+section)\s+"
        rf"it\s+is\s+immaterial\s+whether\s+the\s+(?P<target>{offences})\s+is\s+intended\s+to\s+be\s+committed\s+"
        rf"or\s+has\s+been\s+committed\s+within\s+or\s+without\s+{_TERRITORY})\."
    )
    names = [
        re.sub(r"[‐‑]", "-", phrase.text.casefold()).split()
        for phrase in (wording["offence"], wording["target"], note["target"])
    ]
    if (
        names[0] != names[1]
        or names[0] != names[2]
        or names[0].count("or") != 1
        or any(word in {"and", "if", "where", "unless", "which"} for word in names[0])
    ):
        raise _Unmatched

    def condition() -> Test:
        awareness = graph.group(
            "any",
            *(
                graph.atom(
                    wording[basis], wording["people"], wording[time], wording["offence"]
                )
                for basis in ("knowing", "belief")
                for time in ("future", "past")
            ),
        )
        purpose = graph.group(
            "any",
            *(
                graph.atom(wording["intent"], wording[reason])
                for reason in ("facilitate", "screen")
            ),
        )
        return graph.group(
            "all",
            awareness,
            graph.mention(graph.atom(wording["conduct"]), wording["harbour"]),
            purpose,
        )

    sanctions = _separate_sanctions(graph, wording, condition)
    boundary = graph.effect("state", note["region"])
    for rule in sanctions:
        graph.mention(boundary, note["here"], target=rule)
    return [*sanctions, boundary]


def _harbouring_deserter_penalty(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"Whoever\s+(?P<knowing>knowing)\s+or\s+(?P<suspicion>having\s+reason\s+to\s+believe)\s+"
        rf"(?P<desertion>that\s+{_COVERED_SERVICEMAN}\s+has\s+deserted),\s*"
        r"(?P<harbour>harbours\s+such\s+officer\s+or\s+serviceman)\s+"
        r"(?P<intent>with\s+the\s+intention\s+of\s+preventing\s+the\s+officer\s+or\s+serviceman\s+from\s+being\s+apprehended),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.!?;\r\n]+)\."
    )
    if not is_complete_penalty_effect(wording["penalty"].text):
        raise _Unmatched
    awareness = graph.group(
        "any",
        *(
            graph.atom(wording[mode], wording["desertion"])
            for mode in ("knowing", "suspicion")
        ),
    )
    return [
        graph.rule(
            graph.group(
                "all",
                awareness,
                graph.atom(wording["harbour"]),
                graph.atom(wording["intent"]),
            ),
            graph.effect("require", wording["penalty"]),
            wording=passage,
        )
    ]


def _concealment_despite_ignorance(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<actor>The\s+master\s+or\s+person\s+in\s+charge\s+of\s+a\s+merchant\s+vessel),\s*"
        rf"(?P<concealed>on\s+board\s+of\s+which\s+any\s+deserter\s+from\s+{_ARMED_FORCES}\s+is\s+concealed),\s*"
        r"(?P<modal>shall),\s*(?P<ignorance>though\s+ignorant\s+of\s+such\s+concealment),\s*"
        r"(?P<fine>be\s+punished\s+with\s+[^;.!?\r\n]+?),\s*"
        r"(?P<criterion>if\s+(?:he|she|the\s+person)\s+might\s+have\s+known\s+of\s+such\s+concealment),\s*"
        r"(?P<neglect>but\s+for\s+some\s+neglect\s+of\s+(?:his|her|their)\s+duty\s+as\s+such\s+master\s+or\s+person\s+in\s+charge),\s*or\s+"
        r"(?P<discipline>but\s+for\s+some\s+want\s+of\s+discipline\s+on\s+board\s+of\s+the\s+vessel)\."
    )
    if not is_complete_penalty_effect("shall " + wording["fine"].text):
        raise _Unmatched
    test = graph.group(
        "all",
        graph.atom(wording["actor"], wording["concealed"]),
        graph.group(
            "any",
            *(
                graph.atom(wording["criterion"], wording[cause])
                for cause in ("neglect", "discipline")
            ),
        ),
    )
    fine = graph.effect("require", wording["modal"], wording["fine"])
    rule = graph.rule(test, fine, wording=passage)
    return [
        rule,
        graph.mention(
            graph.effect("state", wording["ignorance"]),
            wording["ignorance"],
            target=rule,
            target_excerpt=wording["fine"],
        ),
    ]


def _comparative_inclusion(
    graph: _Graph, passage: _Passage, operative: Test, antecedent: _Passage
) -> Test:
    category = antecedent.match(rf"any\s+such\s+({_COMPARATIVE_RECORD})")[1]
    term = r"\s+".join(re.escape(word) for word in category.text.split())
    identifier = r"[1-9]\d{0,3}[A-Z]*"
    wording = passage.match(
        rf"{_EXPLANATION_LABEL}(?P<test>an?\s+{term}\s+(?:which|that)\s+is\s+inadmissible\s+"
        r"(?:merely|solely)\s+(?:(?:upon|on)\s+the\s+ground\s+of|because\s+of)\s+"
        r"(?:some|an?)\s+(?:(?:formal|procedural|technical)\s+)?(?:informality|irregularity|defect))"
        rf",?\s+(?P<effect>is\s+an?\s+{term}\s+within\s+the\s+meaning\s+of\s+"
        rf"(?P<scope>this\s+section|section\s+{identifier}|sections\s+{identifier}"
        rf"(?:\s*,\s*{identifier})*,?\s+and\s+{identifier}))\."
    )
    effect = graph.effect("state", wording["effect"])
    scope = wording["scope"]
    if re.fullmatch(r"this\s+section", scope.text, re.I):
        graph.mention(effect, scope, target=operative, target_excerpt=antecedent)
    else:
        header = _HEADING.match(
            graph.source.text.lstrip().removeprefix("\ufeff").lstrip()
        )
        current = header["section"].upper() if header else None
        citations = list(re.finditer(identifier, scope.text, re.I))
        if len({citation[0].upper() for citation in citations}) != len(citations):
            raise _Unmatched
        start = 0
        for citation in citations:
            target = operative if citation[0].upper() == current else None
            graph.mention(
                effect,
                scope.slice(start, citation.end()),
                target=target,
                target_excerpt=antecedent if target else None,
                unresolved=current is None,
            )
            start = citation.end()
    return graph.rule(graph.atom(wording["test"]), effect, wording=passage)


def _comparative_punishment(graph: _Graph, passage: _Passage) -> list[Test]:
    explanation = _EXPLANATION_SUFFIX.search(passage.text)
    sentence = passage.slice(0, explanation.start()) if explanation else passage
    clause = sentence.match(
        r"(?P<trigger>Whoever(?:,\s*|\s+)[^.;!?]+?)\s*,?\s+(?P<modal>shall)"
        r"(?:,\s*(?P<scope>(?:if|where)\s+[^,.;!?]+),\s*|\s+)"
        r"(?P<punishment>be\s+punished\s+in\s+the\s+same\s+manner\s+as\s+if\s+"
        rf"(?P<comparator>{_COMPARATIVE_PRONOUN}\s+[^,.;:!?]+))\."
    )
    comparator = clause["comparator"]
    if re.search(
        r"\b(?:and|if|where|when|unless|except|despite|otherwise|subject\s+to|provided|"
        r"may|must|shall|also|only|however|with\s+(?:a\s+)?(?:fine|imprisonment|caning))\b",
        comparator.text,
        re.IGNORECASE,
    ):
        raise _Unmatched
    antecedent = None
    if clause.match["scope"]:
        test = _residual_punishment_guard(graph, clause["trigger"], clause["scope"])
        effect = graph.effect("require", clause["modal"], clause["punishment"])
    else:
        trigger = clause["trigger"]
        if re.match(r"Whoever,\s*being\s+within\b", trigger.text, re.I):
            abroad = trigger.match(
                rf"Whoever,\s*being\s+(?P<actor>within\s+(?P<place>{_TERRITORY})),\s*"
                r"(?P<abetment>abets\s+the\s+(?P<conduct>[^\W\d_]+)\s+of\s+any\s+(?P<object>[^\W\d_]+)\s+"
                r"(?:out\s+of|outside)\s+(?P=place))"
            )
            act = re.escape(abroad["conduct"].text)
            item = re.escape(abroad["object"].text)
            place = r"\s+".join(map(re.escape, abroad["place"].text.split()))
            comparator.match(
                rf"{_COMPARATIVE_PRONOUN}\s+abetted\s+the\s+{act}\s+of\s+such\s+{item}\s+within\s+{place}"
            )
            test = graph.group(
                "all", graph.atom(abroad["actor"]), graph.atom(abroad["abetment"])
            )
        elif re.match(r"Whoever\s+issues\b", trigger.text, re.I):
            test = _issue_or_sign_false_record(graph, trigger)
        elif re.match(r"Whoever,\s+in\s+any\b", trigger.text, re.I):
            test = _make_false_declaration(graph, trigger)
        else:
            test, antecedent = _use_with_fault(graph, trigger)
        effect = graph.effect(
            "require", sentence.slice(clause.match.start("modal"), -1)
        )
    # the comparator supplies the sentencing basis, never an element of the trigger
    rule = graph.rule(test, graph.mention(effect, comparator), wording=sentence)
    if not explanation:
        return [rule]
    if antecedent is None:
        raise _Unmatched
    return [
        rule,
        _comparative_inclusion(
            graph, passage.slice(explanation.start()), rule, antecedent
        ),
    ]


_REPORTING_OFFENCE = (
    r"(?P<knowing>knowing)\s+or\s+(?P<belief>having\s+reason\s+to\s+believe)\s+"
    r"(?P<offence>that\s+(?:an|any)\s+offence"
    rf"(?:\s+punishable\s+under\s+sections?\s+{_PROVISION_CITATION}"
    rf"(?:\s*,\s*{_PROVISION_CITATION})*(?:,?\s+or\s+{_PROVISION_CITATION})?)?"
    r"\s+has\s+been\s+committed)"
)


def _reporting_offence_awareness(graph: _Graph, wording: _Capture) -> Test:
    offence = wording["offence"]
    return graph.group(
        "any",
        *(
            _external_mentions(graph, graph.atom(wording[route], offence), offence)
            for route in ("knowing", "belief")
        ),
    )


def _consideration_for_screening(graph: _Graph, passage: _Passage) -> list[Test]:
    marker = re.search(r"(?<=\.)\s+Exceptions?\.[^\S\r\n]*[—–]\s*", passage.text, re.I)
    rule_text = passage.slice(0, marker.start()) if marker else passage
    lead, items, _ = _list_parts(rule_text, ("a", "b", "c"))
    wording = lead.match(
        r"Whoever\s+(?P<acts>[^.;!?]+?),\s*(?P<consideration>in\s+consideration)\s+"
        r"(?P<concealing>of\s+(?:his|her|their|that\s+person[’']s)\s+concealing\s+an\s+offence),?\s+or\s+"
        r"(?P<screening>of\s+(?:his|her|their|that\s+person[’']s)\s+screening\s+any\s+person\s+"
        r"from\s+legal\s+punishment\s+for\s+any\s+offence),?\s+or\s+"
        r"(?P<inaction>of\s+(?:his|her|their|that\s+person[’']s)\s+not\s+proceeding\s+against\s+any\s+person\s+"
        r"for\s+the\s+purpose\s+of\s+bringing\s+(?:him|her|them|that\s+person)\s+to\s+legal\s+punishment),\s*"
        r"(?P<modal>shall)\s*[—–:]"
    )
    actions = wording["acts"]
    taking = re.match(r"accepts\b", actions.text, re.I) is not None
    if taking:
        choices = actions.match(
            r"(?P<accepts>accepts),?\s+or\s+(?P<agreement>agrees\s+to\s+accept),?\s+or\s+"
            r"(?P<attempt>attempts\s+to\s+obtain)\s+"
            r"(?P<gratification>any\s+gratification\s+for\s+(?:himself|herself|themselves)\s+or\s+any\s+other\s+person),?\s+or\s+"
            r"(?P<return>any\s+restitution\s+of\s+property\s+to\s+(?:himself|herself|themselves)\s+or\s+any\s+other\s+person)"
        )
    else:
        choices = actions.match(
            r"(?P<gives>gives)\s+or\s+(?P<causes>causes),?\s+or\s+"
            r"(?P<offers>offers)\s+or\s+(?P<agrees>agrees)\s+"
            r"(?P<give>to\s+give)\s+or\s+(?P<cause>cause),?\s+"
            r"(?P<gratification>any\s+gratification\s+to\s+any\s+person),?\s+"
            r"(?P<return>or\s+to\s+restore\s+or\s+cause\s+the\s+restoration\s+of\s+any\s+property\s+to\s+any\s+person)"
        )

    def conduct() -> Test:
        if taking:
            paths = [
                graph.atom(choices[act], choices[object_])
                for act in ("accepts", "agreement", "attempt")
                for object_ in ("gratification", "return")
            ]
        else:
            paths = [
                graph.atom(choices[act], choices["gratification"])
                for act in ("gives", "causes")
            ] + [
                graph.atom(choices[act], choices[effect], choices["gratification"])
                for act in ("offers", "agrees")
                for effect in ("give", "cause")
            ]
        reason = graph.group(
            "any",
            *(
                graph.atom(wording["consideration"], wording[route])
                for route in ("concealing", "screening", "inaction")
            ),
        )
        return graph.group("all", graph.group("any", *paths), reason)

    rules = _offence_class_penalties(graph, items, conduct, wording["modal"])
    if marker:
        exception = passage.slice(marker.end()).match(
            rf"(?P<cue>(?P<first>Sections\s+(?P<first_number>{_SECTION_NUMBER}))\s+and\s+"
            rf"(?P<second>{_SECTION_NUMBER})\s+do\s+not\s+extend\s+to)\s+"
            r"(?P<test>any\s+case\s+in\s+which\s+the\s+offence\s+may\s+lawfully\s+be\s+compounded)\."
        )
        heading = _HEADING.match(graph.source.text.removeprefix("\ufeff").lstrip())
        selected = heading["section"].casefold() if heading else None
        subjects = (
            (exception["first_number"].text.casefold(), exception["first"]),
            (exception["second"].text.casefold(), exception["second"]),
        )
        if selected in {label for label, _ in subjects}:
            excluded = []
            for rule in rules:
                test = graph.mention(graph.atom(exception["test"]), exception["test"])
                for label, cite in subjects:
                    graph.mention(
                        test, cite, target=rule if label == selected else None
                    )
                excluded.append(graph.exception(rule, exception["cue"], test))
            rules = excluded
        else:
            # Without a matching section heading, keep the named exclusion as written.
            effect = graph.effect("state", exception["cue"])
            for _, cite in subjects:
                graph.mention(effect, cite)
            test = graph.mention(graph.atom(exception["test"]), exception["test"])
            rules.append(graph.rule(test, effect))
    if not taking:
        rules.append(
            graph.ambiguity(
                choices["return"],
                "The restoration phrase uses an infinitive. Its relationship to completed, offered and agreed conduct is unresolved.",
            )
        )
    return rules


def _screening_an_offender(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, items, _ = _list_parts(passage, ("a", "b", "c"))
    wording = lead.match(
        rf"Whoever,\s*{_REPORTING_OFFENCE},\s*"
        r"(?P<evidence>causes\s+any\s+evidence\s+of\s+the\s+commission\s+of\s+that\s+offence\s+to\s+disappear)\s+"
        r"(?P<purpose>with\s+the\s+intention\s+of\s+screening\s+the\s+offender\s+from\s+legal\s+punishment),?\s+or\s+"
        r"(?P<same>with\s+that\s+intention)\s+(?P<report>gives\s+any\s+information\s+respecting\s+the\s+offence)\s+"
        rf"(?P<subject>which\s+{_COMPARATIVE_PRONOUN})\s+(?P<knows>knows|know)\s+or\s+"
        r"(?P<believes>believes|believe)\s+(?P<false>to\s+be\s+false),\s*(?P<modal>shall)\s*[—–:]"
    )

    def conduct() -> Test:
        purpose = graph.atom(wording["purpose"])
        evidence = graph.group("all", graph.atom(wording["evidence"]), purpose)
        report = graph.group(
            "all",
            graph.mention(graph.atom(wording["same"]), wording["same"], target=purpose),
            graph.atom(wording["report"]),
            graph.group(
                "any",
                *(
                    graph.atom(wording["subject"], wording[mode], wording["false"])
                    for mode in ("knows", "believes")
                ),
            ),
        )
        return graph.group(
            "all",
            _reporting_offence_awareness(graph, wording),
            graph.group("any", evidence, report),
        )

    return _offence_class_penalties(graph, items, conduct, wording["modal"])


def _omitted_offence_report(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        rf"(?P<actor>Whoever),?\s+{_REPORTING_OFFENCE},?\s+"
        r"(?P<omission>intentionally\s+omits\s+to\s+(?P<report>give|provide|furnish)\s+"
        r"(?P<information>any\s+information\s+(?:respecting|about)\s+that\s+offence))\s+"
        rf"(?P<duty>which\s+{_COMPARATIVE_PRONOUN}\s+(?:is|are)\s+"
        r"(?P<authority>legally\s+bound\s+to\s+(?P=report))),\s+"
        r"(?P<punishment>shall\s+be\s+punished\s+with\s+[^.;]+)\."
    )
    punishment = wording["punishment"]
    if not is_complete_penalty_effect(punishment.text):
        raise _Unmatched
    condition = graph.group(
        "all",
        _reporting_offence_awareness(graph, wording),
        graph.mention(
            graph.atom(wording["information"], wording["duty"]), wording["authority"]
        ),
        graph.atom(wording["actor"], wording["omission"]),
    )
    return [graph.rule(condition, graph.effect("require", punishment), wording=passage)]


_TERRITORIAL_INCLUSION = (
    r'(?P<term>[“"]offence[”"])\s+includes\s+'
    r"(?P<foreign>any\s+act\s+committed\s+(?:at\s+any\s+place\s+out\s+of|outside)\s+"
    rf"(?P<place>{_TERRITORY})),?\s+"
    r"which\s+(?P<hypothetical>if\s+committed\s+in\s+(?P=place)\s+would\s+be\s+punishable\s+"
    r"under\s+(?P<listed>any\s+of\s+the\s+following\s+sections,\s+namely,\s+"
    rf"{_SECTION_NUMBER}(?:\s*,\s*{_SECTION_NUMBER})*,?\s+(?:and|or)\s+{_SECTION_NUMBER}))"
)


def _territorial_offence_definition(
    graph: _Graph,
    extension: _Capture,
    operative: Test,
    premise: _Passage,
    wording: _Passage,
) -> Test:
    inclusion = graph.definition(
        extension["scope"], extension["term"], extension["foreign"], mode="includes"
    )
    graph.mention(inclusion, extension["sections"])
    graph.mention(
        inclusion, extension["here"], target=operative, target_excerpt=premise
    )
    condition = graph.group(
        "all",
        graph.atom(extension["foreign"]),
        graph.mention(graph.atom(extension["hypothetical"]), extension["listed"]),
    )
    return graph.rule(condition, inclusion, wording=wording)


def _offence_definition_extension(
    graph: _Graph, passage: _Passage, operative: Test, premise: _Passage
) -> Test:
    section = _SECTION_NUMBER
    extension = passage.match(
        rf"{_EXPLANATION_LABEL}(?P<scope>In\s+(?P<sections>sections\s+{section}"
        rf"(?:\s*,\s*{section})*,?\s+and\s+{section})\s+and\s+in\s+(?P<here>this\s+section))\s+"
        rf"{_TERRITORIAL_INCLUSION}\."
    )
    return _territorial_offence_definition(
        graph, extension, operative, premise, passage
    )


def _false_offence_report(graph: _Graph, passage: _Passage) -> list[Test]:
    explanation = _EXPLANATION_SUFFIX.search(passage.text)
    sentence = passage.slice(0, explanation.start()) if explanation else passage
    wording = sentence.match(
        rf"(?P<actor>Whoever),?\s+{_REPORTING_OFFENCE},?\s+"
        r"(?P<report>(?:gives|provides|furnishes)\s+any\s+information\s+"
        r"(?:respecting|about)\s+that\s+offence)\s+"
        rf"which\s+{_COMPARATIVE_PRONOUN}\s+(?P<knows>knows)\s+or\s+"
        r"(?P<believes>believes)\s+(?P<falsehood>to\s+be\s+false),\s+"
        r"(?P<punishment>shall\s+be\s+punished\s+with\s+[^.;]+)\."
    )
    punishment = wording["punishment"]
    if not is_complete_penalty_effect(punishment.text):
        raise _Unmatched
    condition = graph.group(
        "all",
        _reporting_offence_awareness(graph, wording),
        graph.atom(wording["actor"], wording["report"]),
        graph.group(
            "any",
            graph.atom(wording["report"], wording["knows"], wording["falsehood"]),
            graph.atom(wording["report"], wording["believes"], wording["falsehood"]),
        ),
    )
    rule = graph.rule(condition, graph.effect("require", punishment), wording=sentence)
    if not explanation:
        return [rule]
    return [
        rule,
        _offence_definition_extension(
            graph, passage.slice(explanation.start()), rule, wording["offence"]
        ),
    ]


def _trial_for_foreign_offence(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<eligibility>Any\s+person\s+(?P<authority>liable\s+by\s+law\s+to\s+be\s+tried))\s+"
        rf"(?P<foreign>for\s+an\s+offence\s+committed\s+beyond\s+the\s+limits\s+of\s+(?P<place>{_TERRITORY})),\s+"
        r"(?P<effect>shall\s+be\s+dealt\s+with\s+according\s+to\s+the\s+provisions\s+of\s+"
        r"(?P<applicable>this\s+(?:Act|Code))\s+for\s+any\s+act\s+committed\s+beyond\s+(?P=place),\s+"
        r"in\s+the\s+same\s+manner\s+as\s+if\s+such\s+act\s+had\s+been\s+committed\s+within\s+(?P=place))\."
    )
    condition = graph.group(
        "all",
        graph.mention(graph.atom(wording["eligibility"]), wording["authority"]),
        graph.atom(wording["foreign"]),
    )
    effect = graph.mention(
        graph.effect("require", wording["effect"]), wording["applicable"]
    )
    return [graph.rule(condition, effect, wording=passage)]


def _domestic_punishment_under_code(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        rf"(?P<person>Every\s+person)\s+(?P<effect>{CODE_PUNISHMENT_SCOPE.pattern})\s+"
        r"(?P<contrary>for\s+every\s+act\s+or\s+omission\s+contrary\s+to\s+the\s+provisions\s+thereof),\s*"
        rf"(?P<location>of\s+which\s+{_COMPARATIVE_PRONOUN}\s+is\s+guilty\s+within\s+Singapore)\."
    )
    return [
        graph.rule(
            graph.group(
                "all", graph.atom(words["contrary"]), graph.atom(words["location"])
            ),
            graph.mention(
                graph.effect("state", words["person"], words["effect"]), words["code"]
            ),
            wording=passage,
        )
    ]


def _preservation_of_other_laws(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"(?P<scope>Nothing\s+in\s+this\s+(?:Code|Act)\s+is\s+intended\s+to\s+repeal,\s*vary,\s*suspend,?\s*or\s+affect\s+any\s+of\s+the\s+provisions)\s+"
        r"(?P<service>of\s+any\s+Act\s+for\s+punishing\s+mutiny\s+and\s+desertion\s+of\s+officers\s+or\s+servicemen\s+in\s+the\s+Singapore\s+Armed\s+Forces),\s*or\s+"
        r"(?P<other>of\s+any\s+other\s+law\s+for\s+the\s+time\s+being\s+in\s+force)\."
    )
    return [
        graph.mention(graph.effect("state", words["scope"], words[key]), words[key])
        for key in ("service", "other")
    ]


def _possession_on_anothers_account(graph: _Graph, passage: _Passage) -> list[Test]:
    rule_text, explanation = _split_unnumbered_tail(passage, r"Explanation\.[—–]")
    words = rule_text.match(
        r"When\s+(?P<holder>property\s+is\s+in\s+the\s+possession\s+of\s+a\s+person[’']s\s+spouse,\s*clerk\s+or\s+servant),\s*"
        r"(?P<account>on\s+account\s+of\s+that\s+person),\s*"
        r"(?P<effect>it\s+is\s+in\s+that\s+person[’']s\s+possession\s+within\s+the\s+meaning\s+of\s+(?P<code>this\s+Code))\."
    )
    scope = explanation.match(
        r"Explanation\.[—–]\s*(?P<temporary>A\s+person\s+employed\s+temporarily\s+or\s+on\s+a\s+particular\s+occasion\s+"
        r"in\s+the\s+capacity\s+of\s+a\s+clerk\s+or\s+servant)\s+"
        r"(?P<classification>is\s+a\s+clerk\s+or\s+servant\s+within\s+the\s+meaning\s+of\s+(?P<here>this\s+section))\."
    )
    holder = graph.atom(words["holder"])
    return [
        graph.rule(
            graph.group("all", holder, graph.atom(words["account"])),
            graph.mention(graph.effect("state", words["effect"]), words["code"]),
            wording=rule_text,
        ),
        graph.rule(
            graph.atom(scope["temporary"]),
            graph.mention(
                graph.effect("state", scope["classification"]),
                scope["here"],
                target=holder,
            ),
            wording=explanation,
        ),
    ]


def _counterfeit_and_deception_presumption(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    sentence, notes = _numbered_explanations(passage)
    if len(notes) != 2:
        raise _Unmatched
    words = sentence.match(
        r'(?P<effect>A\s+person\s+is\s+said\s+to\s+[“"]counterfeit[”"])\s+who\s+'
        r"(?P<resembles>causes\s+one\s+thing\s+to\s+resemble\s+another\s+thing),\s*"
        r"(?P<intent>intending\s+by\s+means\s+of\s+that\s+resemblance\s+to\s+practise\s+deception),\s*or\s+"
        r"(?P<likely>knowing\s+it\s+to\s+be\s+likely\s+that\s+deception\s+will\s+thereby\s+be\s+practised)\."
    )
    exact = (
        notes[0]
        .slice(0)
        .match(
            r"Explanation\s+1\.[—–]\s*(?P<scope>It\s+is\s+not\s+essential\s+to\s+counterfeiting\s+that\s+the\s+imitation\s+should\s+be\s+exact)\."
        )
    )
    assumed = (
        notes[1]
        .slice(0)
        .match(
            r"Explanation\s+2\.[—–]\s*(?P<creation>Where\s+a\s+person\s+causes\s+one\s+thing\s+to\s+resemble\s+another\s+thing)\s+and\s+"
            r"(?P<deceive>the\s+resemblance\s+is\s+such\s+that\s+a\s+person\s+might\s+be\s+deceived\s+thereby),\s*"
            r"(?P<presumption>it\s+shall\s+be\s+presumed)\s+(?P<until>until\s+(?P<proof>the\s+contrary\s+is\s+proved))\s+"
            r"(?P<inference>that\s+the\s+person\s+so\s+causing\s+the\s+one\s+thing\s+to\s+resemble\s+the\s+other\s+thing\s+intended\s+by\s+"
            r"means\s+of\s+that\s+resemblance\s+to\s+practise\s+deception\s+or\s+knew\s+it\s+to\s+be\s+likely\s+that\s+deception\s+would\s+thereby\s+be\s+practised)\."
        )
    )
    similarity = graph.atom(words["resembles"])
    fault = graph.group("any", graph.atom(words["intent"]), graph.atom(words["likely"]))
    presumption = graph.rule(
        graph.group(
            "all", graph.atom(assumed["creation"]), graph.atom(assumed["deceive"])
        ),
        graph.mention(
            graph.effect("state", assumed["presumption"], assumed["inference"]),
            assumed["inference"],
            target=fault,
        ),
    )
    return [
        graph.rule(
            graph.group("all", similarity, fault),
            graph.effect("state", words["effect"]),
            wording=sentence,
        ),
        graph.mention(
            graph.effect("state", exact["scope"]), exact["scope"], target=similarity
        ),
        graph.exception(presumption, assumed["until"], graph.atom(assumed["proof"])),
    ]


def _illegality_and_bound_to_act(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r'(?P<finding>The\s+word\s+[“"]illegal[”"]\s+or\s+[“"]unlawful[”"]\s+is\s+applicable\s+to\s+every\s*thing)\s+'
        r"(?P<offence>which\s+is\s+an\s+offence),\s*or\s+(?P<prohibited>which\s+is\s+prohibited\s+by\s+law),\s*or\s+"
        r"(?P<civil>which\s+furnishes\s+ground\s+for\s+a\s+civil\s+action)\s*:\s*and\s+"
        r'(?P<duty>a\s+person\s+is\s+said\s+to\s+be\s+[“"]legally\s+bound\s+to\s+do[”"])\s+'
        r"(?P<omission>whatever\s+it\s+is\s+(?P<ref>illegal\s+or\s+unlawful)\s+in\s+(?:him|her|them|that\s+person)\s+to\s+omit)\."
    )
    criteria = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[key]), words[key])
            for key in ("offence", "prohibited", "civil")
        ),
    )
    illegality = graph.rule(criteria, graph.effect("state", words["finding"]))
    omission = graph.mention(
        graph.atom(words["omission"]), words["ref"], target=illegality
    )
    return [illegality, graph.rule(omission, graph.effect("state", words["duty"]))]


def _deemed_local_act(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<actor>Every\s+(?:public\s+servant|person))\s+who,\s+being\s+"
        r"(?P<citizen>a\s+citizen)\s+or\s+(?P<resident>(?:a\s+)?permanent\s+resident)\s+"
        rf"(?P<status_place>of\s+(?P<place>{_TERRITORY})),\s+"
        r"(?:(?P<employment>when\s+acting\s+or\s+purporting\s+to\s+act\s+in\s+the\s+course\s+of\s+"
        r"(?:his|her|their)\s+employment),\s+)?"
        r"(?P<conduct>commits\s+an\s+act\s+or\s+omission\s+outside\s+(?P=place))\s+that\s+"
        r"(?P<hypothetical>if\s+committed\s+in\s+(?P=place)\s+would\s+constitute\s+an\s+offence\s+"
        r"under\s+(?P<law>[^,.;]+)),\s+"
        r"(?P<effect>is\s+deemed\s+to\s+have\s+committed\s+that\s+act\s+or\s+omission\s+in\s+(?P=place))\."
    )
    law = wording["law"]
    place = wording["place"].text
    if re.fullmatch(
        rf"the\s+law\s+in\s+force\s+in\s+{re.escape(place)}", law.text, re.I
    ):
        predicate = graph.mention(graph.atom(wording["hypothetical"]), law)
    else:
        chapter = r"[1-9]\d{0,2}[A-Z]*(?:\s+\([^\W\d_]+(?:\s+[^\W\d_]+)*\))?"
        scope = law.match(
            rf"(?P<first>Chapter\s+{chapter})\s+or\s+(?P<second>(?:Chapter\s+)?{chapter})"
        )
        stem = passage.slice(
            wording.match.start("hypothetical"), wording.match.start("law")
        )
        predicate = graph.group(
            "any",
            *(
                graph.mention(graph.atom(stem, scope[name]), scope[name])
                for name in ("first", "second")
            ),
            wording=(wording["hypothetical"],),
        )
    tests = [
        graph.atom(wording["actor"]),
        graph.group(
            "any",
            *(
                graph.atom(wording[name], wording["status_place"])
                for name in ("citizen", "resident")
            ),
        ),
    ]
    if wording.match["employment"]:
        tests.append(graph.atom(wording["employment"]))
    tests.extend((graph.atom(wording["conduct"]), predicate))
    return [
        graph.rule(
            graph.group("all", *tests),
            graph.effect("state", wording["effect"]),
            wording=passage,
        )
    ]


def _definitions_with_shared_scope(graph: _Graph, passage: _Passage) -> list[Test]:
    number = r"[1-9]\d{0,3}[A-Z]*"
    container = (
        rf"(?:sections?|Chapters?)\s+{number}"
        rf"(?:\s*,\s*{number})*(?:,?\s+and\s+{number})?"
    )
    intro = re.match(
        r"(?P<scope>(?:In|For\s+the\s+purposes\s+of)\s+"
        rf"(?P<authority>this\s+(?:Act|Code|Part|Chapter)|{container}))\s*[,—–:]\s*",
        passage.text,
        re.I,
    )
    if intro is None:
        raise _Unmatched
    scope = _Capture(passage, intro)
    body = passage.slice(intro.end())
    ends = [*(cut.end() for cut in re.finditer(";", body.text)), len(body.text)]
    if len(ends) > MAX_SCOPE_BLOCKS:
        raise _Unmatched
    defined: dict[str, tuple[Test, _Passage]] = {}
    roots: list[Test] = []
    start = 0
    for index, end in enumerate(ends):
        clause = body.slice(start, end)
        start = end
        marker = _QUOTED_DECLARATION.match(clause.text)
        if marker is None:
            raise _Unmatched
        head = _Capture(clause, marker)
        term = head["term"]
        key = " ".join(term.text[1:-1].casefold().split())
        if key in defined:
            raise _Unmatched
        mode = cast(Literal["means", "includes", "excludes"], marker["mode"].casefold())
        final = r"\." if index == len(ends) - 1 else ";"
        meaning = clause.slice(marker.end()).match(
            r"(?P<text>[^.;]+?)(?:,\s*(?P<cue>except)\s+"
            rf"(?P<excluded>{_COMPARATIVE_NOUN}(?:\s+{_COMPARATIVE_NOUN}){{0,3}}))?{final}"
        )
        text = meaning["text"]
        # nominal uses of “means” belong to the definition's wording
        scope_wording = re.sub(
            r"\b(?:means\s+of|(?:any|other|such)\s+means)\b", "", text.text, flags=re.I
        )
        if _DEFINITION_BACK_REFERENCE.search(scope_wording):
            raise _Unmatched
        definition = graph.mention(
            graph.definition(scope["scope"], term, text, mode=mode), scope["authority"]
        )
        if meaning.match["excluded"]:
            excluded = meaning["excluded"]
            if (
                mode == "excludes"
                or _DEFINITION_BACK_REFERENCE.search(excluded.text)
                or re.search(r"\b(?:and|or|if|where|when|only)\b", excluded.text, re.I)
            ):
                raise _Unmatched
            test = graph.atom(excluded)
            if target := defined.get(" ".join(excluded.text.casefold().split())):
                graph.mention(
                    test, excluded, target=target[0], target_excerpt=target[1]
                )
            definition = graph.exception(definition, meaning["cue"], test)
        defined[key] = (definition, term)
        roots.append(definition)
    return roots


def _codewide_exceptions(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<scope>Throughout\s+(?P<code>this\s+(?:Act|Code)))\s+"
        r"(?P<objects>every\s+definition\s+of\s+an\s+offence,\s*every\s+penal\s+provision,\s*"
        r"and\s+every\s+illustration\s+of\s+every\s+such\s+definition\s+or\s+penal\s+provision),\s*"
        r"(?P<requirement>shall\s+be\s+understood)\s+"
        r"(?P<qualification>subject\s+to\s+(?P<authority>the\s+exceptions\s+contained\s+in\s+"
        r'(?P<chapters>the\s+Chapters\s+entitled\s+(?:"[^";.]+"|“[^”;.]+”)\s+and\s+'
        r'(?:"[^";.]+"|“[^”;.]+”)))),\s*'
        r"(?P<clarification>though\s+(?P<exceptions>those\s+exceptions)\s+are\s+not\s+"
        r"repeated\s+in\s+such\s+definition,\s*penal\s+provision\s+or\s+illustration)\."
    )
    requirement = graph.mention(
        graph.effect(
            "require", wording["scope"], wording["objects"], wording["requirement"]
        ),
        wording["code"],
    )
    qualified = graph.subject_to(
        requirement, wording["qualification"], wording["authority"]
    )
    clarification = graph.mention(
        graph.effect("state", wording["clarification"]),
        wording["exceptions"],
        target=qualified,
        target_excerpt=wording["chapters"],
    )
    return [qualified, clarification]


def _court_acting_judicially(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r'The\s+words?\s+(?P<term>“court\s+of\s+justice”|"court\s+of\s+justice")\s+denote[s]?\s+'
        r"(?P<judge>a\s+judge\s+who\s+is\s+(?P<alone>empowered\s+by\s+law\s+to\s+act\s+judicially\s+alone)),\s*"
        r"(?P<body>or\s+a\s+body\s+of\s+judges\s+which\s+is\s+(?P<collective>empowered\s+by\s+law\s+"
        r"to\s+act\s+judicially\s+as\s+a\s+body)),\s*"
        r"(?P<active>when\s+such\s+judge\s+or\s+body\s+of\s+judges\s+is\s+acting\s+judicially)\."
    )
    meaning = graph.definition(
        passage.slice(0, wording.match.end("body")),
        wording["term"],
        wording["judge"],
        wording["body"],
    )
    for authority in ("alone", "collective"):
        graph.mention(meaning, wording[authority])
    return [graph.rule(graph.atom(wording["active"]), meaning, wording=passage)]


def _pronoun_usage(graph: _Graph, passage: _Passage) -> list[Test]:
    passage.match(
        r'The\s+pronoun\s+(?:"[^"\r\n]+"|“[^”\r\n]+”)\s+and\s+its\s+derivatives\s+'
        r"are\s+used\s+of\s+any\s+person,\s*whether\s+male\s+or\s+female\."
    )
    return [graph.effect("state", passage)]


def _calendar_unit_usage(graph: _Graph, passage: _Passage) -> list[Test]:
    unit = r"day|week|month|year"
    wording = passage.match(
        r"(?P<usage>Wherever\s+the\s+word)\s+"
        rf'(?P<first>[“"](?P<unit1>{unit})[”"])\s+or\s+(?P<second>[“"](?P<unit2>{unit})[”"])\s+'
        r"(?P<used>is\s+used),\s*"
        r"(?P<effect>it\s+is\s+to\s+be\s+understood\s+that\s+the\s+(?P=unit1)\s+or\s+the\s+(?P=unit2)\s+"
        rf"is\s+to\s+be\s+reckoned\s+according\s+to\s+the\s+{_COMPARATIVE_NOUN}\s+calendar)\."
    )
    condition = graph.group(
        "any",
        *(
            graph.atom(wording["usage"], wording[unit], wording["used"])
            for unit in ("first", "second")
        ),
    )
    return [
        graph.rule(condition, graph.effect("state", wording["effect"]), wording=passage)
    ]


def _voluntary_causation(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r'(?P<effect>A\s+person\s+is\s+said\s+to\s+cause\s+an\s+effect\s+(?:"voluntarily"|“voluntarily”))\s+'
        r"(?P<when>when)\s+(?P<causation>(?P<actor>he|she|they|the\s+person)\s+causes?\s+it)\s+"
        r"(?P<intended>by\s+means\s+whereby\s+(?P=actor)\s+intended\s+to\s+cause\s+it),?\s+or\s+"
        r"(?P<means>by\s+means\s+which),?\s+(?P<time>at\s+the\s+time\s+of\s+"
        r"(?:employing|using)\s+those\s+means),?\s+(?P<knew>(?P=actor)\s+knew)\s+"
        r"or\s+(?P<reason>had\s+reason\s+to\s+believe)\s+(?P<likelihood>to\s+be\s+likely\s+to\s+cause\s+it)\."
    )
    awareness = graph.group(
        "all",
        graph.atom(wording["time"]),
        graph.group(
            "any",
            *(
                graph.atom(
                    wording["means"],
                    wording[fault],
                    wording["likelihood"],
                )
                for fault in ("knew", "reason")
            ),
        ),
    )
    condition = graph.group(
        "all",
        graph.atom(wording["causation"]),
        graph.group("any", graph.atom(wording["intended"]), awareness),
    )
    return [
        graph.rule(
            condition,
            graph.effect("state", wording["effect"]),
            wording=passage,
            cue=wording["when"],
        )
    ]


def _negative_good_faith_classification(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<effect>Nothing\s+is\s+said\s+to\s+be\s+"
        r"(?P<acts>done(?:\s+or\s+believed)?|believed)\s+in\s+good\s+faith)\s+"
        r"(?:which|that)\s+is\s+(?P<condition>(?P=acts)\s+without\s+due\s+care\s+and\s+attention)\."
    )
    return [
        graph.rule(
            graph.atom(wording["condition"]),
            graph.effect("state", wording["effect"]),
            wording=passage,
        )
    ]


def _contextual_extension_of_words(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<scope>In\s+every\s+part\s+of\s+(?P<statute>this\s+(?:Code|Act))),\s*"
        r"(?P<cue>except\s+where)\s+(?P<context>a\s+contrary\s+intention\s+appears\s+from\s+the\s+context),\s*"
        rf"(?P<effect>words\s+which\s+refer\s+to\s+{_COMPARATIVE_NOUN}(?:\s+{_COMPARATIVE_NOUN}){{0,2}}\s+"
        rf"extend\s+also\s+to\s+{_COMPARATIVE_NOUN}(?:\s+{_COMPARATIVE_NOUN}){{0,2}})\."
    )
    extension = graph.mention(
        graph.effect("state", wording["scope"], wording["effect"]), wording["statute"]
    )
    exception = graph.mention(graph.atom(wording["context"]), wording["context"])
    return [graph.exception(extension, wording["cue"], exception)]


def _statutory_title(graph: _Graph, passage: _Passage) -> list[Test]:
    title_word = r"(?-i:[A-Z])[^\W\d_]+(?:-[^\W\d_]+)*"
    passage.match(
        r"This\s+Act\s+(?:is|may\s+be\s+cited\s+as)\s+the\s+"
        rf"{title_word}(?:\s+(?:(?:and|of|for|the)\s+)?{title_word}){{0,10}}\s+[12][0-9]{{3}}\."
    )
    return [graph.effect("state", passage)]


def _act_wide_explanations(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<subject>Every\s+expression)\s+(?P<explained>which\s+is\s+explained\s+in\s+"
        r"(?P<origin>any\s+part\s+of\s+this\s+(?P<statute>Act|Code)))\s+"
        r"(?P<effect>is\s+used\s+in\s+(?P<scope>every\s+part\s+of\s+this\s+(?P=statute))"
        r"\s+in\s+conformity\s+with\s+the\s+explanation)\."
    )
    explained = graph.mention(
        graph.atom(wording["subject"], wording["explained"]), wording["origin"]
    )
    applies = graph.mention(
        graph.effect("state", wording["subject"], wording["effect"]), wording["scope"]
    )
    return [graph.rule(explained, applies, wording=passage)]


def _reciprocal_number_usage(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<cue>Unless)\s+(?P<context>the\s+contrary\s+appears\s+from\s+the\s+context),\s*"
        r"(?P<first>words\s+importing\s+the\s+(?P<number1>singular|plural)\s+number"
        r"\s+include\s+the\s+(?P<number2>singular|plural)\s+number),?\s+and\s+"
        r"(?P<second>words\s+importing\s+the\s+(?P=number2)\s+number"
        r"\s+include\s+the\s+(?P=number1)\s+number)\."
    )
    if wording["number1"].text.casefold() == wording["number2"].text.casefold():
        raise _Unmatched
    return [
        graph.exception(
            graph.effect("state", wording[clause]),
            wording["cue"],
            graph.mention(graph.atom(wording["context"]), wording["context"]),
        )
        for clause in ("first", "second")
    ]


def _two_kinds(graph: _Graph, passage: _Passage) -> list[Test]:
    head = _COMPARATIVE_NOUN
    item = rf"{head}(?:\s+{head}){{0,9}}?"
    wording = passage.match(
        rf"(?P<term>{head}(?:\s+{head}){{0,3}}?)\s+is\s+of\s+(?:2|two)\s+kinds\s*:\s*"
        rf"(?P<first>{item}),?\s+and\s+(?P<second>{item})\."
    )
    if (
        any(
            re.search(
                r"\b(?:and|or|if|when|except|unless|where|means)\b",
                wording[arm].text,
                re.I,
            )
            for arm in ("first", "second")
        )
        or wording["first"].text.casefold() == wording["second"].text.casefold()
    ):
        raise _Unmatched
    return [
        graph.definition(passage, wording["term"], wording["first"], wording["second"])
    ]


def _available_punishments(graph: _Graph, passage: _Passage) -> list[Test]:
    heading = re.search(r"^[^\S\r\n]*Explanation\.[—–]", passage.text, re.I | re.M)
    inventory = passage.slice(0, heading.start()) if heading else passage
    lead, items, _ = _lettered_list(inventory)
    wording = lead.match(
        r"(?P<term>The\s+punishments\s+to\s+which\s+offenders\s+are\s+liable\s+under\s+"
        r"the\s+provisions\s+of\s+(?P<statute>this\s+(?:Act|Code)))\s+are\s*[—–:]"
    )
    punishments = _list_wording(items)
    for punishment in punishments:
        punishment.match(r"death|imprisonment|forfeiture\s+of\s+property|fine|caning")
    if len({" ".join(kind.text.casefold().split()) for kind in punishments}) != len(
        punishments
    ):
        raise _Unmatched
    definition = graph.mention(
        graph.definition(lead, wording["term"], *punishments), wording["statute"]
    )
    if heading is None:
        return [definition]
    explanation = passage.slice(heading.end()).match(
        rf"(?P<method>(?P<sanction>{_COMPARATIVE_NOUN})\s+shall\s+be\s+with\s+an?\s+{_COMPARATIVE_NOUN})\."
    )
    sanction = explanation["sanction"]
    match = next(
        (
            kind
            for kind in punishments
            if kind.text.casefold() == sanction.text.casefold()
        ),
        None,
    )
    if match is None:
        raise _Unmatched
    method = graph.mention(
        graph.effect("require", explanation["method"]),
        sanction,
        target=definition,
        target_excerpt=match,
    )
    return [definition, method]


def _individual_liability_in_joint_act(graph: _Graph, passage: _Passage) -> list[Test]:
    if re.match(r"When\s+", passage.text, re.I):
        wording = passage.match(
            r"(?P<collective>When\s+a\s+criminal\s+act\s+is\s+done\s+by\s+several\s+persons),\s*"
            r"(?P<intention>in\s+furtherance\s+of\s+the\s+common\s+intention\s+of\s+all),\s*"
            r"(?P<effect>each\s+of\s+such\s+persons\s+is\s+liable\s+for\s+that\s+act\s+in\s+the\s+"
            r"same\s+manner\s+as\s+if\s+the\s+act\s+were\s+done\s+by\s+(?:him|her|them|that\s+person)\s+alone)\."
        )
        condition = graph.group(
            "all", graph.atom(wording["collective"]), graph.atom(wording["intention"])
        )
        effect = graph.effect("state", wording["effect"])
    else:
        wording = passage.match(
            r"(?P<collective>Whenever\s+an\s+act,\s*which\s+is\s+criminal\s+only\s+by\s+reason\s+"
            r"of\s+its\s+being\s+done\s+with\s+a\s+criminal\s+knowledge\s+or\s+intention,\s*"
            r"is\s+done\s+by\s+several\s+persons),\s*"
            r"(?P<actor>each\s+of\s+such\s+persons)\s+(?P<participation>who\s+joins\s+in\s+the\s+act\s+"
            r"with\s+such\s+knowledge\s+or\s+intention),\s*"
            r"(?P<effect>is\s+liable\s+for\s+the\s+act\s+in\s+the\s+same\s+manner\s+as\s+"
            r"if\s+the\s+act\s+were\s+done\s+by\s+(?:him|her|them|that\s+person)\s+alone\s+"
            r"with\s+that\s+knowledge\s+or\s+intention)\."
        )
        condition = graph.group(
            "all",
            graph.atom(wording["collective"]),
            graph.atom(wording["participation"]),
        )
        effect = graph.effect("state", wording["actor"], wording["effect"])
    return [graph.rule(condition, effect, wording=passage)]


def _combined_act_and_omission(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<cause>Wherever\s+the\s+causing\s+of\s+a\s+certain\s+effect),\s*or\s+"
        r"(?P<attempt>an\s+attempt\s+to\s+cause\s+that\s+effect),\s*"
        r"(?P<offence>by\s+an\s+act\s+or\s+by\s+an\s+omission,\s*is\s+an\s+offence),\s*"
        r"(?P<effect>it\s+is\s+to\s+be\s+understood\s+that\s+the\s+causing\s+of\s+that\s+"
        r"effect\s+partly\s+by\s+an\s+act\s+and\s+partly\s+by\s+an\s+omission\s+is\s+the\s+same\s+offence)\."
    )
    condition = graph.group(
        "any",
        *(
            graph.atom(wording[route], wording["offence"])
            for route in ("cause", "attempt")
        ),
    )
    return [
        graph.rule(condition, graph.effect("state", wording["effect"]), wording=passage)
    ]


def _cooperation_in_several_acts(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<offence>When\s+an\s+offence\s+is\s+committed\s+by\s+means\s+of\s+several\s+acts),\s*"
        r"(?P<actor>whoever)\s+(?P<cooperation>intentionally\s+cooperates\s+in\s+the\s+"
        r"commission\s+of\s+that\s+offence\s+by\s+doing\s+any\s+one\s+of\s+those\s+acts,\s*"
        r"either\s+singly\s+or\s+jointly\s+with\s+any\s+other\s+person),\s*"
        r"(?P<effect>commits\s+that\s+offence)\."
    )
    condition = graph.group(
        "all", graph.atom(wording["offence"]), graph.atom(wording["cooperation"])
    )
    effect = graph.effect("state", wording["actor"], wording["effect"])
    return [graph.rule(condition, effect, wording=passage)]


def _different_offences_from_one_act(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<condition>Where\s+several\s+persons\s+are\s+engaged\s+or\s+concerned\s+in\s+"
        r"the\s+commission\s+of\s+a\s+criminal\s+act),\s*"
        r"(?P<effect>they\s+may\s+be\s+guilty\s+of\s+different\s+offences\s+by\s+means\s+of\s+that\s+act)\."
    )
    return [
        graph.rule(
            graph.atom(wording["condition"]),
            graph.effect("state", wording["effect"]),
            wording=passage,
        )
    ]


def _definitions_in_other_laws(graph: _Graph, passage: _Passage) -> list[Test]:
    section = _SECTION_NUMBER
    quote = r'(?:"[^";.]+"|“[^”;.]+”)'
    wording = passage.match(
        r"(?P<default>Every\s+definition\s+of\s+a\s+word\s+or\s+expression\s+which\s+is\s+explained\s+in\s+"
        rf"(?P<range>sections\s+{section}\s+to\s+{section}))\s+"
        r"\((?P<except>except)\s+(?P<excluded>the\s+definitions\s+of)\s+"
        rf"(?P<first>{quote})\s+and\s+(?P<second>{quote})\s+in\s+"
        rf"(?P<first_section>sections\s+{section})\s+and\s+(?P<second_section>{section}),\s*respectively\)\s+"
        r"(?P<code>(?P<apply>applies\s+to\s+any\s+offence\s+in)\s+(?P<statute>this\s+(?:Act|Code)))\s+or\s+in\s+"
        r"(?P<other>any\s+other\s+written\s+law)\s+(?P<unless>unless)\s+"
        r"(?P<override>that\s+written\s+law\s+expressly\s+provides\s+for\s+a\s+definition\s+or\s+"
        r"explanation\s+of\s+that\s+same\s+word\s+or\s+expression)\."
    )

    def exclude(effect: Test) -> Test:
        graph.mention(effect, wording["range"])
        terms = graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(
                        wording["excluded"], wording[name], wording[f"{name}_section"]
                    ),
                    wording[f"{name}_section"],
                )
                for name in ("first", "second")
            ),
        )
        return graph.exception(effect, wording["except"], terms)

    code = exclude(
        graph.mention(
            graph.effect("state", wording["default"], wording["code"]),
            wording["statute"],
        )
    )
    other = exclude(
        graph.mention(
            graph.effect(
                "state", wording["default"], wording["apply"], wording["other"]
            ),
            wording["other"],
        )
    )
    return [
        code,
        graph.exception(other, wording["unless"], graph.atom(wording["override"])),
    ]


def _common_object_offence_liability(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"(?P<if>If)\s+(?P<event>an\s+offence\s+is\s+committed\s+by\s+any\s+member\s+of\s+(?P<assembly>an\s+unlawful\s+assembly))\s+"
        r"(?P<object>in\s+prosecution\s+of\s+the\s+common\s+object\s+of\s+that\s+assembly),\s*or\s+"
        r"(?P<knowledge>such\s+as\s+the\s+members\s+of\s+that\s+assembly\s+knew\s+to\s+be\s+likely\s+to\s+be\s+committed\s+"
        r"in\s+prosecution\s+of\s+that\s+object),\s*"
        r"(?P<member>every\s+person\s+who,\s*at\s+the\s+time\s+of\s+the\s+committing\s+of\s+that\s+offence,\s*is\s+a\s+member\s+of\s+the\s+same\s+assembly)\s+"
        r"(?P<guilt>is\s+guilty\s+of\s+that\s+offence)\."
    )
    event = graph.mention(graph.atom(words["event"]), words["assembly"])
    return [
        graph.rule(
            graph.group(
                "all",
                event,
                graph.group(
                    "any", graph.atom(words["object"]), graph.atom(words["knowledge"])
                ),
                graph.atom(words["member"]),
            ),
            graph.mention(
                graph.effect("state", words["guilt"]), words["guilt"], target=event
            ),
            cue=words["if"],
            wording=passage,
        )
    ]


_ASSEMBLY_JOINING = (
    r"to\s+join\s+or\s+become\s+(?:a\s+)?members?\s+of\s+an(?:y)?\s+unlawful\s+assembly"
)


def _assembly_recruiter_liability(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<recruit>hires,\s*or\s+engages,\s*or\s+employs,\s*or\s+promotes\s+or\s+connives\s+at\s+"
        rf"the\s+hiring,\s*engagement,\s*or\s+employment\s+of\s+any\s+person)\s+(?P<join>{_ASSEMBLY_JOINING})\s+"
        r"(?P<base>(?P<modal>shall\s+be\s+punishable)\s+as\s+(?P<capacity>a\s+member\s+of\s+such\s+unlawful\s+assembly)),\s*and\s+"
        r"(?P<acts>for\s+any\s+offence\s+which\s+may\s+be\s+committed\s+by\s+any\s+such\s+person\s+as\s+a\s+member\s+of\s+such\s+unlawful\s+assembly),\s*"
        r"(?P<connection>in\s+pursuance\s+of\s+such\s+hiring,\s*engagement,\s*or\s+employment),\s*"
        r"(?P<comparison>in\s+the\s+same\s+manner\s+as\s+if\s+(?:he|she|the\s+person)\s+had\s+been\s+a\s+member\s+of\s+such\s+unlawful\s+assembly,\s*or\s+"
        r"(?:himself|herself|themselves)\s+had\s+committed\s+such\s+offence)\."
    )

    def recruitment() -> Test:
        return graph.mention(graph.atom(words["recruit"], words["join"]), words["join"])

    membership = graph.rule(
        recruitment(),
        graph.mention(graph.effect("state", words["base"]), words["capacity"]),
    )
    within_scope = graph.group(
        "all",
        recruitment(),
        graph.mention(graph.atom(words["acts"]), words["acts"]),
        graph.atom(words["connection"]),
    )
    return [
        membership,
        graph.rule(
            within_scope,
            graph.mention(
                graph.effect("state", words["modal"], words["comparison"]),
                words["comparison"],
            ),
        ),
    ]


def _harbouring_assembly_recruits(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<conduct>harbours,\s*receives\s+or\s+assembles\s+in\s+any\s+house\s+or\s+premises\s+"
        r"in\s+(?:his|her|their)\s+occupation\s+or\s+charge,\s*or\s+under\s+(?:his|her|their)\s+control,\s*any\s+persons),\s*"
        r"(?P<knowledge>knowing\s+that\s+such\s+persons)\s+(?P<already>have\s+been\s+hired,\s*engaged\s+or\s+employed),\s*or\s+"
        r"(?P<soon>are\s+about\s+to\s+be\s+hired,\s*engaged\s+or\s+employed),?\s+"
        rf"(?P<join>{_ASSEMBLY_JOINING}),\s*"
        r"(?P<intent>with\s+the\s+intention)\s+"
        rf"(?P<facilitate>of\s+permitting\s+or\s+facilitating\s+them\s+{_ASSEMBLY_JOINING}),\s*or\s+"
        r"(?P<screen>of\s+screening\s+them\s+or\s+any\s+of\s+them\s+from\s+punishment),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    knowledge = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(words["knowledge"], words[key], words["join"]), words["join"]
            )
            for key in ("already", "soon")
        ),
    )
    aim = graph.group(
        "any",
        graph.mention(
            graph.atom(words["intent"], words["facilitate"]), words["facilitate"]
        ),
        graph.atom(words["intent"], words["screen"]),
    )
    return [
        graph.rule(
            graph.group("all", graph.atom(words["conduct"]), knowledge, aim),
            graph.effect("require", words["penalty"]),
            wording=passage,
        )
    ]


def _assembly_after_dispersal_command(graph: _Graph, passage: _Passage) -> list[Test]:
    sentence, explanation = _split_unnumbered_tail(passage, r"Explanation\.[—–]")
    words = sentence.match(
        r"Whoever\s+(?P<knowing>knowingly)\s+(?P<joins>joins)\s+or\s+(?P<continues>continues\s+in)\s+"
        r"(?P<assembly>any\s+assembly\s+of\s+[1-9]\d*\s+or\s+more\s+persons\s+likely\s+to\s+cause\s+a\s+disturbance\s+of\s+the\s+public\s+peace),\s*"
        r"(?P<command>after\s+such\s+assembly\s+has\s+been\s+lawfully\s+commanded\s+to\s+disperse),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    alternative = explanation.match(
        rf"(?P<label>Explanation\.)[—–]\s*(?P<if>If)\s+(?P<unlawful>the\s+assembly\s+is\s+an\s+unlawful\s+"
        rf"assembly\s+within\s+the\s+meaning\s+of\s+(?P<definition>section\s+{_PROVISION_CITATION})),\s*"
        rf"(?P<alternate>the\s+offender\s+will\s+be\s+punishable\s+under\s+(?P<punishment>section\s+{_PROVISION_CITATION}))\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched

    def condition() -> Test:
        return graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.atom(words["knowing"], words[key], words["assembly"])
                    for key in ("joins", "continues")
                ),
            ),
            graph.mention(graph.atom(words["command"]), words["command"]),
        )

    base = graph.rule(condition(), graph.effect("require", words["penalty"]))
    referral = graph.rule(
        graph.group(
            "all",
            condition(),
            graph.mention(
                graph.atom(alternative["unlawful"]), alternative["definition"]
            ),
        ),
        graph.mention(
            graph.effect("state", alternative["alternate"]), alternative["punishment"]
        ),
        cue=alternative["if"],
    )
    return [
        base,
        referral,
        graph.ambiguity(
            alternative["label"],
            "The explanation identifies a punishment elsewhere. Its relationship to the penalty stated in this provision remains unresolved.",
        ),
    ]


def _interference_with_dispersing_officer(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<assault>assaults\s+or\s+threatens\s+to\s+assault),\s*or\s+"
        r"(?P<obstacle>obstructs\s+or\s+attempts\s+to\s+obstruct),\s*"
        r"(?P<duty>any\s+public\s+(?P<role>servant|officer)\s+in\s+the\s+discharge\s+of\s+"
        r"(?:his|her|their)\s+duty\s+as\s+such\s+public\s+(?P=role))\s+"
        r"(?P<endeavour>in\s+endeavouring)\s+(?P<disperse>to\s+disperse\s+an\s+unlawful\s+assembly)\s+or\s+"
        r"(?P<suppress>to\s+suppress\s+a\s+riot\s+or\s+an\s+affray),\s*or\s+"
        r"(?P<force>uses,\s*or\s+threatens\s+or\s+attempts\s+to\s+use,\s*(?P<definition>criminal\s+force)\s+to\s+such\s+public\s+(?P=role)),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    conduct = graph.group(
        "any",
        graph.atom(words["assault"]),
        graph.atom(words["obstacle"]),
        graph.mention(graph.atom(words["force"]), words["definition"]),
    )
    duties = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words["endeavour"], words[key]), words[key])
            for key in ("disperse", "suppress")
        ),
    )
    return [
        graph.rule(
            graph.group("all", conduct, graph.atom(words["duty"]), duties),
            graph.effect("require", words["penalty"]),
            wording=passage,
        )
    ]


def _assembly_engagement_penalty_tiers(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<engaged>is\s+engaged\s+or\s+hired),\s*or\s+"
        r"(?P<prospective>offers\s+or\s+attempts\s+to\s+be\s+hired\s+or\s+engaged),\s*"
        r"(?P<acts>to\s+do\s+or\s+assist\s+in\s+doing\s+any\s+of\s+the\s+acts\s+specified\s+in\s+"
        rf"(?P<reference>section\s+{_PROVISION_CITATION})),\s*(?P<first>shall\s+be\s+punished\s+with\s+[^.;!?]+);\s*"
        r"(?P<connector>and\s+whoever),\s*(?P<actual>being\s+so\s+engaged\s+or\s+hired\s+as\s+aforesaid),\s*"
        r"(?P<armed>goes\s+armed,\s*or\s+engages\s+or\s+offers\s+to\s+go\s+armed),\s*"
        r"(?P<weapon>with\s+any\s+deadly\s+weapon),\s*or\s+"
        r"(?P<item>with\s+anything\s+which\s+used\s+as\s+a\s+weapon\s+of\s+offence\s+is\s+likely\s+to\s+cause\s+death),\s*"
        r"(?P<second>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not all(
        is_complete_penalty_effect(words[key].text) for key in ("first", "second")
    ):
        raise _Unmatched
    actual = graph.mention(
        graph.atom(words["engaged"], words["acts"]), words["reference"]
    )
    prospective = graph.mention(
        graph.atom(words["prospective"], words["acts"]), words["reference"]
    )
    return [
        graph.rule(
            graph.group("any", actual, prospective),
            graph.effect("require", words["first"]),
        ),
        graph.rule(
            graph.group(
                "all",
                graph.mention(
                    graph.atom(words["actual"]), words["actual"], target=actual
                ),
                graph.group(
                    "any",
                    *(
                        graph.atom(words["armed"], words[key])
                        for key in ("weapon", "item")
                    ),
                ),
            ),
            graph.effect("require", words["second"]),
        ),
        graph.ambiguity(
            words["connector"],
            "The armed route depends on actual hiring or engagement. The text leaves the relationship between the two punishments unresolved.",
        ),
    ]


def _failure_by_riot_beneficiary_or_agent(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"(?P<riot>Whenever\s+a\s+riot\s+is\s+committed\s+for\s+the\s+benefit\s+or\s+on\s+behalf\s+of\s+any\s+person)\s+"
        r"(?P<property>who\s+is\s+the\s+owner\s+or\s+occupier\s+of\s+any\s+land\s+respecting\s+which\s+such\s+riot\s+takes\s+place),\s*or\s+"
        r"(?P<claim>who\s+claims\s+any\s+interest\s+in\s+such\s+land,\s*or\s+in\s+the\s+subject\s+of\s+any\s+dispute\s+which\s+gave\s+rise\s+to\s+the\s+riot),\s*or\s+"
        r"(?P<benefit>who\s+has\s+accepted\s+or\s+derived\s+any\s+benefit\s+therefrom),\s*"
        r"(?P<recipient>such\s+person|the\s+agent\s+or\s+manager\s+of\s+such\s+person)\s+"
        r"(?P<fine>shall\s+be\s+punishable\s+with\s+fine),\s*(?P<if>if)\s+"
        r"(?P<bound>(?:he|she|they|the\s+person)\s+or\s+(?:his|her|their)\s+agent\s+or\s+manager|such\s+agent\s+or\s+manager),\s*"
        r"(?P<belief>having\s+reason\s+to\s+believe)\s+(?P<likely>that\s+such\s+riot\s+was\s+likely\s+to\s+be\s+committed),\s*or\s+"
        r"(?P<assembly>that\s+the\s+unlawful\s+assembly\s+by\s+which\s+such\s+riot\s+was\s+committed\s+was\s+likely\s+to\s+be\s+held),\s*"
        r"(?P<failure>shall\s+not\s+(?P<respectively>respectively\s+)?use\s+all\s+lawful\s+means\s+in\s+"
        r"(?:his|her|their)(?:\s+or\s+their)?\s+power\s+to\s+prevent\s+such\s+riot\s+or\s+assembly\s+from\s+taking\s+place,\s*"
        r"and\s+for\s+suppressing\s+and\s+dispersing\s+the\s+same)\."
    )
    if words["recipient"].text.casefold().split() == ["such", "person"]:
        if not words.match["respectively"] or re.match(
            r"such\s+agent", words["bound"].text, re.I
        ):
            raise _Unmatched
    elif words.match["respectively"] or not re.match(
        r"such\s+agent", words["bound"].text, re.I
    ):
        raise _Unmatched
    beneficiary = graph.group(
        "any", *(graph.atom(words[key]) for key in ("property", "claim", "benefit"))
    )
    awareness = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(words["bound"], words["belief"], words[key]), words[key]
            )
            for key in ("likely", "assembly")
        ),
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["riot"]),
                beneficiary,
                awareness,
                graph.atom(words["failure"]),
            ),
            graph.effect("state", words["recipient"], words["fine"]),
            cue=words["if"],
            wording=passage,
        )
    ]


def _land_interest_and_assembly_omissions(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"(?P<event>Whenever\s+any\s+unlawful\s+assembly\s+or\s+riot\s+takes\s+place),\s*"
        r"(?P<owner>the\s+owner\s+or\s+occupier\s+of\s+the\s+land\s+upon\s+which\s+such\s+unlawful\s+assembly\s+is\s+held\s+or\s+such\s+riot\s+is\s+committed),\s*and\s+"
        r"(?P<interest>any\s+person\s+having\s+or\s+claiming\s+an\s+interest\s+in\s+such\s+land),\s*"
        r"(?P<fine>shall\s+be\s+punishable\s+with\s+fine\s+not\s+exceeding\s+\$[1-9]\d{0,2}(?:,\d{3})*),\s*(?P<if>if)\s+"
        r"(?P<agent>(?:he|she|the\s+person)\s+or\s+(?:his|her|their)\s+agent\s+or\s+manager),\s*"
        r"(?P<knows>knowing\s+that\s+such\s+offence\s+is\s+being\s+or\s+has\s+been\s+committed),\s*or\s+"
        r"(?P<belief>having\s+reason\s+to\s+believe\s+it\s+is\s+likely\s+to\s+be\s+committed),\s*"
        r"(?P<notice>do\s+not\s+give\s+the\s+earliest\s+notice\s+thereof\s+in\s+(?:his|her|their)\s+or\s+their\s+power\s+"
        r"to\s+the\s+principal\s+officer\s+at\s+the\s+nearest\s+police\s+station),\s*"
        r"(?P<non_use>and\s+do\s+not),\s*(?P<imminent>in\s+the\s+case\s+of\s+(?:his|her|their)\s+or\s+their\s+having\s+reason\s+to\s+believe\s+that\s+it\s+is\s+about\s+to\s+be\s+committed),\s*"
        r"(?P<prevent>use\s+all\s+lawful\s+means\s+in\s+(?:his|her|their)\s+or\s+their\s+power\s+to\s+prevent\s+it),\s*"
        r"(?P<on_event>and\s+in\s+the\s+event\s+of\s+its\s+taking\s+place),\s*"
        r"(?P<suppress>do\s+not\s+use\s+all\s+lawful\s+means\s+in\s+(?:his|her|their)\s+or\s+their\s+power\s+to\s+disperse\s+or\s+suppress\s+the\s+riot\s+or\s+unlawful\s+assembly)\."
    )
    party = graph.group(
        "any", graph.atom(words["owner"]), graph.atom(words["interest"])
    )
    awareness = graph.group(
        "any", *(graph.atom(words["agent"], words[key]) for key in ("knows", "belief"))
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(words["event"]), words["event"]),
                party,
                awareness,
                graph.atom(words["notice"]),
                graph.atom(words["non_use"], words["imminent"], words["prevent"]),
                graph.atom(words["suppress"]),
            ),
            graph.effect("state", words["fine"]),
            cue=words["if"],
        ),
        graph.ambiguity(
            words["on_event"],
            "The diagram gives the branch where the prevention condition arose. Which omissions are sufficient when it never arose remains unresolved.",
        ),
    ]


_ACCEPT_OR_OBTAIN = r"accepts\s+or\s+obtains,?\s+or\s+agrees\s+to\s+accept\s+or\s+attempts\s+to\s+obtain"
_BENEFICIARY = r"for\s+(?:himself|herself|themselves)\s+or\s+for\s+any\s+other\s+person"
_OFFICIAL_BODIES = (
    r"with\s+the\s+Government,\s*or\s+with\s+any\s+Member\s+of\s+Parliament\s+or\s+the\s+Cabinet,\s*"
    r"or\s+with\s+any\s+public\s+(?:servant|officer),\s*as\s+such"
)


def _gratification_for_inducing_officer(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        rf"Whoever\s+(?P<receipt>{_ACCEPT_OR_OBTAIN},\s*from\s+any\s+person,\s*{_BENEFICIARY},\s*any\s+gratification\s+whatever),\s*"
        r"(?P<motive>as\s+a\s+motive\s+or\s+reward\s+for\s+inducing,\s*"
        r"(?:by\s+corrupt\s+or\s+illegal\s+means|by\s+the\s+exercise\s+of\s+personal\s+influence),\s*"
        r"any\s+public\s+(?P<role>servant|officer))\s+"
        r"(?P<act>to\s+do\s+or\s+to\s+forbear\s+to\s+do\s+any\s+official\s+act),\s*or\s+"
        r"(?P<favour>in\s+the\s+exercise\s+of\s+the\s+official\s+functions\s+of\s+such\s+public\s+(?P=role)\s+"
        r"to\s+show\s+favour\s+or\s+disfavour\s+to\s+any\s+person),\s*or\s+"
        r"(?P<service>to\s+render\s+or\s+attempt\s+to\s+render\s+any\s+service\s+or\s+disservice\s+to\s+any\s+person),?\s+"
        rf"(?P<bodies>{_OFFICIAL_BODIES}),\s*"
        r"(?P<sentence>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["sentence"].text):
        raise _Unmatched
    purposes = graph.group(
        "any",
        graph.atom(words["act"]),
        graph.atom(words["favour"]),
        graph.atom(words["service"], words["bodies"]),
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["receipt"]),
                graph.atom(words["motive"]),
                purposes,
            ),
            graph.effect("require", words["sentence"]),
            wording=passage,
        )
    ]


def _officer_gratification_explanations(
    graph: _Graph,
    notes: _Passage,
    rule: Test,
    receipt: Test,
    exception: Test,
    motive: Test,
) -> list[Test]:
    words = notes.match(
        r'Explanations\.[—–]\s*[“"]Expecting\s+to\s+be\s+a\s+public\s+(?:servant|officer)[”"]\.\s*'
        r"(?P<if>If)\s+(?P<pretence>a\s+person\s+not\s+expecting\s+to\s+be\s+in\s+office\s+obtains\s+a\s+gratification\s+"
        rf"by\s+deceiving\s+others\s+into\s+a\s+belief\s+that\s+{_COMPARATIVE_PRONOUN}\s+is\s+about\s+to\s+be\s+in\s+office,\s*"
        rf"and\s+that\s+{_COMPARATIVE_PRONOUN}\s+will\s+then\s+serve\s+them),\s*"
        rf"(?P<possible>{_COMPARATIVE_PRONOUN}\s+may\s+be\s+guilty\s+of\s+(?P<cheating>cheating)),\s*but\s+"
        rf"(?P<no_offence>{_COMPARATIVE_PRONOUN}\s+is\s+not\s+guilty\s+of\s+the\s+offence\s+defined\s+in\s+(?P<here>this\s+section))\.\s*"
        r'[“"]Gratification[”"]\.\s*(?P<gratification>The\s+word\s+[“"]gratification[”"]\s+is\s+not\s+restricted\s+to\s+'
        r"pecuniary\s+gratifications,\s*or\s+to\s+gratifications\s+estimable\s+in\s+money)\.\s*"
        r'[“"]Legal\s+remuneration[”"]\.\s*(?P<remuneration>The\s+words\s+[“"]legal\s+remuneration[”"]\s+are\s+not\s+restricted\s+'
        rf"to\s+remuneration\s+which\s+a\s+public\s+(?:servant|officer)\s+can\s+lawfully\s+demand,\s*but\s+include\s+"
        rf"all\s+remuneration\s+which\s+{_COMPARATIVE_PRONOUN}\s+is\s+permitted\s+by\s+law\s+to\s+accept)\.\s*"
        r'[“"]A\s+motive\s+or\s+reward\s+for\s+doing[”"]\.\s*'
        r"(?P<recipient>A\s+person\s+who\s+receives\s+a\s+gratification)\s+"
        rf"(?P<assurance>as\s+a\s+motive\s+for\s+doing\s+what\s+{_COMPARATIVE_PRONOUN}\s+does\s+not\s+intend\s+to\s+do),\s*or\s+"
        rf"(?P<reward>as\s+a\s+reward\s+for\s+doing\s+what\s+{_COMPARATIVE_PRONOUN}\s+has\s+not\s+done),\s*"
        r"(?P<included>comes\s+within\s+these\s+words)\."
    )
    return [
        graph.rule(
            graph.atom(words["pretence"]),
            graph.mention(graph.effect("state", words["possible"]), words["cheating"]),
            cue=words["if"],
        ),
        graph.rule(
            graph.atom(words["pretence"]),
            graph.mention(
                graph.effect("state", words["no_offence"]), words["here"], target=rule
            ),
            cue=words["if"],
        ),
        graph.mention(
            graph.effect("state", words["gratification"]),
            words["gratification"],
            target=receipt,
        ),
        graph.mention(
            graph.effect("state", words["remuneration"]),
            words["remuneration"],
            target=exception,
        ),
        graph.rule(
            graph.group(
                "any",
                *(
                    graph.atom(words["recipient"], words[key])
                    for key in ("assurance", "reward")
                ),
            ),
            graph.mention(
                graph.effect("state", words["included"]),
                words["included"],
                target=motive,
            ),
        ),
    ]


def _gratification_by_public_officer(graph: _Graph, passage: _Passage) -> list[Test]:
    sentence, notes = _split_unnumbered_tail(passage, r"Explanations\.[—–]")
    words = sentence.match(
        r"Whoever,\s*(?P<actual>being)\s+or\s+(?P<expected>expecting\s+to\s+be)\s+"
        r"(?P<actor>a\s+public\s+(?:servant|officer)),\s*"
        rf"(?P<receipt>{_ACCEPT_OR_OBTAIN},\s*from\s+any\s+person,\s*{_BENEFICIARY},\s*any\s+gratification\s+whatever),\s*"
        r"(?P<except>other\s+than)\s+(?P<remuneration>legal\s+remuneration),\s*"
        r"(?P<motive>as\s+a\s+motive\s+or\s+reward)\s+"
        r"(?P<act>for\s+doing\s+or\s+forbearing\s+to\s+do\s+any\s+official\s+act),\s*or\s+"
        r"(?P<favour>for\s+showing\s+or\s+forbearing\s+to\s+show,\s*"
        r"in\s+the\s+exercise\s+of\s+(?:his|her|their)\s+official\s+functions,\s*favour\s+or\s+disfavour\s+to\s+any\s+person),\s*or\s+"
        r"(?P<service>for\s+rendering\s+or\s+attempting\s+to\s+render\s+any\s+service\s+or\s+disservice\s+to\s+any\s+person),?\s+"
        rf"(?P<bodies>{_OFFICIAL_BODIES}),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    status = graph.group(
        "any",
        *(graph.atom(words[key], words["actor"]) for key in ("actual", "expected")),
    )
    receipt = graph.atom(words["receipt"])
    exception = graph.negate(words["except"], graph.atom(words["remuneration"]))
    motive = graph.atom(words["motive"])
    purposes = graph.group(
        "any",
        graph.atom(words["act"]),
        graph.atom(words["favour"]),
        graph.atom(words["service"], words["bodies"]),
    )
    rule = graph.rule(
        graph.group("all", status, receipt, exception, motive, purposes),
        graph.effect("require", words["penalty"]),
        wording=sentence,
    )
    return [
        rule,
        *_officer_gratification_explanations(
            graph, notes, rule, receipt, exception, motive
        ),
    ]


def _officer_receives_valuable_thing(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever,\s*(?P<official>being\s+a\s+public\s+(?P<role>servant|officer)),\s*"
        rf"(?P<receipt>{_ACCEPT_OR_OBTAIN},\s*{_BENEFICIARY},\s*any\s+valuable\s+thing),\s*"
        r"(?P<none>without\s+consideration),\s*or\s+"
        rf"(?P<inadequate>for\s+a\s+consideration\s+which\s+{_COMPARATIVE_PRONOUN}\s+knows\s+to\s+be\s+inadequate),\s*"
        rf"(?P<direct>from\s+any\s+person\s+whom\s+{_COMPARATIVE_PRONOUN}\s+knows\s+to\s+have\s+been,\s*or\s+to\s+be,\s*"
        r"or\s+to\s+be\s+likely\s+to\s+be\s+concerned\s+in\s+any\s+proceedings\s+or\s+business\s+transacted,\s*"
        r"or\s+about\s+to\s+be\s+transacted,\s*by\s+such\s+public\s+(?P=role)),\s*or\s+"
        r"(?P<connected>having\s+any\s+connection\s+with\s+the\s+official\s+functions\s+of\s+(?:himself|herself|themselves)\s+"
        rf"or\s+of\s+any\s+public\s+(?P=role)\s+to\s+whom\s+{_COMPARATIVE_PRONOUN}\s+is\s+subordinate),\s*or\s+"
        rf"(?P<related>from\s+any\s+person\s+whom\s+{_COMPARATIVE_PRONOUN}\s+knows\s+to\s+be\s+interested\s+in\s+or\s+related\s+to\s+"
        r"(?P<ref>the\s+person\s+so\s+concerned)),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    participant = graph.atom(words["direct"])
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["official"]),
                graph.atom(words["receipt"]),
                graph.group(
                    "any", graph.atom(words["none"]), graph.atom(words["inadequate"])
                ),
                graph.group(
                    "any",
                    participant,
                    graph.mention(
                        graph.atom(words["related"]), words["ref"], target=participant
                    ),
                ),
            ),
            graph.effect("require", words["penalty"]),
        ),
        graph.ambiguity(
            words["connected"],
            "The connection to official functions could qualify the giver or the proceedings or business. The selection leaves that attachment unresolved.",
        ),
    ]


def _abetment_by_affected_officer(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever,\s*(?P<actor>being\s+a\s+public\s+(?:servant|officer)),\s*"
        r"(?P<related>in\s+respect\s+of\s+whom\s+either\s+of\s+the\s+offences\s+defined\s+in\s+"
        rf"(?P<references>sections\s+{_PROVISION_CITATION}\s+and\s+{_PROVISION_CITATION})\s+is\s+committed),\s*"
        r"(?P<abet>abets\s+the\s+offence),\s*"
        r"(?P<sentence>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["sentence"].text):
        raise _Unmatched
    outside = graph.mention(graph.atom(words["related"]), words["references"])
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["actor"]),
                outside,
                graph.mention(graph.atom(words["abet"]), words["abet"], target=outside),
            ),
            graph.effect("require", words["sentence"]),
            wording=passage,
        )
    ]


def _official_duty_and_penalty(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever,\s*(?P<actor>being\s+a\s+public\s+(?P<role>servant|officer)),\s*and\s+"
        r"(?P<bound>being\s+legally\s+bound\s+as\s+such\s+public\s+(?P=role)\s+not\s+to\s+"
        r"(?:engage\s+in\s+trade|purchase\s+or\s+bid\s+for\s+certain\s+property)),\s*"
        r"(?P<act>[^.;]+?),\s*(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)"
        r"(?:;\s*and\s+(?P<property>the\s+property),\s*(?P<if>if)\s+"
        r"(?P<purchased>purchased),\s*(?P<confiscation>shall\s+be\s+confiscated))?\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched

    def office() -> tuple[Test, Test]:
        return graph.atom(words["actor"]), graph.mention(
            graph.atom(words["bound"]), words["bound"]
        )

    if re.fullmatch(r"engages\s+in\s+trade", words["act"].text, re.I):
        if words.match["confiscation"] or not words["bound"].text.casefold().endswith(
            "trade"
        ):
            raise _Unmatched
        return [
            graph.rule(
                graph.group("all", *office(), graph.atom(words["act"])),
                graph.effect("require", words["penalty"]),
                wording=passage,
            )
        ]

    actions = words["act"].match(
        r"(?P<buy>purchases)\s+or\s+(?P<bid>bids\s+for)\s+(?P<property>that\s+property),\s*"
        r"(?P<capacity>either\s+in\s+(?:his|her|their)\s+own\s+name\s+or\s+in\s+the\s+name\s+of\s+another,\s*"
        r"or\s+jointly\s+or\s+in\s+shares\s+with\s+others)"
    )
    if not words.match["confiscation"] or not words["bound"].text.casefold().endswith(
        "property"
    ):
        raise _Unmatched
    purchase = graph.atom(actions["buy"], actions["property"], actions["capacity"])
    bidding = graph.atom(actions["bid"], actions["property"], actions["capacity"])
    punishment = graph.rule(
        graph.group("all", *office(), graph.group("any", purchase, bidding)),
        graph.effect("require", words["penalty"]),
    )
    confiscation = graph.rule(
        graph.group(
            "all",
            *office(),
            graph.mention(
                graph.atom(words["property"], words["purchased"]),
                words["purchased"],
                target=purchase,
            ),
        ),
        graph.effect("require", words["property"], words["confiscation"]),
        cue=words["if"],
    )
    return [punishment, confiscation]


def _assumed_public_office_conduct(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<pretence>pretends\s+to\s+hold\s+any\s+particular\s+office\s+as\s+a\s+public\s+(?:servant|officer)),\s*"
        rf"(?P<knowledge>knowing\s+that\s+{_COMPARATIVE_PRONOUN}\s+does\s+not\s+hold\s+such\s+office),\s*or\s+"
        r"(?P<personation>falsely\s+personates\s+any\s+other\s+person\s+holding\s+such\s+office),\s*and\s+"
        r"(?P<act>in\s+such\s+assumed\s+character\s+does\s+or\s+attempts\s+to\s+do\s+any\s+act\s+under\s+colour\s+of\s+such\s+office),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    assumption = graph.group(
        "any",
        graph.atom(words["pretence"], words["knowledge"]),
        graph.atom(words["personation"]),
    )
    return [
        graph.rule(
            graph.group("all", assumption, graph.atom(words["act"])),
            graph.effect("require", words["penalty"]),
            wording=passage,
        )
    ]


def _apparent_official_class_conduct(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever,\s*(?P<outside>not\s+(?:belonging\s+to\s+a\s+certain\s+class\s+of\s+public\s+(?P<role>servants|officers)"
        r"|(?P<military>being\s+a\s+serviceman\s+in\s+the\s+Singapore\s+Armed\s+Forces\s+or\s+any\s+visiting\s+forces\s+lawfully\s+present\s+in\s+Singapore))),\s*"
        r"(?P<act>wears\s+any\s+garb\s+or\s+carries\s+any\s+token\s+resembling\s+any\s+garb\s+or\s+token\s+used\s+by\s+"
        r"(?:that\s+class\s+of\s+public\s+(?P=role)|(?P<military_display>such\s+a\s+serviceman))),\s*"
        r"(?P<intent>with\s+the\s+intention\s+that\s+it\s+may\s+be\s+believed)"
        r"(?:,?\s*or\s+(?P<knowledge>with\s+the\s+knowledge\s+that\s+it\s+is\s+likely\s+to\s+be\s+believed),?)?\s+"
        rf"(?P<class>that\s+{_COMPARATIVE_PRONOUN}\s+(?:belongs\s+to\s+that\s+class\s+of\s+public\s+(?P=role)"
        r"|(?P<military_claim>is\s+such\s+a\s+serviceman))),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    military = tuple(
        words.match[key] for key in ("military", "military_display", "military_claim")
    )
    if (any(military) and not all(military)) or not is_complete_penalty_effect(
        words["penalty"].text
    ):
        raise _Unmatched
    outsider = graph.atom(words["outside"])
    display = graph.atom(words["act"])
    intended = graph.atom(words["intent"], words["class"])
    belief = (
        graph.group("any", intended, graph.atom(words["knowledge"], words["class"]))
        if words.match["knowledge"]
        else intended
    )
    return [
        graph.rule(
            graph.group("all", outsider, display, belief),
            graph.effect("require", words["penalty"]),
            wording=passage,
        )
    ]


def _chapter_applies_to_similar_acts(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"(?P<provisions>The\s+provisions\s+of\s+(?P<scope>this\s+Chapter)\s+relating\s+to\s+offences\s+committed\s+in\s+relation\s+to\s+"
        r"members\s+of\s+the\s+Singapore\s+Armed\s+Forces\s+or\s+any\s+visiting\s+forces\s+lawfully\s+present\s+in\s+Singapore)\s+"
        r"(?P<apply>shall\s+apply),\s*(?P<modifications>with\s+the\s+necessary\s+modifications),\s*"
        r"(?P<similar>to\s+similar\s+acts\s+committed\s+in\s+relation\s+to\s+members\s+of)\s+"
        r"(?P<police>the\s+Singapore\s+Police\s+Force)\s+or\s+"
        r"(?P<attached>any\s+volunteer,\s*auxiliary\s+or\s+special\s+force\s+attached\s+to,\s*or\s+coming\s+under\s+the\s+jurisdiction\s+of,\s*that\s+Force)\."
    )
    return [
        graph.rule(
            graph.group(
                "any",
                *(
                    graph.atom(words["similar"], words[key])
                    for key in ("police", "attached")
                ),
            ),
            graph.mention(
                graph.effect("state", words["provisions"], words["apply"]),
                words["scope"],
            ),
        ),
        graph.ambiguity(
            words["modifications"],
            "The extension requires modifications whose scope depends on the underlying Chapter provisions and the similar act.",
        ),
    ]


def _assembly_membership(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"Whoever,\s+(?P<awareness>being\s+aware\s+of\s+facts\s+(?:which|that)\s+"
        r"(?P<classification>(?:render|make)\s+any\s+(?P<group>assembly|group)\s+an?\s+"
        r"(?P<designation>(?:unlawful|prohibited)\s+(?P=group)))),\s+"
        r"(?P<joining>intentionally\s+joins\s+that\s+(?P=group)),?\s+"
        r"(?P<remaining>or\s+continues\s+in\s+it),\s+"
        r"(?P<effect>is\s+said\s+to\s+be\s+a\s+member\s+of\s+an?\s+(?P=designation))\."
    )
    awareness = graph.mention(
        graph.atom(wording["awareness"]), wording["classification"]
    )
    condition = graph.group("all", awareness, graph.atom(wording["joining"]))
    return [
        graph.rule(condition, graph.effect("state", wording["effect"])),
        graph.ambiguity(
            wording["remaining"],
            "It is unclear whether intentionally also qualifies continuing in the group.",
        ),
    ]


def _public_disturbance_classification(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"Where\s+(?P<count>(?:[2-9]|[1-9]\d{1,2}|two|three|four|five)\s+or\s+more\s+(?:persons|people))\s+"
        r"(?P<disturbance>disturb\s+the\s+public\s+peace\s+by\s+fighting\s+in\s+a\s+public\s+place),\s+"
        r'(?P<effect>they\s+are\s+said\s+to\s+(?:"[^";.]+"|“[^”;.]+”))\.'
    )
    condition = graph.group(
        "all", graph.atom(wording["count"]), graph.atom(wording["disturbance"])
    )
    return [
        graph.rule(condition, graph.effect("state", wording["effect"]), wording=passage)
    ]


def _linked_confinement_classification(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<conduct>Whoever\s+(?P<restraint>wrongfully\s+restrains)\s+any\s+person)\s+"
        r"(?P<result>in\s+such\s+a\s+manner\s+as\s+to\s+prevent\s+that\s+person\s+"
        r"from\s+proceeding\s+beyond\s+certain\s+circumscribing\s+limits),\s*"
        r'(?P<effect>is\s+said\s+[“"]wrongfully\s+to\s+confine[”"]\s+that\s+person)\.'
    )
    restraint = graph.mention(graph.atom(wording["conduct"]), wording["restraint"])
    return [
        graph.rule(
            graph.group("all", restraint, graph.atom(wording["result"])),
            graph.effect("state", wording["effect"]),
            wording=passage,
        )
    ]


def _assembly_common_object(graph: _Graph, passage: _Passage) -> Test:
    method = (
        r"(?P<by>by\s+means\s+of)\s+(?P<force>criminal\s+force),?\s+or\s+"
        r"(?P<show>show\s+of\s+criminal\s+force),\s*"
    )
    property_object = method + (
        r"(?P<person>to\s+any\s+person),\s*"
        r"(?P<possession>to\s+take\s+or\s+obtain\s+possession\s+of\s+any\s+property),?\s+or\s+"
        r"(?P<deprivation>to\s+deprive\s+any\s+person\s+of\s+the\s+enjoyment\s+of\s+a\s+right\s+of\s+way,?\s+"
        r"or\s+of\s+the\s+use\s+of\s+water\s+or\s+other\s+incorporeal\s+right\s+of\s+which\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+is\s+in\s+possession\s+or\s+enjoyment),?\s+or\s+"
        r"(?P<enforcement>to\s+enforce\s+any\s+right\s+or\s+supposed\s+right)"
    )
    compulsion_object = method + (
        r"(?P<compel>to\s+compel\s+any\s+person)\s+"
        rf"(?P<act>to\s+do\s+what\s+{_COMPARATIVE_PRONOUN}\s+is\s+not\s+legally\s+bound\s+to\s+do),?\s+or\s+"
        rf"(?P<omit>to\s+omit\s+to\s+do\s+what\s+{_COMPARATIVE_PRONOUN}\s+is\s+legally\s+entitled\s+to\s+do)"
    )
    if match := re.fullmatch(property_object, passage.text, re.I):
        words = _Capture(passage, match)
        purpose = graph.group(
            "any",
            *(
                graph.atom(words[name])
                for name in ("possession", "deprivation", "enforcement")
            ),
        )
        recipients: tuple[Test, ...] = (graph.atom(words["person"]),)
    elif match := re.fullmatch(compulsion_object, passage.text, re.I):
        words = _Capture(passage, match)
        purpose = graph.group(
            "any",
            *(graph.atom(words["compel"], words[name]) for name in ("act", "omit")),
        )
        recipients = ()
    else:
        return _external_mentions(graph, graph.atom(passage), passage)
    means = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words["by"], words[name]), words[name])
            for name in ("force", "show")
        ),
    )
    return graph.group("all", means, *recipients, purpose)


def _assembly_by_listed_common_object(graph: _Graph, passage: _Passage) -> list[Test]:
    marker = _EXPLANATION_SUFFIX.search(passage.text)
    sentence = passage.slice(0, marker.start()) if marker else passage
    preamble, clauses, _ = _lettered_list(sentence)
    words = preamble.match(
        r"(?P<assembly>An\s+assembly\s+of\s+[1-9]\d{0,2}\s+or\s+more\s+persons)\s+"
        r'(?P<effect>is\s+designated\s+an\s+[“"]unlawful\s+assembly[”"]),?\s+'
        r"(?P<if>if)\s+(?P<object>the\s+common\s+object\s+of\s+the\s+persons\s+composing\s+that\s+assembly\s+is)\s*[—–:]"
    )
    objects = graph.group(
        "any",
        *(
            _assembly_common_object(graph, clause)
            for clause in _list_wording(clauses, join="or")
        ),
        wording=(words["object"],),
    )
    outcome = graph.rule(
        graph.group("all", graph.atom(words["assembly"]), objects),
        graph.effect("state", words["effect"]),
        cue=words["if"],
    )
    if not marker:
        return [outcome]
    change = passage.slice(marker.start()).match(
        rf"{_EXPLANATION_LABEL}(?P<effect>An\s+assembly\s+which\s+was\s+not\s+unlawful\s+when\s+it\s+assembled\s+"
        r"may\s+(?P<subsequent>subsequently\s+become\s+an\s+unlawful\s+assembly))\."
    )
    return [
        outcome,
        graph.mention(
            graph.effect("state", change["effect"]),
            change["subsequent"],
            target=outcome,
        ),
    ]


def _assembly_force_classification(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<cue>Whenever)\s+(?P<force>force)\s+or\s+(?P<violence>violence)\s+(?P<usage>is\s+used)\s+"
        r"(?P<assembly>by\s+an\s+(?P<reference>unlawful\s+assembly))\s+or\s+"
        r"(?P<member>by\s+any\s+member\s+thereof),\s*"
        r"(?P<object>in\s+prosecution\s+of\s+the\s+common\s+object\s+of\s+such\s+assembly),\s*"
        r"(?P<outcome>every\s+member\s+of\s+such\s+assembly\s+is\s+guilty\s+of\s+the\s+offence\s+of\s+[^.;,!?\r\n]+)\."
    )
    assembly = graph.mention(graph.atom(wording["assembly"]), wording["reference"])
    return [
        graph.rule(
            graph.group(
                "all",
                graph.group(
                    "any",
                    *(
                        graph.atom(wording[name], wording["usage"])
                        for name in ("force", "violence")
                    ),
                ),
                graph.group(
                    "any",
                    assembly,
                    graph.atom(wording["member"]),
                ),
                graph.atom(wording["object"]),
            ),
            graph.effect("state", wording["outcome"]),
            wording=passage,
            cue=wording["cue"],
        )
    ]


def _cheating_explanations(
    graph: _Graph,
    passages: tuple[_Passage, ...],
    deception: Test,
    property_: Test,
    act_or_omission: Test,
) -> list[Test]:
    if len(passages) != 5:
        raise _Unmatched
    conceal, contract, agent, entity_deception, entity_inducement = passages
    concealed = conceal.match(
        r"(?P<test>A\s+dishonest\s+concealment\s+of\s+facts)\s+"
        r"(?P<effect>is\s+a\s+deception\s+within\s+the\s+meaning\s+of\s+(?P<scope>this\s+section))\."
    )
    breach = contract.match(
        r"Mere\s+breach\s+of\s+contract\s+is\s+not\s+of\s+itself\s+proof\s+of\s+an\s+original\s+fraudulent\s+intent\."
    )
    representation = agent.match(
        r"(?P<representation>Whoever\s+makes\s+a\s+representation\s+through\s+any\s+agent)\s+"
        r"(?P<effect>is\s+to\s+be\s+treated\s+as\s+having\s+made\s+the\s+representation\s+(?:himself|herself|themself))\."
    )
    entity = r"A\s+person\s+that\s+is\s+a\s+company\s+or\s+association\s+or\s+body\s+of\s+persons,\s*whether\s+incorporated\s+or\s+not,"
    deemed_deceived = entity_deception.match(
        entity
        + r"\s+can\s+be\s+deceived\s+for\s+the\s+purposes\s+of\s+(?P<scope>this\s+section),\s*"
        r"even\s+though\s+none\s+of\s+its\s+individual\s+officers,\s*employees\s+or\s+agents\s+is\s+personally\s+deceived\."
    )
    deemed_induced = entity_inducement.match(
        entity
        + r"\s+can\s+be\s+induced\s+to\s+act\s+in\s+a\s+manner\s+mentioned\s+in\s+(?P<scope>this\s+section)\s+"
        r"even\s+though\s+none\s+of\s+its\s+individual\s+officers,\s*employees\s+or\s+agents\s+is\s+personally\s+induced\s+to\s+act\s+in\s+such\s+manner\."
    )
    induced = graph.effect("state", entity_inducement)
    for target in (property_, act_or_omission):
        graph.mention(induced, deemed_induced["scope"], target=target)
    return [
        graph.rule(
            graph.atom(concealed["test"]),
            graph.mention(
                graph.effect("state", concealed["effect"]),
                concealed["scope"],
                target=deception,
            ),
            wording=conceal,
        ),
        graph.effect("state", breach.passage),
        graph.rule(
            graph.atom(representation["representation"]),
            graph.effect("state", representation["effect"]),
        ),
        graph.mention(
            graph.effect("state", entity_deception),
            deemed_deceived["scope"],
            target=deception,
        ),
        induced,
    ]


def _cheating_by_deceptive_inducement(graph: _Graph, passage: _Passage) -> list[Test]:
    primary, explanations = _explanation_blocks(passage)
    words = primary.match(
        r"(?P<deception>Whoever,\s*by\s+deceiving\s+any\s+person),\s*"
        r"(?P<concession>whether\s+or\s+not\s+such\s+deception\s+was\s+the\s+sole\s+or\s+main\s+inducement),\s*"
        r"(?P<fraud>fraudulently)\s+or\s+(?P<dishonest>dishonestly)\s+"
        r"(?P<induce>induces\s+the\s+person\s+so\s+deceived)\s+"
        r"(?P<delivery>to\s+deliver\s+or\s+cause\s+the\s+delivery\s+of\s+any\s+property\s+to\s+any\s+person),?\s+or\s+"
        r"(?P<retention>to\s+consent\s+that\s+any\s+person\s+shall\s+retain\s+any\s+property),?\s+or\s+"
        r"(?P<intent>intentionally\s+induces\s+the\s+person\s+so\s+deceived\s+to\s+do\s+or\s+omit\s+to\s+do\s+anything)\s+"
        rf"(?P<counterfactual>which\s+{_COMPARATIVE_PRONOUN}\s+would\s+not\s+do\s+or\s+omit\s+to\s+do\s+if\s+"
        rf"{_COMPARATIVE_PRONOUN}\s+were\s+not\s+so\s+deceived),?\s+and\s+"
        r"(?P<harm>which\s+act\s+or\s+omission\s+causes\s+or\s+is\s+likely\s+to\s+cause\s+damage\s+or\s+harm\s+to\s+any\s+"
        r"person\s+in\s+body,\s*mind,\s*reputation\s+or\s+property),\s*"
        r'(?P<effect>is\s+said\s+to\s+[“"]cheat[”"])\.'
    )
    deception = graph.atom(words["deception"], words["concession"])
    property_ = graph.group(
        "all",
        graph.group(
            "any",
            *(
                graph.mention(graph.atom(words[k]), words[k])
                for k in ("fraud", "dishonest")
            ),
        ),
        graph.group(
            "any",
            *(graph.atom(words["induce"], words[k]) for k in ("delivery", "retention")),
        ),
    )
    conduct = graph.group(
        "all",
        graph.atom(words["intent"]),
        graph.atom(words["counterfactual"]),
        graph.atom(words["harm"]),
    )
    result = graph.rule(
        graph.group("all", deception, graph.group("any", property_, conduct)),
        graph.effect("state", words["effect"]),
        wording=primary,
    )
    return [
        result,
        *_cheating_explanations(graph, explanations, deception, property_, conduct),
    ]


def _cheating_by_personation(graph: _Graph, passage: _Passage) -> list[Test]:
    primary, explanations = _explanation_blocks(passage)
    words = primary.match(
        r'(?P<effect>A\s+person\s+is\s+said\s+to\s+[“"]cheat\s+by\s+personation[”"]),?\s+'
        rf"(?P<cue>if)\s+(?P<cheating>{_COMPARATIVE_PRONOUN}\s+(?P<cheats>cheats))\s+"
        r"(?P<pretence>by\s+pretending\s+to\s+be\s+some\s+other\s+person),?\s+or\s+"
        r"(?P<substitution>by\s+knowingly\s+substituting\s+one\s+person\s+for\s+another),?\s+or\s+"
        rf"(?P<representation>representing\s+that\s+{_COMPARATIVE_PRONOUN}\s+or\s+any\s+other\s+person\s+is\s+a\s+person\s+"
        rf"other\s+than\s+{_COMPARATIVE_PRONOUN}\s+or\s+such\s+other\s+person\s+really\s+is)\."
    )
    match explanations:
        case (note,):
            clarification = note.match(
                r"The\s+offence\s+is\s+committed\s+whether\s+the\s+individual\s+personated\s+is\s+a\s+real\s+or\s+an\s+imaginary\s+person\."
            )
        case _:
            raise _Unmatched
    definition = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(words["cheating"]), words["cheats"]),
            graph.group(
                "any",
                *(
                    graph.atom(words[k])
                    for k in ("pretence", "substitution", "representation")
                ),
            ),
        ),
        graph.effect("state", words["effect"]),
        wording=primary,
        cue=words["cue"],
    )
    return [
        definition,
        graph.mention(
            graph.effect("state", note), clarification.passage, target=definition
        ),
    ]


def _cheating_against_protected_interest(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"(?P<cheating>Whoever\s+(?P<cheats>cheats))\s+"
        r"(?P<knowledge>with\s+the\s+knowledge\s+that\s+(?:he|she|the\s+person)\s+is\s+likely\s+thereby\s+"
        r"to\s+cause\s+wrongful\s+loss\s+to\s+a\s+person)\s+"
        r"(?P<interest>whose\s+interest,\s*in\s+the\s+transaction\s+to\s+which\s+the\s+cheating\s+relates,\s*"
        r"(?:he|she|the\s+person)\s+was\s+bound)\s+either\s+(?P<law>by\s+law)\s+or\s+(?P<contract>by\s+a\s+legal\s+contract)\s+"
        r"(?P<protect>to\s+protect)\s+(?P<sentence>shall\s+be\s+punished\s+with\s+[^;.!?\r\n]+)\."
    )
    if not is_complete_penalty_effect(words["sentence"].text):
        raise _Unmatched
    interest = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(words["interest"], words[arm], words["protect"]), words[arm]
            )
            for arm in ("law", "contract")
        ),
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(words["cheating"]), words["cheats"]),
                graph.atom(words["knowledge"]),
                interest,
            ),
            graph.effect("require", words["sentence"]),
            wording=passage,
        )
    ]


def _intent_to_forge_record(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"(?P<conduct>Whoever\s+makes\s+any\s+(?P<record>false\s+document\s+or\s+electronic\s+record\s+"
        r"or\s+part\s+of\s+a\s+document\s+or\s+an\s+electronic\s+record))\s+"
        r"(?P<intent>with\s+intent)\s+(?P<damage>to\s+cause\s+damage\s+or\s+injury\s+to\s+the\s+public\s+or\s+to\s+any\s+person),?\s+or\s+"
        r"(?P<claim>to\s+support\s+any\s+claim\s+or\s+title),?\s+or\s+"
        r"(?P<property>to\s+cause\s+any\s+person\s+to\s+part\s+with\s+property),?\s+"
        r"(?P<contract>or\s+to\s+enter\s+into\s+any\s+express\s+or\s+implied\s+contract),?\s+or\s+"
        r"(?P<fraud_intent>with\s+intent)\s+(?P<commit>to\s+commit\s+fraud)\s+or\s+"
        r"(?P<fraud>that\s+fraud\s+may\s+be\s+committed),\s*(?P<effect>commits\s+forgery)\."
    )
    intent = graph.group(
        "any",
        *(
            graph.atom(words["intent"], words[name])
            for name in ("damage", "claim", "property")
        ),
        graph.atom(words["fraud_intent"], words["commit"]),
        graph.atom(words["fraud_intent"], words["fraud"]),
    )
    conduct = graph.mention(graph.atom(words["conduct"]), words["record"])
    return [
        graph.rule(
            graph.group("all", conduct, intent), graph.effect("state", words["effect"])
        ),
        graph.ambiguity(
            words["contract"],
            "The contract phrase does not state who enters the contract. It may continue the reference to causing another person to act.",
        ),
    ]


def _forgery_for_a_stated_purpose(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"(?P<trigger>Whoever\s+commits\s+(?P<forgery>forgery)),\s*"
        r"(?P<intent>intending\s+that\s+the\s+document\s+or\s+electronic\s+record\s+forged)\s+"
        r"(?:(?P<cheating>shall\s+be\s+used\s+for\s+the\s+purpose\s+of\s+cheating)|"
        r"(?P<harm>shall\s+harm\s+the\s+reputation\s+of\s+any\s+person),?\s+or\s+"
        r"(?P<knowledge>knowing\s+that\s+it\s+is\s+likely\s+to\s+be\s+used\s+for\s+(?P<purpose>that\s+purpose))),\s*"
        + _PRISON_WITH_OPTIONAL_ADDITIONAL
        + r"\."
    )

    def condition() -> Test:
        forgery = graph.mention(graph.atom(words["trigger"]), words["forgery"])
        if words.match["cheating"]:
            intent = graph.mention(
                graph.atom(words["intent"], words["cheating"]), words["cheating"]
            )
            return graph.group("all", forgery, intent)
        intent = graph.atom(words["intent"], words["harm"])
        knowledge = graph.mention(
            graph.atom(words["knowledge"]),
            words["purpose"],
            target=intent,
            target_excerpt=words["harm"],
        )
        return graph.group("all", forgery, graph.group("any", intent, knowledge))

    return _separate_sanctions(graph, words, condition)


def _forgery_of_public_or_authorising_records(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"(?P<trigger>Whoever\s+(?P<forges>forges)\s+a\s+document\s+or\s+an\s+electronic\s+record),\s*"
        r"(?P<purport>purporting\s+to\s+be)\s+"
        r"(?P<court>a\s+record\s+or\s+proceeding\s+of\s+or\s+before\s+a\s+court\s+of\s+justice),?\s+or\s+"
        r"(?P<events>a\s+register\s+of\s+birth,\s*baptism,\s*marriage\s+or\s+burial),?\s+or\s+"
        r"(?P<register>a\s+register\s+kept\s+by\s+a\s+public\s+servant\s+as\s+such),?\s+or\s+"
        r"(?P<item>a\s+certificate\s+or\s+document\s+or\s+an\s+electronic\s+record),\s*"
        r"(?P<public>purporting\s+to\s+be\s+made\s+by\s+a\s+public\s+servant\s+in\s+(?:his|her|their)\s+official\s+capacity),?\s+or\s+"
        r"(?P<authority>an\s+authority)\s+(?P<suit>to\s+institute\s+or\s+defend\s+a\s+suit),?\s+or\s+"
        r"(?P<proceed>to\s+take\s+any\s+proceedings\s+therein),?\s+or\s+"
        r"(?P<judgment>to\s+confess\s+judgment),?\s+or\s+(?P<power>a\s+power\s+of\s+attorney),\s*"
        + _PRISON_WITH_OPTIONAL_ADDITIONAL
        + r"\."
    )

    def condition() -> Test:
        records = graph.group(
            "any",
            graph.atom(words["purport"], words["court"]),
            graph.atom(words["purport"], words["events"]),
            graph.mention(
                graph.atom(words["purport"], words["register"]), words["register"]
            ),
            graph.mention(graph.atom(words["item"], words["public"]), words["public"]),
            graph.group(
                "any",
                *(
                    graph.atom(words["purport"], words["authority"], words[name])
                    for name in ("suit", "proceed", "judgment")
                ),
            ),
            graph.mention(graph.atom(words["purport"], words["power"]), words["power"]),
        )
        forgery = graph.mention(graph.atom(words["trigger"]), words["forges"])
        return graph.group("all", forgery, records)

    return _separate_sanctions(graph, words, condition)


def _forgery_of_dispositive_records(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"(?P<trigger>Whoever\s+(?P<forges>forges)\s+a\s+document)\s+"
        r"(?P<is>which\s+purports\s+to\s+be)\s+(?P<security>a\s+valuable\s+security)\s+or\s+"
        r"(?P<will>a\s+will),?\s+or\s+(?P<adopt>an\s+authority\s+to\s+adopt\s+a\s+child),?\s+or\s+"
        r"(?P<authority>which\s+purports\s+to\s+give\s+authority\s+to\s+any\s+person)\s+"
        r"(?P<transfer>to\s+make\s+or\s+transfer\s+any\s+valuable\s+security),?\s+or\s+"
        r"(?P<receive>to\s+receive\s+the\s+principal,\s*interest,?\s+or\s+dividends\s+thereon),?\s+or\s+"
        r"(?P<deliver>to\s+receive\s+or\s+deliver\s+any\s+money,\s*movable\s+property,?\s+or\s+valuable\s+security),?\s+or\s+"
        r"(?P<receipt>any\s+document\s+purporting\s+to\s+be)\s+"
        r"(?P<payment>an\s+acquittance\s+or\s+a\s+receipt,\s*acknowledging\s+the\s+payment\s+of\s+money),?\s+or\s+"
        r"(?P<property>an\s+acquittance\s+or\s+a\s+receipt\s+for\s+the\s+delivery\s+of\s+any\s+movable\s+property\s+or\s+valuable\s+security),\s*"
        + _PRISON_WITH_OPTIONAL_ADDITIONAL
        + r"\."
    )

    def condition() -> Test:
        standalone = graph.group(
            "any",
            *(
                graph.mention(graph.atom(words["is"], words[name]), words[name])
                for name in ("security", "will", "adopt")
            ),
        )
        authorisations = graph.group(
            "any",
            *(
                graph.mention(graph.atom(words["authority"], words[name]), words[name])
                for name in ("transfer", "receive", "deliver")
            ),
        )
        acknowledgements = graph.group(
            "any",
            graph.atom(words["receipt"], words["payment"]),
            graph.mention(
                graph.atom(words["receipt"], words["property"]), words["property"]
            ),
        )
        forgery = graph.mention(graph.atom(words["trigger"]), words["forges"])
        return graph.group(
            "all",
            forgery,
            graph.group("any", standalone, authorisations, acknowledgements),
        )

    return _separate_sanctions(graph, words, condition)


def _forgery_impression_instrument(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<make>makes\s+or\s+counterfeits)\s+"
        r"(?P<instrument>any\s+seal,\s*plate\s+or\s+other\s+instrument\s+for\s+making\s+an\s+impression),\s*"
        r"(?P<purpose>intending\s+that\s+the\s+same\s+shall\s+be\s+used\s+for\s+the\s+purpose\s+of\s+committing\s+any\s+forgery\s+"
        rf"which\s+would\s+be\s+punishable\s+under\s+(?:any\s+section\s+of\s+this\s+Chapter\s+other\s+than\s+)?section\s+{_PROVISION_CITATION}),\s*or\s+"
        rf"(?P<possess>(?P<same_intent>with\s+such\s+intent)\s+has\s+in\s+{_POSSESSIVE}\s+possession\s+"
        r"(?P<same_instrument>any\s+such\s+seal,\s*plate\s+or\s+other\s+instrument)),\s*"
        r"(?P<knows>knowing\s+the\s+same\s+to\s+be\s+counterfeit),\s*"
        + _PRISON_AND_FINE_LIABILITY
    )
    purpose = _external_mentions(graph, graph.atom(words["purpose"]), words["purpose"])
    makes = graph.atom(words["make"], words["instrument"])
    possesses = graph.mention(
        graph.atom(words["possess"]), words["same_intent"], target=purpose
    )
    graph.mention(
        possesses,
        words["same_instrument"],
        target=makes,
        target_excerpt=words["instrument"],
    )
    return _prison_and_fine_routes(
        graph,
        words,
        graph.group(
            "all",
            purpose,
            graph.group(
                "any",
                makes,
                graph.group("all", possesses, graph.atom(words["knows"])),
            ),
        ),
    )


def _counterfeit_authentication_mark(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<make>counterfeits\s+upon\s+or\s+in\s+the\s+substance\s+of\s+any\s+material)\s+"
        r"(?P<mark>any\s+device\s+or\s+mark\s+used\s+for\s+the\s+purpose\s+of\s+authenticating\s+"
        rf"any\s+(?:document|document\s+or\s+electronic\s+record\s+other\s+than\s+the\s+documents)\s+described\s+in\s+section\s+{_PROVISION_CITATION}),\s*"
        r"(?P<purpose>intending\s+that\s+such\s+device\s+or\s+mark\s+shall\s+be\s+used\s+for\s+the\s+purpose\s+of\s+giving\s+the\s+appearance\s+of\s+authenticity\s+"
        r"to\s+any\s+document(?:\s+or\s+electronic\s+record)?\s+then\s+forged\s+or\s+thereafter\s+to\s+be\s+forged\s+on\s+such\s+material),\s*or\s+"
        rf"(?P<possess>who\s+(?P<same_intent>with\s+such\s+intent)\s+has\s+in\s+{_POSSESSIVE}\s+possession\s+any\s+material\s+"
        r"upon\s+or\s+in\s+the\s+substance\s+of\s+which\s+(?P<same_mark>any\s+such\s+device\s+or\s+mark)\s+has\s+been\s+counterfeited),\s*"
        + _PRISON_AND_FINE_LIABILITY
    )
    mark = _external_mentions(graph, graph.atom(words["mark"]), words["mark"])
    purpose = graph.atom(words["purpose"])
    possesses = graph.atom(words["possess"])
    graph.mention(possesses, words["same_intent"], target=purpose)
    graph.mention(possesses, words["same_mark"], target=mark)
    condition = graph.group(
        "all",
        purpose,
        graph.group(
            "any", graph.group("all", graph.atom(words["make"]), mark), possesses
        ),
    )
    return _prison_and_fine_routes(graph, words, condition)


def _forged_record_possession_tiers(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        rf"Whoever\s+(?P<possession>has\s+in\s+{_POSSESSIVE}\s+possession\s+any\s+document\s+or\s+electronic\s+record),\s*"
        r"(?P<knows>knowing\s+the\s+same\s+to\s+be\s+forged),\s*and\s+"
        r"(?P<intent>intending\s+that\s+the\s+same\s+shall\s+fraudulently\s+or\s+dishonestly\s+be\s+used\s+as\s+genuine),\s*"
        r"(?P<ordinary_sentence>(?P<modal>shall),\s*(?P<record>if\s+the\s+document\s+or\s+electronic\s+record\s+is\s+one\s+of\s+the\s+descriptions\s+mentioned\s+in\s+"
        rf"section\s+{_PROVISION_CITATION}),\s*(?P<ordinary>be\s+punished\s+with\s+imprisonment[^;]+));\s*and\s+"
        r"(?P<special_sentence>(?P<document>if\s+the\s+document\s+is\s+one\s+of\s+the\s+descriptions\s+mentioned\s+in\s+"
        rf"section\s+{_PROVISION_CITATION}),\s*(?P<special>shall\s+be\s+punished\s+with\s+imprisonment[^.;]+))\."
    )
    sanctions = []
    for classification, penalty in (("record", "ordinary"), ("document", "special")):
        case = words[classification]
        condition = graph.group(
            "all",
            graph.atom(words["possession"]),
            graph.mention(graph.atom(words["knows"]), words["knows"]),
            graph.atom(words["intent"]),
            _external_mentions(graph, graph.atom(case), case),
        )
        terms = words[penalty].match(
            r"(?P<prison>(?:shall\s+)?be\s+punished\s+with\s+imprisonment[^,.;]+),\s*and\s+"
            r"(?P<fine>shall\s+also\s+be\s+liable\s+to\s+(?:a\s+)?fine)"
        )
        prison = terms["prison"]
        modal = () if penalty == "special" else (words["modal"],)
        if not is_complete_penalty_effect(
            " ".join(part.text for part in (*modal, prison))
        ):
            raise _Unmatched
        sanctions.append(
            graph.rule(
                condition,
                graph.sanction_group(
                    "all_of",
                    words[penalty],
                    graph.effect("require", prison),
                    graph.effect("state", terms["fine"]),
                ),
                wording=words[penalty + "_sentence"],
            )
        )
    return sanctions


_INSTRUMENT_ACCESS = (
    rf"(?P<make>makes)\s+or\s+(?P<has>has)\s+(?P<custody>in\s+{_POSSESSIVE}\s+custody)"
    rf"\s+or\s+(?P<control>under\s+{_POSSESSIVE}\s+control)\s+"
    r"(?P<item>a\s+machine\s+or\s+implement,\s*or\s+paper\s+or\s+other\s+material)"
)


def _instrument_making_or_custody(graph: _Graph, words: _Capture) -> Test:
    return graph.group(
        "any",
        graph.atom(words["make"], words["item"]),
        *(
            graph.atom(words["has"], words[key], words["item"])
            for key in ("custody", "control")
        ),
    )


def _equipment_designed_for_false_instruments(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"Whoever\s+"
        + _INSTRUMENT_ACCESS
        + rf",\s*which\s+(?P<knowledge>to\s+{_POSSESSIVE}\s+knowledge)\s+"
        r"(?P<design>is\s+or\s+has\s+been\s+specifically\s+designed\s+or\s+adapted\s+for\s+the\s+making\s+of\s+any\s+"
        r"(?P<instrument>false\s+instrument))\s+" + _DIRECT_PENALTY
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    use = graph.mention(
        graph.atom(words["knowledge"], words["design"]), words["instrument"]
    )
    return [
        graph.rule(
            graph.group("all", _instrument_making_or_custody(graph, words), use),
            graph.effect("require", words["penalty"]),
        )
    ]


def _equipment_with_deceptive_intended_use(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    opening, (access, intended), indent = _list_parts(passage, ("a", "b"), nested=True)
    opening.match(r"Any\s+person\s+\(A\)\s+who\s*[—–:]")
    words = access.match(
        _INSTRUMENT_ACCESS
        + r",\s*which\s+(?P<design>is\s+or\s+has\s+been\s+specifically\s+designed\s+or\s+adapted\s+for\s+the\s+making\s+of\s+any\s+instrument);\s+and"
    )
    lead, (use, harm), _ = _list_parts(intended, ("i", "ii"), marker=_ROMAN)
    intention = lead.match(r"(?P<intent>intends\s+that)\s*[—–:]")
    aim = use.match(
        r"(?P<creation>(?:he|she|they|A)\s+or\s+another\s+person\s+makes\s+a\s+"
        r"(?P<instrument>false\s+instrument)\s+using\s+(?P<item>the\s+machine\s+or\s+implement,\s*or\s+paper\s+or\s+other\s+material))\s+"
        r"(?P<inducement>in\s+order\s+to\s+induce\s+another\s+person\s+\(B\)\s+to\s+accept\s+it\s+as\s+genuine);\s+and"
    )
    ending = harm.match(
        r"(?P<result>by\s+reason\s+of\s+(?P<acceptance>so\s+accepting\s+it),\s*B\s+does\s+or\s+does\s+not\s+do\s+some\s+act\s+"
        rf"(?P<prejudice>to\s+B[’']s\s+or\s+any\s+other\s+person[’']s\s+prejudice)),{_LINE_GAP}"
        r"(?P<indent>[ \t]*)(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    _require_dedent(indent, ending.match["indent"])
    if not is_complete_penalty_effect(ending["penalty"].text):
        raise _Unmatched
    equipment = _instrument_making_or_custody(graph, words)
    deceptive_use = graph.atom(intention["intent"], aim["creation"], aim["inducement"])
    graph.mention(deceptive_use, aim["instrument"])
    graph.mention(
        deceptive_use, aim["item"], target=equipment, target_excerpt=words["item"]
    )
    intended_outcome = graph.atom(intention["intent"], ending["result"])
    graph.mention(
        intended_outcome,
        ending["acceptance"],
        target=deceptive_use,
        target_excerpt=aim["inducement"],
    )
    graph.mention(intended_outcome, ending["prejudice"])
    return [
        graph.rule(
            graph.group(
                "all",
                equipment,
                graph.atom(words["item"], words["design"]),
                graph.group("all", deceptive_use, intended_outcome),
            ),
            graph.effect("require", ending["penalty"]),
        )
    ]


def _interference_with_dispositive_document(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<fraudulent>fraudulently)\s+or\s+(?P<dishonest>dishonestly),\s*or\s+"
        r"(?P<intent>with\s+intent\s+to\s+cause\s+damage\s+or\s+injury\s+to\s+the\s+public\s+or\s+to\s+any\s+person),\s*"
        r"(?P<alter>cancels,\s*destroys,?\s+or\s+defaces),\s*or\s+"
        r"(?P<try_alter>attempts\s+to\s+cancel,\s*destroy,?\s+or\s+deface),\s*or\s+"
        r"(?P<conceal>secretes),\s*or\s+(?P<try_conceal>attempts\s+to\s+secrete)\s+"
        r"(?P<document>any\s+document\s+which\s+is\s+or\s+purports\s+to\s+be)\s+"
        r"(?P<will>a\s+will),\s*or\s+(?P<adoption>an\s+authority\s+to\s+adopt\s+a\s+child),\s*or\s+"
        r"(?P<security>any\s+valuable\s+security),\s*or\s+(?P<damage>commits\s+(?P<mischief>mischief)\s+"
        r"in\s+respect\s+to\s+(?P<same>such\s+document)),\s*"
        + _PRISON_AND_FINE_LIABILITY
    )
    document = graph.group(
        "any",
        *(
            graph.atom(words["document"], words[key])
            for key in ("will", "adoption", "security")
        ),
    )
    mischief = graph.mention(graph.atom(words["damage"]), words["mischief"])
    graph.mention(mischief, words["same"], target=document)
    return _prison_and_fine_routes(
        graph,
        words,
        graph.group(
            "all",
            graph.group(
                "any",
                *(
                    graph.atom(words[key])
                    for key in ("fraudulent", "dishonest", "intent")
                ),
            ),
            document,
            graph.group(
                "any",
                *(
                    graph.atom(words[key])
                    for key in ("alter", "try_alter", "conceal", "try_conceal")
                ),
                mischief,
            ),
        ),
    )


_EMPLOYMENT_RECORDS = r"book,\s*electronic\s+record,\s*paper,\s*writing,\s*valuable\s+security\s+or\s+account"


def _false_entries_and_employer_records(graph: _Graph, passage: _Passage) -> list[Test]:
    operative, explanations = _numbered_explanations(passage)
    if len(explanations) != 2:
        raise _Unmatched
    words = operative.match(
        r"Whoever,\s*(?P<role>being\s+a\s+clerk,\s*officer\s+or\s+servant),\s*or\s+"
        r"(?P<capacity>employed\s+or\s+acting\s+in\s+the\s+capacity\s+of\s+a\s+clerk,\s*officer\s+or\s+servant),\s*"
        r"(?P<first_fault>intentionally\s+and\s+with\s+intent\s+to\s+defraud)\s+"
        r"(?P<alteration>destroys,\s*alters,\s*conceals,\s*mutilates\s+or\s+falsifies)\s+"
        rf"(?P<book>any\s+{_EMPLOYMENT_RECORDS}\s+(?P<set>or\s+a\s+set\s+thereof))\s+"
        rf"(?P<owned>which\s+belongs\s+to\s+or\s+is\s+in\s+the\s+possession\s+of\s+{_POSSESSIVE}\s+employer),\s*or\s+"
        r"(?P<received>has\s+been\s+received\s+by\s+(?:him|her|them)\s+for\s+or\s+on\s+behalf\s+of\s+"
        rf"{_POSSESSIVE}\s+employer),\s*or\s+"
        r"(?P<second_fault>intentionally\s+and\s+with\s+intent\s+to\s+defraud)\s+"
        r"(?P<false_entry>makes\s+or\s+abets\s+the\s+making\s+of\s+any\s+false\s+entry\s+in),\s*or\s+"
        r"(?P<material>omits\s+or\s+alters\s+or\s+abets\s+the\s+omission\s+or\s+alteration\s+of\s+"
        r"any\s+material\s+particular\s+from\s+or\s+in)\s+"
        rf"(?P<same>any\s+such\s+{_EMPLOYMENT_RECORDS}\s+or\s+a\s+set\s+thereof),\s*"
        + _DIRECT_PENALTY
    )
    charging = (
        explanations[0]
        .slice(0)
        .match(
            r"Explanation\s+1\.[—–]\s*(?P<sufficient>It\s+shall\s+be\s+sufficient)\s+"
            r"(?P<charge>in\s+any\s+charge\s+under\s+(?P<here>this\s+section))\s+"
            r"(?P<pleading>to\s+allege\s+a\s+general\s+intent\s+to\s+defraud\s+without\s+naming\s+any\s+particular\s+person\s+intended\s+to\s+be\s+defrauded,?\s+"
            r"or\s+specifying\s+any\s+particular\s+sum\s+of\s+money\s+intended\s+to\s+be\s+the\s+subject\s+of\s+the\s+fraud\s+"
            r"or\s+any\s+particular\s+day\s+on\s+which\s+the\s+offence\s+was\s+committed)\."
        )
    )
    sets = (
        explanations[1]
        .slice(0)
        .match(
            r"Explanation\s+2\.[—–]\s*(?P<items>Any\s+books,\s*electronic\s+records,\s*papers,\s*writings,\s*valuable\s+securities\s+or\s+accounts\s+or\s+any\s+combination\s+thereof)\s+"
            r"(?P<finding>form\s+a\s+set)\s+(?P<if>if)\s+"
            r"(?P<similarity>they\s+serve\s+the\s+same\s+function\s+or\s+purpose\s+in\s+relation\s+to\s+the\s+employer[’']s\s+affairs\s+or\s+business)\."
        )
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    record = graph.group(
        "any", *(graph.atom(words["book"], words[key]) for key in ("owned", "received"))
    )
    entry_actions = graph.group(
        "any",
        *(
            graph.mention(
                graph.atom(words[key], words["same"]), words["same"], target=record
            )
            for key in ("false_entry", "material")
        ),
    )
    offence = graph.rule(
        graph.group(
            "all",
            graph.group(
                "any", graph.atom(words["role"]), graph.atom(words["capacity"])
            ),
            record,
            graph.group(
                "any",
                graph.atom(words["first_fault"], words["alteration"]),
                graph.group("all", graph.atom(words["second_fault"]), entry_actions),
            ),
        ),
        graph.effect("require", words["penalty"]),
    )
    return [
        offence,
        graph.rule(
            graph.mention(
                graph.atom(charging["charge"]), charging["here"], target=offence
            ),
            graph.effect("state", charging["sufficient"], charging["pleading"]),
            wording=charging.passage,
        ),
        graph.rule(
            graph.atom(sets["items"], sets["similarity"]),
            graph.mention(
                graph.effect("state", sets["finding"]),
                sets["finding"],
                target=record,
                target_excerpt=words["set"],
            ),
            wording=sets.passage,
            cue=sets["if"],
        ),
    ]


def _paired_forgery_classifications(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<paper>A\s+false\s+(?P<document>document))\s+or\s+"
        r"(?P<digital>false\s+(?P<record>electronic\s+record)),\s*"
        r"(?P<made>made)\s+(?P<whole>wholly)\s+or\s+(?P<part>in\s+part)\s+(?P<method>by\s+(?P<forgery>forgery)),\s*"
        r'(?P<effect>is\s+designated)\s+(?P<forged_document>[“"]a\s+forged\s+document[”"])\s+or\s+'
        r'(?P<forged_record>[“"]a\s+forged\s+electronic\s+record[”"]),\s*respectively\.'
    )

    def method() -> Test:
        return graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(wording["made"], wording[name], wording["method"]),
                    wording["forgery"],
                )
                for name in ("whole", "part")
            ),
        )

    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(wording[subject]), wording[ref]),
                method(),
            ),
            graph.effect("state", wording["effect"], wording[label]),
            wording=passage,
        )
        for subject, ref, label in (
            ("paper", "document", "forged_document"),
            ("digital", "record", "forged_record"),
        )
    ]


def _offence_classification_sentence(passage: _Passage) -> _Capture:
    word = r"[^\W\d_]+(?:[-‐‑][^\W\d_]+)*"
    return passage.match(
        r"Whoever\s+(?P<conduct>[^.?!;]+?),\s*"
        rf'(?P<effect>is\s+said\s+to\s+commit\s+(?P<term>[“"]{word}(?:\s+{word}){{0,3}}[”"]))\.'
    )


def _trespass_through_entry_or_remaining(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    clause = _offence_classification_sentence(passage)
    words = clause["conduct"].match(
        r"(?P<entry>enters\s+into\s+or\s+upon)\s+(?P<property>property\s+in\s+the\s+possession\s+of\s+another)\s+"
        r"(?P<intent1>with\s+intent)\s+(?P<offence1>to\s+commit\s+an\s+offence)\s+or\s+"
        r"(?P<acts1>to\s+intimidate,\s*insult\s+or\s+annoy\s+any\s+person\s+in\s+possession\s+of\s+such\s+property),\s*or\s+"
        r"(?P<lawful>having\s+lawfully\s+entered\s+into\s+or\s+upon\s+such\s+property),\s*"
        r"(?P<remain>unlawfully\s+remains\s+there)\s+"
        r"(?P<intent2>with\s+intent\s+thereby)\s+(?P<acts2>to\s+intimidate,\s*insult\s+or\s+annoy\s+any\s+such\s+person),\s*or\s+"
        r"(?P<offence2>with\s+intent\s+to\s+commit\s+an\s+offence)"
    )
    entry = graph.group(
        "all",
        graph.atom(words["entry"]),
        graph.group(
            "any",
            graph.mention(
                graph.atom(words["intent1"], words["offence1"]), words["offence1"]
            ),
            graph.atom(words["intent1"], words["acts1"]),
        ),
    )
    remaining = graph.group(
        "all",
        graph.atom(words["lawful"]),
        graph.atom(words["remain"]),
        graph.group(
            "any",
            graph.atom(words["intent2"], words["acts2"]),
            graph.mention(graph.atom(words["offence2"]), words["offence2"]),
        ),
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["property"]),
                graph.group("any", entry, remaining),
            ),
            graph.effect("state", clause["effect"]),
            wording=passage,
        )
    ]


def _trespass_in_qualifying_premises(graph: _Graph, passage: _Passage) -> list[Test]:
    marker = _EXPLANATION_SUFFIX.search(passage.text)
    sentence = passage.slice(0, marker.start()) if marker else passage
    clause = _offence_classification_sentence(sentence)
    words = clause["conduct"].match(
        r"(?P<act>commits\s+(?P<offence>criminal\s+trespass))\s+"
        r"(?P<by>by)\s+(?P<entry>entering\s+into),?\s+or\s+(?P<remain>remaining\s+in),?\s+"
        r"(?P<any>any)\s+(?P<building>building),\s*(?P<tent>tent),\s*(?P<container>container)\s+or\s+(?P<vessel>vessel)\s+"
        r"(?P<dwelling>used\s+as\s+a\s+human\s+dwelling),\s*or\s+"
        r"(?P<places>any\s+building\s+used)\s+(?P<worship>as\s+a\s+place\s+for\s+worship)\s+or\s+"
        r"(?P<storage>as\s+a\s+place\s+for\s+the\s+custody\s+of\s+property)"
    )
    entering = graph.atom(words["by"], words["entry"])
    premises = graph.group(
        "any",
        *(
            graph.atom(words["any"], words[structure], words["dwelling"])
            for structure in ("building", "tent", "container", "vessel")
        ),
        graph.atom(words["places"], words["worship"]),
        graph.atom(words["places"], words["storage"]),
    )
    rule = graph.rule(
        graph.group(
            "all",
            graph.mention(graph.atom(words["act"]), words["offence"]),
            graph.group("any", entering, graph.atom(words["by"], words["remain"])),
            premises,
        ),
        graph.effect("state", clause["effect"]),
        wording=sentence,
    )
    if not marker:
        return [rule]
    explanation = passage.slice(marker.start()).match(
        rf"{_EXPLANATION_LABEL}(?P<act>The\s+introduction\s+of\s+any\s+part\s+of\s+the\s+"
        r"(?P<offender>criminal\s+trespasser)[’']s\s+body)\s+"
        r"(?P<effect>is\s+(?P<entry>entering)\s+sufficient\s+to\s+constitute\s+(?P<result>[^.,;!?\r\n]+))\."
    )
    if (
        re.sub(r"[-‐‑]", "-", explanation["result"].text.casefold()).split()
        != re.sub(r"[-‐‑]", "-", clause["term"].text[1:-1].casefold()).split()
    ):
        raise _Unmatched
    return [
        rule,
        graph.rule(
            graph.mention(graph.atom(explanation["act"]), explanation["offender"]),
            graph.mention(
                graph.effect("state", explanation["effect"]),
                explanation["entry"],
                target=entering,
            ),
            wording=explanation.passage,
        ),
    ]


def _classification_with_express_converse(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    wording = passage.match(
        r'(?P<effect>A\s+person\s+is\s+said\s+to\s+have\s+(?:"[^";.]+"|“[^”;.]+”)\s+a\s+thing),?\s+'
        rf"(?P<condition>if\s+{_COMPARATIVE_PRONOUN}\s+(?:has|have)\s+sufficient\s+cause\s+"
        r"to\s+believe\s+that\s+thing),\s*(?P<converse>but\s+not\s+otherwise)\."
    )
    rule = graph.rule(
        graph.atom(wording["condition"]),
        graph.effect("state", wording["effect"]),
        wording=passage,
    )
    converse = graph.effect("state", wording["converse"])
    graph.draft.link(rule[0], "otherwise", converse[0], *converse[1])
    return [rule]


def _inclusive_specified_term(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<lead>An\s+offence\s+described)\s+in\s+(?P<local>this\s+(?:Act|Code))\s+or\s+in\s+"
        r"(?P<other>any\s+written\s+law\s+for\s+the\s+time\s+being\s+in\s+force)\s+"
        r"(?P<kind>as\s+being\s+punishable\s+with\s+imprisonment\s+for\s+a\s+specified\s+term\s+or\s+upwards)\s+"
        r"includes\s+(?P<inclusion>an\s+offence\s+for\s+which\s+the\s+specified\s+term\s+is\s+"
        r"the\s+maximum\s+term\s+of\s+imprisonment)\."
    )
    definition = graph.definition(
        passage,
        (wording["lead"], wording["kind"]),
        wording["inclusion"],
        mode="includes",
    )
    for authority in ("local", "other"):
        graph.mention(definition, wording[authority])
    return [definition]


def _classified_injury(graph: _Graph, passage: _Passage) -> list[Test]:
    explanation = _EXPLANATION_SUFFIX.search(passage.text)
    sentence = passage.slice(0, explanation.start()) if explanation else passage
    harm = r"(?:bodily\s+pain|physical\s+pain|disease|infirmity|injury|illness)"
    wording = sentence.match(
        r"(?P<actor>Whoever\s+causes)\s+"
        rf"(?P<first>{harm}),\s+(?P<second>{harm}),?\s+or\s+(?P<third>{harm})\s+"
        r"(?P<person>to\s+any\s+person)\s+"
        rf"(?P<effect>is\s+said\s+to\s+cause\s+(?P<kind>{_COMPARATIVE_NOUN}))\."
    )
    condition = graph.group(
        "any",
        *(
            graph.atom(wording["actor"], wording[outcome], wording["person"])
            for outcome in ("first", "second", "third")
        ),
    )
    rule = graph.rule(
        condition, graph.effect("state", wording["effect"]), wording=sentence
    )
    if not explanation:
        return [rule]
    kind = re.escape(wording["kind"].text)
    suffix = passage.slice(explanation.start())
    inclusion = suffix.match(
        rf"{_EXPLANATION_LABEL}(?P<effect>A\s+person\s+is\s+said\s+to\s+cause\s+{kind})\s+"
        rf"(?P<test>if\s+{_COMPARATIVE_PRONOUN}\s+causes\s+another\s+person\s+to\s+be\s+unconscious)\."
    )
    return [
        rule,
        graph.rule(
            graph.atom(inclusion["test"]),
            graph.effect("state", inclusion["effect"]),
            wording=suffix,
        ),
    ]


def _classified_movement(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<actor>Whoever)\s+(?P<compels>by\s+force\s+compels),?\s+or\s+"
        r"(?P<induces>by\s+(?:any\s+)?(?:deceitful|fraudulent)\s+means\s+induces)\s+"
        r"(?P<movement>any\s+person\s+to\s+go\s+from\s+any\s+place),\s+"
        r"(?P<effect>is\s+said\s+to\s+abduct\s+that\s+person)\."
    )
    condition = graph.group(
        "any",
        *(
            graph.atom(wording["actor"], wording[route], wording["movement"])
            for route in ("compels", "induces")
        ),
    )
    return [
        graph.rule(condition, graph.effect("state", wording["effect"]), wording=passage)
    ]


def _refusal_on_required_act(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<refusal>Whoever\s+refuses\s+to\s+(?P<act>[^,.;]+)),\s+"
        r"(?P<request>when\s+required\s+(?P<requested>[^,.;]+?))\s+by\s+"
        r"(?P<official>a\s+public\s+(?:servant|officer))\s+"
        rf"(?P<competence>legally\s+competent\s+to\s+require\s+that\s+"
        rf"(?P<subject>{_COMPARATIVE_PRONOUN})\s+shall\s+(?P<required>[^,.;]+)),\s+"
        r"(?P<punishment>shall\s+be\s+punished\s+with\s+[^.;]+)\."
    )
    subject = " ".join(wording["subject"].text.casefold().split())
    recipient, reflexive = {
        "he": ("him", "himself"),
        "she": ("her", "herself"),
        "they": ("them", "themselves"),
        "the person": ("the person", "themselves"),
        "that person": ("that person", "themselves"),
    }[subject]
    if wording["act"].text.casefold().startswith("sign"):
        value = r"\s+".join(recipient.split())
        wording["act"].match(rf"sign\s+any\s+statement\s+made\s+by\s+{value}")
        wording["requested"].match(r"to\s+sign\s+that\s+statement")
        wording["required"].match(r"sign\s+that\s+statement")
    else:
        wording["act"].match(
            rf"bind\s+{reflexive}\s+by\s+an\s+oath\s+to\s+state\s+the\s+truth"
        )
        wording["requested"].match(rf"so\s+to\s+bind\s+{reflexive}")
        wording["required"].match(rf"so\s+bind\s+{reflexive}")
    punishment = wording["punishment"]
    if not is_complete_penalty_effect(punishment.text):
        raise _Unmatched
    competence = wording["competence"]
    tests = graph.group(
        "all",
        graph.atom(wording["refusal"]),
        graph.atom(wording["request"], wording["official"]),
        graph.mention(graph.atom(wording["official"], competence), competence),
    )
    return [graph.rule(tests, graph.effect("require", punishment), wording=passage)]


def _refusal_to_answer(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, penalties, _ = _list_parts(passage, ("a", "b"))
    wording = lead.match(
        r"A\s+person\s+who,\s*(?P<duty>being\s+legally\s+bound\s+to\s+state\s+the\s+truth"
        r"\s+on\s+any\s+subject\s+to\s+any\s+public\s+(?P<role>servant|officer)),\s*"
        r"(?P<refusal>refuses\s+to\s+answer\s+any\s+question\s+demanded\s+of\s+the\s+person"
        r"\s+touching\s+that\s+subject\s+by\s+that\s+public\s+(?P=role)),\s*"
        r"(?P<power>in\s+the\s+exercise\s+of\s+the\s+legal\s+powers\s+of\s+such\s+public\s+(?P=role)),\s*"
        r"(?P<modal>shall\s*[—–:])"
    )

    def liability() -> Test:
        duty, power = wording["duty"], wording["power"]
        return graph.group(
            "all",
            graph.mention(graph.atom(duty), duty),
            graph.atom(wording["refusal"]),
            graph.mention(graph.atom(power), power),
        )

    return _person_penalty_rules(
        graph, (penalties, (liability(), liability()), wording["modal"])
    )


def _omitted_submission(graph: _Graph, passage: _Passage) -> list[Test]:
    lead, penalties, _ = _list_parts(passage, ("a", "b"))
    wording = lead.match(
        r"A\s+person\s+who,\s*(?P<duty>being\s+(?P<authority>legally\s+bound\s+to\s+produce\s+or\s+deliver\s+up)"
        r"\s+any\s+(?:document\s+or\s+electronic\s+record|record\s+or\s+instrument)"
        r"\s+to\s+any\s+public\s+(?:servant|officer),\s*as\s+such),\s*"
        r"(?P<omission>intentionally\s+omits\s+so\s+to\s+produce\s+or\s+deliver\s+up\s+the\s+same),\s*"
        r"(?P<modal>shall\s*[—–:])"
    )

    def liability() -> Test:
        return graph.group(
            "all",
            graph.mention(graph.atom(wording["duty"]), wording["authority"]),
            graph.atom(wording["omission"]),
        )

    return _person_penalty_rules(
        graph, (penalties, (liability(), liability()), wording["modal"])
    )


def _absconding_penalty_tiers(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<act>Whoever\s+absconds)\s+"
        r"(?P<warrant>in\s+order\s+to\s+avoid\s+being\s+arrested\s+on\s+a\s+warrant),?\s+or\s+"
        r"(?P<service>to\s+avoid\s+being\s+served\s+with\s+a\s+summons,\s+a\s+notice,\s*or\s+an\s+order)\s+"
        r"(?P<issued>proceeding\s+from\s+any\s+public\s+(?P<role>servant|officer),\s*"
        r"(?P<authority>legally\s+competent,\s*as\s+such\s+public\s+(?P=role),\s*"
        r"to\s+issue\s+such\s+warrant,\s*summons,\s*notice\s+or\s+order)),\s*"
        r"(?P<basic>(?P<modal>shall\s+be\s+punished)\s+with\s+[^;]+);\s*"
        r"(?P<alternative>or,\s*(?=if))(?P<court>if\s+the\s+summons,\s*notice\s+or\s+order\s+is\s+"
        r"to\s+attend\s+in\s+person\s+or\s+by\s+agent,\s*or\s+to\s+produce"
        r"\s+a\s+document\s+or\s+an\s+electronic\s+record\s+before\s+a\s+court\s+of\s+justice),\s*"
        r"(?P<enhanced>with\s+[^.;]+)\."
    )
    basic, modal, enhanced = (wording[key] for key in ("basic", "modal", "enhanced"))
    if not (
        is_complete_penalty_effect(basic.text)
        and is_complete_penalty_effect(f"{modal.text} {enhanced.text}")
    ):
        raise _Unmatched

    def issued() -> Test:
        return graph.mention(graph.atom(wording["issued"]), wording["authority"])

    court = wording["court"]
    ordinary = graph.group(
        "all",
        graph.atom(wording["act"]),
        issued(),
        graph.group(
            "any",
            graph.atom(wording["warrant"]),
            graph.atom(wording["service"]),
        ),
    )
    switching_condition = graph.group(
        "all", graph.atom(wording["service"]), graph.atom(court)
    )
    court_service = graph.group(
        "all",
        graph.atom(wording["act"]),
        issued(),
        graph.atom(wording["service"]),
        graph.atom(court),
    )
    return [
        graph.exception(
            graph.rule(ordinary, graph.effect("require", basic)),
            wording["alternative"],
            switching_condition,
        ),
        graph.rule(court_service, graph.effect("require", modal, enhanced)),
    ]


def _explained_misappropriation(graph: _Graph, passage: _Passage) -> list[Test]:
    headings = list(_EXPLANATION.finditer(passage.text))
    if [heading[1] for heading in headings] != ["1", "2"]:
        raise _Unmatched
    first, second = headings
    rule = passage.slice(0, first.start()).match(
        r"(Whoever\s+dishonestly\s+misappropriates\s+or\s+converts\s+to\s+(?:his|her|their)\s+own\s+use\s+movable\s+property),\s*"
        r"(shall\s+be\s+punished\s+with\s+[^;.!?\r\n]+)\."
    )
    if not is_complete_penalty_effect(rule[2].text):
        raise _Unmatched
    trigger = graph.atom(rule[1])
    body = graph.rule(trigger, graph.effect("require", rule[2]))
    explanation = passage.slice(first.end(), second.start())
    temporary = explanation.match(
        r"(A\s+dishonest\s+misappropriation\s+for\s+a\s+time\s+only)\s+"
        r"(is\s+a\s+misappropriation\s+within\s+the\s+meaning\s+of\s+(this\s+section))\."
    )
    included = graph.rule(
        graph.atom(temporary[1]),
        graph.mention(
            graph.effect("state", temporary[2]), temporary[3], target=trigger
        ),
        wording=passage.slice(first.start(), second.start()),
    )
    finder = passage.slice(second.start())
    node_count, link_count = len(graph.draft.nodes), len(graph.draft.links)
    try:
        findings = _finder_explanation(graph, finder, trigger)
    except _Unmatched:
        del graph.draft.nodes[node_count:]
        del graph.draft.links[link_count:]
        findings = [
            graph.ambiguity(
                finder,
                "This explanation may affect the offence trigger and remains unresolved.",
            )
        ]
    return [body, included, *findings]


def _finder_explanation(graph: _Graph, passage: _Passage, trigger: Test) -> list[Test]:
    wording = passage.match(
        r"(?P<protected>Explanation\s+2\.[—–]\s*"
        r"(?P<finds>A\s+person\s+who\s+finds\s+property\s+not\s+in\s+the\s+possession\s+of\s+any\s+other\s+person),\s*"
        r"(?P<purpose>and\s+takes\s+such\s+property\s+for\s+the\s+purpose\s+of)\s+"
        r"(?P<protect>protecting\s+it\s+for),\s*or\s+(?P<restore>of\s+restoring\s+it\s+to)\s+(?P<owner>the\s+owner),\s*"
        r"(?P<no_offence>does\s+not\s+take\s+or\s+(?P<mention>misappropriate\s+it\s+dishonestly),\s*and\s+is\s+not\s+guilty\s+of\s+an\s+offence));\s*"
        r"(?P<guilt>but\s+he\s+is\s+guilty\s+of\s+the\s+offence\s+above\s+defined,\s*if\s+[^.\r\n]+\.)\s*"
        r"(?P<fact>What\s+are\s+reasonable\s+means,\s*or\s+what\s+is\s+a\s+reasonable\s+time\s+in\s+such\s+a\s+case,\s*is\s+a\s+question\s+of\s+fact\.)\s*"
        r"(?P<identification>It\s+is\s+not\s+necessary\s+that\s+the\s+finder\s+should\s+know\s+[^.;\r\n]+);\s*"
        r"(?P<belief>it\s+is\s+sufficient\s+if,\s*at\s+the\s+time\s+of\s+appropriating\s+it,\s*[^.\r\n]+\.)"
    )
    purpose = graph.group(
        "any",
        graph.atom(wording["purpose"], wording["protect"], wording["owner"]),
        graph.atom(wording["purpose"], wording["restore"], wording["owner"]),
    )
    protected = graph.rule(
        graph.group("all", graph.atom(wording["finds"]), purpose),
        graph.mention(
            graph.effect("state", wording["no_offence"]),
            wording["mention"],
            target=trigger,
        ),
        wording=wording["protected"],
    )
    return [
        protected,
        graph.ambiguity(
            wording["guilt"],
            "The attachment of the knowledge, notice and reasonable-time conditions remains unresolved.",
        ),
        graph.effect("state", wording["fact"]),
        graph.effect("state", wording["identification"]),
        graph.ambiguity(
            wording["belief"],
            "The scope of the finder’s negated belief and the sufficient condition remains unresolved.",
        ),
    ]


def _life_sentence_with_fine(sentence: _Passage) -> _Capture:
    parts = sentence.match(
        rf"(?P<trigger>Whoever,?\s+[^;.!?\r\n]+?),?\s+(?P<prison>{LIFE_OR_TERM}),?\s+"
        rf"and\s+(?P<modal>shall),\s*(?P<test>{NON_LIFE_CONDITION}),\s*"
        rf"(?P<liability>{CONDITIONAL_FINE})"
    )
    if match_life_or_term(parts["prison"].text) is None:
        raise _Unmatched
    return parts


def _conditional_fine_rules(
    graph: _Graph, parts: _Capture, trigger: Test
) -> list[Test]:
    return [
        graph.rule(trigger, graph.effect("require", parts["prison"])),
        graph.rule(
            graph.group("all", graph.atom(parts["trigger"]), graph.atom(parts["test"])),
            graph.effect("state", parts["modal"], parts["liability"]),
        ),
    ]


def _life_or_capped_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    split = re.search(r"\r?\n[^\S\r\n]*Explanation\.[—–]", passage.text, re.I)
    sentence = passage.slice(0, split.start()) if split else passage
    if not sentence.text.endswith("."):
        raise _Unmatched
    parts = _life_sentence_with_fine(sentence.slice(0, -1))
    trigger = graph.atom(parts["trigger"])
    rules = _conditional_fine_rules(graph, parts, trigger)
    if split:
        explanation = passage.slice(split.start()).match(
            r"Explanation\.[—–]\s*(?P<person>A\s+prisoner\s+of\s+State\s+or\s+prisoner\s+of\s+war\s+"
            r"who\s+is\s+permitted\s+to\s+be\s+at\s+large\s+on\s+his\s+parole\s+within\s+certain\s+limits\s+in\s+Singapore),\s*"
            r"(?P<effect>is\s+said\s+to\s+(?P<escape>escape\s+from\s+lawful\s+custody))\s+"
            r"(?P<if>if)\s+(?P<test>he\s+goes\s+beyond\s+the\s+limits\s+within\s+which\s+he\s+is\s+allowed\s+to\s+be\s+at\s+large)\."
        )
        if not re.search(
            r"\bescaping\s+from\s+lawful\s+custody\b", parts["trigger"].text, re.I
        ):
            raise _Unmatched
        rules.append(
            graph.rule(
                graph.group(
                    "all",
                    graph.atom(explanation["person"]),
                    graph.atom(explanation["test"]),
                ),
                graph.mention(
                    graph.effect("state", explanation["effect"]),
                    explanation["escape"],
                    target=trigger,
                ),
                cue=explanation["if"],
            )
        )
    return rules


def _shared_outcome_fault_with_additional_sanction(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    word = _COMPARATIVE_NOUN
    action = rf"{word}(?:\s+or\s+{word}(?:\s+{word}){{0,2}})?"
    wording = passage.match(
        rf"(?P<conduct>Whoever\s+commits\s+(?P<offence>{word}(?:\s+{word}){{0,3}}?)\s+"
        r"(?:by|to)\s+[^,.;!?\r\n]+),\s*"
        rf"(?P<intent>intending\s+to\s+(?P<action>{action})),\s*or\s+"
        r"(?P<knowledge>knowing\s+it\s+to\s+be\s+likely\s+that\s+"
        r"(?:he|she|they|the\s+person)\s+will\s+thereby\s+(?P=action))"
        r"(?:,|(?=\s+(?:a|an|any|the|that|this|such|those|his|her|their)\s))\s+"
        r"(?P<outcome>(?!(?:and|or|nor|but|then)\b)[^.;!?\r\n]+?),\s*"
        r"(?P<imprisonment>shall\s+be\s+punished\s+with\s+imprisonment[^;.!?\r\n]+?),\s*"
        r"and\s+(?P<additional>shall\s+also\s+[^;.!?\r\n]+)\."
    )
    for clause in ("conduct", "outcome"):
        if re.search(
            r"\b(?:intending|knowing|if|when|unless|except|despite|notwithstanding|"
            r"whether|provided\s+that|subject\s+to|shall|must|may)\b",
            wording[clause].text,
            re.I,
        ):
            raise _Unmatched

    def condition() -> Test:
        conduct = graph.mention(graph.atom(wording["conduct"]), wording["offence"])
        fault = graph.group(
            "any",
            graph.atom(wording["intent"], wording["outcome"]),
            graph.atom(wording["knowledge"], wording["outcome"]),
        )
        return graph.group("all", conduct, fault)

    return _separate_sanctions(graph, wording, condition)


def _offence_with_preparation(graph: _Graph, passage: _Passage) -> list[Test]:
    word = _COMPARATIVE_NOUN
    wording = passage.match(
        rf"(?P<conduct>Whoever\s+(?P<commits>commits\s+(?P<offence>{word}(?:\s+{word}){{0,3}}))),\s*"
        r"(?P<preparation>having\s+made\s+preparation\s+for\s+causing)\s+"
        r"(?:(?P<before>to\s+any\s+person)\s+)?"
        rf"(?P<harm>death\s+or\s+hurt\s+or\s+(?P<restraint>(?:{word}\s+)?restraint)),?\s+or\s+"
        r"(?P<fear>fear\s+of\s+death\s+or\s+of\s+hurt\s+or\s+of\s+(?P=restraint))"
        r"(?:,?\s+(?P<after>to\s+any\s+person))?"
        r"(?:\s+(?P<purpose1>in\s+order\s+to\s+commit\s+such\s+(?P=offence)),?\s+or\s+"
        r"(?P<purpose2>in\s+order\s+to\s+effect\s+(?:his|her|their)\s+escape\s+after\s+committing\s+"
        r"such\s+(?P=offence)),?\s+or\s+(?P<purpose3>in\s+order\s+to\s+retain\s+"
        r"property\s+taken\s+by\s+such\s+(?P=offence)))?,\s*"
        r"(?P<imprisonment>shall\s+be\s+punished\s+with\s+imprisonment[^;.!?\r\n]+?),\s*"
        r"and\s+(?P<additional>shall\s+also\s+[^;.!?\r\n]+)\."
    )
    if bool(wording.match["before"]) == bool(wording.match["after"]):
        raise _Unmatched

    def condition() -> Test:
        conduct = graph.mention(graph.atom(wording["conduct"]), wording["commits"])
        prepared = []
        for mode in ("harm", "fear"):
            target = (
                (wording["before"], wording[mode])
                if wording.match["before"]
                else (wording[mode], wording["after"])
            )
            prepared.append(graph.atom(wording["preparation"], *target))
        criteria = [conduct, graph.group("any", *prepared)]
        if wording.match["purpose1"]:
            criteria.append(
                graph.group(
                    "any",
                    *(graph.atom(wording[f"purpose{index}"]) for index in (1, 2, 3)),
                )
            )
        return graph.group("all", *criteria)

    return _separate_sanctions(graph, wording, condition)


def _offence_by_listed_methods(graph: _Graph, passage: _Passage) -> list[Test]:
    method = r"(?:rendering\s+useless|[^\W\d_]+ing)"
    wording = passage.match(
        rf"(?P<conduct>Whoever\s+commits\s+(?P<offence>{_COMPARATIVE_NOUN}"
        rf"(?:\s+{_COMPARATIVE_NOUN}){{0,3}}?))\s+(?P<by>by)\s+"
        rf"(?P<methods>{method}(?:,\s+{method})*,?\s+or\s+{method}),?\s+"
        rf"(?P<object>(?:an?|any|the)\s+{_COMPARATIVE_NOUN}(?:\s+{_COMPARATIVE_NOUN}){{0,3}}?),?\s+"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^;.!?\r\n]+)\."
    )
    target = wording["object"]
    if re.search(
        r"\b(?:or|and|when|unless|except|if|where)\b", target.text, re.I
    ) or not is_complete_penalty_effect(wording["penalty"].text):
        raise _Unmatched
    methods = wording["methods"]
    alternatives = graph.group(
        "any",
        *(
            graph.atom(wording["by"], methods.slice(*match.span()), target)
            for match in re.finditer(method, methods.text, re.I)
        ),
    )
    conduct = graph.mention(graph.atom(wording["conduct"]), wording["offence"])
    return [
        graph.rule(
            graph.group("all", conduct, alternatives),
            graph.effect("require", wording["penalty"]),
            wording=passage,
        )
    ]


def _judicial_evidence_penalties(graph: _Graph, passage: _Passage) -> list[Test]:
    sentence, explanations = _numbered_explanations(passage)
    tiers = sentence.match(r"(?P<first>[^;\r\n]+);\s*and\s+(?P<other>[^;\r\n]+)\.")
    terms = (
        r",\s*(?P<imprisonment>shall\s+be\s+punished\s+with\s+imprisonment[^;,]+),\s*"
        r"and\s+(?P<additional>shall\s+also\s+be\s+liable\s+to\s+(?:a\s+)?fine)"
    )
    trial = tiers["first"].match(
        r"Whoever\s+(?P<giving>intentionally\s+gives\s+false\s+evidence\s+in\s+any\s+stage\s+of\s+a\s+judicial\s+proceeding),\s*or\s+"
        rf"(?P<fabricating>fabricates\s+false\s+evidence\s+for\s+the\s+purpose\s+of\s+being\s+used\s+in\s+any\s+stage\s+of\s+a\s+judicial\s+proceeding){terms}"
    )
    residual = tiers["other"].match(
        r"(?P<conduct>whoever\s+intentionally\s+gives\s+or\s+fabricates\s+false\s+evidence)"
        rf"\s+(?P<other>in\s+any\s+other\s+case){terms}"
    )

    judicial_guards: list[Test] = []

    def judicial() -> Test:
        guard = graph.group(
            "any", graph.atom(trial["giving"]), graph.atom(trial["fabricating"])
        )
        judicial_guards.append(guard)
        return guard

    judicial_rules = _separate_sanctions(graph, trial, judicial)

    def other_case() -> Test:
        return graph.mention(
            graph.atom(residual["conduct"], residual["other"]),
            residual["other"],
            target=judicial_guards[0],
        )

    rules = [*judicial_rules, *_separate_sanctions(graph, residual, other_case)]
    for explanation in explanations:
        body = explanation.slice(0).match(
            r"Explanation\s+\d+\.[—–]\s*"
            r"(?P<subject>A\s+trial\s+before\s+a\s+court\s+martial|An\s+investigation\s+directed\s+by\s+"
            r"(?:law\s+preliminary\s+to\s+a\s+proceeding\s+before\s+a\s+court\s+of\s+justice|"
            r"a\s+court\s+of\s+justice\s+according\s+to\s+law,\s*and\s+conducted\s+under\s+the\s+authority\s+of\s+a\s+court\s+of\s+justice))"
            r",?\s+(?P<finding>is\s+(?:a\s+stage\s+of\s+)?a\s+judicial\s+proceeding"
            r"(?:,\s*though\s+that\s+investigation\s+may\s+not\s+take\s+place\s+before\s+a\s+court\s+of\s+justice)?)\."
        )
        rules.append(
            graph.rule(
                graph.atom(body["subject"]),
                graph.mention(
                    graph.effect("state", body["finding"]),
                    body["finding"],
                    target=judicial_guards[0],
                ),
                wording=explanation,
            )
        )
    return rules


_FALSE_STATEMENT = (
    r"(?P<statement>any\s+statement\s+which\s+is\s+false),\s*and\s+"
    rf"which\s+{_COMPARATIVE_PRONOUN}\s+either\s+(?P<knows>knows)\s+or\s+(?P<believes>believes)\s+"
    r"(?P<false>to\s+be\s+false),?\s*or\s+(?P<disbelief>does\s+not\s+believe\s+to\s+be\s+true)"
)


def _false_statement_fault(graph: _Graph, wording: _Capture) -> Test:
    return graph.group(
        "any",
        graph.atom(wording["knows"], wording["false"]),
        graph.atom(wording["believes"], wording["false"]),
        graph.atom(wording["disbelief"]),
    )


def _false_statement_under_oath(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever,\s*(?P<oath>being\s+legally\s+bound\s+by\s+an\s+oath\s+to\s+state\s+the\s+truth\s+on\s+any\s+subject\s+"
        r"to\s+any\s+public\s+(?:servant|officer)\s+or\s+other\s+person\s+"
        r"(?P<authority>authorised\s+by\s+law\s+to\s+administer\s+such\s+oaths)),\s*"
        r"(?P<makes>makes\s+to\s+such\s+public\s+(?:servant|officer)\s+or\s+other\s+person\s+as\s+aforesaid),\s*"
        rf"(?P<subject>touching\s+that\s+subject),\s*{_FALSE_STATEMENT},\s*"
        r"(?P<imprisonment>shall\s+be\s+punished\s+with\s+imprisonment\s+[^,.;]+),\s*and\s+"
        r"(?P<additional>shall\s+also\s+be\s+liable\s+to\s+(?:a\s+)?fine)\."
    )

    def condition() -> Test:
        return graph.group(
            "all",
            graph.mention(graph.atom(words["oath"]), words["authority"]),
            graph.atom(words["makes"], words["subject"], words["statement"]),
            _false_statement_fault(graph, words),
        )

    return _separate_sanctions(graph, words, condition)


def _false_report_to_influence_authority(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<report>gives\s+to\s+any\s+public\s+(?:servant|officer)\s+any\s+information)\s+"
        rf"which\s+{_COMPARATIVE_PRONOUN}\s+(?P<knows>knows)\s+or\s+(?P<believes>believes)\s+(?P<false>to\s+be\s+false),\s*"
        rf"{_INTENDED_OR_LIKELY_CAUSE}\s*"
        r"(?P<power>such\s+public\s+(?:servant|officer)\s+"
        r"to\s+use\s+the\s+lawful\s+power\s+of\s+such\s+public\s+(?:servant|officer))\s+"
        r"(?P<impact>to\s+the)\s+(?P<injury>injury)\s+or\s+(?P<annoyance>annoyance)\s+(?P<person>of\s+any\s+person),\s*or\s+"
        r"(?P<counterfactual>to\s+do\s+or\s+omit\s+anything\s+which\s+such\s+public\s+(?:servant|officer)\s+"
        r"ought\s+not\s+to,\s*or\s+would\s+not,\s*do\s+or\s+omit\s+if\s+the\s+true\s+state\s+of\s+facts\s+"
        r"respecting\s+which\s+such\s+information\s+is\s+given\s+were\s+known\s+by\s+(?:him|her|them)),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched

    def outcome() -> Test:
        return graph.group(
            "any",
            *(
                graph.atom(
                    words["power"],
                    words["impact"],
                    words[result],
                    words["person"],
                )
                for result in ("injury", "annoyance")
            ),
            graph.atom(words["counterfactual"]),
        )

    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["report"]),
                graph.group(
                    "any",
                    *(
                        graph.atom(words[key], words["false"])
                        for key in ("knows", "believes")
                    ),
                ),
                graph.group(
                    "any",
                    *(
                        graph.group("all", graph.atom(words[fault]), outcome())
                        for fault in ("intend", "likely")
                    ),
                ),
            ),
            graph.effect("require", words["penalty"]),
            wording=passage,
        )
    ]


def _threat_about_public_functions(graph: _Graph, words: _Capture) -> Test:
    people = words["recipients"].match(
        r"(?P<officer>any\s+public\s+(?P<role>servant|officer)),\s*or\s+to\s+"
        rf"(?P<interest>any\s+person\s+in\s+whom\s+{_COMPARATIVE_PRONOUN}\s+believes\s+"
        r"that\s+public\s+(?P=role)\s+to\s+be\s+interested)"
    )
    role = people["role"].text
    purpose = words["aim"].match(
        rf"(?P<subject>that\s+public\s+{role})\s+(?P<act>to\s+do\s+any\s+act),\s*or\s+"
        r"(?P<forbear>to\s+forbear)\s+or\s+(?P<delay>delay)\s+(?P<action>to\s+do\s+any\s+act),\s*"
        rf"(?P<connection>connected\s+with\s+the\s+exercise\s+of\s+the\s+public\s+functions\s+of\s+such\s+public\s+{role})"
    )
    return graph.group(
        "all",
        graph.group(
            "any", graph.atom(people["officer"]), graph.atom(people["interest"])
        ),
        graph.group(
            "any",
            graph.atom(
                words["purpose"],
                purpose["subject"],
                purpose["act"],
                purpose["connection"],
            ),
            graph.atom(
                words["purpose"],
                purpose["subject"],
                purpose["forbear"],
                purpose["action"],
                purpose["connection"],
            ),
            graph.atom(
                words["purpose"],
                purpose["subject"],
                purpose["delay"],
                purpose["action"],
                purpose["connection"],
            ),
        ),
    )


def _threat_about_protection_request(graph: _Graph, words: _Capture) -> Test:
    purpose = words["aim"].match(
        r"(?P<request>that\s+person\s+to\s+refrain\s+or\s+desist\s+from\s+making\s+a\s+legal\s+application),\s*"
        r"(?P<protection>for\s+protection\s+against\s+any\s+injury),\s*"
        r"(?P<officer>to\s+any\s+public\s+(?:servant|officer))\s+"
        r"(?P<powers>legally\s+empowered\s+as\s+such\s+to\s+give\s+such\s+protection\s+or\s+to\s+cause\s+such\s+protection\s+to\s+be\s+given)"
    )
    return graph.group(
        "all",
        graph.atom(words["recipients"]),
        graph.mention(
            graph.atom(
                words["purpose"],
                purpose["request"],
                purpose["protection"],
                purpose["officer"],
                purpose["powers"],
            ),
            purpose["powers"],
        ),
    )


def _intentional_inducement_by_threat(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"Whoever\s+(?P<threat>holds\s+out\s+any\s+threat\s+of\s+injury)\s+to\s+(?P<recipients>[^.;]+?),?\s+"
        r"(?P<purpose>for\s+the\s+purpose\s+of\s+inducing)\s+(?P<aim>[^.;]+?),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;]+)\."
    )
    if not is_complete_penalty_effect(wording["penalty"].text):
        raise _Unmatched
    parse = (
        _threat_about_protection_request
        if re.fullmatch(r"any\s+person", wording["recipients"].text, re.I)
        else _threat_about_public_functions
    )
    intent = parse(graph, wording)
    return [
        graph.rule(
            graph.group("all", graph.atom(wording["threat"]), intent),
            graph.effect("require", wording["penalty"]),
            wording=passage,
        )
    ]


def _provocation_with_intended_consequence(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<insult>intentionally\s+insults),\s*and\s+(?P<provocation>thereby\s+gives\s+provocation\s+to\s+any\s+person),\s*"
        r"(?P<intent>intending)\s+or\s+(?P<knowledge>knowing\s+it\s+to\s+be\s+likely)\s+"
        r"(?P<cause>that\s+such\s+provocation\s+will\s+cause\s+(?:him|her|them))\s+"
        r"(?P<peace>to\s+break\s+the\s+public\s+peace),\s*or\s+(?P<other>to\s+commit\s+any\s+other\s+offence),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["insult"]),
                graph.atom(words["provocation"]),
                graph.group(
                    "any",
                    *(
                        graph.atom(words[fault], words["cause"], words[consequence])
                        for fault in ("intent", "knowledge")
                        for consequence in ("peace", "other")
                    ),
                ),
            ),
            graph.effect("require", words["penalty"]),
            wording=passage,
        )
    ]


def _threat_to_alarm_or_compel(graph: _Graph, passage: _Passage) -> list[Test]:
    sentence, explanation = _split_unnumbered_tail(passage, r"Explanation\.[—–]")
    words = sentence.match(
        r"Whoever\s+(?P<threat>threatens\s+another\s+with\s+any\s+injury)\s+"
        r"(?P<self>to\s+(?:his|her|their|that\s+person[’']s)\s+person,\s*reputation\s+or\s+property),\s*or\s+"
        r"(?P<related>to\s+the\s+person\s+or\s+reputation\s+of\s+any\s*one\s+in\s+whom\s+that\s+person\s+is\s+interested),\s*"
        r"(?P<intent>with\s+intent)\s+(?P<alarm>to\s+cause\s+alarm\s+to\s+that\s+person),\s*or\s+"
        r"(?P<induce>to\s+cause\s+that\s+person)\s+"
        r"(?P<act>to\s+do\s+any\s+act\s+which\s+(?:he|she|that\s+person)\s+is\s+not\s+legally\s+bound\s+to\s+do),\s*or\s+"
        r"(?P<omit>to\s+omit\s+to\s+do\s+any\s+act\s+which\s+that\s+person\s+is\s+legally\s+entitled\s+to\s+do),\s*"
        r"(?P<avoid>as\s+the\s+means\s+of\s+avoiding\s+the\s+execution\s+of\s+such\s+threat),\s*"
        r"(?P<effect>commits\s+[^.;!?]+)\."
    )
    words["effect"].match(r"commits\s+criminal\s+intimidation")
    scope = explanation.match(
        r"Explanation\.[—–]\s*(?P<deceased>A\s+threat\s+to\s+injure\s+the\s+reputation\s+"
        r"of\s+any\s+deceased\s+person\s+in\s+whom\s+the\s+person\s+threatened\s+is\s+interested),\s*"
        r"(?P<included>is\s+within\s+(?P<scope>this\s+section))\."
    )
    injury = graph.group(
        "any",
        *(
            graph.atom(words["threat"], words[subject])
            for subject in ("self", "related")
        ),
    )
    intent = graph.group(
        "any",
        graph.atom(words["intent"], words["alarm"]),
        *(
            graph.mention(
                graph.atom(
                    words["intent"], words["induce"], words[conduct], words["avoid"]
                ),
                words[conduct],
            )
            for conduct in ("act", "omit")
        ),
    )
    rule = graph.rule(
        graph.group("all", injury, intent),
        graph.effect("state", words["effect"]),
        wording=sentence,
    )
    return [
        rule,
        graph.rule(
            graph.atom(scope["deceased"]),
            graph.mention(
                graph.effect("state", scope["included"]), scope["scope"], target=injury
            ),
            wording=explanation,
        ),
    ]


_NAMED_OFFENCE_COMMISSION = (
    r"Whoever\s+(?P<conduct>commits\s+the\s+offence\s+of\s+"
    rf"(?P<offence>{_COMPARATIVE_NOUN}(?:\s+(?!(?:by|and|or|without|when|while|shall|may)\b){_COMPARATIVE_NOUN}){{0,3}}))"
)


def _conditional_sentence_tiers(
    graph: _Graph, words: _Capture, enhancement: Test, higher: Test
) -> Test:
    if not is_complete_penalty_effect(words["basic"].text):
        raise _Unmatched
    tiers = graph.rule(enhancement, higher, cue=words["if"])
    basic = graph.effect("require", words["basic"])
    graph.draft.link(tiers[0], "otherwise", basic[0], *basic[1])
    return tiers


def _aggravated_threat_sentence(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        _NAMED_OFFENCE_COMMISSION
        + r"\s+(?P<basic>shall\s+be\s+punished\s+with\s+[^.;!?]+);\s*and\s+"
        r"(?P<if>if)\s+(?P<purpose>the\s+threat\s+is)\s+(?P<death>(?P<verb>to\s+cause)\s+death)"
        r"\s+or\s+(?P<hurt>grievous\s+hurt),\s*or\s+"
        r"(?P<fire>to\s+cause\s+the\s+destruction\s+of\s+any\s+property\s+by\s+fire),\s*or\s+"
        r"(?P<capital>(?P<other>to\s+cause\s+an\s+offence\s+punishable)\s+with\s+death)\s+or\s+"
        r"(?P<term>with\s+imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+to\s+[1-9]\d*\s+years\s+or\s+more),\s*"
        r"(?P<higher>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["higher"].text):
        raise _Unmatched
    threats = graph.group(
        "any",
        graph.atom(words["purpose"], words["death"]),
        graph.atom(words["purpose"], words["verb"], words["hurt"]),
        graph.atom(words["purpose"], words["fire"]),
        graph.mention(graph.atom(words["purpose"], words["capital"]), words["capital"]),
        graph.mention(
            graph.atom(words["purpose"], words["other"], words["term"]), words["other"]
        ),
    )
    tiers = _conditional_sentence_tiers(
        graph, words, threats, graph.effect("require", words["higher"])
    )
    return [
        graph.rule(
            graph.mention(graph.atom(words["conduct"]), words["offence"]),
            tiers,
            wording=passage,
        )
    ]


def _publication_with_intent_or_likelihood(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    exception_label = r"Exception\.[^\S\r\n]*[—–]+"
    operative, exclusion = _split_unnumbered_tail(passage, exception_label)
    lead, (service, public, community), indent = _list_parts(operative, ("a", "b", "c"))
    medium = r"(?:any\s+)?(?:such\s+)?statement,\s*rumou?r\s+or\s+report\s+in\s+written,\s*electronic\s+or\s+other\s+media"
    publishes = r"makes,\s*publishes\s+or\s+circulates"
    publication = lead.match(rf"Whoever\s+(?P<conduct>{publishes}\s+{medium})\s*[—–:]")
    fault = (
        r"(?P<intent>with\s+intent\s+to\s+(?P<verb>cause|incite)),\s*or\s+"
        r"(?P<likely>which\s+is\s+likely\s+to\s+(?P=verb)),?\s+"
    )
    military = service.match(
        fault + r"(?P<result>any\s+officer\s+or\s+serviceman\s+in\s+[^;]+?\s+"
        r"to\s+mutiny\s+or\s+otherwise\s+disregard\s+or\s+fail\s+in\s+[^;]+);"
    )
    public_order = public.match(
        fault
        + r"(?P<result>fear\s+or\s+alarm\s+to\s+[^;]+?\s+whereby\s+any\s+person\s+may\s+be\s+induced\s+"
        r"to\s+commit\s+an\s+offence\s+against\s+[^;]+);(?:\s*or)?"
    )
    incitement = community.match(
        fault
        + r"(?P<result>any\s+class\s+or\s+community\s+of\s+persons\s+to\s+commit\s+any\s+offence\s+"
        rf"against\s+any\s+other\s+class\s+or\s+community\s+of\s+persons),{_LINE_GAP}"
        r"(?P<indent>[ \t]*)(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    _require_dedent(indent, incitement.match["indent"])
    if not is_complete_penalty_effect(incitement["penalty"].text):
        raise _Unmatched
    defence = exclusion.match(
        rf"(?P<cue>{exception_label})\s*It\s+does\s+not\s+amount\s+to\s+an\s+offence\s+within\s+the\s+meaning\s+of\s+this\s+section,\s*"
        rf"when\s+(?P<actor>the\s+person\s+making,\s*publishing\s+or\s+circulating\s+{medium})\s+"
        r"(?P<belief>has\s+reasonable\s+grounds\s+for\s+believing\s+that\s+such\s+statement,\s*rumou?r\s+or\s+report\s+is\s+true)\s+and\s+"
        rf"(?P<dissemination>{publishes}\s+it)\s+(?P<absence>without\s+(?P<reference>any\s+such\s+intent\s+as\s+aforesaid))\."
    )
    conduct = graph.atom(publication["conduct"])
    branches: list[Test] = []
    intents: list[Test] = []
    for words in (military, public_order, incitement):
        result = words["result"]
        intent = _external_mentions(graph, graph.atom(words["intent"], result), result)
        likely = _external_mentions(graph, graph.atom(words["likely"], result), result)
        intents.append(intent)
        branches.append(graph.group("any", intent, likely))
    offence = graph.rule(
        graph.group("all", conduct, graph.group("any", *branches)),
        graph.effect("require", incitement["penalty"]),
    )
    belief = graph.mention(
        graph.atom(defence["actor"], defence["belief"]),
        defence["actor"],
        target=conduct,
    )
    without_intent = graph.atom(defence["dissemination"], defence["absence"])
    for intent in intents:
        graph.mention(without_intent, defence["reference"], target=intent)
    return [
        graph.exception(
            offence, defence["cue"], graph.group("all", belief, without_intent)
        )
    ]


def _anonymous_offence_additional_sentence(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    words = passage.match(
        _NAMED_OFFENCE_COMMISSION
        + r"\s+(?P<anonymous>by\s+an\s+anonymous\s+communication),\s*or\s+"
        r"(?P<conceal>by\s+having\s+taken\s+precautions\s+to\s+conceal\s+the\s+name\s+or\s+abode\s+of\s+the\s+person\s+from\s+whom\s+the\s+threat\s+comes),\s*"
        r"(?P<term>shall\s+be\s+punished\s+with\s+imprisonment\s+for\s+a\s+term\s+[^,.;!?]+),\s*"
        rf"(?P<addition>in\s+addition\s+to\s+the\s+punishment\s+provided\s+for\s+the\s+offence\s+by\s+(?P<basis>section\s+{_PROVISION_CITATION}))\."
    )
    condition = graph.group(
        "all",
        graph.mention(graph.atom(words["conduct"]), words["offence"]),
        graph.group(
            "any", graph.atom(words["anonymous"]), graph.atom(words["conceal"])
        ),
    )
    return _cumulative_penalty_with_reference(graph, words, condition)


_COURSE_OF_JUSTICE = (
    r"obstruct,\s*prevent,\s*pervert,?\s+or\s+defeat\s+the\s+course\s+of\s+justice"
)


def _course_of_justice_obstruction(graph: _Graph, passage: _Passage) -> list[Test]:
    sentence, explanations = _numbered_explanations(passage)
    if len(explanations) != 2:
        raise _Unmatched
    lead, (knowledge, intent), indent = _list_parts(sentence, ("a", "b"))
    conduct = lead.match(
        rf"Whoever\s+(?P<act>does\s+an\s+act\s+that\s+has\s+a\s+tendency\s+to\s+{_COURSE_OF_JUSTICE})\s*[—–:]"
    )
    knows = knowledge.match(
        rf"(?P<knowledge>knowing\s+that\s+the\s+act\s+is\s+likely\s+to\s+{_COURSE_OF_JUSTICE});\s*or"
    )
    intends = intent.match(
        rf"(?P<intent>intending\s+to\s+{_COURSE_OF_JUSTICE}),{_LINE_GAP}"
        r"(?P<indent>[ \t]*)(?P<guilt>shall\s+be\s+guilty\s+of\s+an\s+offence)\s+and\s+"
        r"(?P<sentence>shall\s+(?P<conviction>on\s+conviction)\s+(?P<penalty>be\s+punished\s+with\s+[^.;!?]+))\."
    )
    _require_dedent(indent, intends.match["indent"])
    if not is_complete_penalty_effect("shall " + intends["penalty"].text):
        raise _Unmatched
    warning = (
        explanations[0]
        .slice(0)
        .match(
            r"Explanation\s+1\.[—–]\s*(?P<warning>A\s+mere\s+warning\s+to\s+a\s+witness\s+that\s+"
            r"(?:he|she|they|the\s+witness)\s+may\s+be\s+prosecuted\s+for\s+perjury\s+if\s+"
            r"(?:he|she|they|the\s+witness)\s+(?:gives|give)\s+false\s+evidence)\s+"
            r"(?P<effect>is\s+insufficient\s+to\s+constitute\s+(?P<offence>an\s+offence))\."
        )
    )
    example = (
        explanations[1]
        .slice(0)
        .match(
            r"Explanation\s+2\.[—–]\s*(?P<person>A\s+person\s+sentenced\s+to\s+imprisonment)\s+"
            r"who\s+(?P<leaves>leaves)\s+or\s+(?P<attempts>attempts\s+to\s+leave)\s+"
            rf"(?P<departure>{_TERRITORY}\s+unlawfully\s+to\s+avoid\s+serving\s+that\s+person[’']s\s+sentence)\s+"
            r"(?P<tendency>has\s+done\s+an\s+act\s+which\s+has\s+a\s+tendency\s+to\s+obstruct\s+and\s+defeat\s+the\s+course\s+of\s+justice)\."
        )
    )
    tendency = graph.atom(conduct["act"])
    finding = graph.rule(
        graph.group(
            "all",
            tendency,
            graph.group(
                "any", graph.atom(knows["knowledge"]), graph.atom(intends["intent"])
            ),
        ),
        graph.effect("state", intends["guilt"]),
    )
    conviction = graph.mention(
        graph.atom(intends["conviction"]), intends["conviction"], target=finding
    )
    return [
        finding,
        graph.rule(conviction, graph.effect("require", intends["sentence"])),
        graph.rule(
            graph.atom(warning["warning"]),
            graph.mention(
                graph.effect("state", warning["effect"]),
                warning["offence"],
                target=finding,
            ),
        ),
        graph.rule(
            graph.group(
                "all",
                graph.atom(example["person"]),
                graph.group(
                    "any",
                    *(
                        graph.atom(example[act], example["departure"])
                        for act in ("leaves", "attempts")
                    ),
                ),
            ),
            graph.mention(
                graph.effect("state", example["tendency"]),
                example["tendency"],
                target=tendency,
            ),
        ),
    ]


_PROPERTY_INTEREST = r"any\s+property\s+or\s+any\s+interest\s+therein"
_FRAUDULENT_TRANSFER = rf"fraudulently\s+removes,\s*conceals,\s*transfers,?\s+or\s+delivers\s+to\s+any\s+person\s+{_PROPERTY_INTEREST}"


def _preventing_court_taking(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<conduct>fraudulently\s+[^.;]+?),\s*"
        r"(?P<intent>intending\s+thereby\s+to\s+prevent\s+that\s+property\s+or\s+interest\s+therein)\s+"
        r"(?P<forfeiture>from\s+being\s+taken\s+as\s+a\s+forfeiture\s+or\s+in\s+satisfaction\s+of\s+a\s+fine),?\s+"
        r"(?P<criminal>under\s+a\s+sentence\s+which\s+has\s+been\s+pronounced,?\s+or\s+"
        rf"which\s+{_COMPARATIVE_PRONOUN}\s+knows\s+to\s+be\s+likely\s+to\s+be\s+pronounced\s+by\s+a\s+court\s+of\s+justice\s+or\s+other\s+competent\s+authority),\s*or\s+"
        r"(?P<execution>from\s+being\s+taken\s+in\s+execution\s+of\s+a\s+decree\s+or\s+an\s+order,\s*"
        r"or\s+under\s+or\s+pursuant\s+to\s+an\s+enforcement\s+order),\s*"
        r"(?P<civil>which\s+has\s+been\s+made,?\s+or\s+"
        rf"which\s+{_COMPARATIVE_PRONOUN}\s+knows\s+to\s+be\s+likely\s+to\s+be\s+made\s+by\s+a\s+court\s+of\s+justice\s+in\s+a\s+civil\s+suit),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    course = words["conduct"]
    if re.fullmatch(_FRAUDULENT_TRANSFER, course.text, re.I):
        conduct = graph.atom(course)
    else:
        claim = course.match(
            rf"(?P<take>fraudulently\s+accepts,\s*receives\s+or\s+claims\s+{_PROPERTY_INTEREST}),\s*"
            rf"(?P<knowing>knowing\s+that\s+{_COMPARATIVE_PRONOUN}\s+has\s+no\s+right\s+or\s+rightful\s+claim\s+to\s+"
            r"such\s+property\s+or\s+interest),\s*or\s+"
            r"(?P<deception>practises\s+any\s+deception\s+touching\s+any\s+right\s+to\s+any\s+property\s+or\s+any\s+interest\s+therein)"
        )
        conduct = graph.group(
            "any",
            graph.atom(claim["take"], claim["knowing"]),
            graph.atom(claim["deception"]),
        )
    intent = graph.group(
        "any",
        graph.mention(
            graph.atom(words["intent"], words["forfeiture"], words["criminal"]),
            words["criminal"],
        ),
        graph.mention(
            graph.atom(words["intent"], words["execution"], words["civil"]),
            words["civil"],
        ),
    )
    return [
        graph.rule(
            graph.group("all", conduct, intent),
            graph.effect("require", words["penalty"]),
            wording=passage,
        )
    ]


def _fraudulent_court_order(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<obtain>fraudulently\s+(?:"
        r"causes\s+or\s+suffers\s+a\s+decree\s+or\s+an\s+order\s+to\s+be\s+passed\s+against\s+(?:him|her|them)\s+at\s+the\s+suit\s+of\s+any\s+person"
        r"|obtains\s+a\s+decree\s+or\s+an\s+order\s+against\s+any\s+person))\s+"
        r"(?P<not_due>for\s+a\s+sum\s+not\s+due),\s*or\s+"
        r"(?P<excess>for\s+a\s+larger\s+sum\s+than\s+is\s+due(?:\s+to\s+such\s+person)?),\s*or\s+"
        r"(?P<property>for\s+any\s+property\s+or\s+interest\s+in\s+property\s+to\s+which\s+"
        r"(?:such\s+person|he|she|they)\s+(?:is|are)\s+not\s+entitled),\s*or\s+"
        r"(?P<enforce>fraudulently\s+causes(?:\s+or\s+suffers)?\s+a\s+decree\s+or\s+an\s+order\s+to\s+be\s+"
        r"executed\s+or\s+enforced\s+against\s+(?:him|her|them|any\s+person))\s+"
        r"(?P<after>after\s+it\s+has\s+been\s+satisfied),\s*or\s+"
        r"(?P<for>for\s+anything\s+in\s+respect\s+of\s+which\s+it\s+has\s+been\s+satisfied),\s*"
        r"(?:or\s+(?P<permission>fraudulently\s+suffers\s+or\s+permits\s+(?P<acts>any\s+such\s+act)\s+"
        r"to\s+be\s+done\s+in\s+(?:his|her|their)\s+name),\s*)?"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    obtaining = graph.group(
        "any",
        *(
            graph.atom(words["obtain"], words[key])
            for key in ("not_due", "excess", "property")
        ),
    )
    enforcing = graph.group(
        "any",
        *(graph.atom(words["enforce"], words[key]) for key in ("after", "for")),
    )
    grounds = [obtaining, enforcing]
    if words.match["permission"]:
        permission = graph.atom(words["permission"])
        for antecedent in grounds:
            graph.mention(permission, words["acts"], target=antecedent)
        grounds.append(permission)
    return [
        graph.rule(
            graph.group("any", *grounds),
            graph.effect("require", words["penalty"]),
            wording=passage,
        )
    ]


_DISHONEST_OR_FRAUDULENT = r"dishonestly\s+or\s+fraudulently"


def _property_distribution_trigger(
    graph: _Graph, passage: _Passage
) -> tuple[Test, Test]:
    words = passage.match(
        rf"(?P<fault>{_DISHONEST_OR_FRAUDULENT})\s+(?P<earlier>removes,\s*conceals,?\s+or\s+delivers\s+to\s+any\s+person),\s*or\s+"
        r"(?P<transfer>transfers\s+or\s+causes\s+to\s+be\s+transferred\s+to\s+any\s+person),\s*"
        r"(?P<consideration>without\s+adequate\s+consideration),\s*(?P<property>any\s+property),\s*"
        r"(?P<intent>intending\s+thereby\s+to\s+prevent),\s*or\s+"
        rf"(?P<likely>knowing\s+it\s+to\s+be\s+likely\s+that\s+{_COMPARATIVE_PRONOUN}\s+will\s+thereby\s+prevent),\s*"
        r"(?P<distribution>the\s+distribution\s+of\s+that\s+property\s+(?P<law>according\s+to\s+law)\s+"
        r"among\s+(?:his|her|their)\s+creditors\s+or\s+the\s+creditors\s+of\s+any\s+other\s+person)"
    )
    transfer = graph.atom(
        words["fault"], words["transfer"], words["consideration"], words["property"]
    )
    obstruction = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[key], words["distribution"]), words["law"])
            for key in ("intent", "likely")
        ),
    )
    issue = graph.ambiguity(
        words["earlier"],
        "The attachment of the consideration requirement to the earlier removal, concealment or delivery routes remains unresolved.",
    )
    return graph.group("all", transfer, obstruction), issue


def _disallowed_debt_availability(graph: _Graph, passage: _Passage) -> Test:
    words = passage.match(
        rf"(?P<fault>{_DISHONEST_OR_FRAUDULENT})\s+"
        r"(?P<debt>prevents\s+any\s+debt\s+or\s+demand\s+due\s+to\s+(?:himself|herself|themselves)\s+or\s+to\s+any\s+other\s+person\s+"
        r"from\s+being\s+made\s+available\s+(?P<law>according\s+to\s+law)\s+for\s+payment\s+of\s+(?:his|her|their)\s+debts\s+or\s+the\s+debts\s+of\s+such\s+other\s+person)"
    )
    return graph.mention(graph.atom(words["fault"], words["debt"]), words["law"])


def _false_consideration_or_beneficiary(graph: _Graph, passage: _Passage) -> Test:
    words = passage.match(
        rf"(?P<fault>{_DISHONEST_OR_FRAUDULENT})\s+"
        r"(?P<act>signs,\s*executes,?\s+or\s+becomes\s+a\s+party\s+to\s+any\s+deed\s+or\s+instrument)\s+"
        r"(?P<purpose>which\s+purports\s+to\s+transfer\s+or\s+subject\s+to\s+any\s+charge\s+any\s+property,?\s+or\s+any\s+interest\s+therein),\s*and\s+"
        r"(?P<false>which\s+contains\s+any\s+false\s+statement)\s+"
        r"(?P<consideration>relating\s+to\s+the\s+consideration\s+for\s+such\s+transfer\s+or\s+charge),\s*or\s+"
        r"(?P<beneficiary>relating\s+to\s+the\s+person\s+or\s+persons\s+for\s+whose\s+use\s+or\s+benefit\s+it\s+is\s+really\s+intended\s+to\s+operate)"
    )
    return graph.group(
        "all",
        graph.atom(words["fault"], words["act"]),
        graph.atom(words["purpose"]),
        graph.group(
            "any",
            *(
                graph.atom(words["false"], words[key])
                for key in ("consideration", "beneficiary")
            ),
        ),
    )


def _concealment_or_release(graph: _Graph, passage: _Passage) -> Test:
    words = passage.match(
        rf"(?P<conceal>{_DISHONEST_OR_FRAUDULENT}\s+conceals\s+or\s+removes\s+"
        r"(?P<property>any\s+property\s+of\s+(?:himself|herself|themselves)\s+or\s+any\s+other\s+person)),\s*or\s+"
        rf"(?P<assist>{_DISHONEST_OR_FRAUDULENT}\s+assists\s+in\s+the\s+concealment\s+or\s+removal\s+(?P<ref>thereof)),\s*or\s+"
        rf"(?P<release>dishonestly\s+releases\s+any\s+demand\s+or\s+claim\s+to\s+which\s+{_COMPARATIVE_PRONOUN}\s+is\s+entitled)"
    )
    concealment = graph.atom(words["conceal"])
    return graph.group(
        "any",
        concealment,
        graph.mention(
            graph.atom(words["assist"]),
            words["ref"],
            target=concealment,
            target_excerpt=words["property"],
        ),
        graph.atom(words["release"]),
    )


def _property_and_creditor_dishonesty(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        rf"Whoever\s+(?P<conduct>{_DISHONEST_OR_FRAUDULENT}\s+"
        r"(?P<verb>removes|prevents|signs|conceals)\b[^.;!?]+?),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    verb = words["verb"].text.casefold()
    if verb == "removes":
        condition, issue = _property_distribution_trigger(graph, words["conduct"])
        return [graph.rule(condition, graph.effect("require", words["penalty"])), issue]
    parse = {
        "prevents": _disallowed_debt_availability,
        "signs": _false_consideration_or_beneficiary,
        "conceals": _concealment_or_release,
    }[verb]
    return [
        graph.rule(
            parse(graph, words["conduct"]),
            graph.effect("require", words["penalty"]),
            wording=passage,
        )
    ]


def _theft_in_place_or_employment(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever(?:,\s*|\s+)(?P<conduct>[^.;!?]+?),\s*" + _PRISON_AND_FINE_LIABILITY
    )
    conduct = words["conduct"]
    if re.match(r"commits\s+theft\b", conduct.text, re.I):
        place = conduct.match(
            r"(?P<theft>commits\s+theft)\s+(?P<place>in\s+any\s+building,\s*tent\s+or\s+vessel),\s*"
            r"which\s+building,\s*tent\s+or\s+vessel\s+(?P<used>is\s+used)\s+"
            r"(?P<dwelling>as\s+a\s+human\s+dwelling),\s*or\s+(?P<custody>for\s+the\s+custody\s+of\s+property)"
        )
        trigger = graph.group(
            "all",
            graph.mention(graph.atom(place["theft"]), place["theft"]),
            graph.atom(place["place"]),
            graph.group(
                "any",
                *(
                    graph.atom(place["used"], place[key])
                    for key in ("dwelling", "custody")
                ),
            ),
        )
    else:
        employment = conduct.match(
            r"(?P<actual>being\s+a\s+clerk\s+or\s+servant),\s*or\s+"
            r"(?P<capacity>being\s+employed\s+in\s+the\s+capacity\s+of\s+a\s+clerk\s+or\s+servant),\s*"
            r"(?P<theft>commits\s+theft)\s+(?P<property>in\s+respect\s+of\s+any\s+property\s+"
            r"in\s+the\s+possession\s+of\s+(?:his|her|their)\s+master\s+or\s+employer)"
        )
        trigger = graph.group(
            "all",
            graph.group(
                "any",
                graph.atom(employment["actual"]),
                graph.atom(employment["capacity"]),
            ),
            graph.mention(
                graph.atom(employment["theft"], employment["property"]),
                employment["theft"],
            ),
        )
    return _prison_and_fine_routes(graph, words, trigger)


_RECEPTACLE_CONTENTS = (
    r"(?P<container>any\s+closed\s+receptacle)\s+which\s+(?P<contains>contains)\s+or\s+which\s+"
    rf"(?P<believes>{_COMPARATIVE_PRONOUN}\s+believes\s+to\s+contain)\s+(?P<property>property)"
)
_RECEPTACLE_FAULT = r"(?P<dishonesty>dishonestly),?\s*or\s+(?P<intent>with\s+intent\s+to\s+commit\s+(?P<mischief>mischief))"
_RECEPTACLE_ACT = r"(?P<act>breaks\s+open\s+or\s+unfastens)"


def _opening_closed_receptacle(graph: _Graph, passage: _Passage) -> list[Test]:
    result = passage.match(
        r"Whoever(?:,\s*|\s+)(?P<trigger>[^.;!?]+?),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(result["penalty"].text):
        raise _Unmatched
    trigger = result["trigger"]
    custody: list[Test] = []
    if re.match(r"being\s+entrusted\b", trigger.text, re.I):
        words = trigger.match(
            rf"(?P<entrusted>being\s+entrusted\s+with)\s+{_RECEPTACLE_CONTENTS},\s*"
            r"(?P<authority>without\s+having\s+authority\s+to\s+open\s+the\s+same),\s*"
            rf"{_RECEPTACLE_FAULT},\s*{_RECEPTACLE_ACT}\s+(?P<that>that\s+receptacle)"
        )
        custody.extend(
            (
                graph.atom(words["entrusted"], words["container"]),
                graph.mention(graph.atom(words["authority"]), words["authority"]),
            )
        )
        actual = graph.atom(words["act"], words["that"])
    else:
        words = trigger.match(
            rf"{_RECEPTACLE_FAULT},\s*{_RECEPTACLE_ACT}\s+{_RECEPTACLE_CONTENTS}"
        )
        actual = graph.atom(words["act"], words["container"])
    fault = graph.group(
        "any",
        graph.atom(words["dishonesty"]),
        graph.mention(graph.atom(words["intent"]), words["mischief"]),
    )
    contents = graph.group(
        "any",
        *(
            graph.atom(words[mode], words["property"])
            for mode in ("contains", "believes")
        ),
    )
    return [
        graph.rule(
            graph.group("all", *custody, fault, actual, contents),
            graph.effect("require", result["penalty"]),
            wording=passage,
        )
    ]


def _repeated_offence_caning(graph: _Graph, passage: _Passage) -> list[Test]:
    sections = rf"section\s+{_PROVISION_CITATION}(?:,\s*{_PROVISION_CITATION}){{1,8}},?\s+or\s+{_PROVISION_CITATION}"
    words = passage.match(
        rf"Whoever,\s*(?P<prior>having\s+been\s+convicted\s+of\s+an\s+offence\s+under\s+{sections}),\s*"
        rf"(?P<current>commits\s+an\s+offence\s+under\s+{sections})\s+"
        r"(?P<caning>shall\s+be\s+liable\s+to\s+caning)\s+"
        r"(?P<addition>in\s+addition\s+to\s+(?P<basis>the\s+punishment\s+prescribed\s+for\s+that\s+offence))\."
    )
    current = graph.mention(graph.atom(words["current"]), words["current"])
    penalty = graph.rule(
        graph.group(
            "all", graph.mention(graph.atom(words["prior"]), words["prior"]), current
        ),
        graph.effect("state", words["caning"]),
    )
    basis = graph.mention(graph.effect("state", words["addition"]), words["basis"])
    return [penalty, graph.mention(basis, words["addition"], target=penalty)]


def _housebreaking_with_preparations(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<offence>commits\s+(?P<breaking>house[-‐‑]breaking)),\s*"
        r"(?P<prepared>having\s+made\s+preparation)\s+"
        r"(?P<hurt>for\s+causing\s+hurt\s+to\s+any\s+person),\s*or\s+"
        r"(?P<assault>for\s+assaulting\s+any\s+person),\s*or\s+"
        r"(?P<restraint>for\s+wrongfully\s+restraining\s+any\s+person),\s*or\s+"
        r"(?P<fear>for\s+putting\s+any\s+person\s+in\s+fear\s+of\s+hurt\s+or\s+of\s+assault,\s*or\s+of\s+wrongful\s+restraint),\s*"
        r"(?P<sentence>(?P<prison>shall\s+be\s+punished\s+with\s+imprisonment\s+[^.;!?]+?),?\s+and\s+"
        r"(?P<additional>shall\s+also\s+be\s+liable\s+to\s+(?P<fine>fine),?\s+or\s+to\s+(?P<caning>caning)))\."
    )
    if not is_complete_penalty_effect(words["prison"].text):
        raise _Unmatched
    optional = graph.sanction_group(
        "one_of",
        words["additional"],
        graph.effect("state", words["fine"]),
        graph.effect("state", words["caning"]),
    )
    punishment = graph.sanction_group(
        "all_of", words["sentence"], graph.effect("require", words["prison"]), optional
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(words["offence"]), words["breaking"]),
                graph.group(
                    "any",
                    *(
                        graph.atom(words["prepared"], words[key])
                        for key in ("hurt", "assault", "restraint", "fear")
                    ),
                ),
            ),
            punishment,
            wording=passage,
        )
    ]


def _housebreaking_with_harm(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever,\s*(?P<timing>while\s+committing\s+(?P<offence>house[-‐‑]breaking)),\s*"
        r"(?P<harm>causes\s+grievous\s+hurt\s+to\s+any\s+person),\s*or\s+"
        rf"(?P<attempt>attempts\s+to\s+cause\s+death\s+or\s+grievous\s+hurt\s+to\s+any\s+person),\s*{_RANGE_AND_CANING}\."
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.mention(graph.atom(words["timing"]), words["offence"]),
                graph.group(
                    "any", graph.atom(words["harm"]), graph.atom(words["attempt"])
                ),
            ),
            _required_range_and_caning(graph, words),
            wording=passage,
        )
    ]


def _joint_housebreaking_with_harm(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"(?P<if>If),?\s*(?P<timing>at\s+the\s+time\s+of\s+the\s+committing\s+of\s+(?P<offence>house[-‐‑]breaking)),\s*"
        r"(?P<guilty>any\s+person\s+guilty\s+of\s+such\s+offence)\s+"
        r"(?P<harm>voluntarily\s+causes\s+or\s+attempts\s+to\s+cause\s+death\s+or\s+grievous\s+hurt\s+to\s+any\s+person),\s*"
        r"(?P<recipient>every\s+person\s+jointly\s+concerned\s+in\s+committing\s+such\s+house[-‐‑]breaking),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+imprisonment\s+[^.;!?]+)\."
    )
    if match_imprisonment_range(words["penalty"].text) is None:
        raise _Unmatched
    timing = graph.mention(graph.atom(words["timing"]), words["offence"])
    recipient = graph.mention(
        graph.atom(words["recipient"]), words["recipient"], target=timing
    )
    return [
        graph.rule(
            graph.group(
                "all", timing, graph.atom(words["guilty"], words["harm"]), recipient
            ),
            graph.effect("require", words["penalty"]),
            cue=words["if"],
            wording=passage,
        )
    ]


def _false_charge_sentence_tiers(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever,\s*(?P<intent>with\s+intent\s+to\s+cause\s+injury\s+to\s+any\s+person),\s*"
        r"(?P<institute>institutes)\s+or\s+(?P<cause>causes\s+to\s+be\s+instituted)\s+"
        r"(?P<proceeding>any\s+criminal\s+proceeding\s+against\s+that\s+person),\s*or\s+"
        r"(?P<false>falsely\s+charges\s+any\s+person\s+with\s+having\s+committed\s+an\s+offence),\s*"
        r"(?P<grounds>knowing\s+that\s+there\s+is\s+no\s+just\s+or\s+lawful\s+ground\s+for\s+such\s+proceeding\s+or\s+charge\s+against\s+that\s+person),\s*"
        r"(?P<basic>shall\s+be\s+punished\s+with\s+[^.;!?]+);\s*and\s+"
        r"(?P<if>if)\s+(?P<instituted>such\s+criminal\s+proceeding\s+be\s+instituted\s+on\s+a\s+false\s+charge)\s+"
        r"(?P<offence>of\s+an\s+offence\s+punishable\s+with)\s+"
        r"(?P<capital>death),?\s+or\s+(?P<long>imprisonment\s+for\s+[1-9]\d*\s+years\s+or\s+upwards),\s*"
        r"(?P<higher>(?P<prison>shall\s+be\s+punished\s+with\s+imprisonment\s+[^.;!?]+?)\s+and\s+"
        r"(?P<fine>shall\s+also\s+be\s+liable\s+to\s+(?:a\s+)?fine))\."
    )
    if not is_complete_penalty_effect(words["prison"].text):
        raise _Unmatched
    conditions = graph.group(
        "all",
        graph.atom(words["intent"]),
        graph.group(
            "any",
            graph.atom(words["institute"], words["proceeding"]),
            graph.atom(words["cause"], words["proceeding"]),
            graph.atom(words["false"]),
        ),
        graph.atom(words["grounds"]),
    )
    higher_charge = graph.group(
        "all",
        graph.atom(words["instituted"]),
        graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(words["offence"], words[key]), words["offence"]
                )
                for key in ("capital", "long")
            ),
        ),
    )
    higher = graph.sanction_group(
        "all_of",
        words["higher"],
        graph.effect("require", words["prison"]),
        graph.effect("state", words["fine"]),
    )
    return [
        graph.rule(
            conditions,
            _conditional_sentence_tiers(graph, words, higher_charge, higher),
            wording=passage,
        )
    ]


def _property_recovery_gratification(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<takes>takes),\s*or\s+(?P<agrees>agrees)\s+or\s+(?P<consents>consents)\s+(?P<take>to\s+take),\s*"
        r"(?P<payment>any\s+gratification\s+for\s+(?:himself|herself|themselves)\s+or\s+any\s+other\s+person)\s+"
        r"(?P<pretence>under\s+pretence)\s+or\s+(?P<account>on\s+account)\s+"
        r"(?P<recover>of\s+helping\s+any\s+person\s+to\s+recover\s+any\s+movable\s+property)\s+"
        r"(?P<loss>of\s+which\s+(?:he|she|they|the\s+person)\s+(?:has|have)\s+been\s+deprived\s+by\s+"
        r"(?P<offence>any\s+offence\s+punishable\s+under\s+this\s+(?:Act|Code))),\s*"
        r"(?P<modal>shall),\s*(?P<unless>unless)\s+"
        r"(?P<effort>(?:he|she|they|the\s+person)\s+(?:uses|use)\s+all\s+means\s+in\s+"
        r"(?:his|her|their|the\s+person[’']s)\s+power\s+to\s+cause\s+the\s+offender\s+to\s+be\s+apprehended\s+and\s+convicted\s+of\s+the\s+offence),\s*"
        r"(?P<penalty>be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect("shall " + words["penalty"].text):
        raise _Unmatched
    payment = graph.group(
        "any",
        graph.atom(words["takes"], words["payment"]),
        *(
            graph.atom(words[key], words["take"], words["payment"])
            for key in ("agrees", "consents")
        ),
    )
    recovery = graph.group(
        "any",
        *(graph.atom(words[key], words["recover"]) for key in ("pretence", "account")),
    )
    loss = graph.mention(graph.atom(words["loss"]), words["offence"])
    rule = graph.rule(
        graph.group("all", payment, recovery, loss),
        graph.effect("require", words["modal"], words["penalty"]),
    )
    return [graph.exception(rule, words["unless"], graph.atom(words["effort"]))]


def _evidentiary_record_interference(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<earlier>secretes\s+or\s+destroys)\s+"
        rf"(?P<source>any\s+document\s+or\s+electronic\s+record\s+which\s+{_COMPARATIVE_PRONOUN}\s+may\s+be\s+lawfully\s+compelled\s+to\s+produce\s+as\s+evidence)\s+"
        r"(?P<court>before\s+a\s+court\s+of\s+justice),\s*or\s+"
        r"(?P<proceeding>in\s+any\s+proceeding\s+lawfully\s+held\s+before\s+a\s+public\s+(?:servant|officer)\s+as\s+such),\s*or\s+"
        r"(?P<obliterate>obliterates)\s+or\s+(?P<illegible>renders\s+illegible)\s+"
        r"(?P<object>the\s+whole\s+or\s+any\s+part\s+of\s+such\s+document\s+or\s+electronic\s+record)\s+"
        r"(?P<intent>with\s+the\s+intention\s+of\s+preventing\s+the\s+same\s+from\s+being\s+produced\s+or\s+used\s+"
        r"as\s+evidence\s+before\s+such\s+court\s+or\s+public\s+(?:servant|officer)\s+as\s+aforesaid),\s*or\s+"
        rf"(?P<order>after\s+{_COMPARATIVE_PRONOUN}\s+has\s+been\s+lawfully\s+summoned\s+or\s+required\s+to\s+produce\s+the\s+same\s+for\s+that\s+purpose),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    eligible_record = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words["source"], words[key]), words[key])
            for key in ("court", "proceeding")
        ),
    )
    alteration = graph.group(
        "any",
        *(
            graph.atom(words[key], words["object"])
            for key in ("obliterate", "illegible")
        ),
    )
    trigger = graph.group(
        "any",
        graph.atom(words["intent"]),
        graph.mention(graph.atom(words["order"]), words["order"]),
    )
    return [
        graph.rule(
            graph.group("all", eligible_record, alteration, trigger),
            graph.effect("require", words["penalty"]),
        ),
        graph.ambiguity(
            words["earlier"],
            "The scope of the later intent or lawful-production requirement on secreting or destroying the record is unclear.",
        ),
    ]


def _personation_in_proceedings(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<identity>falsely\s+personates\s+another),\s*and\s+"
        r"(?P<character>in\s+such\s+assumed\s+character)\s+"
        r"(?P<earlier>makes\s+any\s+admission\s+or\s+statement,\s*or\s+confesses\s+judgment,\s*or\s+"
        r"causes\s+any\s+process\s+to\s+be\s+issued,\s*or\s+becomes\s+bail\s+or\s+security),\s*or\s+"
        r"(?P<act>does\s+any\s+other\s+act)\s+(?P<forum>in\s+any\s+suit\s+or\s+criminal\s+prosecution),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;!?]+)\."
    )
    if not is_complete_penalty_effect(words["penalty"].text):
        raise _Unmatched
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["identity"]),
                graph.atom(words["character"], words["act"], words["forum"]),
            ),
            graph.effect("require", words["penalty"]),
        ),
        graph.ambiguity(
            words["earlier"],
            "The selection leaves open whether the preceding acts must also occur in a suit or criminal prosecution.",
        ),
    ]


_EXTORTION_HARM = (
    r"of\s+any\s+harm\s+to\s+that\s+person\s+or\s+to\s+any\s+other\s+person,\s*"
    r"in\s+body,\s*mind,\s*reputation\s+or\s+property,\s*whether\s+such\s+harm\s+is\s+to\s+be\s+caused\s+legally\s+or\s+illegally"
)


_ALLIED_POWER = (
    r"any\s+power\s+in\s+alliance\s+or\s+at\s+peace\s+with\s+the\s+Government"
)


def _war_against_allied_power(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<war>wages\s+war)\s+"
        rf"(?P<target>against\s+the\s+government\s+of\s+{_ALLIED_POWER}),\s*or\s+"
        r"(?P<attempt>attempts\s+to\s+wage\s+such\s+war),\s*or\s+"
        r"(?P<abet>abets\s+the\s+waging\s+of\s+such\s+war),\s*"
        r"(?P<penalty>(?P<life>shall\s+be\s+punished\s+with\s+imprisonment\s+for\s+life),\s*or\s+"
        r"(?P<term>with\s+imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+to\s+[1-9]\d*\s+years,\s*"
        r"(?P<add>to\s+which\s+fine\s+may\s+be\s+added)),\s*or\s+(?P<fine>with\s+fine))\."
    )
    conduct = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words[key], words["target"]), words["target"])
            for key in ("war", "attempt", "abet")
        ),
    )
    term = graph.effect("require", words["term"])
    choices = graph.sanction_group(
        "one_of",
        words["penalty"],
        graph.effect("require", words["life"]),
        term,
        graph.effect("require", words["fine"]),
    )
    return [
        graph.rule(conduct, choices, wording=passage),
        graph.mention(graph.effect("permit", words["add"]), words["add"], target=term),
    ]


def _forfeiture_with_prison_and_fine(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<conduct>[^.;!?]+?),\s*"
        r"(?P<combined>(?P<prison>shall\s+be\s+punished\s+with\s+imprisonment[^,.;!?]+),?\s+and\s+"
        r"(?P<fine>shall\s+also\s+be\s+liable\s+to\s+(?:a\s+)?fine)),\s*and\s+"
        r"(?P<property>[^.;!?]+?),?\s+(?P<forfeit>shall\s+be\s+forfeited)\."
    )
    if not is_complete_penalty_effect(words["prison"].text):
        raise _Unmatched
    property_scope = words["property"]
    conduct = words["conduct"]
    received = re.fullmatch(
        r"the\s+property\s+so\s+received", property_scope.text, re.I
    )

    def taking_or_receipt() -> Test:
        if received:
            receipt = conduct.match(
                r"(?P<takes>receives\s+any\s+property)\s+"
                r"(?P<knowledge>knowing\s+the\s+same\s+to\s+have\s+been\s+taken\s+in\s+the\s+commission\s+of\s+"
                rf"any\s+of\s+the\s+offences\s+mentioned\s+in\s+(?P<sections>sections\s+{_PROVISION_CITATION}\s+and\s+{_PROVISION_CITATION}))"
            )
            return graph.group(
                "all",
                graph.atom(receipt["takes"]),
                graph.mention(graph.atom(receipt["knowledge"]), receipt["sections"]),
            )
        acts = conduct.match(
            r"(?P<act>commits\s+depredation),\s*or\s+"
            r"(?P<prepare>makes\s+preparations\s+to\s+commit\s+depredation),\s*"
            rf"(?P<territory>on\s+the\s+territories\s+of\s+{_ALLIED_POWER})"
        )
        return graph.group(
            "any",
            *(
                graph.mention(
                    graph.atom(acts[key], acts["territory"]), acts["territory"]
                )
                for key in ("act", "prepare")
            ),
        )

    if not received:
        property_scope.match(
            r"any\s+property\s+used,\s*or\s+intended\s+to\s+be\s+used,\s*in\s+committing\s+such\s+depredation,\s*"
            r"or\s+acquired\s+by\s+such\s+depredation"
        )
    penalty = graph.sanction_group(
        "all_of",
        words["combined"],
        graph.effect("require", words["prison"]),
        graph.effect("state", words["fine"]),
    )
    offence = graph.rule(taking_or_receipt(), penalty)
    property_requirement = graph.mention(
        graph.atom(property_scope), property_scope, target=offence
    )
    forfeiture = graph.rule(
        graph.group("all", taking_or_receipt(), property_requirement),
        graph.effect("require", property_scope, words["forfeit"]),
    )
    return [offence, forfeiture]


def _ship_offences_with_local_counselling(
    graph: _Graph, passage: _Passage
) -> list[Test]:
    lead, (ship, cargo, mutiny, assist), indent = _list_parts(
        passage, ("a", "b", "c", "d")
    )
    territory = lead.match(
        r"Whoever,\s*(?P<scope>while\s+in\s+or\s+out\s+of\s+Singapore)\s*[—–:]"
    )["scope"]
    vessel = ship.match(r"(?P<steal>steals\s+a\s+Singapore\s+ship);")["steal"]
    belongings = cargo.match(
        r"(?P<steal>steals)\s+or\s+(?P<other>(?P<authority>without\s+lawful\s+authority)\s+"
        r"throws\s+overboard,\s*damages\s+or\s+destroys)\s+"
        r"(?P<object>anything\s+that\s+is\s+part\s+of\s+the\s+cargo,\s*supplies\s+or\s+fittings\s+in\s+a\s+Singapore\s+ship);"
    )
    mutinous = mutiny.match(
        r"(?P<conduct>does\s+or\s+attempts\s+to\s+do\s+(?P<term>a\s+mutinous\s+act)\s+on\s+a\s+Singapore\s+ship);\s*or"
    )
    words = assist.match(
        r"(?P<aid>counsels\s+or\s+procures\s+a\s+person\s+to\s+do\s+anything\s+mentioned\s+in\s+"
        r"(?P<references>paragraph\s+\(a\),\s*\(b\)\s+or\s+\(c\))),"
        rf"{_LINE_GAP}(?P<indent>[ \t]*)(?P<prison>shall\s+be\s+punished\s+with\s+[^.;!?]+?)\s+and\s+"
        r"(?P<caning>shall\s+be\s+liable\s+to\s+caning)\."
    )
    _require_dedent(indent, words.match["indent"])
    if not is_complete_penalty_effect(words["prison"].text):
        raise _Unmatched

    def condition() -> Test:
        direct = (
            graph.atom(vessel),
            graph.group(
                "any",
                graph.atom(belongings["steal"], belongings["object"]),
                graph.mention(
                    graph.atom(belongings["other"], belongings["object"]),
                    belongings["authority"],
                ),
            ),
            graph.mention(graph.atom(mutinous["conduct"]), mutinous["term"]),
        )
        counsel = graph.atom(words["aid"])
        for branch in direct:
            graph.mention(counsel, words["references"], target=branch)
        return graph.group(
            "all", graph.atom(territory), graph.group("any", *direct, counsel)
        )

    return [
        graph.rule(condition(), graph.effect("require", words["prison"])),
        graph.rule(condition(), graph.effect("state", words["caning"])),
    ]


def _extortion_finding(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<fear>intentionally\s+puts\s+any\s+person\s+in\s+fear)\s+"
        rf"(?P<harm>{_EXTORTION_HARM}),\s*and\s+"
        r"(?P<induce>thereby\s+dishonestly\s+induces\s+the\s+person\s+so\s+put\s+in\s+fear\s+to\s+deliver\s+to\s+any\s+person)\s+"
        r"(?P<security>any\s+property\s+or\s+valuable\s+security),\s*or\s+"
        r"(?P<convertible>anything\s+signed\s+or\s+sealed\s+which\s+may\s+be\s+converted\s+into\s+a\s+valuable\s+security),\s*"
        r'(?P<effect>commits\s+(?:“extortion”|"extortion"))\.'
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.atom(words["fear"], words["harm"]),
                graph.group(
                    "any",
                    *(
                        graph.atom(words["induce"], words[key])
                        for key in ("security", "convertible")
                    ),
                ),
            ),
            graph.effect("state", words["effect"]),
            wording=passage,
        )
    ]


def _fear_of_qualifying_accusation(graph: _Graph, clause: _Passage) -> Test:
    words = clause.match(
        r"(?P<accused>of\s+an\s+accusation\s+against\s+that\s+person\s+or\s+any\s+other),\s*"
        r"(?P<committed>of\s+having\s+committed),?\s*or\s+(?P<attempted>attempted\s+to\s+commit),?\s*"
        r"(?P<offence>an\s+offence\s+punishable)\s+(?P<death>with\s+death),\s*or\s+"
        r"(?P<life>with\s+imprisonment\s+for\s+life),\s*or\s+"
        r"(?P<term>with\s+imprisonment\s+for\s+a\s+term\s+which\s+may\s+extend\s+to\s+[1-9]\d*\s+years)"
        r"(?:,\s*or\s+(?P<induce>of\s+having\s+attempted\s+to\s+induce\s+any\s+other\s+person\s+to\s+commit\s+(?P<ref>such\s+offence)))?"
    )
    predicate = graph.group(
        "any",
        *(
            graph.mention(graph.atom(words["offence"], words[key]), words["offence"])
            for key in ("death", "life", "term")
        ),
    )
    allegations = [graph.atom(words["committed"]), graph.atom(words["attempted"])]
    if words.match["induce"]:
        allegations.append(
            graph.mention(graph.atom(words["induce"]), words["ref"], target=predicate)
        )
    return graph.group(
        "all", graph.atom(words["accused"]), graph.group("any", *allegations), predicate
    )


def _statutory_fear_target(graph: _Graph, clause: _Passage) -> Test:
    if re.fullmatch(_EXTORTION_HARM, clause.text, re.I):
        return graph.atom(clause)
    if re.match(r"of\s+an\s+accusation\b", clause.text, re.I):
        return _fear_of_qualifying_accusation(graph, clause)
    words = clause.match(
        r"(?P<death>of\s+death)\s+or\s+(?P<hurt>of\s+grievous\s+hurt)\s+"
        r"(?P<person>to\s+that\s+person\s+or\s+to\s+any\s+other)"
    )
    return graph.group(
        "any", *(graph.atom(words[key], words["person"]) for key in ("death", "hurt"))
    )


def _extortion_fear_sentences(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever(?:,\s*(?P<purpose>in\s+order\s+to\s+commit\s+(?P<intended>extortion)),\s*"
        r"(?P<puts>puts)\s+or\s+(?P<attempts>attempts\s+to\s+put)"
        r"|\s+(?P<commits>commits\s+(?P<actual>extortion))\s+(?P<by>by\s+putting))\s+"
        r"(?P<fear>any\s+person\s+in\s+fear)\s+(?P<cause>[^.;!?]+?),\s*"
        r"(?P<combined>(?P<prison>shall\s+be\s+punished\s+with\s+imprisonment[^.;!?]+?),?\s+and\s+"
        r"(?:(?P<mandatory>with\s+caning)|(?P<extra>shall\s+also\s+be\s+liable\s+to\s+(?:caning|fine\s+or\s+to\s+caning))))\."
    )
    if match_imprisonment_range(
        words["prison"].text
    ) is None and not is_complete_penalty_effect(words["prison"].text):
        raise _Unmatched
    if words.match["purpose"]:
        offence = graph.mention(graph.atom(words["purpose"]), words["intended"])
        acts = graph.group(
            "any",
            *(graph.atom(words[key], words["fear"]) for key in ("puts", "attempts")),
        )
    else:
        offence = graph.mention(graph.atom(words["commits"]), words["actual"])
        acts = graph.atom(words["by"], words["fear"])
    added = (
        graph.effect("require", words["mandatory"])
        if words.match["mandatory"]
        else graph.effect("state", words["extra"])
    )
    penalty = graph.sanction_group(
        "all_of",
        words["combined"],
        graph.effect("require", words["prison"]),
        added,
    )
    return [
        graph.rule(
            graph.group(
                "all", offence, acts, _statutory_fear_target(graph, words["cause"])
            ),
            penalty,
            wording=passage,
        )
    ]


def _conjoint_robbery_classification(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"When\s+(?P<direct>(?P<threshold>[1-9]\d*)\s+or\s+more\s+persons\s+conjointly\s+commit\s+or\s+attempt\s+to\s+commit\s+a\s+(?P<robbery>robbery)),\s*or\s+"
        r"where\s+(?P<whole>the\s+whole\s+number\s+of\s+persons\s+conjointly\s+committing\s+or\s+attempting\s+to\s+commit\s+a\s+robbery,\s*"
        r"and\s+of\s+persons\s+present\s+and\s+aiding\s+such\s+commission\s+or\s+attempt,\s*amount\s+to\s+(?P=threshold)\s+or\s+more),\s*"
        r'(?P<effect>every\s+person\s+so\s+committing,\s*attempting,?\s*or\s+aiding,\s*is\s+said\s+to\s+commit\s+(?:“gang[-‐‑]robbery”|"gang[-‐‑]robbery"))\.'
    )
    return [
        graph.rule(
            graph.group(
                "any",
                graph.mention(graph.atom(words["direct"]), words["robbery"]),
                graph.mention(graph.atom(words["whole"]), words["whole"]),
            ),
            graph.effect("state", words["effect"]),
            wording=passage,
        )
    ]


def _robbery_participant_trigger(graph: _Graph, conduct: _Passage) -> Test:
    timing = (
        r"(?P<timing>committing\s+or\s+(?:in\s+)?attempting\s+to\s+commit\s+robbery)"
    )
    simpler = re.fullmatch(
        rf"any\s+person,\s*in\s+{timing},\s*(?P<hurt>voluntarily\s+causes\s+hurt)",
        conduct.text,
        re.I,
    )
    if simpler:
        words = _Capture(conduct, simpler)
        means = graph.atom(words["hurt"])
    else:
        words = conduct.match(
            rf"at\s+the\s+time\s+of\s+{timing},\s*the\s+offender\s+"
            r"(?P<weapon>is\s+armed\s+with\s+or\s+uses\s+any\s+deadly\s+weapon),\s*or\s+"
            r"(?P<hurt>causes\s+grievous\s+hurt\s+to\s+any\s+person),\s*or\s+"
            r"(?P<attempts>attempts\s+to\s+cause\s+death\s+or\s+grievous\s+hurt\s+to\s+any\s+person)"
        )
        means = graph.group(
            "any", *(graph.atom(words[key]) for key in ("weapon", "hurt", "attempts"))
        )
    return graph.group(
        "all",
        graph.mention(graph.atom(words["timing"]), words["timing"]),
        means,
    )


def _joint_robbery_sentences(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"(?P<if>If)\s+(?P<actions>[^.;]+?),\s*(?P<actor>such\s+(?:offender|person)),\s*and\s+"
        r"(?P<other>any\s+other\s+person,?\s+jointly\s+concerned\s+in\s+committing\s+or\s+attempting\s+to\s+commit\s+such\s+robbery),\s*"
        r"(?P<penalty>shall\s+be\s+punished\s+with\s+[^.;]+)\."
    )
    trigger = _robbery_participant_trigger(graph, words["actions"])
    affected = graph.group(
        "any",
        graph.mention(graph.atom(words["actor"]), words["actor"], target=trigger),
        graph.mention(graph.atom(words["other"]), words["other"], target=trigger),
    )
    condition = graph.group("all", trigger, affected)
    sentence = words["penalty"]
    pair = re.fullmatch(
        r"(?P<prison>shall\s+be\s+punished\s+with\s+imprisonment[^.;]+?)\s+and\s+"
        r"(?P<caning>shall\s+also\s+be\s+punished\s+with\s+caning[^.;]*)",
        sentence.text,
        re.I,
    )
    if pair:
        parts = _Capture(sentence, pair)
        if (
            match_imprisonment_range(parts["prison"].text) is None
            or match_additional_sanction(parts["caning"].text) is None
        ):
            raise _Unmatched
        penalty = graph.sanction_group(
            "all_of",
            sentence,
            graph.effect("require", parts["prison"]),
            graph.effect("require", parts["caning"]),
        )
        return [graph.rule(condition, penalty, cue=words["if"], wording=passage)]
    extra = sentence.match(
        r"(?P<caning>shall\s+be\s+punished\s+with\s+caning\s+with\s+not\s+less\s+than\s+[1-9]\d*\s+strokes),\s*"
        rf"(?P<addition>in\s+addition\s+to\s+(?P<basis>any\s+other\s+punishment\s+to\s+which\s+{_COMPARATIVE_PRONOUN}\s+"
        r"may\s+be\s+liable\s+under\s+any\s+other\s+section\s+of\s+this\s+(?:Act|Code)))"
    )
    rule = graph.rule(
        condition, graph.effect("require", extra["caning"]), cue=words["if"]
    )
    addition = graph.mention(graph.effect("state", extra["addition"]), extra["basis"])
    return [rule, graph.mention(addition, extra["addition"], target=rule)]


_GANG_ROBBERY = r"gang[-‐‑]robbery"


def _gang_membership_or_assembly(graph: _Graph, trigger: _Passage) -> Test:
    if re.match(r"shall\s+be\s+one\s+of\b", trigger.text, re.I):
        words = trigger.match(
            r"(?P<assembly>shall\s+be\s+one\s+of\s+[1-9]\d*\s+or\s+more\s+persons\s+assembled)\s+"
            rf"(?P<purpose>for\s+the\s+purpose\s+of\s+committing\s+(?P<offence>{_GANG_ROBBERY}))"
        )
        return graph.group(
            "all",
            graph.atom(words["assembly"]),
            graph.mention(graph.atom(words["purpose"]), words["offence"]),
        )
    words = trigger.match(
        r"(?P<member>shall\s+belong\s+to\s+(?:a|any)\s+gang\s+of\s+persons)\s+"
        r"(?P<association>associated\s+for\s+the\s+purpose\s+of\s+habitually\s+committing)\s+"
        rf"(?:(?P<gang>{_GANG_ROBBERY})|(?P<theft>theft)\s+or\s+(?P<robbery>robbery),\s*and\s+"
        r"(?P<not>not\s+being)\s+(?P<exclusion>gang[-‐‑]robbers))"
    )
    membership = graph.atom(words["member"])

    def purpose(key: str) -> Test:
        return graph.mention(graph.atom(words["association"], words[key]), words[key])

    if words.match["gang"]:
        return graph.group("all", membership, purpose("gang"))
    exclusion = graph.mention(graph.atom(words["exclusion"]), words["exclusion"])
    return graph.group(
        "all",
        membership,
        graph.group("any", purpose("theft"), purpose("robbery")),
        graph.negate(words["not"], exclusion),
    )


def _gang_conduct_sentences(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<conduct>shall\s+(?:belong|be)\s+[^.;]+?),\s*"
        r"(?P<combined>(?P<prison>shall\s+be\s+punished\s+with\s+imprisonment[^.;]+?)"
        r"(?:,?\s+and\s+(?P<additional>shall\s+also\s+be\s+liable\s+to\s+caning))?)\."
    )
    if match_life_or_term(
        words["prison"].text
    ) is None and not is_complete_penalty_effect(words["prison"].text):
        raise _Unmatched
    trigger = _gang_membership_or_assembly(graph, words["conduct"])
    prison = graph.effect("require", words["prison"])
    penalty = (
        graph.sanction_group(
            "all_of",
            words["combined"],
            prison,
            graph.effect("state", words["additional"]),
        )
        if words.match["additional"]
        else prison
    )
    return [graph.rule(trigger, penalty, wording=passage)]


def _false_evidence_by_statement(graph: _Graph, passage: _Passage) -> list[Test]:
    sentence, explanations = _numbered_explanations(passage)
    words = sentence.match(
        r"Whoever,\s*(?P<bound>being\s+legally\s+bound)\s+(?P<oath>by\s+an\s+oath),?\s*or\s+"
        r"(?P<law>by\s+any\s+express\s+provision\s+of\s+law)\s+(?P<truth>to\s+state\s+the\s+truth),\s*or\s+"
        r"(?P<declaration>being\s+bound\s+by\s+law\s+to\s+make\s+a\s+declaration\s+upon\s+any\s+subject),\s*"
        rf"(?P<makes>makes)\s+{_FALSE_STATEMENT},\s*(?P<effect>is\s+said\s+to\s+give\s+false\s+evidence)\."
    )
    classification = graph.rule(
        graph.group(
            "all",
            graph.group(
                "any",
                graph.atom(words["bound"], words["oath"], words["truth"]),
                graph.mention(
                    graph.atom(words["bound"], words["law"], words["truth"]),
                    words["law"],
                ),
                graph.mention(graph.atom(words["declaration"]), words["declaration"]),
            ),
            graph.atom(words["makes"], words["statement"]),
            _false_statement_fault(graph, words),
        ),
        graph.effect("state", words["effect"]),
        wording=sentence,
    )
    rules = [classification]
    for explanation in explanations:
        body = explanation.slice(0).match(
            r"Explanation\s+[1-9]\d*\.[—–]\s*"
            r"(?P<effect>A\s+statement\s+is\s+within\s+the\s+meaning\s+of\s+(?P<scope>this\s+section)"
            r"\s+whether\s+it\s+is\s+made\s+verbally\s+or\s+otherwise"
            r"|A\s+false\s+statement\s+as\s+to\s+the\s+belief\s+of\s+the\s+person\s+attesting\s+is\s+"
            r"within\s+the\s+meaning\s+of\s+(?P<belief_scope>this\s+section),\s*and\s+a\s+person\s+may\s+be\s+guilty\s+"
            r"of\s+giving\s+false\s+evidence\s+by\s+stating\s+that\s+he\s+believes\s+a\s+thing\s+which\s+he\s+does\s+not\s+"
            r"believe,\s*as\s+well\s+as\s+by\s+stating\s+that\s+he\s+knows\s+a\s+thing\s+which\s+he\s+does\s+not\s+know)\."
        )
        scope = "scope" if body.match["scope"] else "belief_scope"
        rules.append(
            graph.mention(
                graph.effect("state", body["effect"]),
                body[scope],
                target=classification,
            )
        )
    return rules


def _false_evidence_by_fabrication(graph: _Graph, passage: _Passage) -> list[Test]:
    words = passage.match(
        r"Whoever\s+(?P<circumstance>causes\s+any\s+circumstance\s+to\s+exist),\s*or\s+"
        r"(?P<entry>makes\s+any\s+false\s+entry\s+in\s+any\s+book\s+or\s+record\s+or\s+electronic\s+record),\s*or\s+"
        r"(?P<document>makes\s+any\s+document\s+or\s+electronic\s+record\s+containing\s+a\s+false\s+statement),\s*"
        r"(?P<intent>intending)\s+(?P<evidence>that\s+such\s+circumstance,\s*false\s+entry,?\s+or\s+false\s+statement\s+"
        r"may\s+appear\s+in\s+evidence)\s+(?P<court>in\s+a\s+judicial\s+proceeding),\s*or\s+"
        r"(?P<public>in\s+a\s+proceeding\s+taken\s+by\s+law\s+before\s+a\s+public\s+(?:servant|officer)\s+as\s+such),\s*or\s+"
        r"(?P<arbitrator>before\s+an\s+arbitrator),\s*and\s+"
        r"(?P<opinion>that\s+such\s+circumstance,\s*false\s+entry,?\s+or\s+false\s+statement,\s*so\s+appearing\s+in\s+evidence,\s*"
        r"may\s+cause\s+any\s+person,\s*who\s+in\s+such\s+proceeding\s+is\s+to\s+form\s+an\s+opinion\s+upon\s+the\s+evidence,\s*"
        r"to\s+entertain\s+an\s+erroneous\s+opinion\s+touching\s+any\s+point\s+material\s+to\s+the\s+result\s+of\s+such\s+proceeding),\s*"
        r'(?P<effect>is\s+said\s+(?:[“"])?to\s+fabricate\s+false\s+evidence(?:[”"])?)\.'
    )
    return [
        graph.rule(
            graph.group(
                "all",
                graph.group(
                    "any",
                    *(
                        graph.atom(words[route])
                        for route in ("circumstance", "entry", "document")
                    ),
                ),
                graph.group(
                    "any",
                    *(
                        graph.atom(words["intent"], words["evidence"], words[venue])
                        for venue in ("court", "public", "arbitrator")
                    ),
                ),
                graph.atom(words["intent"], words["opinion"]),
            ),
            graph.effect("state", words["effect"]),
            wording=passage,
        )
    ]


def _resulting_execution_penalty(graph: _Graph, passage: _Passage) -> list[Test]:
    wording = passage.match(
        r"(?P<prior>Whoever\s+gives\s+or\s+fabricates\s+false\s+evidence,\s*[^;\r\n]+);\s*and\s+"
        r"(?P<result>if\s+an\s+innocent\s+person\s+is\s+convicted\s+and\s+executed\s+in\s+consequence\s+of\s+such\s+false\s+evidence),\s*"
        r"(?P<actor>the\s+person\s+who\s+gives\s+such\s+false\s+evidence)\s+"
        r"(?P<sentence>shall\s+be\s+punished\s+either\s+with\s+death\s+or\s+(?P<prior_sentence>the\s+punishment\s+hereinbefore\s+described))\."
    )
    parts = _life_sentence_with_fine(wording["prior"])
    trigger = graph.atom(parts["trigger"])
    rules = _conditional_fine_rules(graph, parts, trigger)
    actor = graph.mention(
        graph.atom(wording["actor"]), wording["actor"], target=trigger
    )
    sentence = graph.effect("require", wording["sentence"])
    for rule in rules:
        graph.mention(sentence, wording["prior_sentence"], target=rule)
    return [
        *rules,
        graph.rule(graph.group("all", graph.atom(wording["result"]), actor), sentence),
    ]


def _excluded_sanction_choices(graph: _Graph, passage: _Passage) -> list[Test]:
    citation = r"[1-9]\d{0,3}[A-Z]{0,2}"
    parts = passage.match(
        r"Whoever,\s*(?P<exception>except\s+(?P<lead>in\s+the\s+case\s+provided\s+for\s+by\s+section)\s+"
        rf"(?P<cites>{citation}(?:(?:,\s*{citation}){{0,8}}\s+or\s+{citation})?)),\s*"
        r"(?P<conduct>voluntarily\s+causes\s+grievous\s+hurt)(?:\s+(?P<means>by\s+means\s+of\s+[^;.!?\r\n]+?))?,\s*"
        r"(?P<prison>shall\s+be\s+punished\s+with\s+imprisonment[^;.!?\r\n]+?),\s*and\s+"
        r"(?P<choice>shall\s+also\s+be\s+liable\s+to\s+[^;.!?\r\n]+)\."
    )
    choice = ADDITIONAL_SANCTION_CHOICE.fullmatch(parts["choice"].text)
    if choice is None:
        raise _Unmatched
    prison = parts["prison"].text
    if choice["condition"]:
        if match_life_or_term(prison) is None:
            raise _Unmatched
    elif not is_complete_penalty_effect(prison):
        raise _Unmatched
    citations = parts["cites"]
    exclusions = [
        citations.slice(*match.span())
        for match in re.finditer(citation, citations.text, re.I)
    ]
    if len({part.text.casefold() for part in exclusions}) != len(exclusions):
        raise _Unmatched

    def qualified(effect: Test) -> Test:
        conduct = graph.atom(parts["conduct"])
        if parts.match["means"]:
            conduct = graph.group("all", conduct, graph.atom(parts["means"]))
        rule = graph.rule(conduct, effect)
        outside_cases = [
            graph.mention(graph.atom(parts["lead"], target), target)
            for target in exclusions
        ]
        return graph.exception(
            rule,
            parts["exception"],
            graph.group("any", *outside_cases)
            if len(outside_cases) > 1
            else outside_cases[0],
        )

    return [
        qualified(graph.effect("require", parts["prison"])),
        qualified(graph.effect("state", parts["choice"])),
    ]


_STANDALONE_RULES: tuple[Callable[[_Graph, _Passage], list[Test]], ...] = (
    _dishonesty_routes,
    _taking_by_movement,
    _declaration_of_no_offence,
    _reason_limited_no_offence,
    _court_order_protection,
    _good_faith_harm_prevention,
    _good_faith_communication,
    _consent_to_harm_or_risk,
    _good_faith_benefit_with_consent,
    _independently_prohibited_act,
    _invalid_consent,
    _benefit_proviso,
    _defence_of_body_and_property,
    _defence_against_act_without_offence,
    _defence_risk_to_innocent_person,
    _defence_limited_to_nonfatal_harm,
    _enumerated_bodily_defence,
    _named_offence_sentence,
    _comparative_punishment,
    _residual_abetment_penalty,
    _counterfactual_abetment_penalty,
    _war_offence_sentence,
    _presumption_of_fire_risk_contribution,
    _hazardous_travel_sentence,
    _dangerous_disease_risk_sentence,
    _adulterated_article_sentence,
    _sale_of_noxious_article_sentence,
    _knowing_dealing_with_adulterated_preparation,
    _misidentified_medical_article_sentence,
    _voluntary_environmental_harm_sentence,
    _quarantine_disobedience_sentence,
    _false_danger_report,
    _public_nuisance_finding,
    _residual_public_nuisance_penalty,
    _repeated_public_nuisance_penalty,
    _unsafe_paid_passage_sentence,
    _public_way_harm_sentence,
    _instrument_for_counterfeiting,
    _coin_weight_or_composition,
    _altering_currency_description,
    _passing_altered_currency,
    _possessing_altered_currency,
    _sale_of_counterfeit_stamp,
    _possession_of_counterfeit_article,
    _dealing_in_counterfeit_currency,
    _reuse_of_revenue_stamp,
    _erasure_of_revenue_stamp_mark,
    _distribution_to_underage_recipient,
    _hurt_for_extortion_or_compulsion,
    _confinement_for_extortion_or_compulsion,
    _hurt_following_administered_substance,
    _hurt_related_to_public_duty,
    _hurt_on_provocation,
    _endangerment_with_likely_death,
    _grievous_hurt_categories,
    _intended_or_known_hurt,
    _voluntarily_caused_grievous_hurt,
    _unintended_grievous_hurt_sentence,
    _force_classification,
    _criminal_force_classification,
    _assault_classification,
    _assault_connected_to_public_duty,
    _assault_during_other_offence,
    _assault_with_provocation_scope,
    _kidnap_from_territory,
    _kidnap_from_guardianship,
    _ordinary_kidnap_sentence,
    _kidnapping_for_murder,
    _kidnapping_for_confinement_or_coercion,
    _confinement_of_kidnapped_person,
    _dealing_with_person_as_slave,
    _habitual_dealing_with_slaves,
    _transfer_for_exploitative_purpose,
    _unlawful_compulsion_sentence,
    _confinement_after_liberation_writ,
    _concealed_wrongful_confinement,
    _wrongful_restraint_finding,
    _attempted_culpable_homicide,
    _abduction_sentencing,
    _armed_assembly_or_rioting,
    _hurt_by_dangerous_means,
    _joint_offence_death_or_life,
    _homicide_sentencing,
    _causing_death_with_fault,
    _death_by_rash_or_negligent_act,
    _endangerment_or_injury_sentence_tiers,
    _offence_with_intent_and_listed_acts,
    _punishment_for_act_and_other_cases,
    _public_or_group_abetment_penalty,
    _abetment_of_an_offence,
    _abetment_of_a_different_result,
    _abetment_of_additional_offence,
    _abetment_with_presence,
    _punishment_for_cited_abetment,
    _territorial_abetment,
    _residual_custody_conduct,
    _intentional_custody_conduct,
    _negligent_escape_from_custody,
    _knowing_disobedience_by_public_servant,
    _incorrect_record_by_public_servant,
    _unlawful_judicial_determination,
    _self_or_residual_resistance,
    _resistance_with_penalty_tiers,
    _concealment_to_facilitate_design,
    _conditional_custody_and_common_fine,
    _conditional_fractions_and_fine,
    _conditional_sentencing_with_intervening_tier,
    _military_assault_or_desertion_penalty,
    _resulting_mutiny_penalty,
    _harbouring_deserter_penalty,
    _harbouring_with_alternative_purposes,
    _screening_an_offender,
    _consideration_for_screening,
    _concealment_despite_ignorance,
    _omitted_offence_report,
    _false_offence_report,
    _trial_for_foreign_offence,
    _domestic_punishment_under_code,
    _preservation_of_other_laws,
    _possession_on_anothers_account,
    _counterfeit_and_deception_presumption,
    _illegality_and_bound_to_act,
    _deemed_local_act,
    _definitions_with_shared_scope,
    _codewide_exceptions,
    _court_acting_judicially,
    _judicial_status_definition,
    _fraudulent_act_definition,
    _uncertain_offence_sentencing,
    _discipline_law_corresponding_offence,
    _pronoun_usage,
    _calendar_unit_usage,
    _voluntary_causation,
    _negative_good_faith_classification,
    _contextual_extension_of_words,
    _statutory_title,
    _act_wide_explanations,
    _reciprocal_number_usage,
    _two_kinds,
    _available_punishments,
    _individual_liability_in_joint_act,
    _combined_act_and_omission,
    _cooperation_in_several_acts,
    _different_offences_from_one_act,
    _definitions_in_other_laws,
    _common_object_offence_liability,
    _assembly_recruiter_liability,
    _harbouring_assembly_recruits,
    _assembly_after_dispersal_command,
    _interference_with_dispersing_officer,
    _assembly_engagement_penalty_tiers,
    _failure_by_riot_beneficiary_or_agent,
    _land_interest_and_assembly_omissions,
    _gratification_for_inducing_officer,
    _gratification_by_public_officer,
    _officer_receives_valuable_thing,
    _abetment_by_affected_officer,
    _official_duty_and_penalty,
    _assumed_public_office_conduct,
    _apparent_official_class_conduct,
    _chapter_applies_to_similar_acts,
    _assembly_membership,
    _public_disturbance_classification,
    _classification_with_express_converse,
    _linked_confinement_classification,
    _assembly_by_listed_common_object,
    _assembly_force_classification,
    _misappropriation_of_deceased_property,
    _basic_breach_of_trust,
    _trust_for_transport_or_storage,
    _habitual_handling,
    _cheating_by_deceptive_inducement,
    _cheating_by_personation,
    _cheating_against_protected_interest,
    _intent_to_forge_record,
    _forgery_for_a_stated_purpose,
    _forgery_of_public_or_authorising_records,
    _forgery_of_dispositive_records,
    _forgery_impression_instrument,
    _counterfeit_authentication_mark,
    _forged_record_possession_tiers,
    _equipment_designed_for_false_instruments,
    _equipment_with_deceptive_intended_use,
    _interference_with_dispositive_document,
    _false_entries_and_employer_records,
    _paired_forgery_classifications,
    _trespass_through_entry_or_remaining,
    _trespass_in_qualifying_premises,
    _inclusive_specified_term,
    _classified_injury,
    _classified_movement,
    _refusal_on_required_act,
    _refusal_to_answer,
    _omitted_submission,
    _authority_sale_or_taking_penalties,
    _bid_at_authorised_sale,
    _absconding_penalty_tiers,
    _life_or_capped_sentence,
    _shared_outcome_fault_with_additional_sanction,
    _offence_with_preparation,
    _offence_by_listed_methods,
    _false_statement_under_oath,
    _false_report_to_influence_authority,
    _intentional_inducement_by_threat,
    _provocation_with_intended_consequence,
    _threat_to_alarm_or_compel,
    _aggravated_threat_sentence,
    _anonymous_offence_additional_sentence,
    _publication_with_intent_or_likelihood,
    _course_of_justice_obstruction,
    _preventing_court_taking,
    _fraudulent_court_order,
    _property_and_creditor_dishonesty,
    _theft_in_place_or_employment,
    _opening_closed_receptacle,
    _repeated_offence_caning,
    _housebreaking_with_preparations,
    _housebreaking_with_harm,
    _joint_housebreaking_with_harm,
    _false_charge_sentence_tiers,
    _property_recovery_gratification,
    _evidentiary_record_interference,
    _personation_in_proceedings,
    _war_against_allied_power,
    _forfeiture_with_prison_and_fine,
    _ship_offences_with_local_counselling,
    _extortion_finding,
    _extortion_fear_sentences,
    _conjoint_robbery_classification,
    _joint_robbery_sentences,
    _gang_conduct_sentences,
    _false_evidence_by_statement,
    _false_evidence_by_fabrication,
    _judicial_evidence_penalties,
    _resulting_execution_penalty,
    _excluded_sanction_choices,
    _offence_sentence_for_named_trigger,
    _compulsion_exception,
    _mischief_definition,
    _explained_misappropriation,
)


def propose_structured(
    selection: Selection,
    *,
    text: str | None = None,
    bounded_sections: bool = False,
) -> ExtractionProposal | None:
    raw = selection.source.text if text is None else text
    passage = _provision_body(raw)
    if ORDINAL_EXCEPTION.search(passage.text):
        graph = _Graph(selection)
        try:
            roots = _defamation_with_named_exceptions(graph, passage)
        except _Unmatched:
            pass
        else:
            if proposal := _grounded_structured(selection, graph, roots):
                return proposal
    if NUMBERED_EXCEPTION.search(passage.text):
        graph = _Graph(selection)
        heading = _HEADING.match(raw.lstrip().removeprefix("\ufeff"))
        try:
            roots = _classification_with_numbered_exceptions(
                graph, passage, heading["section"] if heading else None
            )
        except _Unmatched:
            pass
        else:
            if proposal := _grounded_structured(selection, graph, roots):
                return proposal
    sections = _subsections(passage)
    # Illustration masking keeps offsets by leaving blank lines in the rule text.
    if bounded_sections and (
        not sections or not all(_bounded_rule_block(part) for part in sections.values())
    ):
        return None
    graph = _Graph(selection)
    candidates = (
        (
            partial(recognise, graph, sections)
            for recognise in (_LONG_RULES if bounded_sections else _RULES)
        )
        if sections
        else (partial(recognise, graph, passage) for recognise in _STANDALONE_RULES)
    )
    for recognise in candidates:
        graph.draft = Draft()
        try:
            roots = recognise()
        except _Unmatched:
            continue
        if proposal := _grounded_structured(selection, graph, roots):
            return proposal
    return None


_SCHEDULE_START = re.compile(
    r"^The[^\S\r\n]+Schedule[^\S\r\n]*\r?\n"
    r"(?=Section[^\S\r\n]+4B\(2\)[^\S\r\n]+and[^\S\r\n]+\(3\)[^\S\r\n]*\r?$)",
    re.IGNORECASE | re.MULTILINE,
)
_SECTION_4B = re.compile(r"^4B\.[^\S\r\n]*[—–]?[^\S\r\n]*\(1\)", re.MULTILINE)


def propose_specified_offences(selection: Selection) -> ExtractionProposal | None:
    text = selection.source.text
    # A section and a schedule can be pasted together in either order.
    # Linking requires the explicit section identifier and the matching citation.
    if not (schedule_start := _SCHEDULE_START.search(text.removeprefix("\ufeff"))):
        return None
    passage = _Passage(int(text.startswith("\ufeff")), text.removeprefix("\ufeff"))
    section_start = _SECTION_4B.search(passage.text)
    if not section_start:
        if passage.text[: schedule_start.start()].strip():
            return None
        section = None
        schedule = passage.slice(schedule_start.start())
    elif section_start.start() < schedule_start.start():
        if passage.text[: section_start.start()].strip():
            return None
        section = passage.slice(section_start.start(), schedule_start.start())
        schedule = passage.slice(schedule_start.start())
    else:
        if passage.text[: schedule_start.start()].strip():
            return None
        section = passage.slice(section_start.start())
        schedule = passage.slice(schedule_start.start(), section_start.start())
    if section is not None and len(section.text) > MAX_RULE_CHARACTERS:
        return None
    graph = _Graph(selection)
    graph.slices.extend(schedule_number_segments(selection))
    try:
        heading, header, entries = _specified_schedule(graph, schedule)
        rules = []
        if section is not None:
            body = section.slice(_provision_body(section.text).start)
            sections = _subsections(body)
            rules = _scheduled_offence(graph, sections, (heading, header["heading"]))
            graph.mention(
                heading,
                header["definitions"],
                target=rules[2],
                target_excerpt=sections["2"],
            )
            # The second citation is exact even when the same label occurs in the section.
            graph.mention(
                heading,
                header["amendment"],
                target=rules[3],
                target_excerpt=sections["3"],
            )
        else:
            graph.mention(heading, header["definitions"])
            graph.mention(heading, header["amendment"])
            rules = [
                graph.ambiguity(
                    header["effect"],
                    "The deeming conditions are outside the selection in section 4B.",
                )
            ]
        return _grounded_structured(selection, graph, [*rules, heading, *entries])
    except _Unmatched:
        return None


def _specified_schedule(
    graph: _Graph, passage: _Passage
) -> tuple[Test, _Capture, list[Test]]:
    rows = schedule_entries(passage.text)
    if not rows:
        raise _Unmatched
    raw = passage.text.encode()
    header_end = len(raw[: rows[0].start].decode())
    header = passage.slice(0, header_end).match(
        r"(?P<heading>The[^\S\r\n]+Schedule)[^\S\r\n]*\r?\n"
        r"(?P<definitions>Section[^\S\r\n]+4B\(2\))[^\S\r\n]+and[^\S\r\n]+(?P<amendment>\(3\))[^\S\r\n]*\r?\n"
        r"(?P<effect>Specified\s+offences\s+deemed\s+to\s+be\s+committed\s+in\s+Singapore)"
    )
    heading = graph.effect("state", header["heading"])
    entries = []
    offset = last_end = 0
    for row in rows:
        # Convert row byte ranges into the same character coordinates as the other passages.
        offset += len(raw[last_end : row.start].decode())
        number_end = offset + len(raw[row.start : row.number_end].decode())
        end = offset + len(raw[row.start : row.end].decode())
        body_start = number_end + len(raw[row.number_end : row.body_start].decode())
        number = passage.slice(offset, number_end)
        body = passage.slice(body_start, end)
        entry = _schedule_entry(graph, number, body)
        graph.mention(heading, number, target=entry, target_excerpt=body)
        entries.append(entry)
        offset, last_end = end, row.end
    return heading, header, entries


def _schedule_entry(graph: _Graph, number: _Passage, body: _Passage) -> Test:
    residual = re.fullmatch(
        r"(?P<scope>All\s+other\s+offences\s+in\s+this\s+Code\s+or\s+any\s+other\s+written\s+law\s+with\s+fault\s+elements\s+of\s+fraud,\s*dishonesty\s+or\s+deception)"
        r"\s+(?P<cue>but\s+excluding)\s+(?P<offence>any\s+offence\s+under)\s+"
        r"(?P<first>the\s+[^,.;\r\n]+?\s+Act\s+\d{4})\s+and\s+(?P<second>the\s+[^,.;\r\n]+?\s+Act\s+\d{4})\.",
        body.text,
        re.I,
    )
    if residual:
        parts = _Capture(body, residual)
        return graph.exception(
            graph.effect("state", number, parts["scope"]),
            parts["cue"],
            graph.group(
                "any",
                *(
                    graph.mention(graph.atom(parts["offence"], parts[key]), parts[key])
                    for key in ("first", "second")
                ),
            ),
        )
    entry = graph.effect("state", number, body)
    if citation := re.search(
        r"\bunder\s+(sections?\s+\d+[A-Z]*(?:\s+(?:and|to)\s+\d+[A-Z]*)*)\.$",
        body.text,
        re.I,
    ):
        graph.mention(entry, body.slice(*citation.span(1)))
    return entry


def _grounded_structured(
    selection: Selection, graph: _Graph, roots: list[Test]
) -> ExtractionProposal | None:
    proposal = graph.draft.proposal(selection, *(root[0] for root in roots))
    try:
        ground_proposal(selection, proposal)
    except CompilerError as error:
        if all(
            d.code
            in {"UNACCOUNTED_QUALIFIER", "WITHHELD_QUALIFIER_SCOPE", "RESOURCE_LIMIT"}
            for d in error.diagnostics
        ):
            return None
        raise
    return proposal
