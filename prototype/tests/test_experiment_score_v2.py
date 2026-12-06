import json
from hashlib import sha256
from pathlib import Path

import pytest
from yuho.experiment_score_v2 import compare
from yuho.experiment_score_v3 import compare as compare_v3
from yuho.experiment_score_v4 import compare as compare_v4
from yuho.experiment_score_v5 import compare as compare_v5
from yuho.extract import (
    ReplayExtractor,
    _resolve_candidate,
    extract,
    ground_proposal,
    load_proposal,
    prepare_selection,
)
from yuho.rule_draft import Draft
from yuho.rules import RulesExtractor
from yuho.source import ingest_source
from yuho.validate import load_artifact

FIXTURES = Path(__file__).with_name("fixtures") / "extraction"


@pytest.fixture
def reference():
    data = (FIXTURES / "t2c-permit-reference.json").read_bytes()
    assert (
        sha256(data).hexdigest()
        == "9292a30788bf22831f292e46607467de4b3a34cb87a7a0d70e75bad928dd7d56"
    )
    return load_artifact(data)


@pytest.fixture
def edited(reference):
    document = reference.artifact.model_dump(mode="json")
    return document, {node["id"]: node for node in document["nodes"]}


def _score(reference, document):
    return compare(reference, load_artifact(json.dumps(document).encode()))


def test_exact_fourth_model_proposal_has_evidence_differences_only(reference):
    data = (FIXTURES / "t2c-fourth.proposal.json").read_bytes()
    assert (
        sha256(data).hexdigest()
        == "8aae25fc34d5dc2011af7b2f4e47970c400739ebdd72da0806935e75957c832c"
    )
    source = reference.artifact.sources[0]
    # The historical proposal cites both alternatives on each membership link.
    assert extract(source, ReplayExtractor(data)).artifact.status == "ambiguous"
    actual, _ = _resolve_candidate(prepare_selection(source), load_proposal(data))
    score = compare(reference, actual)
    assert score["legacy_v1"]["critical_errors"] == [
        "condition",
        "operator_scope",
        "scope",
    ]
    assert score["topology_match"] is True
    assert score["evidence_match"] is score["exact_match"] is False
    assert score["critical_errors"] == [] and score["manual_adjudication"]
    assert set(score["differences"]) == {"source_evidence"}
    evidence = score["differences"]["source_evidence"]
    assert {row["prediction_node"] for row in evidence["nodes"]} == {
        "n1",
        "n5",
        "n6",
        "n7",
        "n9",
    }
    assert len(evidence["links"]) == 9


def test_split_anchor_keeps_topology_but_fails_exact_evidence(reference, edited):
    document, nodes = edited
    nodes["open"]["anchors"] = [
        {"source_id": "selection", "start": 42, "end": 51},
        {"source_id": "selection", "start": 52, "end": 59},
    ]
    score = _score(reference, document)
    assert score["topology_match"] is True
    assert score["evidence_match"] is score["full_interpretation_match"] is False
    assert set(score["differences"]) == {"source_evidence"}


def test_imprecise_atomic_evidence_requires_adjudication(reference, edited):
    document, nodes = edited
    nodes["open"]["anchors"][0]["end"] = 51  # "the stall" omits the predicate.
    score = _score(reference, document)
    assert score["topology_match"] is True
    assert score["evidence_match"] is score["exact_match"] is False
    assert score["manual_adjudication"]


def test_wrong_operator_is_critical_with_the_same_node_anchors(reference, edited):
    document, nodes = edited
    nodes["conditions"]["kind"] = "any"
    score = _score(reference, document)
    assert score["topology_match"] is False
    assert "operator_scope" in score["critical_errors"]


def test_same_shape_with_regrouped_operands_changes_topology(reference, edited):
    document, nodes = edited
    nodes["conditions"]["members"][0]["to"] = "food"
    nodes["sales"]["members"][0]["to"] = "open"
    score = _score(reference, document)
    assert score["topology_match"] is False
    assert score["critical_errors"] == ["operator_scope"]
    assert not score["differences"]["topology"]["shape"]


def test_wrong_exception_target_is_critical_with_exact_grounding(reference, edited):
    document, nodes = edited
    document["roots"] = ["qualified_permit"]
    nodes["rule"]["then"]["to"] = "permit"
    nodes["qualified_permit"]["target"]["to"] = "rule"
    nodes["emergency_exception"]["target"]["to"] = "rule"
    score = _score(reference, document)
    assert score["topology_match"] is False
    assert "attachment" in score["critical_errors"]
    assert "source_evidence" not in score["differences"]


def test_missing_condition_is_critical(reference, edited):
    document, nodes = edited
    document["nodes"].remove(nodes["open"])
    document["nodes"].remove(nodes["conditions"])
    nodes["rule"]["condition"]["to"] = "sales"

    score = _score(reference, document)
    assert score["topology_match"] is False
    assert "condition" in score["critical_errors"]
    assert [
        node["node"] for node in score["differences"]["material"]["possible_omissions"]
    ] == ["open"]


def test_invented_condition_is_critical_even_when_quote_is_present(reference, edited):
    document, nodes = edited
    evidence = [{"source_id": "selection", "start": 0, "end": 38}]
    invented = {"kind": "atom", "id": "invented", "anchors": evidence}
    document["nodes"].append(invented)
    nodes["conditions"]["members"].append({"to": "invented", "anchors": evidence})

    score = _score(reference, document)
    assert score["topology_match"] is False
    assert "condition" in score["critical_errors"]
    assert [
        node["node"] for node in score["differences"]["material"]["possible_inventions"]
    ] == ["invented"]


@pytest.mark.parametrize("scorer", [compare, compare_v3])
def test_ambiguous_shared_evidence_is_not_matched_by_node_order(
    reference, edited, scorer
):
    document, nodes = edited
    for key in ("food", "drinks"):
        nodes[key]["anchors"] = nodes["sales"]["anchors"]
    score = scorer(reference, load_artifact(json.dumps(document).encode()))
    assert score["topology_match"] is None
    assert score["manual_adjudication"] and not score["exact_match"]
    assert {
        node["node"]
        for node in score["differences"]["unresolved"]["unpaired"]["prediction"]
    } == {"food", "drinks"}


def test_v3_pairs_shared_citations_through_their_owning_paragraphs():
    source = ingest_source(
        "selection",
        (
            "9. Subject to section 8(2), no licence —\n"
            "  (a) in respect of a stall shall be issued after March; and\n"
            "  (b) to operate a market shall be issued before June."
        ).encode(),
    )
    gold = extract(source, RulesExtractor())
    document = gold.artifact.model_dump(mode="json")
    by_id = {node["id"]: node for node in document["nodes"]}
    for node in document["nodes"]:
        if node["kind"] == "qualified":
            node["anchors"].extend(by_id[node["target"]["to"]]["anchors"])
    document["nodes"].reverse()
    document["roots"].reverse()
    actual = load_artifact(json.dumps(document).encode())
    assert compare(gold, actual)["topology_match"] is None
    score = compare_v3(gold, actual)
    assert score["topology_match"] is True
    assert score["evidence_match"] is score["exact_match"] is False
    assert set(score["differences"]) == {"source_evidence"}

    next(node for node in document["nodes"] if node["kind"] == "reference")[
        "resolution"
    ] = "unresolved"
    drifted = compare_v3(gold, load_artifact(json.dumps(document).encode()))
    assert drifted["topology_match"] is False
    assert "external_reference" in drifted["critical_errors"]


def test_v4_distinguishes_sibling_modifiers_by_their_anchored_citations():
    source = ingest_source(
        "selection",
        (
            "7.—(1) Subject to this section and section 8, the operator must file within —\n"
            "  (a) 2 days in the case of a licensee; or\n"
            "  (b) 5 days in the case of any other operator.\n"
            "(2) The clerk may retain the notice."
        ).encode(),
    )
    gold = extract(source, RulesExtractor())
    assert gold.artifact.status == "interpreted"
    document = gold.artifact.model_dump(mode="json")
    for node in document["nodes"]:
        if node["kind"] == "qualified":
            node["modifiers"].reverse()
    document["nodes"].reverse()
    actual = load_artifact(json.dumps(document).encode())
    assert compare_v3(gold, actual)["exact_match"] is False
    assert compare_v4(gold, actual)["exact_match"] is True

    external = next(
        node
        for node in document["nodes"]
        if node["kind"] == "reference" and node["resolution"] == "outside_selection"
    )
    external["resolution"] = "unresolved"
    drifted = compare_v4(gold, load_artifact(json.dumps(document).encode()))
    assert drifted["exact_match"] is False
    assert "external_reference" in drifted["critical_errors"]


@pytest.fixture
def repeated_citations():
    issue = "The registrar issues a notice"
    withdraw = "The inspector withdraws a notice"
    citation = "either decision"
    requirement = f"The clerk must record {citation}"
    source = ingest_source("selection", f"{issue}. {withdraw}. {requirement}.".encode())
    selection = prepare_selection(source)
    draft = Draft()
    decisions = [
        draft.node("effect", wording, value="state") for wording in (issue, withdraw)
    ]
    duty = draft.node("effect", requirement, value="require")
    for decision in decisions:
        link = draft.node("reference", citation, value="local")
        draft.link(duty, "mentions", link, citation)
        draft.link(link, "refers_to", decision, citation)
    return ground_proposal(selection, draft.proposal(selection, *decisions, duty))


def test_v5_aligns_identical_citations_to_their_respective_destinations(
    repeated_citations,
):
    document = repeated_citations.artifact.model_dump(mode="json")
    document["nodes"].reverse()
    document["roots"].reverse()
    actual = load_artifact(json.dumps(document).encode())

    assert compare_v4(repeated_citations, actual)["topology_match"] is None
    score = compare_v5(repeated_citations, actual)
    assert (
        score["exact_match"]
        is score["topology_match"]
        is score["evidence_match"]
        is True
    )


def test_v5_rejects_a_repeated_citation_to_the_wrong_destination(repeated_citations):
    document = repeated_citations.artifact.model_dump(mode="json")
    first, second = (node for node in document["nodes"] if node["kind"] == "reference")
    second["target"]["to"] = first["target"]["to"]
    actual = load_artifact(json.dumps(document).encode())

    score = compare_v5(repeated_citations, actual)
    assert score["exact_match"] is False
    assert score["topology_match"] is None
    assert "attachment" in score["legacy_v1"]["critical_errors"]
    assert compare_v5(actual, actual)["topology_match"] is None


def test_v5_still_checks_anchors_on_aligned_citation_links(repeated_citations):
    document = repeated_citations.artifact.model_dump(mode="json")
    first = next(node for node in document["nodes"] if node["kind"] == "reference")
    # Drop the word "decision" from the target edge's evidence only.
    first["target"]["anchors"][0]["end"] -= len(" decision")
    actual = load_artifact(json.dumps(document).encode())

    score = compare_v5(repeated_citations, actual)
    assert score["topology_match"] is True
    assert score["exact_match"] is score["evidence_match"] is False
    assert (
        score["differences"]["source_evidence"]["links"][0]["reference_link"][1]
        == "refers_to"
    )


@pytest.mark.parametrize("status", ["ambiguous", "unsupported"])
def test_matching_withholding_is_correct_abstention(reference, edited, status):
    document, nodes = edited
    document["roots"] = ["gap"]
    document["status"] = status
    document["nodes"] = [
        {
            "id": "gap",
            "kind": "issue",
            "status": status,
            "reason": "Independent synthetic withholding fixture.",
            "anchors": nodes["rule"]["anchors"],
        }
    ]
    withheld = load_artifact(json.dumps(document).encode())
    match, missed = compare(withheld, withheld), compare(reference, withheld)
    assert match["correct_abstention"] and match["exact_match"]
    assert not match["full_interpretation_match"]
    assert not missed["correct_abstention"]
    assert missed["differences"]["unresolved"]["interpretation_status"] == [
        "interpreted",
        status,
    ]
