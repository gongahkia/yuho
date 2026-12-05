"""Boundaries and written dependencies in a complete numbered excerpt."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .ast import (
    Artifact,
    EnrichedArtifact,
    Issue,
    Node,
    Qualified,
    Reference,
    SubjectTo,
    containment,
)
from .citations import SUBSECTION_CITATION, SUBSECTION_ID, citation_mentions
from .diagnostics import CompilerError, Diagnostic
from .layout import (
    SECTION_HEADING,
    complete_subsections,
    inline_subsections,
    subsection_body_end,
)
from .rule_passage import Capture, Passage
from .source import Anchor, Source

_LEADING = re.compile(
    r"(?P<cue>subject\s+to\s+(?P<citation>[^,;]+)),\s*(?P<body>.+)", re.I | re.S
)
_LOCAL_HEAD = re.compile(
    r"(?:if|when|where)\b|(?:the|an?|any|every|each)\s+[^.;!?]+?"
    r"\s+(?:must|shall|may|is|are|does|has)\b",
    re.I,
)
_RESTRICTS = re.compile(
    r"\s+(?:do(?:es)?\s+not\s+apply|appl(?:y|ies)\s+only\s+(?:if|when|to)|"
    r"(?:is|are)\s+subject\s+to|(?:has|have)\s+no\s+effect|(?:is|are)\s+modified)\b",
    re.I,
)
_OVERRIDE_OPENING = re.compile(r"(?:despite|notwithstanding)\s+", re.I)
_NAMED_RESTRICTION = re.compile(r"the\s+(?:duty|requirement|restriction)\s+in\s+", re.I)
_THIS_SECTION = re.compile(r"this\s+section\b", re.I)
_INLINE_LIST_MARKER = re.compile(r"(?<!\S)\([a-z]+\)[^\S\r\n]+")
_SCOPED_DEFINITION = re.compile(r"for\s+the\s+purposes\s+of\s+", re.I)
_DEFINES_TERM = re.compile(
    r'\s*,\s*["“](?P<term>[^"”]+)["”]\s+(?:means|includes)\b', re.I
)
_CITED_SUBJECT = re.compile(
    r"(?:the|an?)\s+[\w\s]+?\s+(?:mentioned\s+in|referred\s+to\s+in|described\s+in)\s+",
    re.I,
)
_SUBJECT_DUTIES = re.compile(r"\s*[—–:]\s*\(a\)\s+(?:must|shall)\b", re.I)
_WIDER = re.compile(
    r"\b(?:despite|notwithstanding|instead|does\s+not\s+apply|applies\s+only|"
    r"for\s+the\s+purposes\s+of\s+subsection|"
    r"(?:this|the\s+(?:preceding|previous|foregoing|earlier))\s+"
    r"(?:section|subsection|provision|requirement|rule|duty))\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class NumberedCitation:
    wording: Passage
    label: str

    @property
    def local_number(self) -> str | None:
        match = re.match(SUBSECTION_ID, self.label, re.I)
        return match[0][1:-1].upper() if match else None


@dataclass(frozen=True, slots=True)
class NumberedQualification:
    cue: Passage
    citation: NumberedCitation
    consequence: Passage


@dataclass(frozen=True, slots=True)
class NumberedPart:
    label: str
    region: Passage
    clause: Passage
    qualification: NumberedQualification | None
    references: tuple[NumberedCitation, ...]
    overrides: tuple[NumberedCitation, ...]
    wider: bool
    section_override: bool

    @property
    def locally_stated(self) -> bool:
        body = self.qualification.consequence if self.qualification else self.clause
        return not self.wider and bool(_LOCAL_HEAD.match(body.text))

    @property
    def other_references(self) -> tuple[NumberedCitation, ...]:
        if self.qualification is None:
            return self.references
        # The leading qualification limits this clause. Its own citation does
        # not change the rule in the cited subsection.
        start = self.qualification.consequence.start
        return tuple(ref for ref in self.references if ref.wording.start >= start)

    def may_restrict(self, reference: NumberedCitation, target: NumberedPart) -> bool:
        if reference in self.overrides:
            return True
        start = reference.wording.start - self.clause.start
        before = self.clause.text[:start]
        after = self.clause.text[start + len(reference.wording.text) :]
        if _CITED_SUBJECT.fullmatch(before) and _SUBJECT_DUTIES.match(after):
            return False
        if _SCOPED_DEFINITION.fullmatch(before) and (
            definition := _DEFINES_TERM.match(after)
        ):
            term = " ".join(definition["term"].casefold().split())
            target_text = " ".join(target.clause.text.casefold().split())
            return term in target_text
        return True


def _citations(
    passage: Passage, section: str, statute: str | None
) -> tuple[NumberedCitation, ...]:
    return tuple(
        NumberedCitation(passage.slice(end - len(wording), end), label)
        for end, wording, label in citation_mentions(passage.text, section, statute)
    )


def _qualification(
    clause: Passage, section: str, statute: str | None
) -> NumberedQualification | None:
    lead = _LEADING.fullmatch(clause.text)
    if not lead:
        return None
    parts = Capture(clause, lead)
    span = parts["citation"]
    cites = _citations(span, section, statute)
    if len(cites) == 1 and cites[0].wording == span:
        return NumberedQualification(parts["cue"], cites[0], parts["body"])
    if len(cites) == 2:
        number, authority = cites
        if (
            number.label == authority.label
            and number.wording.start == span.start
            and authority.wording.start + len(authority.wording.text)
            == span.start + len(span.text)
            and re.fullmatch(
                r"\s+of\s+(?:the\s+)?",
                span.text[
                    len(number.wording.text) : authority.wording.start - span.start
                ],
                re.I,
            )
        ):
            return NumberedQualification(
                parts["cue"], NumberedCitation(span, authority.label), parts["body"]
            )
    return None


def _overrides(
    clause: Passage, references: tuple[NumberedCitation, ...]
) -> tuple[NumberedCitation, ...]:
    text = clause.text
    opening = _OVERRIDE_OPENING.match(text)
    lead = opening or _NAMED_RESTRICTION.match(text)
    start = lead.end() if lead else 0
    citation = SUBSECTION_CITATION.match(text, start)
    if citation and (opening or _RESTRICTS.match(text, citation.end())):
        end = clause.start + citation.end()
        return tuple(
            reference
            for reference in references
            if reference.local_number and reference.wording.start < end
        )
    return ()


def numbered_parts(
    source: Source, *, stop: int | None = None
) -> tuple[str, tuple[NumberedPart, ...]]:
    passage = Passage(0, source.text[:stop]).slice(0)
    if passage.text.startswith("\ufeff"):
        passage = passage.slice(1)
    metadata = source.metadata
    heading = SECTION_HEADING.match(passage.text)
    if heading:
        section = heading[1].upper()
        passage = passage.slice(heading.end())
    else:
        provision = (
            re.match(r"(\d+[A-Z]*)(?=\(|$)", metadata.provision or "", re.I)
            if metadata
            else None
        )
        section = provision[1].upper() if provision else ""
    if not passage.text.startswith("("):
        return section, ()
    statute = metadata.statute if metadata else None
    marks = complete_subsections(passage.text)
    if not marks and not _INLINE_LIST_MARKER.search(passage.text):
        marks = inline_subsections(passage.text)
    if not marks:
        return section, ()
    ends = [*(m.start() for m in marks[1:]), len(passage.text)]
    parts = []
    for mark, end in zip(marks, ends, strict=True):
        stop = subsection_body_end(passage.text, mark.end(), end)
        clause = passage.slice(mark.end(), stop)
        region = passage.slice(mark.start(), stop)
        qualification = _qualification(clause, section, statute)
        refs = _citations(clause, section, statute)
        overrides = _overrides(clause, refs)
        remainder = qualification.consequence.text if qualification else clause.text
        wider = bool(not overrides and _WIDER.search(remainder))
        section_wording = _THIS_SECTION.match(clause.text)
        section_override = bool(
            section_wording and _RESTRICTS.match(clause.text, section_wording.end())
        )
        parts.append(
            NumberedPart(
                mark[1].upper(),
                region,
                clause,
                qualification,
                refs,
                overrides,
                wider,
                section_override,
            )
        )
    return section, tuple(parts)


def check_numbered_scope(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> None:
    """Verify ownership of literal leading qualifications and withheld overrides."""
    section, parts = numbered_parts(source)
    if not any(
        part.qualification
        or part.section_override
        or any(ref.local_number for ref in part.references)
        for part in parts
    ):
        return
    by_id = {node.id: node for node in artifact.nodes}
    roots = tuple(by_id[key] for key in artifact.roots)
    offsets = [0]
    for char in source.text:
        offsets.append(offsets[-1] + len(char.encode()))

    def bounds(passage: Passage) -> tuple[int, int]:
        return offsets[passage.start], offsets[passage.start + len(passage.text)]

    def contains(anchors: tuple[Anchor, ...], passage: Passage) -> bool:
        start, end = bounds(passage)
        return any(
            a.source_id == source.id and a.start <= start and end <= a.end
            for a in anchors
        )

    def overlaps(anchors: tuple[Anchor, ...], passage: Passage) -> bool:
        start, end = bounds(passage)
        return any(
            a.source_id == source.id and a.start < end and start < a.end
            for a in anchors
        )

    def reject(message: str) -> None:
        raise CompilerError(Diagnostic("EVIDENCE_SCOPE", message, source_id=source.id))

    def statements(node: Node) -> tuple[Anchor, ...]:
        return node.anchors + tuple(
            anchor
            for role, link in containment(node)
            if role in {"then", "otherwise", "qualifies", "sanction"}
            for anchor in statements(by_id[link.to])
        )

    retained = {
        part.label: tuple(
            root
            for root in roots
            if not isinstance(root, Issue) and overlaps(statements(root), part.clause)
        )
        for part in parts
    }
    withheld = {
        part.label
        for part in parts
        if any(
            isinstance(root, Issue) and contains(root.anchors, part.clause)
            for root in roots
        )
    }
    by_number = {part.label: part for part in parts}
    for part in parts:
        if contains(excluded, part.clause):
            continue

        if part.label in withheld:
            if part.section_override and any(retained.values()):
                reject(
                    f"The unresolved override in subsection ({part.label}) can reach the whole section."
                )
            if any(
                retained.get(citation.local_number or "") for citation in part.overrides
            ):
                reject(
                    f"Withhold the duty that subsection ({part.label}) may override."
                )
            if any(
                retained.get(number) and part.may_restrict(citation, by_number[number])
                for citation in part.other_references
                if (number := citation.local_number) is not None
            ):
                reject(
                    f"A withheld citation in subsection ({part.label}) may affect the cited duty."
                )
        qualification = part.qualification
        if qualification is None:
            continue
        citation = qualification.citation
        number = citation.local_number
        # A lettered destination can be projected into a shared branch. Its
        # ownership is established by the paragraph-specific extractor.
        if number is not None and citation.label.upper() != f"({number})":
            continue
        for owner in retained[part.label]:
            modifiers = (
                tuple(by_id[link.to] for link in owner.modifiers)
                if isinstance(owner, Qualified)
                else ()
            )
            references = [
                by_id[modifier.reference.to]
                for modifier in modifiers
                if isinstance(modifier, SubjectTo)
                and contains(
                    modifier.anchors + modifier.reference.anchors, qualification.cue
                )
                and contains(by_id[modifier.reference.to].anchors, citation.wording)
            ]
            if len(references) != 1 or not isinstance(references[0], Reference):
                reject(
                    f"Keep the written 'subject to' dependency on the statement in subsection ({part.label})."
                )
            reference = references[0]
            assert isinstance(reference, Reference)
            if number and reference.target is not None:
                destination = by_number.get(number)
                if destination is None or not overlaps(
                    by_id[reference.target.to].anchors, destination.region
                ):
                    reject(
                        f"The local reference in subsection ({part.label}) must cite its actual numbered target."
                    )
            if number in withheld and reference.resolution != "unresolved":
                reject(
                    f"The cited subsection ({number}) is withheld in this selection."
                )
            if (
                number
                and number not in retained
                or section
                and citation.label[:1].isdigit()
                and citation.label.upper() != section
            ) and reference.resolution == "local":
                reject(
                    f"The cited provision in subsection ({part.label}) is outside this selection."
                )
