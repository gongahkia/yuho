import pytest
from yuho.analysis import analyze
from yuho.ast import (
    ENRICHED_TEMPORAL_SCHEMA_VERSION,
    TEMPORAL_SCHEMA_VERSION,
    Conditional,
    Effect,
    Qualified,
    TemporalModifier,
)
from yuho.diagnostics import CompilerError
from yuho.enrich import enrich
from yuho.extract import extract, ground_proposal, prepare_selection
from yuho.rules import RulesExtractor
from yuho.source import ingest_source
from yuho.validate import load_artifact


@pytest.mark.parametrize(
    "when", ["Before the hearing", "During the inquiry", "Where a dispute arises"]
)
@pytest.mark.parametrize(
    "subject,modal,expected",
    [
        ("no entry", "may", "prohibit"),
        ("a copy", "may", "permit"),
        ("a copy", "may not", "prohibit"),
        ("no entry", "may not", None),
        ("no more than two entries", "may", None),
    ],
)
def test_a_leading_event_does_not_set_the_polarity_of_the_passive(
    when, subject, modal, expected
):
    statement = f"{subject} {modal} be received in evidence"
    data = f"{when}, {statement}.".encode()
    result = analyze(data)
    effects = [n for n in result.validated.artifact.nodes if isinstance(n, Effect)]
    if expected is None:
        assert not effects
        return
    (effect,) = effects
    assert effect.mode == expected
    (span,) = effect.anchors
    assert data[span.start : span.end].decode().rstrip(".") == statement
    assert any(when in n["label"] for n in result.source_map["nodes"])


@pytest.mark.parametrize(
    "authority", ["the magistrate", "a tribunal", "the court of appeal"]
)
def test_an_appearance_before_an_authority_does_not_set_a_deadline(authority):
    result = analyze(f"The witness must appear before {authority}.".encode())
    assert not any(
        isinstance(n, TemporalModifier) for n in result.validated.artifact.nodes
    )


@pytest.mark.parametrize(
    ("statement", "mode", "relation", "wording", "event"),
    [
        (
            "Before moving the café exhibit, the custodian must photograph it.",
            "require",
            "before",
            "Before moving the café exhibit",
            "moving the café exhibit",
        ),
        (
            "The officer must, within 3 working days after the order is served, duplicate the packet.",
            "require",
            "within",
            "within 3 working days after the order is served",
            "the order is served",
        ),
        (
            "The officer must, within 3 working days after the order\r\nis served, duplicate the packet.",
            "require",
            "within",
            "within 3 working days after the order\r\nis served",
            "the order\r\nis served",
        ),
        (
            "Before moving the café\nexhibit, the custodian must photograph\nit.",
            "require",
            "before",
            "Before moving the café\nexhibit",
            "moving the café\nexhibit",
        ),
        (
            "An examiner is prohibited from disclosing the transcript until the hearing ends.",
            "prohibit",
            "until",
            "until the hearing ends",
            "the hearing ends",
        ),
        (
            "Before the hearing, a witness is at liberty to inspect the index.",
            "permit",
            "before",
            "Before the hearing",
            "the hearing",
        ),
        (
            "The custodian shall photograph the docket not later than noon.",
            "require",
            "no_later_than",
            "not later than noon",
            "noon",
        ),
        (
            "The prosecutor must supply the transcript before sentencing.",
            "require",
            "before",
            "before sentencing",
            "sentencing",
        ),
        (
            "The usher is legally bound to send the stamped notice to the tribunal within forty‑eight hours after service of the order.",
            "require",
            "within",
            "within forty‑eight hours after service of the order",
            "service of the order",
        ),
        (
            "The technician must hand the sealed packet to the clerk before the hearing starts.",
            "require",
            "before",
            "before the hearing starts",
            "the hearing starts",
        ),
        (
            "The form must be served by the officer before the hearing starts.",
            "require",
            "before",
            "before the hearing starts",
            "the hearing starts",
        ),
    ],
)
def test_timing_qualifies_the_legal_effect_with_its_event(
    statement, mode, relation, wording, event
):
    data = ("\ufeff8.\u00a0" + statement + "\r\n").encode()
    output = analyze(data)
    artifact = output.validated.artifact
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (rule,) = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Qualified)
    effect = nodes[rule.target.to]
    (timing,) = (nodes[link.to] for link in rule.modifiers)
    assert isinstance(effect, Effect)
    assert isinstance(timing, TemporalModifier)
    assert effect.mode == mode
    assert timing.relation == relation
    assert source.recover_text(timing.anchors[0]) == wording
    assert source.recover_text(timing.event.anchors[0]) == event
    assert source.recover_text(nodes[timing.event.to].anchors[0]) == event
    assert "TIMING" in output.diagram
    (link,) = (
        link for link in output.source_map["edges"] if link["kind"] == "temporal_event"
    )
    (anchor,) = link["anchors"]
    assert data[anchor["start"] : anchor["end"]] == event.encode()
    assert artifact.schema_version == TEMPORAL_SCHEMA_VERSION
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
    enriched = enrich(artifact)
    assert enriched.schema_version == ENRICHED_TEMPORAL_SCHEMA_VERSION
    assert load_artifact(enriched.model_dump_json().encode()).artifact == enriched
    assert analyze(data) == output


@pytest.mark.parametrize("space", [" ", "\r\n"])
def test_passive_trigger_and_action_keep_distinct_scope(space):
    trigger = f"Where an order{space}is made"
    action = f"notice must be{space}served"
    text = f"{trigger}, {action} before the hearing."
    source = ingest_source("selection", text.encode())
    artifact = extract(source, RulesExtractor()).artifact
    nodes = {node.id: node for node in artifact.nodes}
    (rule,) = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Conditional)
    assert trigger == source.recover_text(rule.condition.anchors[0])
    timed = nodes[rule.then.to]
    assert isinstance(timed, Qualified)
    effect = nodes[timed.target.to]
    assert isinstance(effect, Effect)
    assert effect.mode == "require"
    assert action == source.recover_text(effect.anchors[0])


@pytest.mark.parametrize("space", [" ", "\t", "\u00a0", "\r\n"])
def test_after_keeps_the_trigger_and_its_original_spacing(space):
    trigger = f"After{space}receiving a request"
    statement = f"{trigger}, the clerk must send the record."
    result = analyze(statement.encode())
    artifact = result.validated.artifact
    nodes = {n.id: n for n in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    assert isinstance(rule, Conditional)
    assert artifact.sources[0].recover_text(rule.condition.anchors[0]) == trigger


@pytest.mark.parametrize(
    "text",
    [
        "The apparatus may malfunction before inspection.",
        "The instrument shall expire before the end of the review.",
        "The clerk must hold the exhibits until then.",
        "The clerk must store the exhibits seized before the hearing.",
        "The clerk must send the order to the person appointed before the hearing.",
        "The clerk must provide the release form submitted to the tribunal within four days of filing.",
        "The court must direct the inspector to return the docket to the registrar within four days of notice.",
        "After the audit ends, the clerk must count payments to the fund before the audit starts.",
        "The clerk must ascertain how many payments went to the fund before the audit starts.",
    ],
)
def test_uncertain_force_or_temporal_attachment_does_not_acquire_a_timed_rule(text):
    artifact = analyze(text.encode()).validated.artifact
    assert not any(isinstance(node, TemporalModifier) for node in artifact.nodes)
    assert not any(
        isinstance(node, Effect) and node.mode == "permit" for node in artifact.nodes
    )


@pytest.mark.parametrize(
    "text",
    [
        "The bridge is bound to collapse before the survey starts.",
        "The examiner is bound to have left before the poll closes.",
    ],
)
def test_inevitability_or_inference_does_not_become_a_duty(text):
    artifact = analyze(text.encode()).validated.artifact
    assert not any(isinstance(node, Effect) for node in artifact.nodes)


def test_grounding_rejects_relabelled_temporal_relation():
    source = ingest_source(
        "selection", b"Before releasing the docket, the custodian must index it."
    )
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    assert ground_proposal(selection, proposal).artifact.status == "interpreted"
    nodes = tuple(
        node.model_copy(update={"value": "after"}) if node.kind == "temporal" else node
        for node in proposal.nodes
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, proposal.model_copy(update={"nodes": nodes}))


def test_receipt_deadline_qualifies_the_complete_written_appeal():
    text = (
        "If the person remains aggrieved by the order, the person may, "
        "within 14 days after the person receives the order, appeal in writing to the tribunal."
    )
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    assert artifact.status == "interpreted"
    (timing,) = [node for node in artifact.nodes if isinstance(node, TemporalModifier)]
    assert source.recover_text(timing.anchors[0]) == (
        "within 14 days after the person receives the order"
    )
    nodes = tuple(
        node.model_copy(
            update={
                "evidence": tuple(
                    part.model_copy(update={"excerpt": "appeal in writing"})
                    if part.excerpt == "appeal in writing to the tribunal"
                    else part
                    for part in node.evidence
                )
            }
        )
        if node.kind == "effect"
        else node
        for node in proposal.nodes
    )
    with pytest.raises(
        CompilerError, match="Keep the written legal force and temporal wording"
    ):
        ground_proposal(selection, proposal.model_copy(update={"nodes": nodes}))


@pytest.mark.parametrize(
    ("sentence", "mode"),
    [
        ("A defective sensor may distort the recording.", "state"),
        ("The registrar may delay the inspection.", "permit"),
    ],
)
def test_possible_physical_causation_and_legal_permission_keep_their_own_force(
    sentence, mode
):
    data = f"{sentence} If the recording is lost, the clerk must retain the transcript."
    source = ingest_source("selection", data.encode())
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    nodes = {node.id: node for node in artifact.nodes}
    assert artifact.status == "interpreted"
    first, second = (nodes[root] for root in artifact.roots)
    assert isinstance(first, Effect)
    assert first.mode == mode
    assert isinstance(second, Conditional)
    assert nodes[second.then.to].mode == "require"

    if mode == "state":
        forged = tuple(
            node.model_copy(update={"value": "permit"}) if node.id == first.id else node
            for node in proposal.nodes
        )
        with pytest.raises(CompilerError, match="EVIDENCE_CLAUSE"):
            ground_proposal(selection, proposal.model_copy(update={"nodes": forged}))


@pytest.mark.parametrize(
    "uncertain",
    [
        "A late change may obscure the original answer.",
        "The loss of a witness may delay the hearing.",
        "The interpreter may hear the question from the desk.",
    ],
)
def test_unsupported_active_may_does_not_withhold_an_independent_prohibition(uncertain):
    text = "No clerk may erase a correction. " + uncertain
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "partial"
    (effect,) = (node for node in artifact.nodes if isinstance(node, Effect))
    assert effect.mode == "prohibit"
    (source,) = artifact.sources
    (warning,) = (node for node in artifact.nodes if node.kind == "issue")
    assert source.recover_text(warning.anchors[0]).removesuffix(".") == uncertain[:-1]
