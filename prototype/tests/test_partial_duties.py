import pytest
from yuho.analysis import analyze
from yuho.ast import Conditional, Effect, Issue
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.graph import project_for_rendering
from yuho.rule_draft import Draft
from yuho.source import ingest_source

CRITERION = "the witness is present or the seal is intact and the form is accepted"


@pytest.mark.parametrize(
    ("separator", "body", "mode"),
    [
        (" and,\r\n", f"unless {CRITERION}, must file the original.", "require"),
        ("; and ", f"if {CRITERION}, the keeper must release the exhibit.", "prohibit"),
        (".\r\n", f"When {CRITERION}, the keeper must release the exhibit.", "require"),
        (
            " and ",
            f"the keeper must, unless {CRITERION}, release the exhibit.",
            "require",
        ),
        (". ", f"The keeper must, unless {CRITERION}, release the exhibit.", "require"),
    ],
)
def test_preserves_first_duty_and_places_warning_with_second(separator, body, mode):
    trigger = "When the registrar has signed"
    first = (
        "the clerk must not open the café exhibit"
        if mode == "prohibit"
        else "the clerk must log the café exhibit"
    )
    text = f"{trigger}, {first}{separator}{body}"
    result = analyze(text.encode())
    artifact = result.validated.artifact
    assert artifact.status == "partial"
    nodes = {n.id: n for n in artifact.nodes}
    statement, issue = (nodes[id_] for id_ in artifact.roots)
    assert isinstance(statement, Conditional)
    assert isinstance(issue, Issue) and "grouping remains unresolved" in issue.reason
    effect = nodes[statement.then.to]
    assert isinstance(effect, Effect) and effect.mode == mode
    (source,) = artifact.sources
    assert [source.recover_text(a) for a in effect.anchors] == [first]
    assert [source.recover_text(a) for a in nodes[statement.condition.to].anchors] == [
        trigger
    ]
    assert [source.recover_text(a) for a in issue.anchors] == [body]
    graph = project_for_rendering(result.validated)
    by_id = {n.id: n for n in graph.nodes}
    quotes = [e for e in graph.edges if e.kind == "withheld_quote"]
    assert {e.label for e in quotes} == {
        "withheld second statement",
        "unresolved qualification",
    }
    for edge in quotes:
        assert edge.source == f"n_{issue.id}"
        target = by_id[edge.target]
        assert target.kind == "withheld_quote"
        assert edge.anchors == target.anchors
        assert target.label == source.recover_text(edge.anchors[0])
    assert result.diagram == analyze(text.encode()).diagram
    assert result.source_map == analyze(text.encode()).source_map


@pytest.mark.parametrize(
    ("text", "qualifier"),
    [
        (
            "A clerk must log the record and the keeper must lock the box when the bell sounds.",
            "when the bell sounds",
        ),
        (
            "A clerk must log the record and, unless the preceding duty is suspended, the keeper must lock the box.",
            "unless the preceding duty is suspended",
        ),
    ],
)
def test_shared_or_backward_qualification_never_turns_a_duty_unconditional(
    text, qualifier
):
    result = analyze(text.encode())
    assert result.validated.artifact.status == "ambiguous"
    (issue,) = result.validated.artifact.nodes
    assert isinstance(issue, Issue)
    graph = project_for_rendering(result.validated)
    wording = {
        "A clerk must log the record",
        "the keeper must lock the box",
        qualifier,
    }
    if qualifier.startswith("when"):
        wording.add("and")
    assert {
        node.label for node in graph.nodes if node.kind == "withheld_quote"
    } == wording
    assert all(node.kind != "effect" for node in graph.nodes)

    source = prepare_selection(result.validated.artifact.sources[0])
    draft = Draft()
    first = draft.node("effect", "A clerk must log the record", value="require")
    remainder = text[text.index(" and") :]
    warning = draft.node("issue", remainder, value="ambiguous", reason="Unknown scope")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(source, draft.proposal(source, first, warning))


def test_replay_cannot_drop_a_clear_dutys_guard_or_understate_the_withheld_scope():
    trigger = "When the seal is broken"
    first = "a clerk must log the request"
    qualifier = f"unless {CRITERION}"
    remainder = f"{qualifier}, the keeper must transfer the record."
    text = f"{trigger}, {first} and, {remainder}"
    selection = prepare_selection(ingest_source("selection", text.encode()))
    for missing_guard, issue_text in ((True, remainder), (False, qualifier)):
        draft = Draft()
        effect = draft.node("effect", first, value="require")
        if missing_guard:
            retained = effect
        else:
            guard = draft.node("atom", trigger)
            retained = draft.node("conditional", trigger, excerpts=(trigger, first))
            draft.link(retained, "when", guard, trigger)
            draft.link(retained, "then", effect, first)
        issue = draft.node(
            "issue", issue_text, value="ambiguous", reason="Scope unclear"
        )
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
            ground_proposal(selection, draft.proposal(selection, retained, issue))


def test_clipped_local_qualification_is_visible_without_inventing_a_second_duty():
    text = "The registrar must log the exhibit and, unless"
    result = analyze(text.encode())
    assert result.validated.artifact.status == "partial"
    assert any(
        isinstance(n, Issue) and n.status == "unsupported"
        for n in result.validated.artifact.nodes
    )
    graph = project_for_rendering(result.validated)
    (quote,) = (n for n in graph.nodes if n.kind == "withheld_quote")
    assert quote.label == "unless"
    assert graph.sources[0].recover_text(quote.anchors[0]) == "unless"
    assert not any(e.label == "withheld second statement" for e in graph.edges)


def test_a_clear_local_exception_keeps_its_interpreted_result():
    text = (
        "When the file is signed, the registrar must log the exhibit and, "
        "unless the seal is broken, must return the exhibit."
    )
    result = analyze(text.encode())
    assert result.validated.artifact.status == "interpreted"
    assert (
        len([e for e in result.source_map["edges"] if e["kind"] == "exception_to"]) == 1
    )


@pytest.mark.parametrize("termination", ["unless", "if the", "only if the notice is"])
def test_separate_modal_sentence_with_clipped_tail_keeps_the_complete_sibling(
    termination,
):
    first = "The registrar must catalogue the exhibits."
    second = f"The interpreter must provide the translation {termination}"
    text = first + "\r\n" + second
    result = analyze(text.encode())
    assert result.validated.artifact.status == "partial"
    graph = project_for_rendering(result.validated)
    quotes = [n.label for n in graph.nodes if n.kind == "withheld_quote"]
    assert quotes == ["The interpreter must provide the translation", termination]
    assert any(n.label == "REQUIRE: " + first[:-1] for n in graph.nodes)
    selection = prepare_selection(graph.sources[0])
    draft = Draft()
    effect = draft.node("effect", first, value="require")
    issue = draft.node(
        "issue", second, value="ambiguous", reason="Incomplete qualifier."
    )
    assert (
        ground_proposal(
            selection, draft.proposal(selection, effect, issue)
        ).artifact.status
        == "partial"
    )


def test_authorisation_at_the_end_of_alternatives_is_never_assumed_local():
    text = (
        "The marshal may seal the ticket or the warden may inspect the crate "
        "with written consent of the coroner."
    )
    result = analyze(text.encode())
    assert result.validated.artifact.status == "ambiguous"
    graph = project_for_rendering(result.validated)
    assert {n.label for n in graph.nodes if n.kind == "withheld_quote"} == {
        "The marshal may seal the ticket",
        "the warden may inspect the crate",
        "or",
        "with written consent of the coroner",
    }


def test_a_single_unresolved_condition_exposes_the_exact_nonassertive_context():
    text = f"The keeper must return the exhibit if {CRITERION}."
    result = analyze(text.encode())
    assert result.validated.artifact.status == "ambiguous"
    graph = project_for_rendering(result.validated)
    assert {n.label for n in graph.nodes if n.kind == "withheld_quote"} == {
        "The keeper must return the exhibit",
        f"if {CRITERION}",
    }
