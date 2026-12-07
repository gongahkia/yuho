import pytest
from yuho.analysis import analyze
from yuho.ast import All, Conditional, Effect
from yuho.diagnostics import CompilerError
from yuho.extract import Evidence, ground_proposal, prepare_selection
from yuho.rules import RulesExtractor
from yuho.source import ingest_source

_EVENT = "If a café licence notice is displayed contrary to section 7"
_PRINT = "in the case of a notice in print"
_SCREEN = "in the case of a notice on a screen"
_OWNER = "each proprietor of the press"
_EDITOR = "the editor who approved the display"
_VERDICT = "shall be guilty of an offence"
_FINE = "a fine not exceeding $900"


def _source(newline=" "):
    return (
        f"{_EVENT} —{newline}(a) {_PRINT} — {_OWNER}; or{newline}"
        f"(b) {_SCREEN} — {_EDITOR},{newline}{_VERDICT} "
        f"and shall be liable on conviction to {_FINE}."
    ).encode()


@pytest.mark.parametrize("newline", (" ", "\r\n"))
def test_shared_condition_and_conviction_are_distinct_and_clickable(newline):
    raw = _source(newline)
    reading = analyze(raw)
    artifact = reading.validated.artifact
    assert artifact.status == "interpreted"
    assert reading.diagram.count(_EVENT) == 1
    assert reading.diagram.count("on conviction for this offence") == 2
    edges = reading.source_map["edges"]
    convictions = [edge for edge in edges if edge["kind"] == "sentencing_context"]
    assert len(convictions) == 2
    for edge in convictions:
        assert len(edge["anchors"]) == 1
        span = edge["anchors"][0]
        assert raw[span["start"] : span["end"]] == b"on conviction"
    nodes = {node.id: node for node in artifact.nodes}
    source = artifact.sources[0]
    branches = []
    for root in artifact.roots:
        rule = nodes[root]
        assert isinstance(rule, Conditional)
        assert isinstance(nodes[rule.condition.to], All)
        effect = nodes[rule.then.to]
        assert isinstance(effect, Effect)
        branches.append(
            (
                tuple(source.recover_text(anchor) for anchor in rule.condition.anchors),
                source.recover_text(effect.anchors[-1]),
            )
        )
    assert branches == [
        ((_EVENT, _PRINT, _OWNER), _VERDICT),
        ((_EVENT, _SCREEN, _EDITOR), _VERDICT),
        ((_PRINT, _OWNER, "on conviction"), _FINE),
        ((_SCREEN, _EDITOR, "on conviction"), _FINE),
    ]


@pytest.mark.parametrize(
    "original, changed",
    [
        (_PRINT, _SCREEN),
        (_OWNER, _EDITOR),
        ("on conviction", _EVENT),
    ],
)
def test_replay_rejects_swapping_cases_actors_or_the_conviction_trigger(
    original, changed
):
    selection = prepare_selection(ingest_source("selection", _source()))
    intact = RulesExtractor().propose(selection)
    match = next(
        node
        for node in intact.nodes
        if node.kind == "atom" and node.evidence[0].excerpt == original
    )
    changed_evidence = (Evidence(segment="s0", excerpt=changed),)
    nodes = tuple(
        node.model_copy(update={"evidence": changed_evidence})
        if node.id == match.id
        else node
        for node in intact.nodes
    )
    altered = intact.model_copy(update={"nodes": nodes})
    with pytest.raises(CompilerError, match="each actor’s local qualification"):
        ground_proposal(selection, altered)


def test_unknown_actor_exception_is_withheld():
    raw = _source().replace(_EDITOR.encode(), (_EDITOR + " unless reinstated").encode())
    result = analyze(raw)
    assert result.validated.artifact.status == "ambiguous"
    assert (
        "connection between the shared offence condition and the listed actors"
        in result.diagram
    )


@pytest.mark.parametrize(
    "opening",
    (
        "It is an offence for any of the following persons to close the gate:",
        "Each of the following persons commits an offence by closing the gate:",
    ),
)
def test_shared_conduct_and_separately_scoped_actor_qualifications(opening):
    result = analyze(
        (
            f"{opening} (a) a conservator whose shift has started and whose lantern is lit; or "
            "(b) the trainer, after the final whistle. "
            "Upon conviction for that offence the offender shall be liable to a fine not exceeding $20."
        ).encode()
    )
    assert result.validated.artifact.status == "interpreted"
    assert "whose shift has started and whose lantern is lit" in result.diagram
    assert "after the final whistle" in result.diagram
    assert result.diagram.count("on conviction for this offence") == 2
    assert result.diagram.count("the gate") == 1


def test_actor_paths_survive_a_withheld_shared_penalty():
    result = analyze(_source().replace(_FINE.encode(), b"the penalty set by the Board"))
    assert result.validated.artifact.status == "partial"
    assert result.diagram.count(_VERDICT) == 2
    assert "The shared penalty is unresolved." in result.diagram
    assert "shared penalty unresolved" in result.diagram


def test_offence_before_actor_list_and_conviction_in_next_sentence():
    raw = (
        "The following persons commit an offence when a register is altered:\r\n"
        "(i) the clerk who signed the entry;\r\n"
        "(ii) a supervisor who countersigned the entry.\r\n"
        "A person convicted of that offence is liable to a fine of up to $500."
    ).encode()
    result = analyze(raw)
    assert result.validated.artifact.status == "interpreted"
    assert result.diagram.count("when a register is altered") == 1
    assert "who signed the entry" in result.diagram
    assert "who countersigned the entry" in result.diagram
    assert result.diagram.count("a fine of up to $500") == 2
    for edge in result.source_map["edges"]:
        if edge["kind"] == "sentencing_context":
            (span,) = edge["anchors"]
            assert raw[span["start"] : span["end"]] == b"convicted of that offence"


def test_conjunctive_roster_without_distributive_force_is_withheld():
    raw = b"If a register is altered: (a) the clerk; and (b) the supervisor commit an offence."
    result = analyze(raw)
    assert result.validated.artifact.status == "ambiguous"
    assert (
        "connection between the shared offence condition and the listed actors"
        in result.diagram
    )
