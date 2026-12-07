import pytest
from yuho.analysis import analyze
from yuho.ast import Atom, Conditional, Effect
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source


@pytest.mark.parametrize(
    "source,mode,fragment,fragment_mode",
    [
        (
            "The notice must state that the officer may enter the premises.",
            "require",
            "the officer may enter the premises",
            "permit",
        ),
        (
            "The notice must contain the words “the officer may enter the premises”.",
            "require",
            "the officer may enter the premises",
            "permit",
        ),
        (
            "The court must be satisfied that the accused knew the record was false.",
            "require",
            "the accused knew the record was false",
            "state",
        ),
        (
            "The certificate is evidence that the officer may enter the premises.",
            "state",
            "the officer may enter the premises",
            "permit",
        ),
        (
            "The clerk, other than a clerk acting under section 8, must file the record.",
            "require",
            "must file the record",
            "require",
        ),
        (
            "Any custodian who knowingly removes or marks a seal commits an offence.",
            "state",
            "marks a seal commits an offence",
            "state",
        ),
    ],
)
def test_complete_assertion_on_paste_and_replay(source, mode, fragment, fragment_mode):
    raw = source.encode()
    selection = prepare_selection(ingest_source("selection", raw))

    def replay(wording, force):
        draft = Draft()
        root = draft.node("effect", wording, value=force)
        return ground_proposal(selection, draft.proposal(selection, root))

    with pytest.raises(CompilerError) as error:
        replay(fragment, fragment_mode)
    assert error.value.diagnostics[0].code == "EVIDENCE_ASSERTION"
    assert replay(source[:-1], mode).artifact.status == "interpreted"
    result = analyze(raw)
    assert result.validated.artifact.status == "interpreted"
    assert [
        n.mode for n in result.validated.artifact.nodes if isinstance(n, Effect)
    ] == [mode]


@pytest.mark.parametrize(
    "text",
    [
        "The witness must have misunderstood the question.",
        "The accused is entitled to inspect the record.",
    ],
)
def test_forces_remain_attributed_to_the_written_predicate(text):
    result = analyze(text.encode())
    (node,) = result.validated.artifact.nodes
    assert isinstance(node, Effect) and node.mode == "state"
    assert (
        result.validated.artifact.sources[0].recover_text(node.anchors[0]) == text[:-1]
    )


def test_quote_the_complete_guard_of_a_power_without_splitting_its_alternatives():
    text = (
        "19. If the café supervisor arrives or is replaced, the officer from whom "
        "that supervisor took custody may retrieve and retain the record."
    )
    result = analyze(text.encode())
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    by_id = {node.id: node for node in artifact.nodes}
    rule = by_id[artifact.roots[0]]
    assert isinstance(rule, Conditional)
    test = by_id[rule.condition.to]
    assert isinstance(test, Atom)
    assert artifact.sources[0].recover_text(test.anchors[0]) == (
        "the café supervisor arrives or is replaced"
    )
    assert artifact.sources[0].recover_text(rule.condition.anchors[0]) == (
        "If the café supervisor arrives or is replaced"
    )
