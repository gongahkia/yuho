import re

import pytest
from yuho.analysis import analyze
from yuho.numbered_scope import numbered_parts
from yuho.source import ingest_source


def _parts(text):
    source = ingest_source("selection", text.encode())
    _, parts = numbered_parts(source, nested_lists=True)
    for p in parts:
        assert (
            text[p.region.start : p.region.start + len(p.region.text)] == p.region.text
        )
        assert (
            text[p.clause.start : p.clause.start + len(p.clause.text)] == p.clause.text
        )
    return parts


@pytest.mark.parametrize("opening", ["", "48E.—", "\ufeff39.\u00a0\u00a0"])
@pytest.mark.parametrize("break_at", [1, 2, 3, 4, 5, 6, 7])
def test_subsection_series_survives_word_wrapping_and_inserted_labels(
    opening, break_at
):
    rows = [
        ("3", "The agent must issue a café receipt."),
        ("3A", "The duty under subsection (3) applies on every visit."),
        ("3B", "A copy of the receipt is evidence of admission."),
        ("4", "The holder may inspect the original."),
    ]
    plain = " ".join(f"({k}) {v}" for k, v in rows)
    wrapped = "".join(
        ("\r\n" if i and i % break_at == 0 else " " if i else "") + w
        for i, w in enumerate(plain.split())
    )
    parts = _parts(opening + wrapped)
    assert [(p.label, " ".join(p.clause.text.split())) for p in parts] == rows


@pytest.mark.parametrize("next_line", ["\r\n", " ", "\u00a0"])
def test_a_wrapped_citation_is_not_a_sibling(next_line):
    text = (
        "(1) The clerk must archive the file.\r\n"
        "(2) The clerk must keep the notice under subsection\r\n"
        "(1) at the office." + next_line + "(3) The registrar must retain a copy."
    )
    parts = _parts(text)
    assert [p.label for p in parts] == ["1", "2", "3"]
    assert [(c.local_number, c.wording.text) for c in parts[1].references] == [
        ("1", "subsection\r\n(1)")
    ]


@pytest.mark.parametrize("reference", ["subsections (4) and", "section 23A(4) or"])
def test_a_later_cited_label_can_begin_a_line(reference):
    text = f"(2) A clerk must check the form. (3) A form under {reference}\r\n(5) is sufficient."
    parts = _parts(text)
    assert [p.label for p in parts] == ["2", "3"]
    assert parts[1].clause.text == f"A form under {reference}\r\n(5) is sufficient."


@pytest.mark.parametrize(
    "middle",
    [
        "(2) A person may apply. (4) A copy is sufficient.",
        "(2) A person may apply. (2) A copy is sufficient.",
        "(2) A person may apply. (2B) A copy is sufficient.",
        "(2) A person may apply. (03) A copy is sufficient.",
        "(2) A person may apply. (3) An incomplete",
        "(2) A person may apply.\r\n36.—(3) A copy is sufficient.",
        "(2) A person may apply. 36.—(1) A copy is sufficient.",
        "(2) A person may apply\r\n(3) A copy is sufficient.",
        "(2) A person may apply\r\n(3) A copy is sufficient. (4) A notice is conclusive.",
    ],
)
def test_partial_physical_sequence_cannot_hide_an_incomplete_series(middle):
    assert _parts("(1) An office must remain open.\r\n" + middle) == ()


def test_mixed_breaks_preserve_the_clicks_and_target_of_a_local_qualification():
    text = (
        "32.—(1) The registrar must log the café exhibit.\r\n"
        "(2) Subject to subsection (1), the clerk must store the exhibit. "
        "(3) Subject to subsection (1), the officer may inspect the exhibit."
    )
    raw = text.encode()
    rendered = analyze(raw)
    artifact = rendered.validated.artifact
    assert artifact.status == "interpreted"
    assert len(artifact.roots) == 3
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    refs = [n for n in artifact.nodes if n.kind == "reference"]
    assert len(refs) == 2
    assert [r.anchors[0].start for r in refs] == [
        m.start() for m in re.finditer(rb"subsection \(1\)", raw)
    ]
    for ref in refs:
        assert ref.target.to == artifact.roots[0]


def test_a_wrapped_action_keeps_its_trigger_and_does_not_inherit_the_next_one():
    text = (
        "(1) When a hearing opens, the registrar holding the appointment "
        "must record the names of the parties. "
        "(2) The inspecting officer must keep the record in a sealed envelope."
    )
    wrapped = (
        text.replace("holding the", "holding\r\nthe")
        .replace("of the parties", "of\r\nthe parties")
        .replace("keep the", "keep\r\nthe")
    )

    def wording(data):
        result = analyze(data)
        assert result.validated.artifact.status == "interpreted"
        return [
            (n["kind"], " ".join(n["label"].split()))
            for n in result.source_map["nodes"]
        ]

    assert wording(text.encode()) == wording(wrapped.encode())


def test_an_empty_line_in_a_modal_statement_is_not_a_word_wrap():
    data = (
        b"(1) The inspecting officer making the report must sign\r\n\r\nthe record. "
        b"(2) The registrar must file a copy."
    )
    result = analyze(data)
    assert result.validated.artifact.status != "interpreted"
