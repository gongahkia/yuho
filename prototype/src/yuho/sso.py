"""Convert saved Singapore Statutes Online HTML into hash-pinned source selections."""

import json
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal
from zipfile import BadZipFile, ZipFile

from pydantic import ConfigDict, Field, ValidationError

from .archive import publish_zip
from .diagnostics import CompilerError, Diagnostic
from .layout import (
    ILLUSTRATION_HEADING,
    ScheduleEntry,
    illustration_boundary,
    schedule_entries,
)
from .source import (
    MAX_SOURCE_BYTES,
    CalendarDate,
    Digest,
    Identifier,
    Record,
    SourceMetadata,
    SourceProvenance,
)

MAX_HTML_BYTES = 16 * 1024 * 1024
MAX_ARTIFACT_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 16


class _DuplicateKey(ValueError):
    pass


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey(f"Duplicate JSON field {key!r}.")
        result[key] = value
    return result


def _reject_constant(value: str) -> object:
    raise ValueError(f"Nonstandard JSON constant {value}.")


def decode_document_json(data: bytes) -> object:
    if len(data) > MAX_ARTIFACT_BYTES:
        raise CompilerError(Diagnostic("RESOURCE_LIMIT", "Artifact exceeds 1 MiB."))
    try:
        text = data.decode("utf-8")
        fields = json.loads(
            text, object_pairs_hook=_unique_object, parse_constant=_reject_constant
        )
    except UnicodeDecodeError:
        raise CompilerError(
            Diagnostic("ARTIFACT_UTF8", "Artifact JSON must be valid UTF-8.")
        ) from None
    except _DuplicateKey as error:
        raise CompilerError(Diagnostic("DUPLICATE_FIELD", str(error))) from None
    except RecursionError:
        raise CompilerError(
            Diagnostic("RESOURCE_LIMIT", "Artifact JSON nesting is too deep.")
        ) from None
    except ValueError as error:
        raise CompilerError(Diagnostic("JSON_INVALID", str(error))) from None
    _check_json_depth(fields)
    return fields


def _check_json_depth(fields: object) -> None:
    pending = [(fields, 1)]
    while pending:
        value, depth = pending.pop()
        if isinstance(value, (dict, list)):
            if depth > MAX_JSON_DEPTH:
                raise CompilerError(
                    Diagnostic(
                        "RESOURCE_LIMIT", "Artifact JSON nesting exceeds 16 levels."
                    )
                )
            children = value.values() if isinstance(value, dict) else value
            pending.extend((child, depth + 1) for child in children)


_MAX_DEPTH = 96
_VOID = frozenset(
    "area base br col embed hr img input link meta param source track wbr".split()
)
_BLOCK = frozenset({"div", "li", "p", "tr", "br", "hr"})
_LAYOUT_DEPTH = {"p1_1": 1, "p2_1": 2, "p3_1": 3, "p4_1": 4}
_SECTION_ID = re.compile(r"pr(\d+[A-Z]*)-")
_SCHEDULE_ID = re.compile(r"Sc([A-Z0-9]*)-")
_EXPLANATION = re.compile(r"^Explanations?(?:\s+\d+)?\s*(?:[.—–:]|$)", re.IGNORECASE)
_SAVED_URL = re.compile(r"saved from url=\(\d+\)(https://sso\.agc\.gov\.sg/[^\s]+)")
_ATTRIBUTION = (
    "Singapore legislation is subject to Singapore Government copyright and is "
    "reproduced with permission from the Attorney-General's Chambers of Singapore "
    "under the Singapore Statutes Online Terms of Use. Readers may check Singapore "
    "Statutes Online for the latest version. Yuho is responsible for reproduction "
    "accuracy. Neither the Attorney-General's Chambers nor Singapore Statutes Online "
    "is affiliated with or endorses Yuho."
)


def _error(message: str) -> CompilerError:
    return CompilerError(Diagnostic("SSO_CAPTURE", message))


@dataclass(slots=True)
class _Element:
    tag: str
    attrs: dict[str, str | None] = field(default_factory=dict)
    children: list["_Element | str"] = field(default_factory=list)

    @property
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def elements(self) -> Iterator["_Element"]:
        for child in self.children:
            if isinstance(child, _Element):
                yield child
                yield from child.elements()

    def text(self, *, omit_notes: bool = False) -> Iterator[str]:
        if omit_notes and "amendNote" in self.classes:
            return
        for child in self.children:
            if isinstance(child, str):
                yield child
            else:
                yield from child.text(omit_notes=omit_notes)


class _CaptureParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.root = _Element("")
        self.stack = [self.root]
        self.saved_url: str | None = None

    def _insert(self, tag: str, attrs: list[tuple[str, str | None]]) -> _Element:
        element = _Element(tag, dict(attrs))
        self.stack[-1].children.append(element)
        return element

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element = self._insert(tag, attrs)
        if tag not in _VOID:
            if len(self.stack) >= _MAX_DEPTH:
                raise _error("HTML nesting exceeds the capture limit.")
            self.stack.append(element)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._insert(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)

    def handle_comment(self, data: str) -> None:
        if saved := _SAVED_URL.fullmatch(data.strip()):
            self.saved_url = saved[1]


@dataclass(frozen=True, slots=True)
class Cell:
    start: int
    end: int
    rowspan: int
    colspan: int


@dataclass(frozen=True, slots=True)
class Row:
    kind: Literal["explanation", "illustration_heading", "illustration", "table_row"]
    cells: tuple[Cell, ...]


@dataclass(frozen=True, slots=True)
class Table:
    start: int
    end: int
    rows: tuple[Row, ...]


@dataclass(frozen=True, slots=True)
class SelectionText:
    id: str
    heading: str
    anchor: str
    data: bytes
    tables: tuple[Table, ...]
    entries: tuple[ScheduleEntry, ...] = ()


@dataclass(frozen=True, slots=True)
class Capture:
    title: str
    status: str
    generated: str
    saved_url: str | None
    sha256: str
    front: SelectionText | None
    sections: tuple[SelectionText, ...]
    schedules: tuple[SelectionText, ...]


class _TextLayout:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.lines: list[str] = []
        self.tables: list[Table] = []
        self.depth = 0
        self.size = 0

    def flush(self) -> None:
        line = re.sub(r"[\t\r\n\f ]+", " ", "".join(self.parts)).strip(" ")
        if line.strip():
            line = "  " * self.depth + line
            self.lines.append(line)
            self.size += len(line.encode("utf-8")) + 1
        self.parts.clear()

    def visit(self, node: _Element | str, depth: int = 0) -> None:
        if isinstance(node, str):
            if node.strip() and not self.parts:
                self.depth = depth
            self.parts.append(node)
            return
        classes = node.classes
        if "amendNote" in classes:
            return
        if node.tag in {"img", "svg", "math", "iframe", "script", "style"}:
            raise _error(f"Unsupported element in statutory text: {node.tag}.")
        if node.tag == "table" and {"tbl", "table"} <= classes:
            self.visit_table(node, depth)
            return
        depth = max((depth, *(_LAYOUT_DEPTH.get(name, 0) for name in classes)))
        if node.tag in _BLOCK:
            self.flush()
        if node.tag in {"td", "th"} and self.parts:
            self.parts.append(" ")
        for child in node.children:
            self.visit(child, depth)
        if node.tag in _BLOCK:
            self.flush()

    def visit_table(self, table: _Element, depth: int) -> None:
        self.flush()
        table_start = self.size
        rows = []
        illustration = False
        illustration_indent = 0
        illustration_heading_indent = 0
        elements = (
            descendant
            for child in table.children
            if isinstance(child, _Element)
            for descendant in (
                child.children if child.tag in {"thead", "tbody", "tfoot"} else (child,)
            )
            if isinstance(descendant, _Element)
        )
        for row in elements:
            if row.tag == "caption":
                self.visit(row, depth)
                self.flush()
            if row.tag != "tr":
                continue
            cells = tuple(
                cell
                for cell in row.children
                if isinstance(cell, _Element) and cell.tag in {"td", "th"}
            )
            if not cells:
                continue
            first_line = len(self.lines)
            locations = []
            for cell in cells:
                start = self.size
                self.visit(cell, depth)
                self.flush()
                end = self.size - 1 if self.size > start else start
                locations.append(
                    Cell(start, end, _span(cell, "rowspan"), _span(cell, "colspan"))
                )
            lead = "".join(cells[0].text(omit_notes=True)).strip()
            row_indent = 0
            if first_line < len(self.lines):
                line = self.lines[first_line]
                row_indent = len(line) - len(line.lstrip())
            kind: Literal[
                "explanation", "illustration_heading", "illustration", "table_row"
            ]
            if ILLUSTRATION_HEADING.fullmatch(lead) and len(cells) == 1:
                kind, illustration = "illustration_heading", True
                illustration_heading_indent = row_indent
                illustration_indent = row_indent
            elif _EXPLANATION.match(lead):
                kind, illustration = "explanation", False
            else:
                if illustration and (
                    illustration_boundary(lead)
                    or (
                        row_indent < illustration_indent
                        and illustration_indent > illustration_heading_indent
                        and not lead.startswith("[")
                    )
                ):
                    illustration = False
                kind = "illustration" if illustration else "table_row"
                if illustration:
                    illustration_indent = max(illustration_indent, row_indent)
            rows.append(Row(kind, tuple(locations)))
        if not rows:
            raise _error("A content table contained no rows.")
        table_end = self.size - 1 if self.size > table_start else table_start
        self.tables.append(Table(table_start, table_end, tuple(rows)))


def _span(cell: _Element, attr: str) -> int:
    span = cell.attrs.get(attr, "1")
    if span is None or not re.fullmatch(r"[1-9][0-9]{0,3}", span):
        raise _error(f"Unsupported {attr} in a content table.")
    return int(span)


def _label(node: _Element) -> str:
    return " ".join("".join(node.text()).split())


def _one(nodes: Iterator[_Element], label: str) -> _Element:
    matches = tuple(nodes)
    if len(matches) != 1:
        raise _error(f"Expected one {label}, found {len(matches)}.")
    return matches[0]


def _selection(
    node: _Element, identifier: str, heading: str, anchor: str
) -> SelectionText:
    layout = _TextLayout()
    layout.visit(node)
    layout.flush()
    text = "\n".join(layout.lines)
    if not text or re.sub(r"\s+", "", text) != re.sub(
        r"\s+", "", "".join(node.text(omit_notes=True))
    ):
        raise _error(f"Text in {anchor} is empty or changed during conversion.")
    data = text.encode("utf-8")
    if len(data) > MAX_SOURCE_BYTES:
        raise _error(f"Text in {anchor} exceeds the selection size limit.")
    tables = tuple(sorted(layout.tables, key=lambda table: (table.start, -table.end)))
    return SelectionText(identifier, heading, anchor, data, tables)


def _schedule_index(node: _Element, data: bytes) -> tuple[ScheduleEntry, ...]:
    entries = schedule_entries(data.decode())
    rows = []
    for row in (element for element in node.elements() if element.tag == "tr"):
        cells = [
            cell
            for cell in row.children
            if isinstance(cell, _Element) and cell.tag in {"td", "th"}
        ]
        if not any("sIndentNo" in cell.classes for cell in cells):
            continue
        if (
            len(cells) != 2
            or "sIndentNo" not in cells[0].classes
            or "pIndentTxt" not in cells[1].classes
        ):
            return ()
        rows.append(
            tuple("".join(cell.text(omit_notes=True)).split() for cell in cells)
        )
    if len(rows) != len(entries):
        return ()
    for entry, (number, body) in zip(entries, rows, strict=True):
        if (
            data[entry.start : entry.number_end].decode().split() != number
            or data[entry.body_start : entry.end].decode().split() != body
        ):
            return ()
    return entries


def parse_capture(data: bytes) -> Capture:
    if len(data) > MAX_HTML_BYTES:
        raise _error("Saved HTML exceeds 16 MiB.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise _error(f"Saved HTML is not UTF-8 at byte {error.start}.") from None
    parser = _CaptureParser()
    parser.feed(text)
    parser.close()
    elements = tuple(parser.root.elements())
    status = _label(
        _one((e for e in elements if "doc-status" in e.classes), "document status")
    )
    generated = _label(
        _one((e for e in elements if "generated-on" in e.classes), "generation date")
    )
    law = _one(
        (e for e in elements if e.attrs.get("id") == "legis"), "legislation body"
    )
    law_elements = tuple(law.elements())
    title = _label(_one((e for e in law_elements if "actHd" in e.classes), "Act title"))
    fronts = [e for e in law_elements if "front" in e.classes]
    if len(fronts) > 1:
        raise _error("The capture contains multiple front matter blocks.")
    front = _selection(fronts[0], "front", title, "aT-") if fronts else None
    sections = []
    for provision in (e for e in law_elements if "prov1" in e.classes):
        parts = tuple(provision.elements())
        header = _one(
            (
                e
                for e in parts
                if "prov1Hdr" in e.classes
                and _SECTION_ID.fullmatch(e.attrs.get("id") or "")
            ),
            "numbered section heading",
        )
        anchor = header.attrs.get("id") or ""
        number = _SECTION_ID.fullmatch(anchor)
        assert number is not None
        body = _one((e for e in parts if "prov1Txt" in e.classes), "section text body")
        section = _selection(body, f"s{number[1]}", _label(header), anchor)
        if not re.match(rf"{number[1]}[.\s—–-]", section.data.decode()):
            raise _error(f"Section heading and text disagree for {anchor}.")
        sections.append(section)
    if not sections or len(sections) != len({section.id for section in sections}):
        raise _error("The capture has no sections or repeats a section identifier.")
    schedules = []
    for schedule in (e for e in law_elements if "schedule" in e.classes):
        header = _one(
            (
                e
                for e in schedule.elements()
                if "sHdr" in e.classes and e.attrs.get("id")
            ),
            "schedule heading",
        )
        anchor = header.attrs.get("id") or ""
        number = _SCHEDULE_ID.fullmatch(anchor)
        if number is None:
            raise _error(f"Unsupported schedule anchor {anchor!r}.")
        selection = _selection(schedule, f"schedule{number[1]}", _label(header), anchor)
        schedules.append(
            replace(selection, entries=_schedule_index(schedule, selection.data))
        )
    if len(schedules) != len({schedule.id for schedule in schedules}):
        raise _error("The capture repeats a schedule identifier.")
    return Capture(
        title,
        status,
        generated,
        parser.saved_url,
        sha256(data).hexdigest(),
        front,
        tuple(sections),
        tuple(schedules),
    )


def _entry(selection: SelectionText, files: dict[str, bytes]) -> dict[str, object]:
    path = f"selections/{selection.id}.txt"
    files[path] = selection.data
    out = {
        "id": selection.id,
        "heading": selection.heading,
        "anchor": selection.anchor,
        "path": path,
        "sha256": sha256(selection.data).hexdigest(),
        "bytes": len(selection.data),
        "tables": [asdict(table) for table in selection.tables],
    }
    if selection.entries:
        out["entries"] = [asdict(entry) for entry in selection.entries]
    return out


def publish_capture(
    path: Path,
    capture: Capture,
    *,
    captured_on: str | None = None,
    in_force_on: str | None = None,
) -> None:
    files: dict[str, bytes] = {}
    manifest = {
        "schema_version": "yuho.sso-capture/v1",
        "title": capture.title,
        "document_status": capture.status,
        "generated": capture.generated,
        "saved_url": capture.saved_url,
        "archive_sha256": capture.sha256,
        "attribution": _ATTRIBUTION,
        "terms": "https://sso.agc.gov.sg/Terms-of-Use",
        "front": _entry(capture.front, files) if capture.front else None,
        "sections": [_entry(section, files) for section in capture.sections],
        "schedules": [_entry(schedule, files) for schedule in capture.schedules],
    }
    dates = SourceProvenance(captured_on=captured_on, in_force_on=in_force_on)
    manifest.update(dates.model_dump())
    files["manifest.json"] = (
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    ).encode()
    publish_zip(path, files)


class _CaptureEntry(Record):
    model_config = ConfigDict(extra="ignore")

    id: Identifier
    anchor: str
    path: str
    sha256: Digest
    bytes: int = Field(ge=1, le=MAX_SOURCE_BYTES)


class _CaptureManifest(Record):
    model_config = ConfigDict(extra="ignore")

    schema_version: Literal["yuho.sso-capture/v1"]
    title: str
    document_status: str
    generated: str
    saved_url: str | None = None
    archive_sha256: Digest
    front: _CaptureEntry | None = None
    sections: list[_CaptureEntry]
    schedules: list[_CaptureEntry]
    captured_on: CalendarDate | None = None
    in_force_on: CalendarDate | None = None


def _read_member(archive: ZipFile, name: str, limit: int) -> bytes:
    matches = [info for info in archive.infolist() if info.filename == name]
    if len(matches) != 1:
        raise _error(f"The capture must contain exactly one {name!r} member.")
    (member,) = matches
    if member.file_size > limit or member.flag_bits & 1:
        raise _error(f"Capture member {name!r} exceeds its limit or is encrypted.")
    with archive.open(member) as reader:
        data = reader.read(limit + 1)
    if len(data) > limit:
        raise _error(f"Capture member {name!r} exceeds its limit.")
    return data


def load_capture_selection(
    path: Path, selection_id: str
) -> tuple[bytes, SourceMetadata]:
    """Read one verified selection and its provenance without extracting the ZIP."""
    try:
        with ZipFile(path) as archive:
            manifest = _CaptureManifest.model_validate(
                decode_document_json(
                    _read_member(archive, "manifest.json", MAX_ARTIFACT_BYTES)
                )
            )
            entries = [*manifest.sections, *manifest.schedules]
            if manifest.front is not None:
                entries.append(manifest.front)
            matches = [item for item in entries if item.id == selection_id]
            if len(matches) != 1:
                raise _error(f"The capture has no unique selection {selection_id!r}.")
            (entry,) = matches
            if entry.path != f"selections/{entry.id}.txt":
                raise _error("The selection path does not agree with its identifier.")
            data = _read_member(archive, entry.path, MAX_SOURCE_BYTES)
            if len(data) != entry.bytes or sha256(data).hexdigest() != entry.sha256:
                raise _error(
                    "The selection does not match its recorded size and digest."
                )
    except (BadZipFile, EOFError, NotImplementedError, ValidationError) as error:
        raise _error("Cannot read the saved SSO archive or its manifest.") from error

    section = _SECTION_ID.fullmatch(entry.anchor)
    saved_url = manifest.saved_url
    return data, SourceMetadata(
        url=(
            f"{saved_url.split('#', 1)[0]}#{entry.anchor}"
            if saved_url and saved_url.startswith("https://sso.agc.gov.sg/")
            else None
        ),
        jurisdiction="SG",
        statute=manifest.title,
        provision=section[1] if section else None,
        provenance=SourceProvenance(
            version_label=manifest.document_status,
            generated_label=manifest.generated,
            in_force_on=manifest.in_force_on,
            captured_on=manifest.captured_on,
            capture_sha256=manifest.archive_sha256,
            selection_id=entry.id,
        ),
    )
