import pytest
from yuho.analysis import analyze
from yuho.ast import Conditional, Effect, ExceptionModifier, Qualified
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.rules import RulesExtractor
from yuho.single_rule import selection_rule
from yuho.source import ingest_source


def test_full_grant_keeps_instrument_and_embedded_criterion_with_its_bearer():
    text = (
        "\ufeff—(2)\u00a0Where a notice is served under this section, the Registrar may,\r\n"
        "by written order, require the applicant to furnish the café records that may be "
        "necessary to decide the application."
    )
    raw = text.encode()
    out = analyze(raw)
    artefact = out.validated.artifact
    assert artefact.status == "interpreted"
    source = artefact.sources[0]
    assert source.original_bytes() == raw
    nodes = {item.id: item for item in artefact.nodes}
    (root_id,) = artefact.roots
    root = nodes[root_id]
    assert isinstance(root, Conditional)
    assert (
        source.recover_text(root.condition.anchors[0])
        == "Where a notice is served under this section"
    )
    action = nodes[root.then.to]
    assert isinstance(action, Effect) and action.mode == "permit"
    assert source.recover_text(action.anchors[0]) == text.split("section, ", 1)[1][:-1]
    assert [n.mode for n in artefact.nodes if isinstance(n, Effect)] == ["permit"]
    assert analyze(raw) == out


@pytest.mark.parametrize(
    ("wording", "mode"),
    [
        (
            "A transcript signed by a member as may be authorised by the tribunal "
            "is prima facie evidence of the order.",
            "state",
        ),
        ("A copy may be published by written order of the tribunal.", "permit"),
        (
            "The Registrar may, with a view to helping applicants comply with this Part, "
            "cause to be published in the Gazette a notice describing the procedure.",
            "permit",
        ),
    ],
)
def test_legal_effects_and_manner_survive_as_exact_wording(wording, mode):
    artifact = analyze(wording.encode()).validated.artifact
    assert artifact.status == "interpreted"
    (effect,) = [node for node in artifact.nodes if isinstance(node, Effect)]
    assert effect.mode == mode
    assert (
        artifact.sources[0].recover_text(effect.anchors[0]).removesuffix(".")
        == wording[:-1]
    )


def test_passive_prohibition_keeps_the_written_exception():
    text = "No statement may be published unless the tribunal authorises publication."
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    (root_id,) = artifact.roots
    root = nodes[root_id]
    assert isinstance(root, Qualified)
    effect = nodes[root.target.to]
    assert isinstance(effect, Effect) and effect.mode == "prohibit"
    qualifier = nodes[root.modifiers[0].to]
    assert isinstance(qualifier, ExceptionModifier)
    assert (
        artifact.sources[0].recover_text(qualifier.condition.anchors[0])
        == "the tribunal authorises publication"
    )


@pytest.mark.parametrize(
    "text",
    [
        "The registrar may, by written notice, require a respondent to disclose a record unless the respondent objects.",
        "The registrar may, by written notice, direct the clerk to file the report and the decision is final.",
        "The registrar must issue the permit by notice and the permit expires after seven days.",
        "A certificate is admissible in evidence and the applicant is entitled to a refund.",
        "The applicant says the Registrar may, by written notice, require disclosure.",
        "The copy may be missing by the hearing.",
        "The clerk who is inexperienced may cause the register to fail by mistake.",
        "A certificate may, by order of arrival, be issued in error.",
        "The sales commission may cause a loss.",
        "The clerk must publish the legend «valid unless the seal is broken».",
        "The clerk who is on duty must publish a direction that the certificate is void unless the registrar consents.",
        "A copy, which the applicant says is equivalent to the original, is evidence.",
    ],
)
def test_fallback_needs_positive_scope_and_force(text):
    assert selection_rule(ingest_source("selection", text.encode())) is None
    art = analyze(text.encode()).validated.artifact
    assert all(n.mode != "permit" for n in art.nodes if isinstance(n, Effect))


def test_replay_cannot_drop_the_written_instrument():
    text = (
        "The Registrar may, by written order, require the applicant to furnish "
        "copies that may be necessary to decide the application."
    )
    selection = prepare_selection(ingest_source("selection", text.encode()))
    assert (
        ground_proposal(selection, RulesExtractor().propose(selection)).artifact.status
        == "interpreted"
    )
    draft = Draft()
    key = draft.node(
        "effect",
        text,
        value="permit",
        excerpts=("The Registrar may", text.split("order, ", 1)[1][:-1]),
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, draft.proposal(selection, key))


def test_existing_guard_atom_can_start_after_the_if_cue():
    artifact = analyze(
        b"If the seal is broken, the clerk must issue the warrant by notice."
    ).validated.artifact
    assert artifact.status == "interpreted"
    assert isinstance(artifact.nodes[-1], Conditional)


@pytest.mark.parametrize(
    ("text", "alter"),
    [
        (
            "Where the seal under this Act is broken, the clerk must issue the warrant by notice.",
            "consequence",
        ),
        (
            "The clerk must serve the notice by order unless the court consents.",
            "exception test",
        ),
    ],
)
def test_replay_cannot_move_evidence_between_the_rule_and_qualification(text, alter):
    selection = prepare_selection(ingest_source("selection", text.encode()))
    proposal = RulesExtractor().propose(selection)
    assert ground_proposal(selection, proposal).artifact.status == "interpreted"
    if alter == "consequence":
        link = next(link for link in proposal.links if link.role == "then")
        condition = next(link for link in proposal.links if link.role == "when")
        malformed = link.model_copy(update={"evidence": condition.evidence})
        proposal = proposal.model_copy(
            update={
                "links": tuple(
                    malformed if item == link else item for item in proposal.links
                )
            }
        )
    else:
        (test,) = [node for node in proposal.nodes if node.kind == "atom"]
        bad_evidence = test.evidence[0].model_copy(
            update={"segment": "s0", "excerpt": text}
        )
        malformed = test.model_copy(update={"evidence": (bad_evidence,)})
        proposal = proposal.model_copy(
            update={
                "nodes": tuple(
                    malformed if item == test else item for item in proposal.nodes
                )
            }
        )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, proposal)
