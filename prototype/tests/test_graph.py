import json
from hashlib import sha256

import pytest
from yuho.graph import project, source_map
from yuho.validate import load_artifact

EXPECTED = {
    "conditional": (
        "interpreted",
        [
            ("rule", "expiry", "when"),
            ("rule", "return", "then"),
        ],
    ),
    "nested": (
        "interpreted",
        [
            ("rule", "criteria", "when"),
            ("rule", "permit", "then"),
            ("criteria", "open", "member"),
            ("criteria", "alternatives", "member"),
            ("alternatives", "food", "member"),
            ("alternatives", "no_drinks", "member"),
            ("no_drinks", "drinks", "operand"),
        ],
    ),
    "exception": (
        "interpreted",
        [
            ("qualified", "display", "qualifies"),
            ("qualified", "unless", "modifier"),
            ("unless", "exempt", "exception_when"),
            ("unless", "display", "exception_to"),
        ],
    ),
    "definition": ("interpreted", []),
    "reference": (
        "interpreted",
        [
            ("qualified", "issue", "qualifies"),
            ("qualified", "limit", "modifier"),
            ("limit", "section_four", "subject_to"),
        ],
    ),
    "partial": ("partial", []),
}


@pytest.mark.parametrize("name", EXPECTED)
def test_expected_graph_relations_and_provenance(artifact, name):
    validated = artifact(name)
    graph = project(validated)
    status, expected_edges = EXPECTED[name]
    assert graph.status == status
    assert graph.roots == tuple(f"n_{node_id}" for node_id in validated.artifact.roots)
    by_id = {n.id: n.ast_id for n in graph.nodes}
    assert len(by_id) == len(validated.artifact.nodes)
    assert [
        (by_id[e.source], by_id[e.target], e.kind) for e in graph.edges
    ] == expected_edges

    mapping = source_map(graph)
    assert len(mapping["nodes"]) == len(graph.nodes)
    assert len(mapping["edges"]) == len(graph.edges)
    assert mapping["sources"][0]["sha256"] == validated.artifact.sources[0].sha256
    for entry in [*mapping["nodes"], *mapping["edges"]]:
        assert entry["ast_id"] in by_id.values() and entry["anchors"]
        assert all(a["end"] > a["start"] for a in entry["anchors"])


def test_selected_labels_and_exact_anchoring(artifact):
    synthetic = artifact("exception")
    graph = project(synthetic)
    source = synthetic.artifact.sources[0]
    exception = next(e for e in graph.edges if e.kind == "exception_to")
    assert [source.recover_text(anchor) for anchor in exception.anchors] == [
        "An operator must display a permit",
        "unless",
    ]
    assert exception.target == "n_display"
    assert {n.ast_id: n.label for n in project(artifact("nested")).nodes}[
        "drinks"
    ] == "(b) it … serve drinks"
    assert (
        project(artifact("definition")).nodes[0].label
        == "“Café” means a place that serves tea"
    )
    assert (
        project(artifact("reference")).nodes[-1].label == "outside selection: section 4"
    )
    assert [n.label.split(":")[0] for n in project(artifact("partial")).nodes] == [
        "PERMIT",
        "AMBIGUOUS",
        "UNSUPPORTED",
    ]


def test_explicit_alternative_is_projected(raw_artifact):
    data = raw_artifact("conditional")
    source = data["sources"][0]
    start = len(source["text"].encode()) + 1
    source["text"] += " Otherwise, the holder may keep a copy."
    source["sha256"] = sha256(source["text"].encode()).hexdigest()
    end = len(source["text"].encode())
    text_anchor = {
        "source_id": "selection",
        "start": start + len("Otherwise, "),
        "end": end,
    }
    cue_anchor = {
        "source_id": "selection",
        "start": start,
        "end": start + len("Otherwise"),
    }
    data["nodes"][0]["anchors"][0]["end"] = end
    data["nodes"][0]["otherwise"] = {"to": "copy", "anchors": [cue_anchor]}
    data["nodes"].append(
        {"id": "copy", "kind": "effect", "mode": "permit", "anchors": [text_anchor]}
    )
    graph = project(load_artifact(json.dumps(data).encode()))
    assert [
        (e.source, e.target, e.kind) for e in graph.edges if e.kind == "otherwise"
    ] == [
        ("n_rule", "n_copy", "otherwise"),
    ]
