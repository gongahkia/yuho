import pytest

from yuho.analysis import analyze
from yuho.ast import Conditional, Effect, Issue
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rules import RulesExtractor
from yuho.source import ingest_source

_LIST = (
    "When the notice is signed, the clerk must —\r\n"
    "  (a) record the café date;\r\n"
    "  (b) if the judge is present or the office is open and the witness is ready, seal the receipt; and\r\n"
    "  (c) deliver the notice."
)


@pytest.mark.parametrize("numbered", [False, True])
def test_retains_local_actions_with_their_shared_guard(numbered):
    text = (
        f"(1) {_LIST}\r\n(2) The officer must retain the file." if numbered else _LIST
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "partial"
    (source,) = artifact.sources
    by_id = {node.id: node for node in artifact.nodes}
    assert len(artifact.roots) == (4 if numbered else 3)
    first, held, last = (by_id[key] for key in artifact.roots[:3])
    assert isinstance(held, Issue)
    assert source.recover_text(held.anchors[0]).startswith(
        "(b) if the judge is present"
    )
    for rule, expected in [
        (first, "record the café date"),
        (last, "deliver the notice"),
    ]:
        assert isinstance(rule, Conditional)
        assert (
            source.recover_text(rule.condition.anchors[0])
            == "When the notice is signed"
        )
        effect = by_id[rule.then.to]
        assert isinstance(effect, Effect) and effect.mode == "require"
        assert [source.recover_text(anchor) for anchor in effect.anchors] == [
            "the clerk must",
            expected,
        ]


def test_replay_cannot_omit_a_retained_actions_shared_condition():
    source = ingest_source("selection", _LIST.encode())
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    rule, *other_roots = proposal.roots
    children = {link.role: link.to for link in proposal.links if link.owner == rule}
    dropped = {rule, children["when"]}
    unsafe = proposal.model_copy(
        update={
            "roots": (children["then"], *other_roots),
            "nodes": tuple(node for node in proposal.nodes if node.id not in dropped),
            "links": tuple(
                link for link in proposal.links if link.owner not in dropped
            ),
        }
    )
    with pytest.raises(CompilerError, match="shared conditions"):
        ground_proposal(selection, unsafe)


def test_replay_cannot_invent_an_effect_from_a_shared_modal_alone():
    source = ingest_source("selection", _LIST.encode())
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    effect = next(node for node in proposal.nodes if node.kind == "effect")
    extra = effect.model_copy(update={"id": "extra", "evidence": effect.evidence[:1]})
    unsafe = proposal.model_copy(
        update={
            "roots": (*proposal.roots, extra.id),
            "nodes": (*proposal.nodes, extra),
        }
    )
    with pytest.raises(CompilerError, match="shared conditions"):
        ground_proposal(selection, unsafe)


def test_does_not_distribute_a_disjunctive_list_or_an_unresolved_shared_proviso():
    alternative = _LIST.replace("receipt; and", "receipt; or")
    common_proviso = _LIST.replace(
        "deliver the notice.",
        "deliver the notice,\r\nprovided that the judge approves or the clerk agrees and the witness signs.",
    )
    for text in (alternative, common_proviso):
        result = analyze(text.encode()).validated.artifact
        assert result.status in {"ambiguous", "unsupported"}
        assert all(isinstance(node, Issue) for node in result.nodes)


@pytest.mark.parametrize(
    "action",
    [
        "cancel the duties imposed above",
        "revoke the obligation to record the date",
        "deliver the notice, with the approval of the Minister",
    ],
)
def test_unresolved_branch_potentially_affecting_an_earlier_duty_blocks_recovery(
    action,
):
    text = (
        "The clerk must —\n"
        "(a) record the date; and\n"
        f"(b) if the office is closed or the judge is absent and the seal is missing, {action}."
    )
    result = analyze(text.encode()).validated.artifact
    assert result.status in {"ambiguous", "unsupported"}
    assert all(isinstance(node, Issue) for node in result.nodes)


def test_numbered_mixed_condition_stays_local_to_the_statement_it_governs():
    text = (
        "(1) The keeper must record the café notice.\n"
        "(2) If the court is closed or the judge is absent and the witness is ready, the officer must deliver the file.\n"
        "(3) The attendant must seal the ledger."
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "partial"
    by_id = {node.id: node for node in artifact.nodes}
    assert [by_id[key].kind for key in artifact.roots] == ["effect", "issue", "effect"]


def test_nonlimiting_intro_does_not_erase_the_cited_duty():
    text = (
        "(1) The registrar must retain the café ledger.\n"
        "(2) Without limiting subsection (1), such officers must —\n"
        "  (a) act in accordance with whatever order prevails; or\n"
        "  (b) if a party objects, seal the papers."
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "partial"
    by_id = {node.id: node for node in artifact.nodes}
    assert [by_id[key].kind for key in artifact.roots] == ["effect", "issue"]
    assert "Without limiting subsection (1)" in artifact.sources[0].recover_text(
        by_id[artifact.roots[1]].anchors[0]
    )


def test_proceeding_remedy_does_not_erase_the_separately_stated_permission():
    text = (
        "(1) The applicant may lodge a claim (called in this section the proceeding).\n"
        "(2) In those proceedings, if the tribunal approves the claim, "
        "the tribunal may award such compensation as the tribunal may, "
        "taking all the circumstances into consideration, consider just."
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "partial"
    by_id = {node.id: node for node in artifact.nodes}
    permission, held = (by_id[key] for key in artifact.roots)
    assert isinstance(permission, Effect) and permission.mode == "permit"
    assert isinstance(held, Issue)


@pytest.mark.parametrize(
    "trigger", ["When the registrar returns the exhibit", "Upon signing the receipt"]
)
@pytest.mark.parametrize("prefix", ["", "33.—", "33.—(2) "])
def test_fronted_event_conditions_are_grounded(trigger, prefix):
    text = f"{prefix}{trigger}, the clerk must enter the time in the café ledger."
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)
    result = analyze(text.encode()).validated.artifact
    assert result.status == "interpreted"
    by_id = {node.id: node for node in result.nodes}
    (rule_id,) = result.roots
    rule = by_id[rule_id]
    assert isinstance(rule, Conditional)
    assert source.recover_text(rule.condition.anchors[0]) == trigger

    proposal = RulesExtractor().propose(selection)
    effect = next(node for node in proposal.nodes if node.kind == "effect")
    unsafe = proposal.model_copy(
        update={
            "roots": (effect.id,),
            "nodes": (effect,),
            "links": (),
        }
    )
    with pytest.raises(CompilerError, match="written trigger"):
        ground_proposal(selection, unsafe)


def test_recording_duty_survives_an_independent_unresolved_release_permission():
    text = (
        "On returning the reel, the attendant must record its condition in the log.\r\n\r\n"
        "The custodian may release a certified copy under whichever undertaking is sufficient."
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "partial"
    nodes = {node.id: node for node in artifact.nodes}
    duty, held = (nodes[key] for key in artifact.roots)
    assert isinstance(duty, Conditional)
    assert isinstance(held, Issue)
    assert (
        artifact.sources[0].recover_text(duty.condition.anchors[0])
        == "On returning the reel"
    )
    assert (
        artifact.sources[0]
        .recover_text(held.anchors[0])
        .startswith("The custodian may release")
    )

    wider = text.replace(
        "The custodian", "Except where directed otherwise, the custodian"
    )
    affected = analyze(wider.encode()).validated.artifact
    assert affected.status in {"unsupported", "ambiguous"}


@pytest.mark.parametrize("note", ["", "\r\n\r\n[remainder of paragraph (c) missing]"])
def test_clipped_final_action_retains_the_previous_conjuncts_with_the_trigger(note):
    lead = "When the court seals the packet"
    text = (
        f"{lead}, the clerk must —\r\n"
        "(a) record the café reference;\r\n"
        "(b) retain the original; and\r\n"
        f"(c) deliver a copy to{note}"
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "partial"
    nodes = {node.id: node for node in artifact.nodes}
    first, second, held = (nodes[key] for key in artifact.roots)
    assert isinstance(held, Issue) and held.status == "unsupported"
    assert (
        artifact.sources[0].recover_text(held.anchors[0])
        == f"(c) deliver a copy to{note}"
    )
    for rule in (first, second):
        assert isinstance(rule, Conditional)
        assert artifact.sources[0].recover_text(rule.condition.anchors[0]) == lead
