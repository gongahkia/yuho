import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.source import ingest_source


@pytest.mark.parametrize("join", ["; but ", ";\r\nbut "])
def test_a_discretion_to_presume_does_not_extend_to_a_protected_fact(join):
    discretion = "The tribunal may presume that the copy corresponds with the original"
    exclusion = "the tribunal is not to make any presumption as to the date on which it was produced."
    text = f"{discretion}{join}{exclusion}"
    view = analyze(text.encode())
    labels = [n["label"] for n in view.source_map["nodes"]]
    assert "the copy" in labels and "corresponds with the original" in labels
    assert any("PERMIT:" in n and "may presume" in n for n in labels)
    assert any("PROHIBIT:" in n and "presumption" in n for n in labels)
    assert any("as to the date" in n and "copy corresponds" not in n for n in labels)
    selected = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    merged = draft.node("effect", text, value="permit")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*prohibit"):
        ground_proposal(selected, draft.proposal(selected, merged))
    draft = Draft()
    require = draft.node("effect", discretion, value="require")
    restriction = draft.node("effect", exclusion, value="prohibit")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*permit"):
        ground_proposal(selected, draft.proposal(selected, require, restriction))


def test_cross_examination_is_a_hypothetical_limit_on_both_purposes():
    condition = "Whenever a statement under section 7 is proved"
    purposes = "all matters may be proved either in order to support it, or in order to attack the maker’s credit"
    limit = "which might have been proved if the maker had testified and had denied the statement under oath."
    text = f"{condition}, {purposes}, {limit}"
    view = analyze(text.encode())
    labels = {node["id"]: node["label"] for node in view.source_map["nodes"]}
    links = view.source_map["edges"]
    (hypothetical,) = [e for e in links if e["kind"] == "hypothetical_limit"]
    assert "may be proved" in labels[hypothetical["source"]]
    assert labels[hypothetical["target"]] == limit
    assert "support it" in view.diagram and "attack" in view.diagram
    assert sum(e["kind"] == "when" for e in links) == 1
    selected = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    result = draft.node("effect", purposes, value="permit")
    rule = guarded(draft, leaf(draft, condition), result, (purposes,), excerpts=(text,))
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*which might"):
        ground_proposal(selected, draft.proposal(selected, rule))


def test_presumption_can_be_rebutted_at_the_stated_standard():
    raw = (
        b"In proceedings for a short delivery, a dispatch entry is presumed to record "
        b"the quantity delivered unless the carrier proves on the balance of probabilities "
        b"that the instrument was defective. The court may use that presumption only to "
        b"assess the shortfall."
    )
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    labels = {node["id"]: node["label"] for node in view.source_map["nodes"]}
    (exception,) = [e for e in view.source_map["edges"] if e["kind"] == "rebuttal"]
    assert "presumed" in labels[exception["source"]]
    assert "carrier proves" in labels[exception["target"]]
    assert "on the balance of probabilities" in labels[exception["target"]]
    assert any("only to assess" in value for value in labels.values())


def test_an_attributed_presumption_does_not_become_a_new_power():
    raw = (
        b"The report states that the judge may presume that the copy was filed; "
        b"but the judge must not make any presumption about its date."
    )
    view = analyze(raw)
    assert "PERMIT:" not in view.diagram
    assert "must not make any presumption" in view.diagram
