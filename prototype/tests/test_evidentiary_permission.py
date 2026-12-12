import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source


def test_party_can_make_a_showing_only_about_the_qualified_decision():
    who = "Either party to a hearing"
    first = "which is relevant under section 4"
    second = "and which has been proved by the respondent"
    text = (
        f"{who} may show that an order {first}, {second}, was issued without authority "
        "or was obtained by fraud or collusion."
    )
    view = analyze(text.encode())
    assert view.validated.artifact.status == "interpreted"
    labels = {node["id"]: node["label"] for node in view.source_map["nodes"]}
    targets = {labels[e["target"]] for e in view.source_map["edges"]}
    assert first in targets and second in targets
    assert any("PERMIT" in label and "may show" in label for label in labels.values())
    assert not any("STATE" in label for label in labels.values())
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    pieces = tuple(text.split(f", {second},"))
    root = draft.node(
        "effect", pieces[0], value="permit", excerpts=(pieces[0], pieces[1].strip())
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*proved by"):
        ground_proposal(selection, draft.proposal(selection, root))


def test_permission_exception_and_the_power_to_decide_have_different_owners():
    decision_maker = "the keeper of the register"
    prohibition = (
        "No person is permitted to copy an entry, or to give any extract from it, "
        f"except with the permission of {decision_maker}"
    )
    power = "may give or withhold such permission as the keeper thinks fit"
    control = "subject to the control of the board."
    text = f"{prohibition}, who {power}, {control}"
    view = analyze(text.encode())
    assert view.validated.artifact.status == "interpreted"
    nodes = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    (control_link,) = [
        e for e in view.source_map["edges"] if nodes[e["target"]] == control
    ]
    assert power in nodes[control_link["source"]]
    assert sum("PERMIT:" in n for n in nodes.values()) == 1
    assert any("PROHIBIT:" in n for n in nodes.values())
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    ban = draft.node("effect", prohibition, value="prohibit")
    permission = draft.node(
        "effect", power, value="permit", excerpts=(decision_maker, power)
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*control of the board"):
        ground_proposal(selection, draft.proposal(selection, ban, permission))


def test_no_grant_to_the_subject_of_a_report():
    text = (
        b"A party to an appeal says the witness may show that an order which is relevant, "
        b"and which has been filed, was altered or was obtained improperly."
    )
    assert "PERMIT:" not in analyze(text).diagram
