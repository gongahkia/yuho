import pytest
from yuho.analysis import analyze
from yuho.ast import Atom, Conditional, Effect, Reference, SubjectTo
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rules import RulesExtractor
from yuho.source import ingest_source


@pytest.mark.parametrize(
    ("prefix", "citation", "label"),
    [
        (
            "For the purposes of section\u00a09(2)",
            "section\u00a09(2)",
            "for the purposes of",
        ),
        ("Under regulation 8", "regulation 8", "under"),
        ("Under regulation\r\n8", "regulation\r\n8", "under"),
        (
            "For\nthe purposes of section\n9(2)",
            "section\n9(2)",
            "for the purposes of",
        ),
    ],
)
def test_explicit_context_limits_the_effect_without_becoming_a_test(
    prefix, citation, label
):
    action = "the court may grant bail"
    source = ingest_source("selection", f"{prefix},\r\n{action}.".encode())
    result = analyze(source.original_bytes())
    effect, reference = result.validated.artifact.nodes
    assert isinstance(effect, Effect) and effect.mode == "permit"
    assert isinstance(reference, Reference) and reference.target is None
    assert source.recover_text(reference.anchors[0]) == citation
    assert source.recover_text(effect.references[0].anchors[0]) == prefix
    assert f'|"{label}"|' in result.diagram

    draft = Draft()
    permit = draft.node("effect", action, value="permit")
    guard = leaf(draft, prefix)
    ref = draft.node("reference", citation, value="outside_selection")
    draft.link(guard[0], "mentions", ref, citation)
    root = guarded(draft, guard, permit, (action,))
    selection = prepare_selection(source)
    with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
        ground_proposal(selection, draft.proposal(selection, root))

    quoted = Draft()
    wording = source.text[:-1]
    root = quoted.node("effect", wording, value="permit")
    artifact = ground_proposal(selection, quoted.proposal(selection, root)).artifact
    (effect,) = artifact.nodes
    assert isinstance(effect, Effect) and effect.references == ()
    assert source.recover_text(effect.anchors[0]) == wording

    for words, mode in ((wording, "require"), (action, "permit")):
        altered = Draft()
        root = altered.node("effect", words, value=mode)
        with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
            ground_proposal(selection, altered.proposal(selection, root))


@pytest.mark.parametrize(
    "trigger",
    [
        "Where, under section 18(2)(a), the court extends the period",
        "If the warrant is issued under section 18(2)(a)",
    ],
)
@pytest.mark.parametrize("space", [" ", "\n", "\r\n"])
def test_enabling_citation_inside_a_trigger_stays_with_the_trigger(trigger, space):
    citation = f"section{space}18(2)(a)"
    trigger = trigger.replace("section 18(2)(a)", citation)
    source = ingest_source(
        "selection",
        f"{trigger}, the clerk must record the decision.".encode(),
    )
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    by_id = {node.id: node for node in artifact.nodes}
    rule = by_id[artifact.roots[0]]
    assert isinstance(rule, Conditional)
    guard, effect = by_id[rule.condition.to], by_id[rule.then.to]
    assert isinstance(guard, Atom)
    assert isinstance(effect, Effect) and effect.mode == "require"
    assert effect.references == ()
    (link,) = guard.references
    assert source.recover_text(by_id[link.to].anchors[0]) == citation
    assert source.recover_text(link.anchors[0]) in (citation, "under " + citation)
    assert "under " + citation in source.recover_text(guard.anchors[0])
    assert source.recover_text(rule.condition.anchors[0]) == trigger

    for keep_original in (False, True):
        links = tuple(
            edge for edge in proposal.links if keep_original or edge.role != "mentions"
        )
        original = next(edge for edge in proposal.links if edge.role == "mentions")
        nodes = proposal.nodes
        target = original.to
        if keep_original:
            reference = next(n for n in nodes if n.id == target)
            target = "misattached"
            nodes = (*nodes, reference.model_copy(update={"id": target}))
        moved = original.model_copy(update={"owner": effect.id, "to": target})
        with pytest.raises(CompilerError, match="EVIDENCE_ASSERTION"):
            ground_proposal(
                selection,
                proposal.model_copy(update={"nodes": nodes, "links": (*links, moved)}),
            )


@pytest.mark.parametrize("space", [" ", "\r\n"])
def test_context_keeps_permission_to_treat_without_an_invented_actor(space):
    text = (
        f"For{space}the purposes of section{space}9, an entry, endorsement or other filing "
        "may be treated as giving notice."
    )
    analysis = analyze(text.encode())
    (effect,) = (
        node for node in analysis.validated.artifact.nodes if isinstance(node, Effect)
    )
    assert effect.mode == "permit"
    assert (
        analysis.validated.artifact.sources[0].recover_text(effect.anchors[0])
        == text[:-1]
    )


@pytest.mark.parametrize("space", [" ", "\r\n"])
def test_incorporation_and_object_mentions_keep_their_distinct_roles(space):
    context = analyze(
        f"If the requirements under section{space}7 are met, the clerk may grant leave to appeal.".encode()
    )
    nodes = {node.id: node for node in context.validated.artifact.nodes}
    rule = nodes[context.validated.artifact.roots[0]]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, Atom)
    (link,) = guard.references
    recovered = context.validated.artifact.sources[0].recover_text
    assert recovered(link.anchors[0]) == f"section{space}7"
    assert recovered(nodes[link.to].anchors[0]) == f"section{space}7"
    assert '|"when"|' in context.diagram

    source = analyze(b"The clerk must file the notice under section 6.")
    assert not any(
        isinstance(n, (Conditional, SubjectTo)) for n in source.validated.artifact.nodes
    )
    assert '|"mentions"|' in source.diagram


@pytest.mark.parametrize("context", ["Under the authority\nof a delegate", "Under   "])
def test_a_wrapped_opening_without_a_citation_does_not_license_a_power(context):
    analysis = analyze(f"{context}, the clerk may grant leave.".encode())
    assert not any(
        isinstance(node, (Reference, Effect))
        for node in analysis.validated.artifact.nodes
    )


def test_a_wrapped_report_preserves_its_subject_and_inside_reference():
    wording = "The return says that under section\r\n9 the clerk may grant a licence"
    result = analyze(f"{wording}.".encode())
    artifact = result.validated.artifact
    (effect,) = (node for node in artifact.nodes if isinstance(node, Effect))
    assert effect.mode == "state"
    assert artifact.sources[0].recover_text(effect.anchors[0]) == wording
    (reference,) = (node for node in artifact.nodes if isinstance(node, Reference))
    assert artifact.sources[0].recover_text(reference.anchors[0]) == "section\r\n9"
