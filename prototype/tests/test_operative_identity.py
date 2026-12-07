import pytest
from yuho.analysis import analyze
from yuho.ast import Effect
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source


def _replay(source, *assertions):
    selection = prepare_selection(source)
    draft = Draft()
    roots = tuple(draft.node("effect", text, value=force) for text, force in assertions)
    return ground_proposal(selection, draft.proposal(selection, *roots))


@pytest.mark.parametrize(
    ("text", "expected", "altered"),
    [
        (
            "The panel constituted by the tribunal may issue practice directions "
            "governing how applications must be assigned.",
            "permit",
            "require",
        ),
        (
            "For the purposes of regulation 8, the official appointed by the board "
            "may make rules prescribing how exhibits must be stored.",
            "permit",
            "require",
        ),
        (
            "The appeals board, and the panel established under section 13, may "
            "make regulations concerning the registry.",
            "permit",
            "require",
        ),
        (
            "The licence holder is liable on conviction to a fine not exceeding $500.",
            "state",
            "require",
        ),
        (
            "No appellate panel may make regulations concerning access to sealed records.",
            "prohibit",
            "permit",
        ),
    ],
)
def test_source_supplies_operative_actor_action_and_force(text, expected, altered):
    source = ingest_source("selection", text.encode())
    reading = analyze(source.original_bytes())
    assert reading.validated.artifact.status == "interpreted"
    (effect,) = (
        node for node in reading.validated.artifact.nodes if isinstance(node, Effect)
    )
    assert effect.mode == expected
    assert source.recover_text(effect.anchors[0]) == text[:-1]
    assert _replay(source, (text, expected)).artifact.status == "interpreted"
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION|EVIDENCE_CLAUSE"):
        _replay(source, (text, altered))


def test_embedded_force_cannot_create_its_own_effect():
    text = (
        "The panel designated by the tribunal may make rules governing how "
        "the clerk must retain an exhibit."
    )
    source = ingest_source("selection", text.encode())
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        _replay(
            source, (text, "permit"), ("the clerk must retain an exhibit", "require")
        )


def test_shared_force_stays_with_both_named_bearers():
    text = "The board and the tribunal may make rules concerning review."
    source = ingest_source("selection", text.encode())
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        _replay(source, ("the tribunal may make rules concerning review", "permit"))


def test_repeated_actions_need_their_own_bearer_and_force():
    first = "The board constituted by the council may make rules concerning the café records."
    second = "The tribunal appointed by the council must make rules concerning the café records."
    source = ingest_source("selection", f"{first}\r\n{second}".encode())
    assert _replay(source, (first, "permit"), (second, "require")).artifact.status == (
        "interpreted"
    )
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        _replay(source, (first, "require"), (second, "permit"))
