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


@pytest.mark.parametrize(
    ("modal", "event", "mode"),
    [
        ("must", "after receipt of the direction", "require"),
        ("may", "from the date of the hearing", "permit"),
        ("must", "of its issuing any order or notice under this Part", "require"),
        ("shall", "after the record is lodged under subsection (2)", "require"),
    ],
)
def test_deadline_stays_inside_the_stated_modal_effect(modal, event, mode):
    wording = f"The registry {modal},\r\n within 14\u00a0days {event},\r\n notify any person affected by such order or notice."
    raw = f"17.—(3)\u00a0{wording}".encode()
    result = analyze(raw)
    a = result.validated.artifact
    root = next(node for node in a.nodes if node.id == a.roots[0])
    assert isinstance(root, Effect) and root.mode == mode
    assert a.sources[0].original_bytes() == raw
    assert a.sources[0].recover_text(root.anchors[0]) == wording
    if "subsection" in event:
        (reference_link,) = root.references
        assert a.sources[0].recover_text(reference_link.anchors[0]) == "subsection (2)"


@pytest.mark.parametrize(
    "interruption",
    [
        "within 7 days",
        "within 7 days after receipt of",
        "within 7 days after receipt of the notice or the hearing starts",
        "within 7 days after receipt of the notice under subsection (3) or the hearing starts",
        "within 7 days if the Board approves",
    ],
)
def test_a_clipped_or_competing_deadline_does_not_release_the_duty(interruption):
    raw = f"The registry must, {interruption}, notify the parties.".encode()
    assert analyze(raw).validated.artifact.status in {"unsupported", "ambiguous"}
