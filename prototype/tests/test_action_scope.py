import pytest
from yuho.analysis import analyze
from yuho.ast import Atom, Conditional, Effect, Issue, Qualified, Reference
from yuho.diagnostics import CompilerError
from yuho.extract import extract, ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.rules import RulesExtractor
from yuho.source import ingest_source


HANDOFF = (
    "Any person affected by the order may, within 7 days after receipt of the order, "
    "appeal to the Review Tribunal which may rescind or vary the order."
)


def test_handoff_grounded_to_the_proceeding_and_separate_bearer():
    raw = (
        "\ufeff91.\u00a0(1) The clerk must retain the café record.\r\n(2) " + HANDOFF
    ).encode()
    result = analyze(raw)
    a = result.validated.artifact
    assert a.status == "interpreted"
    (source,) = a.sources
    nodes = {node.id: node for node in a.nodes}
    clerk, appellant, tribunal = (nodes[key] for key in a.roots)
    assert isinstance(clerk, Effect) and clerk.mode == "require"
    assert isinstance(appellant, Qualified)
    assert isinstance(tribunal, Conditional)
    first = nodes[appellant.target.to]
    second = nodes[tribunal.then.to]
    assert isinstance(first, Effect) and first.mode == "permit"
    assert isinstance(second, Effect) and second.mode == "permit"
    assert tuple(map(source.recover_text, second.anchors)) == (
        "the Review Tribunal",
        "may rescind or vary the order",
    )
    guard = nodes[tribunal.condition.to]
    assert isinstance(guard, Atom)
    assert tuple(map(source.recover_text, guard.anchors)) == (
        "appeal to the Review Tribunal",
    )
    ref = nodes[guard.references[0].to]
    assert isinstance(ref, Reference)
    assert ref.target and ref.target.to == appellant.id
    time = nodes[appellant.modifiers[0].to]
    assert (
        source.recover_text(time.anchors[0])
        == "within 7 days after receipt of the order"
    )
    (edge,) = (
        edge for edge in result.source_map["edges"] if edge["kind"] == "refers_to"
    )
    (a0,) = edge["anchors"]
    assert raw[a0["start"] : a0["end"]] == b"appeal to the Review Tribunal"
    assert analyze(raw) == result


def test_each_handoff_action_keeps_its_own_time_limit():
    raw = HANDOFF.replace(
        "may rescind", "may, within 30 days after the hearing, rescind"
    ).encode()
    a = analyze(raw).validated.artifact
    nodes = {node.id: node for node in a.nodes}
    first, second = (nodes[key] for key in a.roots)
    assert isinstance(first, Qualified)
    assert isinstance(second, Conditional)
    secondary = nodes[second.then.to]
    assert isinstance(secondary, Qualified)
    (source,) = a.sources
    assert [
        source.recover_text(rule.modifiers[0].anchors[0]) for rule in (first, secondary)
    ] == [
        "within 7 days after receipt of the order",
        "within 30 days after the hearing",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "The typist must record the signature; if the order is made, the clerk must file the report.",
        "The typist must record the signature; the clerk must file the report if the order is made.",
        "The typist must record the signature, and, if the order is made, the clerk must file the report.",
    ],
)
def test_second_action_keeps_its_own_condition(text):
    a = analyze(text.encode()).validated.artifact
    by_id = {node.id: node for node in a.nodes}
    first, later = (by_id[key] for key in a.roots)
    assert isinstance(first, Effect)
    assert isinstance(later, Conditional)
    (source,) = a.sources
    assert (
        source.recover_text(first.anchors[0]) == "The typist must record the signature"
    )
    assert source.recover_text(later.condition.anchors[0]) == "if the order is made"
    assert (
        source.recover_text(later.then.anchors[0]) == "the clerk must file the report"
    )


def test_a_locally_unresolved_grouping_preserves_the_independent_first_duty():
    unresolved = (
        "if the hearing ends or the judge returns and the clerk is present, "
        "the officer must file the report."
    )
    raw = f"The typist must record the signature, and {unresolved}".encode()
    a = analyze(raw).validated.artifact
    assert a.status == "partial"
    first, warning = a.nodes
    assert isinstance(first, Effect) and first.mode == "require"
    assert isinstance(warning, Issue) and warning.status == "ambiguous"
    assert a.sources[0].recover_text(warning.anchors[0]) == unresolved


def test_an_unresolved_second_branch_that_could_displace_the_first_is_not_local():
    raw = (
        "The clerk must file the report, and if the seal is broken or the page "
        "is torn and the clerk is absent, the filing obligation must cease."
    ).encode()
    a = analyze(raw).validated.artifact
    assert a.status in {"ambiguous", "unsupported"}


@pytest.mark.parametrize(
    "text",
    [
        "The applicant may submit a petition to a court which may dismiss the petition.",
        "The clerk must copy the label “The court may cancel the order”.",
        "If the court directs, the clerk must file the report, and the officer must close the file.",
        "The court may examine a device which may obscure the result.",
        "During the hearing, the clerk must sign the report, and the officer must close the file.",
        "The clerk must sign the report, and the officer must close the file, before noon.",
        "The applicant may refer the petition to the registrar instead of the court, which may dismiss the petition.",
        "The clerk may apply for a permit to carry a package to the court, which may dismiss the application.",
        "The clerk must file the report; the officer must determine if the seal is broken.",
        "The clerk must file the report; the officer must ask the registrar if the seal is broken.",
    ],
)
def test_a_second_modal_is_insufficient_evidence_of_independent_force(text):
    a = analyze(text.encode()).validated.artifact
    assert sum(isinstance(node, Effect) for node in a.nodes) <= 1


def test_replay_cannot_merge_or_detach_the_second_actor_on_a_supported_handoff():
    source = ingest_source("selection", HANDOFF.encode())
    selection = prepare_selection(source)
    merged = Draft()
    only = merged.node("effect", HANDOFF, value="permit")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, merged.proposal(selection, only))

    artifact = extract(source, RulesExtractor()).artifact
    proposal = RulesExtractor().propose(selection)
    second = next(node for node in artifact.nodes if isinstance(node, Conditional))
    # Give the second bearer the same authority unconditionally.
    removed = {second.id, second.condition.to}
    removed.update(node.id for node in artifact.nodes if isinstance(node, Reference))
    changed = proposal.model_copy(
        update={
            "nodes": tuple(node for node in proposal.nodes if node.id not in removed),
            "roots": (artifact.roots[0], second.then.to),
            "links": tuple(
                link
                for link in proposal.links
                if link.owner not in removed and link.to not in removed
            ),
        }
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, changed)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (
            "The clerk must retain the report; if the seal is broken, the officer must close the file.",
            "conditional",
        ),
        (
            "The clerk must keep the report; the officer must, before noon, return the seal.",
            "qualified",
        ),
    ],
)
def test_replay_wrapper_cannot_open_the_other_actions_wording(text, kind):
    selection = prepare_selection(ingest_source("selection", text.encode()))
    proposal = RulesExtractor().propose(selection)
    wrapper = next(node for node in proposal.nodes if node.kind == kind)
    changed = wrapper.model_copy(update={"evidence": proposal.nodes[0].evidence})
    nodes = tuple(changed if node.id == wrapper.id else node for node in proposal.nodes)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, proposal.model_copy(update={"nodes": nodes}))
