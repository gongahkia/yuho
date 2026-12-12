"""Structural markers that survive when a statutory selection is pasted on one line."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise

from .citations import SECTION_CITATION, SUBSECTION_CITATION, SUBSECTION_ID

SECTION_HEADING = re.compile(r"(\d+[A-Z]*)\.[^\S\r\n]*(?:[—–][^\S\r\n]*)?")
NUMBERED_SUBSECTION = re.compile(r"^\((\d+[A-Z]?)\)[^\S\r\n]+", re.MULTILINE)
NUMBERED_EXCEPTION = re.compile(
    r"^[^\S\r\n]*(?P<label>Exception[^\S\r\n]+(?P<number>[1-9][0-9]?)\.)"
    r"[—–][^\S\r\n]*",
    re.IGNORECASE | re.MULTILINE,
)
_EXCEPTION_CAPTIONS = {
    "first": "imputation of any truth which the public good requires to be made or published",
    "second": "public conduct of public servants",
    "third": "conduct of any person touching any public question",
    "fourth": "publication of reports of proceedings of courts of justice, etc.",
    "fifth": "merits of case decided in a court of justice; or conduct of witnesses and others concerned therein",
    "sixth": "merits of a public performance",
    "seventh": "censure passed in good faith by a person having lawful authority over another",
    "eighth": "accusation preferred in good faith to a duly authorised person",
    "ninth": "imputation made in good faith by a person for the protection of his interests",
    "tenth": "caution intended for the good of the person to whom it is conveyed or for the public good",
}
ORDINAL_EXCEPTION_NAMES = tuple(_EXCEPTION_CAPTIONS)
ORDINAL_EXCEPTION = re.compile(
    rf"^[^\S\r\n]*(?P<label>(?P<ordinal>{'|'.join(ORDINAL_EXCEPTION_NAMES)})[^\S\r\n]+Exception\.)[—–][^\S\r\n]*",
    re.IGNORECASE | re.MULTILINE,
)
ILLUSTRATION_HEADING = re.compile(r"Illustrations?\s*(?:\.[—–]?|[:—–])?", re.IGNORECASE)
_ILLUSTRATION_BOUNDARY = re.compile(
    r"^(?:\(\d+[A-Z]?\)|Provided that\b"
    r"|(?:(?:\w+\s+)?Exceptions?|Explanations?)(?:\s+\d+)?\s*[:.—])",
    re.IGNORECASE,
)
MAX_RULE_CHARACTERS = 2048
MAX_SCOPE_BLOCKS = 26
_INLINE_SUBSECTION = re.compile(r"(?:\A|(?<=\.)\s+)\((\d+[A-Z]?)\)\s+")
# The empty group has the same position as the physical marker's indentation.
_INLINE_PARAGRAPH = re.compile(r"(?<!\S)()\(([a-z])\)[^\S\r\n]+")
_SIBLING_DELIMITER = re.compile(r";(?:\s+(?:and|or))?\s*$", re.IGNORECASE)
_UNFINISHED_PARAGRAPH = re.compile(
    r";[^\S\r\n]*and(?=\s)(?:[^\S\r\n]*\r?\n)?[^\S\r\n]*(?P<marker>\((?P<label>[b-z])\))"
    r"[^\S\r\n]+(?:if|when|where)[^\S\r\n]+(?P<condition>[\w’'‑-]+(?:[^\S\r\n]+[\w’'‑-]+)*)"
    r",?\s*\Z",
    re.I,
)
_WIDER_SCOPE = re.compile(
    r"\b(?:both|either|each|all|preceding|previous|former|latter|foregoing|above|"
    r"paragraphs?|duties|obligations?|requirements?|subsections?|sections?|provisions?|"
    r"rule|list|conditions?|appl(?:y|ies)|proviso|"
    r"unless|except|provided|otherwise|and|or|must|may|shall)\b",
    re.I,
)
_LINE_BREAK = re.compile(r"[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]")
_SUBSECTION_LABEL = re.compile(r"([1-9][0-9]{0,3})([A-Z]?)")
DELETED_SUBSECTION = re.compile(
    r"\[Deleted by Act [1-9]\d* of \d{4}(?: wef \d{2}/\d{2}/\d{4})?\]", re.IGNORECASE
)
TRAILING_NUMERIC_FRAGMENT = re.compile(r"(?<=\.)\r?\n[ \t]*\[[0-9]{1,4}\Z")
_SUBSECTION_HEADING = re.compile(
    r"(?:Other offences by convicts|When (?:theft|extortion) is robbery)"
)


def optional_provision_caption(caption: str) -> str:
    """Match a known caption on its own line before the numbered provision."""
    words = r"\s+".join(map(re.escape, caption.split()))
    return rf"(?:{words}[^\S\r\n]*\r?\n[^\S\r\n]*)?"


_SCHEDULE_HEADING = re.compile(
    r"(?:the|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s+schedule",
    re.IGNORECASE,
)
_SCHEDULE_ROW = re.compile(r"(?P<number>[1-9]\d{0,3}\.)[^\S\r\n]+(?P<body>\S.*)")
_CONSENT_GENERAL_START = re.compile(
    r"^[^\S\r\n]*"
    + optional_provision_caption(
        "Consent given under fear or misconception, by person of unsound mind, etc., and by child"
    )
    + SECTION_HEADING.pattern
    + r"A\s+consent\s+is\s+not\s+such\s+a\s+consent\b",
    re.I | re.M,
)
_CONSENT_FOCUSED_START = re.compile(
    r"^[^\S\r\n]*"
    + optional_provision_caption("Consent given under misconception in sexual offences")
    + SECTION_HEADING.pattern
    + r"\(1\)[^\S\r\n]+Despite\s+section\s+(?P<cited>\d+[A-Z]*)\(a\)\(ii\),",
    re.I | re.M,
)
_NUMBERED_LINE = re.compile(r"^[^\S\r\n]*" + SECTION_HEADING.pattern, re.M)
_SENTENCING_LIMIT_START = re.compile(
    r"\(1\)\s+Where\s+anything\s+which\s+is\s+an\s+offence\s+is\s+made\s+up\s+of\s+parts\b",
    re.I,
)
_DISPERSAL_OFFENCE_START = re.compile(
    r"Whoever\s+knowingly\s+joins\s+or\s+continues\s+in\s+any\s+assembly\b", re.I
)
_UNLAWFUL_DISPERSAL_START = re.compile(
    r"Whoever\s+joins\s+or\s+continues\s+in\s+an\s+unlawful\s+assembly\b", re.I
)
_REFERRED_DISPERSAL_PENALTY = re.compile(
    r"the\s+offender\s+will\s+be\s+punishable\s+under\s+section\s+(\d+[A-Z]*)\.",
    re.I,
)
_ASSEMBLY_DEFINITION_START = re.compile(
    r'An\s+assembly\s+of\s+\d+\s+or\s+more\s+persons\s+is\s+designated\s+an\s+[“"]unlawful\s+assembly[”"]',
    re.I,
)
_REFERRED_ASSEMBLY_DEFINITION = re.compile(
    r"unlawful\s+assembly\s+within\s+the\s+meaning\s+of\s+section\s+(\d+[A-Z]*),",
    re.I,
)
SENTENCING_CAP_EFFECT = (
    r"the\s+person\s+who\s+committed\s+the\s+offence\s+(?:must|shall)\s+not\s+be\s+punished\s+with\s+"
    r"a\s+more\s+severe\s+punishment\s+than\s+the\s+court\s+which\s+tries\s+(?:the\s+person|him|her|them)\s+"
    r"could\s+award\s+for\s+any\s+one\s+of\s+such\s+offences"
)


@dataclass(frozen=True, slots=True)
class ProvisionOpening:
    """Character offsets for the caption or number, and for the number alone."""

    start: int
    number: int


def consent_context_starts(
    text: str,
) -> tuple[ProvisionOpening, ProvisionOpening] | None:
    """Locate an expressly cited consent pair, in either source order."""
    trimmed = text.lstrip().removeprefix("\ufeff").lstrip()
    offset = len(text) - len(trimmed)
    if general := _CONSENT_GENERAL_START.match(trimmed):
        focused = _CONSENT_FOCUSED_START.search(trimmed, general.end())
    elif focused := _CONSENT_FOCUSED_START.match(trimmed):
        general = _CONSENT_GENERAL_START.search(trimmed, focused.end())
    else:
        return None
    if not general or not focused or focused["cited"].upper() != general[1].upper():
        return None
    if general[1].upper() == focused[1].upper():
        return None

    def opening(match: re.Match[str]) -> ProvisionOpening:
        leading = len(match[0]) - len(match[0].lstrip())
        return ProvisionOpening(
            offset + match.start() + leading, offset + match.start(1)
        )

    return opening(general), opening(focused)


def _numbered_sections(text: str) -> tuple[int, list[re.Match[str]]]:
    trimmed = text.lstrip().removeprefix("\ufeff").lstrip()
    headings = list(_NUMBERED_LINE.finditer(trimmed))
    if headings and headings[0].start() != 0:
        return 0, []
    return len(text) - len(trimmed), headings


def sentencing_context_starts(text: str) -> tuple[int, int] | None:
    """Find a numbered sentencing limit beside one other numbered provision."""
    if not _SENTENCING_LIMIT_START.search(text):
        return None
    offset, headings = _numbered_sections(text)
    if len(headings) != 2:
        return None
    first, second = headings
    trimmed = first.string
    limits = [
        _SENTENCING_LIMIT_START.match(trimmed, heading.end())
        for heading in (first, second)
    ]
    if bool(limits[0]) == bool(limits[1]):
        return None
    limit, offence = (first, second) if limits[0] else (second, first)
    return offset + limit.start(1), offset + offence.start(1)


@dataclass(frozen=True, slots=True)
class DispersalContext:
    offence: int
    punishment: int | None
    definition: int | None
    limit: int | None
    starts: tuple[int, ...]


def dispersal_context(text: str) -> DispersalContext | None:
    """Find the expressly cited punishment and any supplied sentencing limit."""
    if not _REFERRED_DISPERSAL_PENALTY.search(text):
        return None
    offset, headings = _numbered_sections(text)
    if not 2 <= len(headings) <= 4 or len(
        {heading[1].upper() for heading in headings}
    ) != len(headings):
        return None
    trimmed = headings[0].string
    referring = [
        (index, heading)
        for index, heading in enumerate(headings)
        if _DISPERSAL_OFFENCE_START.match(trimmed, heading.end())
    ]
    if len(referring) != 1:
        return None
    ((index, offence),) = referring
    end = headings[index + 1].start() if index + 1 < len(headings) else len(trimmed)
    cite = _REFERRED_DISPERSAL_PENALTY.search(trimmed, offence.end(), end)
    definition_cite = _REFERRED_ASSEMBLY_DEFINITION.search(trimmed, offence.end(), end)
    if cite is None or definition_cite is None:
        return None
    punishment = definition = limit = None
    for heading in headings:
        if heading is offence:
            continue
        start = offset + heading.start(1)
        if heading[1].upper() == cite[1].upper() and _UNLAWFUL_DISPERSAL_START.match(
            trimmed, heading.end()
        ):
            punishment = start
        elif heading[1].upper() == definition_cite[
            1
        ].upper() and _ASSEMBLY_DEFINITION_START.match(trimmed, heading.end()):
            definition = start
        elif limit is None and _SENTENCING_LIMIT_START.match(trimmed, heading.end()):
            limit = start
    return DispersalContext(
        offset + offence.start(1),
        punishment,
        definition,
        limit,
        tuple(offset + heading.start(1) for heading in headings),
    )


@dataclass(frozen=True, slots=True)
class ScheduleEntry:
    number: str
    start: int
    number_end: int
    body_start: int
    end: int


def schedule_entries(text: str) -> tuple[ScheduleEntry, ...]:
    """Read intact numbered schedule rows and record the number and body bytes."""
    lines = text.splitlines(keepends=True)
    first = next((line for line in lines if line.strip()), "")
    if not _SCHEDULE_HEADING.fullmatch(first.strip().removeprefix("\ufeff").strip()):
        return ()
    offset = 0
    entries: list[ScheduleEntry] = []
    for line in lines:
        if match := _SCHEDULE_ROW.fullmatch(line.rstrip()):
            number = str(len(entries) + 1)
            if (
                match["number"] != number + "."
                or len(entries) >= MAX_SCOPE_BLOCKS
                or len(match["body"]) > MAX_RULE_CHARACTERS
            ):
                return ()
            entries.append(
                ScheduleEntry(
                    number,
                    offset,
                    offset + len(match["number"].encode()),
                    offset + len(line[: match.start("body")].encode()),
                    offset + len(match[0].encode()),
                )
            )
        elif entries and line.strip():
            return ()
        offset += len(line.encode())
    return tuple(entries)


def illustration_boundary(text: str) -> bool:
    return bool(SECTION_HEADING.match(text) or _ILLUSTRATION_BOUNDARY.match(text))


def subsection_subheading(line: str, following: str) -> bool:
    """Recognize a documented subheading immediately before a numbered subsection."""
    return bool(
        _SUBSECTION_HEADING.fullmatch(line) and NUMBERED_SUBSECTION.match(following)
    )


def exception_subheading(line: str, following: str) -> bool:
    """Recognize a descriptive heading immediately before a labelled exception."""
    if ordinal := ORDINAL_EXCEPTION.match(following.lstrip()):
        return (
            " ".join(line.casefold().split())
            == _EXCEPTION_CAPTIONS[ordinal["ordinal"].casefold()]
        )
    if not line.casefold().startswith("when "):
        return False
    heading = " ".join(line[5:].casefold().split())
    if not re.fullmatch(r".+\bis not\b.+", heading):
        return False
    marker = NUMBERED_EXCEPTION.match(following)
    if marker is None or marker["number"] != "1":
        return False
    operative = " ".join(following[marker.end() :].casefold().split())
    return operative.startswith(heading + " if ") or operative.startswith(
        heading + " when "
    )


def subsection_body_end(text: str, start: int, end: int) -> int:
    """Leave the next subsection's heading outside the preceding sentence."""
    line = text[start:end].rstrip().rsplit("\n", 1)[-1]
    if end < len(text) and subsection_subheading(line, text[end:]):
        previous = start + len(text[start:end].rstrip()) - len(line)
        if text[start:previous].rstrip().endswith("."):
            return previous
    return end


def _consecutive(text: str, marks: list[re.Match[str]]) -> bool:
    if not 2 <= len(marks) <= MAX_SCOPE_BLOCKS or marks[0].start() != 0:
        return False
    if re.search(r"\.\s+\d+[A-Z]*\.(?=\s|[—–])", text) or any(
        SECTION_HEADING.match(line.lstrip()) for line in text.splitlines()
    ):
        return False
    labels: list[tuple[int, int]] = []
    for mark in marks:
        label = _SUBSECTION_LABEL.fullmatch(mark[1])
        if label is None:
            return False
        number, suffix = label.groups()
        labels.append((int(number), ord(suffix) - ord("A") + 1 if suffix else 0))
    return all(
        right in ((number, suffix + 1), (number + 1, 0))
        for (number, suffix), right in pairwise(labels)
    )


def _physical_markers(text: str) -> list[re.Match[str]]:
    marks = list(NUMBERED_SUBSECTION.finditer(text))
    # A mix of line starts and inline labels must not yield a plausible
    # but incomplete series. Compare label positions, not the whitespace.
    positions = {m.start(1) for m in marks}
    if any(m.start(1) not in positions for m in _INLINE_SUBSECTION.finditer(text)):
        return []
    return marks


def complete_subsections(text: str) -> list[re.Match[str]]:
    """Identify consecutive, complete physical subsections for bounded parsing."""
    marks = _physical_markers(text)
    if not _consecutive(text, marks):
        return []
    ends = [*(mark.start() for mark in marks[1:]), len(text)]
    for mark, end in zip(marks, ends, strict=True):
        body = text[mark.end() : subsection_body_end(text, mark.end(), end)].rstrip()
        if not body.endswith(".") and not DELETED_SUBSECTION.fullmatch(body):
            return []
    return marks


def inline_subsections(text: str) -> list[re.Match[str]]:
    """Use full stops and consecutive labels even when pasted lines wrap."""
    if not text.startswith("(") or not text.endswith("."):
        return []
    markers = list(_INLINE_SUBSECTION.finditer(text))
    if not _consecutive(text, markers):
        return []
    # Do not silently fold a paragraph lacking a full stop into a neighbour.
    # A line break inside an explicit citation supplies no new subsection.
    positions = {m.start(1) for m in markers}
    unmatched = {
        m.start()
        for m in NUMBERED_SUBSECTION.finditer(text)
        if m.start(1) not in positions
    }
    if unmatched:
        cited = {
            citation.start() + label.start()
            for pattern in (SECTION_CITATION, SUBSECTION_CITATION)
            for citation in pattern.finditer(text)
            for label in re.finditer(SUBSECTION_ID, citation[0])
        }
        if not unmatched <= cited:
            return []
    return markers


def subsection_markers(text: str) -> list[re.Match[str]]:
    """Retain physical forms like deleted subsections and labelled fragments."""
    return inline_subsections(text) or _physical_markers(text)


def unfinished_paragraph(text: str) -> re.Match[str] | None:
    """A final conjunct starts its own condition and contains no consequent."""
    tail = _UNFINISHED_PARAGRAPH.search(text)
    if tail and not _WIDER_SCOPE.search(tail["condition"]):
        return tail
    return None


def inline_paragraphs(
    text: str, *, allow_fragment: bool = False
) -> list[re.Match[str]]:
    if _LINE_BREAK.search(text) or not (allow_fragment or text.endswith(".")):
        return []
    markers = []
    for marker in _INLINE_PARAGRAPH.finditer(text):
        before = text[: marker.start()]
        if before.rstrip().endswith(("—", "–", ":")) or _SIBLING_DELIMITER.search(
            before
        ):
            markers.append(marker)
    if not 2 <= len(markers) <= 26:
        return []
    if not text[: markers[0].start()].rstrip().endswith(("—", "–", ":")):
        return []
    return (
        markers
        if [marker[2] for marker in markers]
        == [chr(ord("a") + index) for index in range(len(markers))]
        else []
    )


def inline_scope_spans(text: str) -> Iterator[tuple[int, int]]:
    left = len(text) - len(text.lstrip())
    if text[left : left + 1] == "\ufeff":
        left += 1
    right = len(text.rstrip())
    if heading := SECTION_HEADING.match(text, left):
        left = heading.end()
    body = text[left:right]
    sections = inline_subsections(body)
    limits = [*(marker.start() for marker in sections[1:]), len(body)]
    parts = (
        [
            (left + marker.end(), left + stop)
            for marker, stop in zip(sections, limits, strict=True)
        ]
        if sections
        else [(left, right)]
    )
    for start, stop in parts:
        if sections:
            yield start, stop
        body = text[start:stop].rstrip()
        paragraphs = inline_paragraphs(
            body, allow_fragment=unfinished_paragraph(body) is not None
        )
        if paragraphs:
            yield start, start + paragraphs[0].start()
            ends = [*(marker.start() for marker in paragraphs[1:]), stop - start]
            for marker, end in zip(paragraphs, ends, strict=True):
                begin, finish = start + marker.end(), start + end
                yield begin, finish
                for piece in re.finditer(r"[^,;]+", text[begin:finish]):
                    if piece[0].strip() and piece[0] != text[begin:finish]:
                        yield begin + piece.start(), begin + piece.end()
