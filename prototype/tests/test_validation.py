import json
from copy import deepcopy

import pytest
from yuho.diagnostics import CompilerError
from yuho.validate import MAX_ARTIFACT_BYTES, MAX_DEPTH, MAX_NODES, load_artifact


def validate(data: dict):
    return load_artifact(json.dumps(data).encode())


def rejected(data: dict) -> list:
    with pytest.raises(CompilerError) as error:
        validate(data)
    return list(error.value.diagnostics)


def test_collects_independent_relationship_and_source_failures(raw_artifact):
    data = raw_artifact()
    data["nodes"][0]["condition"]["to"] = "missing"
    data["nodes"][0]["then"]["anchors"] = []
    data["nodes"][1]["anchors"][0]["source_id"] = "wrong"
    data["nodes"][2]["anchors"][0]["end"] = 10000
    data["sources"][0]["sha256"] = "0" * 64
    diagnostics = rejected(data)
    assert {d.code for d in diagnostics} == {
        "NODE_REFERENCE",
        "UNANCHORED",
        "SOURCE_ID",
        "SPAN_RANGE",
        "SOURCE_DIGEST",
        "OWNERSHIP",
    }
    assert next(d for d in diagnostics if d.code == "SOURCE_ID").source_id == "wrong"
    assert next(d for d in diagnostics if d.code == "SPAN_RANGE").node_id == "return"


def test_duplicate_sources_nodes_and_roots(raw_artifact):
    data = raw_artifact()
    for field in ("sources", "nodes", "roots"):
        data[field].append(deepcopy(data[field][0]))
    assert sum(d.code == "DUPLICATE_ID" for d in rejected(data)) == 3


def test_containment_cycle_in_disconnected_component(raw_artifact):
    data = raw_artifact()
    anchors = data["nodes"][0]["anchors"]
    data["nodes"].extend(
        [
            {
                "id": a,
                "kind": "not",
                "anchors": anchors,
                "operand": {"to": b, "anchors": anchors},
            }
            for a, b in [("left", "right"), ("right", "left")]
        ]
    )
    assert {d.code for d in rejected(data)} == {"CONTAINMENT_CYCLE"}


def test_shared_child_and_root_child_are_both_invalid(raw_artifact):
    data = raw_artifact("nested")
    group = next(node for node in data["nodes"] if node["id"] == "criteria")
    group["members"].append(deepcopy(group["members"][0]))
    data["roots"].append("permit")
    assert {d.node_id for d in rejected(data) if d.code == "OWNERSHIP"} == {
        "open",
        "permit",
    }


def test_wrong_type_and_wrong_arity(raw_artifact):
    data = raw_artifact("nested")
    group = next(node for node in data["nodes"] if node["id"] == "criteria")
    group["members"] = [{"to": "permit", "anchors": group["anchors"]}]
    by_code = {d.code: d for d in rejected(data)}
    assert (
        by_code["LINK_KIND"].node_id == by_code["OPERATOR_ARITY"].node_id == "criteria"
    )


def test_exception_cannot_override_another_statement(raw_artifact):
    data = raw_artifact("exception")
    exception = next(node for node in data["nodes"] if node["kind"] == "exception")
    exception["target"]["to"] = "copy"
    (diagnostic,) = rejected(data)
    assert (diagnostic.code, diagnostic.node_id) == ("EXCEPTION_TARGET", "unless")


def test_local_reference_cycle_is_not_containment(raw_artifact):
    data = raw_artifact("exception")
    for owner, target in [("display", "copy"), ("copy", "display")]:
        node = next(item for item in data["nodes"] if item["id"] == owner)
        anchors = node["anchors"]
        node["references"] = [{"to": f"ref_{owner}", "anchors": anchors}]
        data["nodes"].append(
            {
                "id": f"ref_{owner}",
                "kind": "reference",
                "anchors": anchors,
                "resolution": "local",
                "target": {"to": target, "anchors": anchors},
            }
        )
    assert validate(data).artifact.status == "interpreted"


@pytest.mark.parametrize("resolution", ["outside_selection", "unresolved", "local"])
def test_reference_resolution_contract(raw_artifact, resolution):
    data = raw_artifact("reference")
    ref = next(node for node in data["nodes"] if node["kind"] == "reference")
    ref["resolution"] = resolution
    if resolution != "local":
        ref["target"] = {"to": "issue", "anchors": ref["anchors"]}
    assert {d.code for d in rejected(data)} == {"REFERENCE_RESOLUTION"}


def test_interpretation_state_and_withheld_regions(raw_artifact):
    data = raw_artifact("partial")
    data["nodes"][1]["anchors"] = (
        data["nodes"][0]["anchors"] + data["nodes"][1]["anchors"]
    )
    assert {d.code for d in rejected(data)} == {"UNRESOLVED_OVERLAP"}
    data["status"] = "interpreted"
    assert {d.code for d in rejected(data)} == {"INTERPRETATION_STATE"}


@pytest.mark.parametrize(("status", "index"), [("ambiguous", 1), ("unsupported", 2)])
def test_issue_only_outputs_are_valid(raw_artifact, status, index):
    data = raw_artifact("partial")
    data.update(
        status=status, roots=[data["roots"][index]], nodes=[data["nodes"][index]]
    )
    assert validate(data).artifact.status == status


def test_bad_utf8_boundary_and_zero_width_evidence(raw_artifact):
    data = raw_artifact("definition")
    data["nodes"][0]["term"][0]["start"] = 1
    data["nodes"][0]["meaning"][0].update(start=0, end=0)
    assert {d.code for d in rejected(data)} == {"SPAN_BOUNDARY", "SPAN_EMPTY"}


def test_artifact_size_node_count_and_depth_bounds(raw_artifact):
    with pytest.raises(CompilerError, match="RESOURCE_LIMIT"):
        load_artifact(b" " * (MAX_ARTIFACT_BYTES + 1))
    data = raw_artifact()
    data["nodes"] *= MAX_NODES
    assert {d.code for d in rejected(data)} == {"RESOURCE_LIMIT"}

    data = raw_artifact()
    anchors = data["nodes"][0]["anchors"]
    data["nodes"][0]["condition"]["to"] = "nested_0"
    for i in range(MAX_DEPTH):
        target = f"nested_{i + 1}" if i + 1 < MAX_DEPTH else "expiry"
        data["nodes"].append(
            {
                "id": f"nested_{i}",
                "kind": "not",
                "anchors": anchors,
                "operand": {"to": target, "anchors": anchors},
            }
        )
    assert {d.code for d in rejected(data)} == {"RESOURCE_LIMIT"}
