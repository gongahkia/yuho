"""Structural markers that survive when a statutory selection is pasted on one line."""

import re
from collections.abc import Iterator

SECTION_HEADING = re.compile(r"(\d+[A-Z]*)\.[^\S\r\n]*(?:[—–][^\S\r\n]*)?")
ILLUSTRATION_HEADING = re.compile(r"Illustrations?\s*(?:\.[—–]?|[:—–])?", re.IGNORECASE)
_ILLUSTRATION_BOUNDARY = re.compile(
    r"^(?:\(\d+[A-Z]?\)|Provided that\b"
    r"|(?:(?:\w+\s+)?Exceptions?|Explanations?)(?:\s+\d+)?\s*[:.—])",
    re.IGNORECASE,
)
MAX_RULE_CHARACTERS = 2048
_INLINE_SUBSECTION = re.compile(r"(?:\A|(?<=\.)[^\S\r\n]+)\((\d+)\)[^\S\r\n]+")
# The empty group has the same position as the physical marker's indentation.
_INLINE_PARAGRAPH = re.compile(r"(?<!\S)()\(([a-z])\)[^\S\r\n]+")
_SIBLING_DELIMITER = re.compile(r";(?:\s+(?:and|or))?\s*$", re.IGNORECASE)
_LINE_BREAK = re.compile(r"[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]")


def illustration_boundary(text: str) -> bool:
    return bool(SECTION_HEADING.match(text) or _ILLUSTRATION_BOUNDARY.match(text))


def inline_subsections(text: str) -> list[re.Match[str]]:
    if _LINE_BREAK.search(text) or not text.endswith("."):
        return []
    markers = list(_INLINE_SUBSECTION.finditer(text))
    if not 2 <= len(markers) <= 26 or markers[0].start() != 0:
        return []
    numbers = [item[1] for item in markers]
    if any(len(number) > 4 for number in numbers):
        return []
    first = int(numbers[0])
    if not first or numbers != [str(first + index) for index in range(len(numbers))]:
        return []
    return markers


def inline_paragraphs(text: str) -> list[re.Match[str]]:
    if _LINE_BREAK.search(text) or not text.endswith("."):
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
        paragraphs = inline_paragraphs(text[start:stop].rstrip())
        if paragraphs:
            yield start, start + paragraphs[0].start()
            ends = [*(marker.start() for marker in paragraphs[1:]), stop - start]
            for marker, end in zip(paragraphs, ends, strict=True):
                begin, finish = start + marker.end(), start + end
                yield begin, finish
                for piece in re.finditer(r"[^,;]+", text[begin:finish]):
                    if piece[0].strip() and piece[0] != text[begin:finish]:
                        yield begin + piece.start(), begin + piece.end()
