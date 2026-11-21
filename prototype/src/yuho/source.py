from hashlib import sha256
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from .diagnostics import CompilerError, Diagnostic

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
MAX_SOURCE_BYTES = 128 * 1024


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class SourceMetadata(Record):
    url: str | None = None
    jurisdiction: str | None = None
    statute: str | None = None
    provision: str | None = None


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
