import pytest
from yuho.analysis import analyze
from yuho.ast import Effect


@pytest.mark.parametrize(
    "phrase",
    [
        "direct or by documentary evidence",
        "documentary or electronic evidence",
        "a certified copy of the exhibit or by a written admission",
    ],
)
def test_alternative_means_of_proof_remain_one_passive_permission(phrase):
    wording = f"The contents of the exhibit may be proved by {phrase}."
    raw = f"13.—(2)\u00a0{wording}".encode()
    a = analyze(raw)
    (source,) = a.validated.artifact.sources
    (effect,) = a.validated.artifact.nodes
    assert isinstance(effect, Effect) and effect.mode == "permit"
    assert source.recover_text(effect.anchors[0]) == wording
    assert a.validated.artifact.roots == (effect.id,)
    (mapped,) = a.source_map["nodes"]
    start, end = mapped["anchors"][0]["start"], mapped["anchors"][0]["end"]
    assert raw[start:end].decode() == wording


@pytest.mark.parametrize(
    "tail",
    [
        "primary or by secondary evidence unless the court directs otherwise.",
        "primary or take a deposition.",
        "a copy of the exhibit.",
    ],
)
def test_proof_rule_does_not_add_a_freestanding_power(tail):
    raw = f"The contents of an exhibit or a statement may be proved by {tail}".encode()
    result = analyze(raw).validated.artifact
    assert result.status in {"unsupported", "ambiguous"}
