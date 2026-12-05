from datetime import date
from hashlib import sha256
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    SerializerFunctionWrapHandler,
    StringConstraints,
    model_serializer,
)

from .diagnostics import CompilerError, Diagnostic

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
MAX_SOURCE_BYTES = 128 * 1024


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


def calendar_date(value: str) -> str:
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("Use a calendar date in YYYY-MM-DD form.")
    return value


CalendarDate = Annotated[str, AfterValidator(calendar_date)]


class SourceProvenance(Record):
    version_label: str | None = None
    in_force_on: CalendarDate | None = None
    captured_on: CalendarDate | None = None
    generated_label: str | None = None
    capture_sha256: Digest | None = None
    selection_id: Identifier | None = None

    @model_serializer(mode="wrap")
    def omit_unknown(
        self, serialize: SerializerFunctionWrapHandler
    ) -> dict[str, object]:
        values = serialize(self)
        return {key: value for key, value in values.items() if value is not None}


class SourceMetadata(Record):
    url: str | None = None
    jurisdiction: str | None = None
    statute: str | None = None
    provision: str | None = None
    provenance: SourceProvenance | None = None

    @model_serializer(mode="wrap")
    def omit_absent_provenance(
        self, serialize: SerializerFunctionWrapHandler
    ) -> dict[str, object]:
        values: dict[str, object] = serialize(self)
        if values.get("provenance") is None:
            values.pop("provenance", None)
        return values


class Anchor(Record):
    source_id: Identifier
    start: int
    end: int


class Source(Record):
    id: Identifier
    text: str
    sha256: Digest
    metadata: SourceMetadata | None = None

    def original_bytes(self) -> bytes:
        try:
            return self.text.encode("utf-8")
        except UnicodeEncodeError:
            raise CompilerError(
                Diagnostic(
                    "SOURCE_UTF8", "Source text is not valid UTF-8.", source_id=self.id
                )
            ) from None

    def recover_bytes(self, anchor: Anchor) -> bytes:
        return recover_span(self.id, self.original_bytes(), anchor)

    def recover_text(self, anchor: Anchor) -> str:
        return self.recover_bytes(anchor).decode("utf-8")


def ingest_source(
    source_id: str, data: bytes, metadata: SourceMetadata | None = None
) -> Source:
    if len(data) > MAX_SOURCE_BYTES:
        raise CompilerError(
            Diagnostic("RESOURCE_LIMIT", "Source exceeds 128 KiB.", source_id=source_id)
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise CompilerError(
            Diagnostic(
                "SOURCE_UTF8",
                f"Invalid UTF-8 at byte {error.start}.",
                source_id=source_id,
            )
        ) from None
    return Source(
        id=source_id, text=text, sha256=sha256(data).hexdigest(), metadata=metadata
    )


def recover_span(source_id: str, data: bytes, anchor: Anchor) -> bytes:
    if anchor.source_id != source_id:
        raise CompilerError(
            Diagnostic(
                "SOURCE_ID",
                "Anchor names a different source.",
                source_id=anchor.source_id,
            )
        )
    start, end = anchor.start, anchor.end
    if not 0 <= start <= end <= len(data):
        raise CompilerError(
            Diagnostic(
                "SPAN_RANGE",
                f"Byte range [{start}, {end}) is outside a source of {len(data)} bytes or reversed.",
                source_id=source_id,
            )
        )
    # An interior UTF-8 code point boundary cannot be a continuation byte.
    if any(i < len(data) and data[i] & 0xC0 == 0x80 for i in (start, end)):
        raise CompilerError(
            Diagnostic(
                "SPAN_BOUNDARY",
                f"Byte range [{start}, {end}) splits a UTF-8 code point.",
                source_id=source_id,
            )
        )
    return data[start:end]
