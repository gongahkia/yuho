import pytest
from yuho.analysis import analyze
from yuho.ast import Conditional, Effect, Qualified
from yuho.diagnostics import CompilerError
from yuho.extract import (
    ExtractionProposal,
    Selection,
    ground_proposal,
    prepare_selection,
)
from yuho.rule_draft import Draft
from yuho.rules import RulesExtractor
from yuho.source import ingest_source


@pytest.mark.parametrize("actor", ["the intake facilitator", "a case steward"])
@pytest.mark.parametrize(
    ("trigger", "action"),
    [
        ("If the application is admissible", "may grant bail"),
        ("Where a complaint is recorded", "may issue a summons"),
        ("On receipt of a notice", "may stay the prosecution"),
    ],
)
def test_procedural_act_supplies_authority_without_an_office_list(
    actor, trigger, action
):
    effect = f"{actor} {action}"
    source = ingest_source("selection", f"{trigger},\r\n{effect}.".encode())
    selection = prepare_selection(source)
    analysis = analyze(source.original_bytes())
    (root,) = analysis.validated.artifact.roots
    nodes = {node.id: node for node in analysis.validated.artifact.nodes}
    rule = nodes[root]
    assert isinstance(rule, Conditional)
    assert source.recover_text(rule.condition.anchors[0]) == trigger
    outcome = nodes[rule.then.to]
    assert isinstance(outcome, Effect) and outcome.mode == "permit"
    assert source.recover_text(outcome.anchors[0]) == effect
    proposal = RulesExtractor().propose(selection)
    _assert_force_reversal_fails(selection, proposal, "require")

    draft = Draft()
    root = draft.node("effect", effect, value="permit")
    with pytest.raises(CompilerError, match="EVIDENCE_CLAUSE|EVIDENCE_SCOPE"):
        ground_proposal(selection, draft.proposal(selection, root))


@pytest.mark.parametrize(
    ("text", "wording", "role"),
    [
        (
            "The case steward has the power to set aside the conviction only if a notice is filed.",
            "The case steward has the power to set aside the conviction",
            Qualified,
        ),
        (
            "Upon receipt of an objection, a case steward has statutory power to request the original packet.",
            "a case steward has statutory power to request the original packet",
            Conditional,
        ),
        (
            "An intake facilitator is authorised to open the envelope only if the signature is verified.",
            "An intake facilitator is authorised to open the envelope",
            Qualified,
        ),
    ],
)
def test_written_grant_stays_on_the_qualified_effect(text, wording, role):
    selection = prepare_selection(ingest_source("selection", text.encode()))
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    nodes = {node.id: node for node in artifact.nodes}
    assert isinstance(nodes[artifact.roots[0]], role)
    (outcome,) = (node for node in artifact.nodes if isinstance(node, Effect))
    assert outcome.mode == "permit"
    assert selection.source.recover_text(outcome.anchors[0]) == wording
    _assert_force_reversal_fails(selection, proposal, "require")


@pytest.mark.parametrize(
    "text",
    [
        "Where the blue handle, the case steward may issue a search warrant.",
        "When the order is recorded, the case steward may issue a search warrant by mistake.",
        "If the switch is activated, the motor has power to lift the lid.",
        "The paint sprayer may release a plume only if the pressure rises.",
        "The workshop coordinator may unseal the parcel only if the label matches.",
        "If the authorisation is recorded, the automated system may issue a summons.",
    ],
)
def test_a_qualified_form_alone_does_not_establish_legal_authority(text):
    assert not any(
        isinstance(node, Effect) and node.mode == "permit"
        for node in analyze(text.encode()).validated.artifact.nodes
    )


def test_clear_scoped_factual_possibility_remains_a_statement():
    source = ingest_source(
        "selection",
        b"If the specimen is repositioned, the retoucher may misread the serial number.",
    )
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    (effect,) = (node for node in artifact.nodes if isinstance(node, Effect))
    assert effect.mode == "state"
    _assert_force_reversal_fails(selection, proposal, "permit")


@pytest.mark.parametrize(
    ("trigger", "wording", "mode"),
    [
        (
            "Where any petition, application or appeal is registered",
            "the case steward may issue a summons",
            "permit",
        ),
        (
            "If a receipt, a certificate, or a warrant is found",
            "the clerk must copy the receipt, certificate or warrant",
            "require",
        ),
        (
            "When the original is attached to an affidavit, application or petition",
            "the case steward may stay the prosecution",
            "permit",
        ),
        (
            "Where a seal, cap or clasp conceals the latch",
            "the intake facilitator may issue a summons",
            "permit",
        ),
    ],
)
def test_fronted_nominal_series_keeps_its_complete_condition(trigger, wording, mode):
    source = ingest_source("selection", f"{trigger},\r\n{wording}.".encode())
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    nodes = {node.id: node for node in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    assert isinstance(rule, Conditional)
    assert source.recover_text(rule.condition.anchors[0]) == trigger
    assert source.recover_text(nodes[rule.condition.to].anchors[0]) == trigger
    effect = nodes[rule.then.to]
    assert isinstance(effect, Effect) and effect.mode == mode
    assert source.recover_text(effect.anchors[0]) == wording
    _assert_force_reversal_fails(selection, proposal, "prohibit")


def test_an_extra_condition_is_not_absorbed_into_a_nominal_series():
    source = (
        "If a notice, certificate or warrant is signed, or if a hearing is listed, "
        "the case steward may issue a summons."
    )
    artifact = analyze(source.encode()).validated.artifact
    assert not any(isinstance(node, Effect) for node in artifact.nodes)


def test_fronted_transitive_test_without_a_list_uses_the_same_force_check():
    source = ingest_source(
        "selection",
        b"If the applicant signs the waiver, the case facilitator may grant bail.",
    )
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    (effect,) = (node for node in artifact.nodes if isinstance(node, Effect))
    assert effect.mode == "permit"
    _assert_force_reversal_fails(selection, proposal, "require")


def _assert_force_reversal_fails(
    selection: Selection, proposal: ExtractionProposal, mode: str
):
    changed = tuple(
        node.model_copy(update={"value": mode}) if node.kind == "effect" else node
        for node in proposal.nodes
    )
    with pytest.raises(
        CompilerError, match="EVIDENCE_CLAUSE|EVIDENCE_SCOPE|EVIDENCE_ASSERTION"
    ):
        ground_proposal(selection, proposal.model_copy(update={"nodes": changed}))
