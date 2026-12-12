import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source


def test_permission_to_compel_stays_under_the_witness_exception():
    raw = (
        "21.—(1) No one may be compelled to disclose a sealed page unless the person gives evidence, "
        "in which case the person may be compelled to disclose pages necessary to explain the testimony, "
        "but no others.\n(2) In subsection (1) and section 19, “sealed page” means —\n"
        "(a) a register page; or\n(b) a copy kept under section 7."
    ).encode()
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    labels = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    (exception,) = [e for e in view.source_map["edges"] if e["kind"] == "exception"]
    assert "PROHIBIT" in labels[exception["source"]]
    assert "unless" in labels[exception["target"]]
    assert any(
        e["source"] == exception["target"] and "but no others" in labels[e["target"]]
        for e in view.source_map["edges"]
    )
    assert "Alternatives" in view.diagram
    assert "section 19" in view.diagram


def test_instituting_proceedings_needs_consent_even_when_preserved_as_one_effect():
    first = "A prosecution must not be instituted"
    last = "except with the consent of the Director."
    text = f"{first} under this Part {last}"
    selection = prepare_selection(ingest_source("selection", text.encode()))

    def proposal(phrases):
        draft = Draft()
        root = draft.node("effect", phrases[0], value="prohibit", excerpts=phrases)
        return draft.proposal(selection, root)

    assert (
        ground_proposal(selection, proposal((text,))).artifact.status == "interpreted"
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*under this Part"):
        ground_proposal(selection, proposal((first, last)))


def test_parallel_prohibitions_cannot_inherit_the_retrial_exception():
    raw = (
        b"(1) No person shall be punished for a permitted act, and no person shall suffer "
        b"greater punishment than was prescribed at the time.\n"
        b"(2) A person who has been acquitted shall not be tried again for the same offence "
        b"except where the acquittal has been quashed and a retrial ordered by a superior court."
    )
    view = analyze(raw)
    labels = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    assert sum("PROHIBIT" in label for label in labels.values()) == 3
    (exception,) = [e for e in view.source_map["edges"] if e["kind"] == "exception"]
    assert "tried" in labels[exception["source"]]
    assert "quashed and a retrial" in labels[exception["target"]]


def test_commencement_without_a_named_actor_does_not_imply_a_grant():
    raw = b"A prosecution must not be instituted except with the written consent of the Director."
    view = analyze(raw)
    assert "PERMIT:" not in view.diagram
    assert "consent" in view.diagram
    assert any("exception" in e["kind"] for e in view.source_map["edges"])
