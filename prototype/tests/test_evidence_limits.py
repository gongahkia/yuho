import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source


def test_identify_the_document_before_stating_what_is_presumed():
    officers = "a commissioner or a registrar of the district"
    description = (
        f"any record purporting to be a grant, and to have been certified by {officers}"
    )
    fact = "was so certified."
    raw = f"17.  The judge shall presume that {description}, {fact}".encode()
    result = analyze(raw)
    labels = {n["id"]: n["label"] for n in result.source_map["nodes"]}
    assert any("REQUIRE:" in n and "presume" in n for n in labels.values())
    assert description in labels.values()
    assert fact in labels.values()
    (note,) = [e for e in result.source_map["edges"] if e["kind"] == "scope_note"]
    assert labels[note["source"]] == description
    assert "last" in labels[note["target"]]
    (anchor,) = note["anchors"]
    assert raw[anchor["start"] : anchor["end"]].decode() == officers


def test_an_undivided_official_title_does_not_create_a_dispute():
    raw = (
        b"The tribunal is to presume that every certificate purporting to be "
        b"issued by the registrar of the district, was so issued."
    )
    result = analyze(raw)
    assert "was so issued." in [n["label"] for n in result.source_map["nodes"]]
    assert "scope unclear" not in result.diagram


@pytest.mark.parametrize("separator", [" ", "\u00a0", "\r\n"])
def test_independent_exceptions_lift_only_the_stated_exclusion(separator):
    rule = "Entries as to the contents of a café ledger are not admissible"
    first = "unless the applicant shows that the original was lost"
    second = "unless the owner consents."
    text = f"{rule} {first},{separator}or {second}"
    result = analyze(text.encode())
    labels = {n["id"]: n["label"] for n in result.source_map["nodes"]}
    assert not any("PERMIT:" in n for n in labels.values())
    edges = result.source_map["edges"]
    assert [(e["kind"], labels[e["target"]]) for e in edges] == [
        ("exception", first),
        ("alternative_exception", second),
    ]
    assert all(rule in labels[e["source"]] for e in edges)
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    outcome = draft.node("effect", text, value="state")
    ground_proposal(selection, draft.proposal(selection, outcome))
    draft = Draft()
    outcome = draft.node("effect", rule, value="state", excerpts=(rule, second))
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*applicant shows"):
        ground_proposal(selection, draft.proposal(selection, outcome))


def test_exception_in_a_report_remains_attributed():
    result = analyze(
        b"The notice states that entries are not admissible unless the owner consents."
    )
    assert not any(edge["kind"] == "exception" for edge in result.source_map["edges"])
