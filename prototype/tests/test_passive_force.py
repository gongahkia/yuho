import pytest
from yuho.analysis import analyze
from yuho.ast import Atom, Effect, ExceptionModifier, Qualified
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, except_when, leaf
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
