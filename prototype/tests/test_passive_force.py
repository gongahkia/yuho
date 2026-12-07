import pytest
from yuho.analysis import analyze
from yuho.ast import Atom, Effect, ExceptionModifier, Issue, Not, Qualified
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, except_when, leaf
from yuho.rules import RulesExtractor
from yuho.source import ingest_source


@pytest.mark.parametrize(
    ("action", "when", "cue", "mode", "leading"),
    [
        (
            "No proceeding is to be commenced",
            "the written consent of the court",
            "without",
            "prohibit",
            False,
        ),
        (
            "The packet is not to be opened",
            "with the leave of the judge",
            "except",
            "prohibit",
            False,
        ),
        (
            "A notice is to be served on the accused",
            "the registrar directs otherwise",
            "Unless",
            "require",
            True,
        ),
        (
            "The notice is prohibited from being copied",
            "the consent of the court",
            "without",
            "prohibit",
            False,
        ),
        (
            "A recording is permitted to be copied",
            "the court forbids copying",
            "unless",
            "permit",
            False,
        ),
    ],
)
def test_passive_force_stays_on_the_action_qualified_by_its_exception(
    action, when, cue, mode, leading
):
    exception = f"{cue} {when}"
    text = f"{exception},\r\n{action}." if leading else f"{action}\u00a0{exception}."
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)

    def replay(force):
        draft = Draft()
        effect = draft.node("effect", action, value=force)
        root = except_when(
            draft,
            effect,
            exception,
            leaf(draft, when),
            target_evidence=(action,),
            excerpts=(text,),
        )
        return ground_proposal(selection, draft.proposal(selection, root))

    assert replay(mode).artifact.status == "interpreted"
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION.*written legal force"):
        replay("require" if mode != "require" else "permit")
    result = analyze(source.original_bytes())
    artifact = result.validated.artifact
    by_id = {node.id: node for node in artifact.nodes}
    rule = by_id[artifact.roots[0]]
    assert isinstance(rule, Qualified)
    effect = by_id[rule.target.to]
    modifier = by_id[rule.modifiers[0].to]
    assert isinstance(effect, Effect) and effect.mode == mode
    assert source.recover_text(effect.anchors[0]) == action
    assert isinstance(modifier, ExceptionModifier) and modifier.target.to == effect.id
    condition = by_id[modifier.condition.to]
    assert isinstance(condition, Atom)
    assert source.recover_text(condition.anchors[0]) == when


@pytest.mark.parametrize(
    ("text", "mode"),
    [
        ("The notice is to be served on the accused.", "require"),
        ("The café register was signed by the clerk.", "state"),
        ("A notice is deemed to be valid.", "state"),
        ("The notice is admissible in evidence to prove service.", "state"),
        ("The notice is to be received as evidence of service.", "require"),
    ],
)
def test_passive_form_does_not_determine_legal_force_on_its_own(text, mode):
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)
    result = analyze(source.original_bytes()).validated.artifact
    (effect,) = result.nodes
    assert isinstance(effect, Effect) and effect.mode == mode

    draft = Draft()
    bad = draft.node("effect", text[:-1], value="permit")
    with pytest.raises(
        CompilerError, match="EVIDENCE_ASSERTION|EVIDENCE_CLAUSE|EVIDENCE_SCOPE"
    ):
        ground_proposal(selection, draft.proposal(selection, bad))


@pytest.mark.parametrize(
    "text",
    [
        b"The applicant is not required to be interviewed.",
        b"No copy is required to be filed.",
    ],
)
def test_absence_of_a_duty_is_not_a_passive_prohibition(text):
    result = analyze(text)
    assert not any(
        isinstance(node, Effect) and node.mode == "prohibit"
        for node in result.validated.artifact.nodes
    )


@pytest.mark.parametrize("comparison", ["more", "fewer"])
def test_passive_quantity_comparison_is_not_subject_negation(comparison):
    source = f"No {comparison} than two papers are to be filed.".encode()
    assert analyze(source).validated.artifact.status == "unsupported"


def test_reported_passive_does_not_supply_a_separate_duty():
    written = "a notice is to be served on the accused"
    text = f"The record states that {written}."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    root = draft.node("effect", written, value="require")
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        ground_proposal(selection, draft.proposal(selection, root))


@pytest.mark.parametrize(
    ("action", "cue", "mode"),
    [
        ("The café register is not to be admitted in evidence", "unless", "prohibit"),
        ("The café register may be admitted in evidence", "only if", "permit"),
    ],
)
def test_written_compound_proof_stays_with_its_outer_force(action, cue, mode):
    proof = "it is proved that the register was signed by the clerk and is complete"
    wording = f"{action}\u00a0{cue}\r\n{proof}."
    source = ingest_source("selection", wording.encode())
    selection = prepare_selection(source)
    artifact = analyze(source.original_bytes()).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    assert isinstance(rule, Qualified)
    effect = nodes[rule.target.to]
    modifier = nodes[rule.modifiers[0].to]
    assert isinstance(effect, Effect) and effect.mode == mode
    assert isinstance(modifier, ExceptionModifier) and modifier.target.to == effect.id
    condition = nodes[modifier.condition.to]
    if cue == "only if":
        assert isinstance(condition, Not)
        condition = nodes[condition.operand.to]
    assert isinstance(condition, Atom)
    assert source.recover_text(condition.anchors[0]) == proof
    assert source.recover_text(effect.anchors[0]) == action

    proposal = RulesExtractor().propose(selection)
    rewritten = tuple(
        node.model_copy(update={"value": "require"}) if node.kind == "effect" else node
        for node in proposal.nodes
    )
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION.*written legal force"):
        ground_proposal(selection, proposal.model_copy(update={"nodes": rewritten}))


def test_unresolved_qualification_stays_on_its_own_clause():
    action = "An exhibit is not to be released"
    condition = "the court grants leave if counsel objects"
    sentence = f"{action} unless {condition}."
    sibling = "A receipt is to be filed."
    selection = prepare_selection(
        ingest_source("selection", f"{sentence}\n{sibling}".encode())
    )
    artifact = analyze(selection.source.original_bytes()).validated.artifact
    assert artifact.status == "partial"
    issue, effect = artifact.nodes
    assert isinstance(issue, Issue)
    assert "governing qualification" in issue.reason
    assert selection.source.recover_text(issue.anchors[0]) == sentence
    assert isinstance(effect, Effect) and effect.mode == "require"
    assert selection.source.recover_text(effect.anchors[0]) == sibling[:-1]

    selection = prepare_selection(ingest_source("selection", sentence.encode()))
    draft = Draft()
    alleged = draft.node("effect", action, value="prohibit")
    root = except_when(
        draft,
        alleged,
        f"unless {condition}",
        leaf(draft, condition),
        target_evidence=(action,),
        excerpts=(sentence,),
    )
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION.*unresolved governing"):
        ground_proposal(selection, draft.proposal(selection, root))


@pytest.mark.parametrize(
    ("condition", "status"),
    [
        (
            "the archivist digitises the index and the clerk fastens the tag",
            "interpreted",
        ),
        (
            "the archivist digitises the index or the clerk fastens the tag",
            "interpreted",
        ),
        ("the archive index and the clerk's tag", "ambiguous"),
    ],
)
def test_compound_qualification_checks_finite_clauses_before_quoting(condition, status):
    action = "The custodian must retain the envelope"
    cue = f"unless {condition}"
    sentence = f"{action} {cue}."
    selection = prepare_selection(ingest_source("selection", sentence.encode()))
    result = analyze(selection.source.original_bytes())
    assert result.validated.artifact.status == status
    if status == "interpreted":
        (test,) = (n for n in result.validated.artifact.nodes if isinstance(n, Atom))
        assert selection.source.recover_text(test.anchors[0]) == condition

    draft = Draft()
    effect = draft.node("effect", action, value="prohibit")
    root = except_when(
        draft,
        effect,
        cue,
        leaf(draft, condition),
        target_evidence=(action,),
        excerpts=(sentence,),
    )
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION.*written legal force"):
        ground_proposal(selection, draft.proposal(selection, root))
