import pytest
from yuho.analysis import analyze
from yuho.ast import Atom, Effect, ExceptionModifier, Qualified


@pytest.mark.parametrize("cue", ["unless", "except"])
def test_compact_exception_keeps_the_prohibition_and_its_authority(cue):
    effect_wording = "The custodian must not destroy any record or instrument"
    condition = "with the prior written consent of the Board under subsection\u00a0(2)"
    raw = f"17.—(3) {effect_wording} {cue} {condition}.".encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (rule,) = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Qualified)
    effect = nodes[rule.target.to]
    assert isinstance(effect, Effect) and effect.mode == "prohibit"
    assert [source.recover_text(a) for a in effect.anchors] == [effect_wording]
    modifier = nodes[rule.modifiers[0].to]
    assert isinstance(modifier, ExceptionModifier) and modifier.target.to == effect.id
    test = nodes[modifier.condition.to]
    assert isinstance(test, Atom) and [
        source.recover_text(a) for a in test.anchors
    ] == [condition]
    ref = nodes[test.references[0].to]
    assert ref.resolution == "outside_selection"
    assert [source.recover_text(a) for a in ref.anchors] == ["subsection\u00a0(2)"]
    link = next(e for e in result.source_map["edges"] if e["kind"] == "exception_to")
    (span,) = link["anchors"]
    assert raw[span["start"] : span["end"]].decode() == f"{cue} {condition}"


@pytest.mark.parametrize(
    "tail",
    [
        "unless with the consent of.",
        "unless with consent of the Board, subject to the Court's directions.",
        "unless with the prior consent or the record is sealed.",
        "and the clerk enters the date unless with consent of the Board.",
    ],
)
def test_compact_exception_does_not_release_a_prohibition_with_unsettled_scope(tail):
    raw = f"The custodian must not destroy a record {tail}".encode()
    assert analyze(raw).validated.artifact.status in {"unsupported", "ambiguous"}
