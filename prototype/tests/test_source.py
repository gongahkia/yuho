import pytest
from pydantic import ValidationError
from yuho.diagnostics import CompilerError
from yuho.source import Anchor, SourceMetadata, ingest_source


def test_original_bytes_digest_and_optional_metadata():
    source = ingest_source("first", b"abc")
    same_bytes = ingest_source("second", b"abc", SourceMetadata())
    assert source.metadata is None and same_bytes.metadata == SourceMetadata()
    assert source.original_bytes() == same_bytes.original_bytes() == b"abc"
    assert (
        source.sha256
        == same_bytes.sha256
        == ("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    )
    assert ingest_source("first", b"abc\r\n").sha256 != source.sha256
    with pytest.raises(ValidationError):
        source.text = "edited"


def test_unicode_and_crlf_are_exact_and_repeated_phrases_are_positioned():
    raw = "é猫\r\n“no”, no!\n".encode()
    source = ingest_source(
        "s",
        raw,
        SourceMetadata(url="https://example.test/act", jurisdiction="fictional"),
    )
    assert source.original_bytes() == raw
    assert source.recover_text(Anchor(source_id="s", start=0, end=5)) == "é猫"
    assert source.recover_bytes(Anchor(source_id="s", start=5, end=7)) == b"\r\n"
    for start, end in [(10, 12), (17, 19)]:
        assert (
            source.recover_bytes(Anchor(source_id="s", start=start, end=end)) == b"no"
        )
    assert source.recover_text(Anchor(source_id="s", start=7, end=16)) == "“no”,"


def test_empty_source_is_recoverable():
    source = ingest_source("empty", b"")
    assert source.original_bytes() == b""
    assert source.recover_bytes(Anchor(source_id="empty", start=0, end=0)) == b""


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (-1, 2, "SPAN_RANGE"),
        (4, 3, "SPAN_RANGE"),
        (0, 5, "SPAN_RANGE"),
        (1, 4, "SPAN_BOUNDARY"),
        (0, 3, "SPAN_BOUNDARY"),
        (1, 1, "SPAN_BOUNDARY"),
    ],
)
def test_span_errors_are_structured(start, end, expected):
    source = ingest_source("s", "éé".encode())
    with pytest.raises(CompilerError) as error:
        source.recover_bytes(Anchor(source_id="s", start=start, end=end))
    (diagnostic,) = error.value.diagnostics
    assert (diagnostic.code, diagnostic.source_id) == (expected, "s")


def test_wrong_source_and_bad_utf8():
    with pytest.raises(CompilerError, match="SOURCE_ID"):
        ingest_source("s", b"abc").recover_text(
            Anchor(source_id="other", start=0, end=1)
        )
    with pytest.raises(CompilerError, match="SOURCE_UTF8.*byte 1"):
        ingest_source("bad", b"a\xffb")
