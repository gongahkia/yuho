"""Recognize explicitly labelled illustration blocks and map them to the source."""

import re
from dataclasses import dataclass, replace
from typing import Literal

from .layout import (
    ILLUSTRATION_HEADING,
    SECTION_HEADING,
    consent_context_starts,
    dispersal_context,
    exception_subheading,
    illustration_boundary,
    sentencing_context_starts,
    subsection_subheading,
)
from .mermaid import escape_label
from .source import Anchor, Source

_ITEM = re.compile(r"^\([a-z]{1,3}\)\s+", re.IGNORECASE)
_DELETED_ITEM = re.compile(
    r"\([a-z]{1,3}\)\s+\[Deleted\s+by\s+Act\s+[1-9]\d*\s+of\s+\d{4}\]",
    re.IGNORECASE,
)
_NOTE = re.compile(
    r"^(?:\[(?:Act|S)\s+.+\s+wef\s+.+\]$"
    r"|This illustration (?:also )?(?:applies|is applicable)\b)",
    re.IGNORECASE,
)
_REFERENCE_NOTE = re.compile(
    r"(?:This|The\s+(?:last|preceding|previous))\s+section\s+is\s+subject\s+to\s+"
    r"the\s+same\s+illustrations?\s+as\s+section\s+[1-9]\d*[A-Z]*\.",
    re.IGNORECASE,
)
_COORDINATION_START = re.compile(r"(?:and|or)\s+\S", re.IGNORECASE)
_COORDINATION_END = re.compile(r",\s*(?:and|or)\Z", re.IGNORECASE)
_SINGLE_LINE_BREAK = re.compile(r"[^\S\r\n]*(?:\r\n?|\n)[^\S\r\n]*")


@dataclass(frozen=True, slots=True)
class _Line:
    text: str
    anchor: Anchor
    indent: int


@dataclass(frozen=True, slots=True)
class Example:
    anchor: Anchor
    kind: Literal["example", "source_note"]


@dataclass(frozen=True, slots=True)
class IllustrationGroup:
    heading: Anchor
    examples: tuple[Example, ...]


@dataclass(frozen=True, slots=True)
class IllustrationView:
    diagram: str
    source_map: dict[str, object]


def _lines(source: Source) -> list[_Line]:
    lines = []
    offset = 0
    for raw in source.text.splitlines(keepends=True):
        if text := raw.strip():
            leading = raw[: len(raw) - len(raw.lstrip())]
            start = offset + len(leading.encode("utf-8"))
            anchor = Anchor(
                source_id=source.id, start=start, end=start + len(text.encode("utf-8"))
            )
            lines.append(_Line(text, anchor, len(leading.expandtabs())))
        offset += len(raw.encode("utf-8"))
    return lines


def _wrapped_coordination(data: bytes, previous: _Line, line: _Line) -> bool:
    return bool(
        (
            (previous.text.endswith(",") and _COORDINATION_START.match(line.text))
            or _COORDINATION_END.search(previous.text)
        )
        and _SINGLE_LINE_BREAK.fullmatch(
            data[previous.anchor.end : line.anchor.start].decode()
        )
    )


def _resumed_consent_boundary(source: Source) -> int | None:
    pair = consent_context_starts(source.text)
    if pair and pair[0].start > pair[1].start:
        return len(source.text[: pair[0].start].encode())
    return None


def find_illustrations(source: Source) -> tuple[IllustrationGroup, ...]:
    lines = _lines(source)
    data = source.original_bytes()
    resumed_consent = _resumed_consent_boundary(source)
    groups = []
    for index, heading in enumerate(lines):
        if not ILLUSTRATION_HEADING.fullmatch(heading.text):
            continue
        singular = heading.text.lower().rstrip(":.—– ") == "illustration"
        examples: list[Example] = []
        example_indent = 0
        labelled = False
        for cursor in range(index + 1, len(lines)):
            line = lines[cursor]
            if (
                line.anchor.start == resumed_consent
                or ILLUSTRATION_HEADING.fullmatch(line.text)
                or illustration_boundary(line.text)
            ):
                break
            if _REFERENCE_NOTE.fullmatch(line.text) or (
                examples and _NOTE.match(line.text)
            ):
                examples.append(Example(line.anchor, "source_note"))
                continue
            marker = bool(_ITEM.match(line.text))
            if marker and (
                not examples or (labelled and line.indent == example_indent)
            ):
                labelled = True
            elif not examples and (singular or line.indent > heading.indent):
                labelled = marker
            elif (
                examples
                and examples[-1].kind == "example"
                and (
                    line.indent > example_indent
                    or (
                        not marker
                        and _wrapped_coordination(data, lines[cursor - 1], line)
                    )
                )
            ):
                anchor = examples[-1].anchor.model_copy(update={"end": line.anchor.end})
                examples[-1] = replace(examples[-1], anchor=anchor)
                continue
            elif not labelled and not singular and line.indent > heading.indent:
                pass
            else:
                break
            examples.append(Example(line.anchor, "example"))
            example_indent = line.indent
        if examples:
            groups.append(IllustrationGroup(heading.anchor, tuple(examples)))
    return tuple(groups)


def prefix_before_illustrations(
    source: Source, groups: tuple[IllustrationGroup, ...], *, end: int | None = None
) -> bytes | None:
    """Return the original rule prefix only when every later byte is accounted for."""
    data = source.original_bytes()
    boundary = len(data) if end is None else end
    if groups[-1].examples[-1].anchor.end > boundary:
        return None
    starts = (group.heading.start for group in groups[1:])
    ends = (group.examples[-1].anchor.end for group in groups)
    if any(
        data[end:start].decode().strip()
        for end, start in zip(ends, (*starts, boundary), strict=True)
    ):
        return None
    return data[: groups[0].heading.start]


def terminal_illustration_prefix(source: Source) -> bytes | None:
    groups = find_illustrations(source)
    prefix = prefix_before_illustrations(source, groups) if groups else None
    return prefix if prefix is not None and prefix.decode().strip() else None


def interleaved_illustration_spans(
    source: Source, groups: tuple[IllustrationGroup, ...]
) -> tuple[Anchor, ...]:
    """Separate illustrations only at recognized provision boundaries."""
    if not groups:
        return ()
    raw = source.original_bytes()
    if sum(
        bool(ILLUSTRATION_HEADING.fullmatch(line.text)) for line in _lines(source)
    ) != len(groups):
        return ()
    spans = tuple(
        Anchor(
            source_id=source.id,
            start=group.heading.start,
            end=group.examples[-1].anchor.end,
        )
        for group in groups
    )
    before = raw[: spans[0].start].decode().rstrip()
    if not before.endswith("."):
        return ()
    interleaved = False
    resumed_consent = _resumed_consent_boundary(source)
    next_starts = (*[span.start for span in spans[1:]], len(raw))
    for group, span, next_start in zip(groups, spans, next_starts, strict=True):
        if any(
            not (text := source.recover_text(item.anchor)).endswith(".")
            and not _DELETED_ITEM.fullmatch(text)
            for item in group.examples
            if item.kind == "example"
        ):
            return ()
        following = raw[span.end : next_start].decode()
        continuation = following.strip()
        if continuation:
            start = span.end + len(
                following[: len(following) - len(following.lstrip())].encode()
            )
            lines = continuation.splitlines()
            line = lines[0]
            if len(lines) > 1 and (
                subsection_subheading(line, lines[1])
                or exception_subheading(line, lines[1])
            ):
                line = lines[1].lstrip()
            if start != resumed_consent and not illustration_boundary(line):
                return ()
            if start != resumed_consent and SECTION_HEADING.match(line):
                continuations = []
                if locations := sentencing_context_starts(source.text):
                    continuations.append(max(locations))
                if dispersal := dispersal_context(source.text):
                    continuations.extend(dispersal.starts[1:])
                if not any(
                    len(source.text[:index].encode()) == start
                    for index in continuations
                ):
                    return ()
            interleaved = True
            if next_start < len(raw) and not continuation.endswith("."):
                return ()
    return spans if interleaved else ()


def render_illustrations(
    sources: tuple[Source, ...], groups: tuple[IllustrationGroup, ...]
) -> IllustrationView | None:
    if not groups:
        return None

    by_id = {source.id: source for source in sources}
    lines = ["mindmap"]
    nodes: list[dict[str, object]] = []

    def emit(
        depth: int, label: str, kind: str, *anchors: Anchor, parent: str | None = None
    ) -> str:
        name = f"i_{len(nodes)}"
        lines.append(f'{"  " * depth}{name}["{escape_label(label)}"]')
        nodes.append(
            {
                "id": name,
                "label": label,
                "kind": kind,
                "parent": parent,
                "anchors": [anchor.model_dump(mode="json") for anchor in anchors],
            }
        )
        return name

    multiple = len(groups) > 1
    root = emit(1, "Illustrations", "collection") if multiple else None
    depth = 2 if multiple else 1
    for group in groups:
        source = by_id[group.heading.source_id]
        heading = source.recover_text(group.heading)
        if multiple and source.metadata and source.metadata.provision:
            heading = f"{heading} · {source.metadata.provision}"
        parent = emit(depth, heading, "heading", group.heading, parent=root)
        for example in group.examples:
            wording = source.recover_text(example.anchor)
            label = " ".join(wording.split())
            if len(label) > 70:
                label = label[:69].rstrip() + "…"
            if example.kind == "source_note" and not _REFERENCE_NOTE.fullmatch(wording):
                label = "Source note"
            emit(depth + 1, label, example.kind, example.anchor, parent=parent)

    return IllustrationView(
        "\n".join(lines) + "\n",
        {
            "schema_version": "yuho.illustration-map/v1",
            "sources": [
                source.model_dump(mode="json", exclude={"text"}) for source in sources
            ],
            "nodes": nodes,
        },
    )
