import pytest
from yuho.analysis import analyze
from yuho.ast import Conditional, Effect, ExceptionModifier, Qualified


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


def test_exception_to_the_required_means_of_proof_owns_the_citation():
    duty = "Records must be proved by documentary evidence"
    exclusion = "except in the circumstances specified in subsection (3)"
    raw = f"43.—(4)\u00a0{duty}\r\n{exclusion}.".encode()
    a = analyze(raw).validated.artifact
    nodes = {node.id: node for node in a.nodes}
    root = nodes[a.roots[0]]
    assert isinstance(root, Qualified)
    (modifier,) = root.modifiers
    exception = nodes[modifier.to]
    assert isinstance(exception, ExceptionModifier)
    effect, condition = nodes[exception.target.to], nodes[exception.condition.to]
    assert isinstance(effect, Effect) and effect.mode == "require"
    assert not effect.references
    (citation,) = condition.references
    source = a.sources[0]
    assert source.recover_text(effect.anchors[0]) == duty
    assert source.recover_text(exception.anchors[0]) == exclusion
    assert source.recover_text(citation.anchors[0]) == "subsection (3)"
    assert source.original_bytes() == raw


@pytest.mark.parametrize(
    ("wording", "mode"),
    [
        (
            "Such authenticated copies may be produced in proof of the exhibit.",
            "permit",
        ),
        (
            "A signed inventory is prima facie evidence of the items recorded in it.",
            "state",
        ),
        ("The authenticated transcript shall be admissible in evidence.", "state"),
        ("A stamped receipt is admissible as evidence that payment was made.", "state"),
        ("Written affidavits must be received as evidence.", "require"),
    ],
)
def test_evidentiary_permission_or_status_uses_the_entire_statement(wording, mode):
    a = analyze(wording.encode()).validated.artifact
    (root,) = a.nodes
    assert isinstance(root, Effect) and root.mode == mode
    assert a.sources[0].recover_text(root.anchors[0]).removesuffix(".") == wording[:-1]


@pytest.mark.parametrize("leading", [False, True])
def test_express_production_event_guards_evidentiary_status(leading):
    statement = (
        "The register under subsection (2) shall be admissible in evidence at hearings"
    )
    if leading:
        condition = "On filing of the register"
        proof = "without proof."
        raw = f"17.—(3)\u00a0{condition},\r\n{statement} {proof}".encode()
        expected = [f"{statement} {proof}"]
    else:
        statement = statement.replace("at hearings", "in criminal trials")
        condition = "on its filing"
        proof = "without proof."
        raw = f"17.—(3)\u00a0{statement}\r\n{condition}\u00a0{proof}".encode()
        expected = [statement, proof]
    a = analyze(raw).validated.artifact
    nodes = {node.id: node for node in a.nodes}
    root = nodes[a.roots[0]]
    assert isinstance(root, Conditional)
    guard, effect = nodes[root.condition.to], nodes[root.then.to]
    assert isinstance(effect, Effect) and effect.mode == "state"
    source = a.sources[0]
    assert [source.recover_text(anchor) for anchor in guard.anchors] == [condition]
    assert [source.recover_text(anchor) for anchor in effect.anchors] == expected
    assert source.recover_text(effect.references[0].anchors[0]) == "subsection (2)"


@pytest.mark.parametrize(
    "wording",
    [
        "A receipt is admissible in evidence unless the judge directs otherwise.",
        "Copies may be produced in proof of the exhibit; ask the judge.",
        "The certificate shall be prima facie evidence of ownership and the judge must dismiss the case.",
        "No receipt is admissible in evidence.",
        "An invoice must be proved by written evidence except in circumstances the Court decides.",
        "The report shall be prima facie evidence of the loss incurred on its production.",
        "The report is admissible in evidence without further proof on its production.",
        "The note is admissible as evidence of facts recorded on production of the transcript.",
        "On production of the register or disclosure of the file, the transcript is admissible in evidence.",
    ],
)
def test_evidence_rule_leaves_incomplete_or_overlapping_scope_uninterpreted(wording):
    assert analyze(wording.encode()).validated.artifact.status in {
        "unsupported",
        "ambiguous",
    }


@pytest.mark.parametrize(
    ("modal", "event", "mode"),
    [
        ("must", "after receipt of the direction", "require"),
        ("may", "from the date of the hearing", "permit"),
        ("must", "of its issuing any order or notice under this Part", "require"),
        ("shall", "after the record is lodged under subsection (2)", "require"),
        ("must", "of its making an order under this Division", "require"),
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
    if "this Division" in event:
        (reference_link,) = root.references
        reference = next(node for node in a.nodes if node.id == reference_link.to)
        assert (
            reference.kind == "reference"
            and reference.resolution == "outside_selection"
        )
        assert a.sources[0].recover_text(reference_link.anchors[0]) == "this Division"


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
