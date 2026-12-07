import pytest
from yuho.analysis import analyze
from yuho.ast import Atom, Conditional, Effect, Not, Qualified, Reference, SubjectTo
from yuho.diagnostics import CompilerError
from yuho.extract import (
    ExtractionProposal,
    Selection,
    ground_proposal,
    prepare_selection,
)
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rules import RulesExtractor
from yuho.source import ingest_source


@pytest.mark.parametrize(
    ("condition", "leading"),
    [
        ("the café log states that the guard may open the gate", True),
        ("the magistrate has found that the seal was broken", True),
        (
            "the report records “The search may proceed, unless the seal is missing.”",
            False,
        ),
    ],
)
def test_report_stays_whole_on_the_actual_effect(condition: str, leading: bool):
    action = "the clerk must preserve the transcript"
    if leading:
        wording = f"If {condition},\r\n{action}."
    else:
        action = action.capitalize()
        wording = f"{action} only if\u00a0{condition}."

    selection = _selection(wording)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    nodes = {node.id: node for node in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    if leading:
        assert isinstance(rule, Conditional)
        guard = nodes[rule.condition.to]
    else:
        assert isinstance(rule, Qualified)
        negate = next(node for node in nodes.values() if isinstance(node, Not))
        guard = nodes[negate.operand.to]
    assert isinstance(guard, Atom)
    assert any(condition in selection.source.recover_text(a) for a in guard.anchors)
    (effect,) = (node for node in nodes.values() if isinstance(node, Effect))
    assert effect.mode == "require"
    assert selection.source.recover_text(effect.anchors[0]) == action
    _reject_new_force(selection, proposal)


def test_grounding_rejects_replacing_report_with_its_content():
    content = "the gate may be opened"
    condition = f"the log states that {content}"
    action = "the clerk must preserve the transcript"
    text = f"If {condition}, {action}."
    selection = _selection(text)
    draft = Draft()
    operative = draft.node("effect", action, value="require")
    root = guarded(
        draft, (leaf(draft, content)[0], (f"If {condition}",)), operative, (action,)
    )
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        ground_proposal(selection, draft.proposal(selection, root))

    # Contiguous evidence from the report also cannot support its own root.
    inner = draft.node("effect", content, value="permit")
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        ground_proposal(selection, draft.proposal(selection, root, inner))


def test_edge_can_cite_the_complete_report_without_repeating_the_connector():
    condition = "the entry states “The permit may be revoked.”"
    action = "the clerk must archive the entry"
    selection = _selection(f"If {condition}, {action}.")
    draft = Draft()
    effect = draft.node("effect", action, value="require")
    root = guarded(draft, leaf(draft, condition), effect, (action,))
    proposal = draft.proposal(selection, root)
    assert ground_proposal(selection, proposal).artifact.status == "interpreted"
    _reject_new_force(selection, proposal)


def test_condition_cannot_be_reassigned_to_the_next_sentence():
    condition = "If the record certifies that the packet was opened"
    text = (
        f"{condition}, the registrar must seal an envelope. "
        "The judge shall examine the warrant."
    )
    selection = _selection(text)
    draft = Draft()
    action = "The judge shall examine the warrant"
    effect = draft.node("effect", action, value="require")
    root = guarded(draft, leaf(draft, condition), effect, (action,))
    with pytest.raises(CompilerError, match="reported or cited condition"):
        ground_proposal(selection, draft.proposal(selection, root))


def test_cited_condition_owns_the_reference():
    action = "the court may grant bail"
    citation = "section 9(2)"
    test = f"the requirements of {citation} are met"
    selection = _selection(f"If {test}, {action}.")
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    nodes = {node.id: node for node in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, Atom)
    (link,) = guard.references
    reference = nodes[link.to]
    assert isinstance(reference, Reference) and reference.target is None
    assert selection.source.recover_text(reference.anchors[0]) == citation
    _reject_new_force(selection, proposal)

    draft = Draft()
    effect = draft.node("effect", action, value="permit")
    root = guarded(draft, leaf(draft, f"If {test}"), effect, (action,))
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        ground_proposal(selection, draft.proposal(selection, root))


@pytest.mark.parametrize("leading", [True, False])
def test_subject_to_qualifies_the_effect_but_a_locator_stays_a_mention(leading: bool):
    source = (
        "Subject to section 11, the registrar must retain the notice."
        if leading
        else "The registrar must retain the notice subject to section 11."
    )
    selection = _selection(source)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    (modifier,) = (node for node in artifact.nodes if isinstance(node, SubjectTo))
    ref = next(n for n in artifact.nodes if n.id == modifier.reference.to)
    assert isinstance(ref, Reference) and ref.target is None
    _reject_new_force(selection, proposal)

    plain = analyze(b"The registrar must retain the notice under section 11.")
    plain_nodes = plain.validated.artifact.nodes
    assert not any(isinstance(node, SubjectTo) for node in plain_nodes)
    (effect,) = (node for node in plain_nodes if isinstance(node, Effect))
    assert len(effect.references) == 1


def test_quotation_does_not_supply_an_operative_reference():
    text = (
        "If the notice states “Section 14 applies, but only if the port is closed.”, "
        "the clerk must retain the notice."
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    assert not any(isinstance(node, Reference) for node in artifact.nodes)


def test_report_and_independent_neighbor_keep_separate_force():
    text = (
        "If the inspector reports “the keeper may reopen the gate”, the bailiff must lock the hatch. "
        "The clerk must record each visit."
    )
    selection = _selection(text)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    nodes = {node.id: node for node in artifact.nodes}
    first, second = (nodes[root] for root in artifact.roots)
    assert isinstance(first, Conditional)
    assert isinstance(second, Effect) and second.mode == "require"
    assert (
        selection.source.recover_text(second.anchors[0])
        == "The clerk must record each visit"
    )
    assert isinstance(nodes[first.condition.to], Atom)
    first_effect = nodes[first.then.to]
    assert isinstance(first_effect, Effect) and first_effect.mode == "require"
    for target in (first.then.to, second.id):
        mutated = tuple(
            node.model_copy(update={"value": "permit"}) if node.id == target else node
            for node in proposal.nodes
        )
        with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
            ground_proposal(selection, proposal.model_copy(update={"nodes": mutated}))


@pytest.mark.parametrize(
    ("text", "citation", "modifier"),
    [
        (
            "Subject to regulation 12(2), the clerk must retain the notice.",
            "regulation 12(2)",
            True,
        ),
        (
            "If the requirements in rule 9A are satisfied, the judge may grant bail.",
            "rule 9A",
            False,
        ),
    ],
)
def test_explicit_dependency_accepts_other_provision_labels(text, citation, modifier):
    selection = _selection(text)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    assert artifact.status == "interpreted"
    (reference,) = (node for node in artifact.nodes if isinstance(node, Reference))
    assert selection.source.recover_text(reference.anchors[0]) == citation
    assert reference.target is None
    assert any(isinstance(node, SubjectTo) for node in artifact.nodes) == modifier
    _reject_new_force(selection, proposal)


def _selection(text: str) -> Selection:
    return prepare_selection(ingest_source("selection", text.encode()))


def _reject_new_force(selection: Selection, proposal: ExtractionProposal) -> None:
    changed = tuple(
        node.model_copy(update={"value": "prohibit"}) if node.kind == "effect" else node
        for node in proposal.nodes
    )
    with pytest.raises(CompilerError, match="EVIDENCE_(?:ASSERTION|CLAUSE)"):
        ground_proposal(selection, proposal.model_copy(update={"nodes": changed}))
