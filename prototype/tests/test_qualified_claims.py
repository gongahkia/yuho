import pytest
from yuho.analysis import analyze
from yuho.ast import Atom, Effect, ExceptionModifier, Not, Qualified
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, except_when, leaf
from yuho.source import ingest_source


@pytest.mark.parametrize(
    ("force", "mode", "altered"),
    [
        ("must not", "prohibit", "permit"),
        ("may", "permit", "prohibit"),
        ("must", "require", "permit"),
    ],
)
def test_exception_preserves_the_legal_force_of_its_target(force, mode, altered):
    action = f"The officer {force} open the sealed register"
    condition = "the court grants leave"
    cue = f"unless {condition}"
    text = f"{action} {cue}."
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)

    def proposal(value, test_words=condition):
        draft = Draft()
        effect = draft.node("effect", action, value=value)
        root = except_when(
            draft,
            effect,
            cue,
            leaf(draft, test_words),
            target_evidence=(action,),
            excerpts=(text,),
        )
        return draft.proposal(selection, root)

    assert ground_proposal(selection, proposal(mode)).artifact.status == "interpreted"
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION.*written legal force"):
        ground_proposal(selection, proposal(altered))
    with pytest.raises(
        CompilerError, match="EVIDENCE_ASSERTION.*governing qualification"
    ):
        ground_proposal(selection, proposal(mode, "the court"))

    result = analyze(source.original_bytes())
    graph = result.validated.artifact
    nodes = {node.id: node for node in graph.nodes}
    root = nodes[graph.roots[0]]
    assert isinstance(root, Qualified)
    effect = nodes[root.target.to]
    assert isinstance(effect, Effect) and effect.mode == mode
    modifier = nodes[root.modifiers[0].to]
    assert isinstance(modifier, ExceptionModifier) and modifier.target.to == effect.id
    assert source.recover_text(nodes[modifier.condition.to].anchors[0]) == condition


def test_necessary_condition_limits_permission_without_creating_an_affirmative_trigger():
    raw = "The magistrate may reopen the hearing only if the suspect gives consent.".encode()
    artifact = analyze(raw).validated.artifact
    nodes = {node.id: node for node in artifact.nodes}
    root = nodes[artifact.roots[0]]
    assert isinstance(root, Qualified)
    modifier = nodes[root.modifiers[0].to]
    assert isinstance(modifier, ExceptionModifier)
    test = nodes[modifier.condition.to]
    assert isinstance(test, Not)
    criterion = nodes[test.operand.to]
    assert isinstance(criterion, Atom)
    assert (
        artifact.sources[0].recover_text(criterion.anchors[0])
        == "the suspect gives consent"
    )


@pytest.mark.parametrize(
    ("context", "rule", "purpose", "mode"),
    [
        (
            "In a criminal trial,",
            "the café receipt is admissible",
            "only to prove service",
            "state",
        ),
        (
            "In a prosecution for perjury,",
            "the transcript may be tendered in evidence",
            "to prove a date",
            "permit",
        ),
        (
            "For the purposes of this section,",
            "the certificate is to be received by the court as prima facie evidence",
            "of the entry",
            "require",
        ),
        (
            "In criminal proceedings,",
            "the recording must not be received in evidence",
            "against the defendant",
            "prohibit",
        ),
    ],
)
def test_evidentiary_use_keeps_each_material_limit(context, rule, purpose, mode):
    text = f"{context}\r\n{rule}\u00a0{purpose}."
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)

    def replay(wording):
        draft = Draft()
        root = draft.node("effect", wording, value=mode)
        return ground_proposal(selection, draft.proposal(selection, root))

    full = text[:-1]
    assert replay(full).artifact.status == "interpreted"
    for fragment in (f"{context}\r\n{rule}", f"{rule}\u00a0{purpose}"):
        with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION.*governing limits"):
            replay(fragment)
    result = analyze(source.original_bytes())
    assert result.validated.artifact.status == "interpreted"
    effect = next(n for n in result.validated.artifact.nodes if isinstance(n, Effect))
    assert effect.mode == mode
    assert source.recover_text(effect.anchors[0]).removesuffix(".") == full
