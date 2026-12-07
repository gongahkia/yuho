import pytest
from yuho.analysis import analyze
from yuho.ast import Conditional, Effect, SanctionGroup
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded
from yuho.rules import RulesExtractor
from yuho.source import ingest_source


def _ground(text, guard, then, *, effect=None):
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)
    draft = Draft()
    condition = draft.node("atom", guard[0], excerpts=guard)
    node = draft.node("effect", effect or then, value="state")
    root = guarded(draft, (condition, guard), node, (then,), excerpts=(text,))
    return ground_proposal(selection, draft.proposal(selection, root))


def test_convicted_class_owns_both_sanctions_including_their_limits():
    wording = (
        "A keeper convicted of altering a café notice shall be punished with "
        "imprisonment for a term not exceeding 3 years or with a fine not exceeding "
        "$800 or with both."
    )
    source = ingest_source("selection", wording.encode())
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    nodes = {node.id: node for node in artifact.nodes}
    (rule,) = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Conditional)
    assert source.recover_text(rule.condition.anchors[0]) == (
        "A keeper convicted of altering a café notice"
    )
    sanction = nodes[rule.then.to]
    assert isinstance(sanction, SanctionGroup) and sanction.mode == "one_or_more"
    assert [
        source.recover_text(nodes[link.to].anchors[0]) for link in sanction.members
    ] == [
        "imprisonment for a term not exceeding 3 years",
        "a fine not exceeding $800",
    ]
    assert all(nodes[link.to].mode == "require" for link in sanction.members)
    assert "ONE OR ANY COMBINATION" in analyze(source.original_bytes()).diagram

    grouped = next(node for node in proposal.nodes if node.kind == "sanction_group")
    clipped = grouped.model_copy(
        update={
            "value": "one_of",
            "evidence": (
                grouped.evidence[0].model_copy(
                    update={
                        "excerpt": grouped.evidence[0].excerpt.removesuffix(
                            " or with both"
                        )
                    }
                ),
            ),
        }
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(
            selection,
            proposal.model_copy(
                update={
                    "nodes": tuple(
                        clipped if node.id == grouped.id else node
                        for node in proposal.nodes
                    )
                }
            ),
        )


def test_conviction_is_required_in_addition_to_the_restricted_bearer():
    actor = "An inspector who alters a notice"
    effect = "is liable on conviction to a fine not exceeding $5,000"
    wording = f"{actor} {effect}."
    result = _ground(wording, (actor, "on conviction"), effect).artifact
    assert result.status == "interpreted"

    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        _ground(wording, (actor,), effect)


@pytest.mark.parametrize(
    ("node_text", "link_text"),
    [
        (
            "is liable on conviction to a fine",
            "is liable on conviction to a fine not exceeding $5,000",
        ),
        (
            "is liable on conviction to a fine not exceeding $5,000",
            "is liable on conviction to a fine",
        ),
    ],
)
def test_limit_must_be_on_both_sanction_and_consequence_link(node_text, link_text):
    actor = "An inspector who alters a notice"
    text = f"{actor} is liable on conviction to a fine not exceeding $5,000."
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        _ground(text, (actor, "on conviction"), link_text, effect=node_text)


def test_repeated_fines_remain_on_their_own_conviction_clause():
    text = (
        "A keeper convicted of tampering shall be punished with a fine of $500.\r\n"
        "A courier convicted of diversion shall be punished with a fine of $500."
    )
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    effects = [node for node in artifact.nodes if isinstance(node, Effect)]
    assert artifact.status == "interpreted" and len(effects) == 2
    assert effects[0].anchors[0].start < effects[1].anchors[0].start
    link = next(link for link in proposal.links if link.role == "then")
    borrowed = link.model_copy(
        update={"evidence": (link.evidence[0].model_copy(update={"segment": "z2"}),)}
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(
            selection,
            proposal.model_copy(
                update={
                    "links": tuple(
                        borrowed if edge == link else edge for edge in proposal.links
                    )
                }
            ),
        )
