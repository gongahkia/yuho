import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.source import ingest_source


@pytest.mark.parametrize("separator", ["\r\n", " "])
def test_extension_request_window_stays_on_the_applicant(separator):
    event = "When a licence expires"
    obligation = (
        "the operator must return the seal to the clerk within six days after expiry."
    )
    application = "If the operator applies"
    time = "before expiry,"
    extension = "the clerk may extend the return period once by up to two days."
    status = "A pending application does not suspend the return period."
    first = f"{event}, {obligation}"
    second = f"{application} {time} {extension}"
    raw = f"7.—(1) {first}{separator}(2) {second}{separator}(3) {status}".encode()
    selection = prepare_selection(ingest_source("selection", raw))

    def replay(moved):
        draft = Draft()
        duty = draft.node("effect", obligation, value="require")
        opening = guarded(
            draft, leaf(draft, event), duty, (obligation,), excerpts=(first,)
        )
        test = application if moved else f"{application} {time}"
        outcome = (time, extension) if moved else (extension,)
        effect = draft.node("effect", extension, value="permit", excerpts=outcome)
        change = guarded(draft, leaf(draft, test), effect, outcome, excerpts=(second,))
        pending = draft.node("effect", status, value="state")
        return draft.proposal(selection, opening, change, pending)

    assert ground_proposal(selection, replay(False)).artifact.status == "interpreted"
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*condition.*before expiry"):
        ground_proposal(selection, replay(True))

    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    mapping = view.source_map
    labels = {n["id"]: n["label"] for n in mapping["nodes"]}
    (trigger,) = [e for e in mapping["edges"] if "applies" in labels[e["target"]]]
    assert "before expiry" in labels[trigger["target"]]
    assert "clerk may" in labels[trigger["source"]]
    assert "does not suspend" in view.diagram
    assert "once by up to two days" in view.diagram


def test_a_deadline_after_the_comma_can_belong_to_the_decision():
    raw = (
        b"If the tenant applies, the board may extend the tenancy before expiry.\n"
        b"A pending application does not suspend the notice period."
    )
    view = analyze(raw)
    labels = [n["label"] for n in view.source_map["nodes"]]
    assert any("extend" in s and "before expiry" in s for s in labels)
    assert not any("applies" in s and "before expiry" in s for s in labels)


def test_a_possible_mechanical_response_is_not_permission():
    raw = b"If the power fails, the sensor may send a signal within a minute."
    assert "PERMIT:" not in analyze(raw).diagram
