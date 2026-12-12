import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.source import ingest_source


def edges(view, relation):
    nodes = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    return [
        (nodes[e["source"]], nodes[e["target"]])
        for e in view.source_map["edges"]
        if e["kind"] == relation
    ]


_FIRST = "a forged receipt"
_LAST = "an unsealed ledger"
_TEST = "if it considers this necessary for the inquiry"


@pytest.mark.parametrize("separator", [" ", "\n", "\r\n", "\u00a0"])
def test_a_written_discretion_after_a_list_keeps_its_inserted_test(separator):
    guard = f"If the appeal concerns either —{separator}(a) {_FIRST}; or{separator}(b) {_LAST},"
    lead = "the tribunal may"
    action = "direct the production of a certified copy."
    consequence = f"{lead}, {_TEST}, {action}"
    text = guard + separator + consequence
    view = analyze(text.encode())
    assert edges(view, "decision_test") == [(f"PERMIT: {lead}", _TEST)]
    assert edges(view, "action") == [(f"PERMIT: {lead}", action)]
    members = edges(view, "list_member")
    assert all("Alternatives" in source for source, _ in members)
    assert [target for _, target in members] == [_FIRST, _LAST]
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    quoted = (lead, action)
    effect = draft.node("effect", lead, excerpts=quoted, value="permit")
    rule = guarded(draft, leaf(draft, guard), effect, quoted, excerpts=(text,))
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*if it considers"):
        ground_proposal(selection, draft.proposal(selection, rule))


@pytest.mark.parametrize("space", [" ", "\r\n", "\u00a0"])
def test_offence_verdict_after_list_keeps_the_last_limbs_conduct_separate(space):
    text = (
        "Any keeper of a café who — (a) knowingly conceals a notice; "
        f"(b) knowingly alters a return; or (c) aids any{space}such concealment or alteration, "
        "shall be guilty of an offence and shall be liable on conviction "
        "to a fine not exceeding 50 coins or to imprisonment for a term not exceeding one day."
    )
    view = analyze(text.encode())
    assert [item for _, item in edges(view, "list_member")] == [
        "knowingly conceals a notice",
        "knowingly alters a return",
        "aids any such concealment or alteration",
    ]
    assert len(edges(view, "on_conviction")) == 1
    assert len(edges(view, "scope_note")) == 1
    (note,) = [n for n in view.source_map["nodes"] if n["kind"] == "scope_note"]
    assert [text.encode()[a["start"] : a["end"]].decode() for a in note["anchors"]] == [
        "knowingly",
        "knowingly",
        f"aids any{space}such concealment or alteration",
    ]
    assert "not exceeding 50 coins" in view.diagram


def test_a_scoped_definition_keeps_the_subsection_controlling_its_application():
    text = (
        "(1) If the appeal concerns either — (a) a forged receipt; or (b) an unsealed ledger, "
        "the tribunal may, if it considers this necessary, direct the production of a copy.\n"
        "(2) In this section and section 7A but subject to subsection (1), "
        "“copy” means a record bearing the seal of the registrar."
    )
    view = analyze(text.encode())
    ((definition, subject),) = edges(view, "subject_to")
    assert "copy" in definition and "tribunal may" in subject
    assert "and section 7A" in view.diagram
    assert "seal of the registrar" in view.diagram
