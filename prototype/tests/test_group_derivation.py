from yuho.ast import All
from yuho.diagnostics import CompilerError
from yuho.extract import _resolve_candidate, ground_proposal, prepare_selection
from yuho.group_derivation import same_derivation
from yuho.rules import RulesExtractor
from yuho.source import ingest_source


def test_source_grammar_checks_relationships_independently_of_proposal_ids():
    text = (
        "(3) The custodian must not release an inspection report unless the respondent "
        "has been served with a copy together with prior written notice."
    )
    selection = prepare_selection(ingest_source("selection", text.encode()))
    proposal = RulesExtractor().propose(selection)
    names = {n.id: f"item_{i}" for i, n in enumerate(reversed(proposal.nodes))}
    renamed = proposal.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(update={"id": names[n.id]})
                for n in reversed(proposal.nodes)
            ),
            "links": tuple(
                link.model_copy(
                    update={"owner": names[link.owner], "to": names[link.to]}
                )
                for link in proposal.links
            ),
            "roots": tuple(names[root] for root in proposal.roots),
        }
    )
    expected = ground_proposal(selection, proposal)
    actual = ground_proposal(selection, renamed)
    assert any(isinstance(n, All) for n in expected.artifact.nodes)
    assert same_derivation(actual.artifact, expected.artifact)

    members = [link for link in renamed.links if link.role == "member"]
    assert len(members) == 2
    changed = renamed.model_copy(
        update={
            "links": tuple(
                link.model_copy(update={"evidence": members[1].evidence})
                if link is members[0]
                else link
                for link in renamed.links
            )
        }
    )
    candidate, _ = _resolve_candidate(selection, changed)
    assert not same_derivation(candidate.artifact, expected.artifact)
    try:
        result = ground_proposal(selection, changed)
    except CompilerError as error:
        assert error.diagnostics[0].code in {"EVIDENCE_SCOPE", "GROUP_SCOPE_UNVERIFIED"}
    else:
        assert not any(isinstance(n, All) for n in result.artifact.nodes)
