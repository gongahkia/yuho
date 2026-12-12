import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source


def _targets(result, label):
    nodes = {n["id"]: n["label"] for n in result.source_map["nodes"]}
    return [
        (nodes[e["source"]], nodes[e["target"]])
        for e in result.source_map["edges"]
        if e["kind"] == label
    ]


@pytest.mark.parametrize("line", [" ", "\n", "\r\n"])
def test_the_same_purpose_can_govern_a_duty_and_a_discretion(line):
    purpose = "For the purpose of preparing a register"
    lead = f"{purpose}, the tribunal"
    first = "must ascertain, as far as possible, the names of the traders"
    second = "may issue notices fixing a day for objections."
    text = f"{lead} —{line}(a) {first}; and{line}(b) {second}"
    result = analyze(text.encode())
    assert {a.split(":")[0] for a, _ in _targets(result, "who")} == {
        "REQUIRE",
        "PERMIT",
    }
    assert [b for _, b in _targets(result, "who")] == ["the tribunal"] * 2
    assert [b for _, b in _targets(result, "purpose")] == [purpose] * 2
    assert "as far as possible" in result.diagram
    selection = prepare_selection(ingest_source("selection", text.encode()))

    def replay(context):
        draft = Draft()
        one = draft.node("effect", first, value="require", excerpts=(lead, first))
        two = draft.node("effect", second, value="permit", excerpts=(context, second))
        return ground_proposal(selection, draft.proposal(selection, one, two))

    replay(lead)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*purpose"):
        replay("the tribunal")


def test_conviction_assessment_stays_on_both_measures():
    trigger = "If the court is satisfied on conviction that the permit was altered"
    text = (
        f"{trigger}, the court — (a) must order the permit to be surrendered; "
        "and (b) may disqualify the offender for a period not exceeding one year."
    )
    view = analyze(text.encode())
    assert [b for _, b in _targets(view, "when")] == [trigger] * 2
    assert "must order" in view.diagram and "may disqualify" in view.diagram
    assert "not exceeding one year" in view.diagram


def test_disjunctive_powers_do_not_become_independent_duties():
    text = (
        "For the purpose of preparing a register, the tribunal — "
        "(a) must notify each trader; or (b) must post a notice."
    )
    assert not _targets(analyze(text.encode()), "who")


def test_a_reported_subject_cannot_become_the_shared_actor():
    text = (
        "The notice states that the court — (a) must issue a receipt; "
        "and (b) may inspect a document."
    )
    assert not _targets(analyze(text.encode()), "who")


def test_a_later_discretion_does_not_replace_the_base_conviction_requirement():
    text = (
        "A collector who charges for admission is liable on conviction to a fine "
        "not exceeding 60 coins. If the court is satisfied on conviction that "
        "the collector used a seal, the court — (a) must order the surrender of "
        "the seal; and (b) may order payment of costs."
    )
    result = analyze(text.encode())
    ((liability, trigger),) = _targets(result, "only_on_conviction")
    assert "liable" in liability and trigger == "on conviction"
    assert _targets(result, "sanction") == [
        (liability, "to a fine not exceeding 60 coins.")
    ]
    assert not any(a == liability for a, _ in _targets(result, "when"))
    assert len(_targets(result, "when")) == 2
