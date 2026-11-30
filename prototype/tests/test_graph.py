import json
from copy import deepcopy
from hashlib import sha256

import pytest
from yuho.analysis import analyze
from yuho.ast import Effect, Reference
from yuho.graph import project, project_for_rendering, source_map
from yuho.mermaid import to_mermaid
from yuho.validate import load_artifact, validate_artifact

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


@pytest.mark.parametrize(
    ("separator", "overlapping_rules", "expected"),
    [(",", False, 1), (";", False, 0), (",", True, 0)],
)
def test_scope_note_requires_one_rule_with_adjacent_evidence(
    raw_artifact, separator, overlapping_rules, expected
):
    data = raw_artifact("conditional")
    source = data["sources"][0]
    opening, effect = source["text"].split(", ")
    withheld = "or the licence was suspended"
    source["text"] = f"{opening}{separator} {withheld}, {effect}"
    source["sha256"] = sha256(source["text"].encode()).hexdigest()
    issue_start = len(opening) + len(separator) + 1
    issue_end = issue_start + len(withheld)
    issue_span = {"source_id": "selection", "start": issue_start, "end": issue_end}
    rule, _, obligation = data["nodes"]
    end = obligation["anchors"][0]
    end.update(start=issue_end + 2, end=len(source["text"]) - 1)
    rule["then"]["anchors"][-1] = end
    rule["anchors"] = [rule["condition"]["anchors"][0], end]
    if overlapping_rules:
        duplicate, test, outcome = deepcopy(data["nodes"])
        duplicate["id"] = "competing_rule"
        duplicate["condition"]["to"] = test["id"] = "other_condition"
        duplicate["then"]["to"] = outcome["id"] = "other_obligation"
        data["roots"].append(duplicate["id"])
        data["nodes"].extend((duplicate, test, outcome))
    data["status"] = "partial"
    data["roots"].append("scope_issue")
    data["nodes"].append(
        {
            "id": "scope_issue",
            "kind": "issue",
            "status": "ambiguous",
            "anchors": [issue_span],
            "reason": "The application of this alternative is unclear.",
        }
    )
    validated = load_artifact(json.dumps(data).encode())
    semantic = project(validated)
    display = project_for_rendering(validated)
    assert display.roots == semantic.roots
    assert display.nodes == semantic.nodes
    assert display.edges[: len(semantic.edges)] == semantic.edges
    assert len(display.edges) - len(semantic.edges) == expected
    if expected:
        note = display.edges[-1]
        assert (note.source, note.target, note.kind) == (
            "n_rule",
            "n_scope_issue",
            "scope_note",
        )
        assert validated.artifact.sources[0].recover_text(note.anchors[0]) == withheld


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


def test_reading_view_shows_shared_regulatory_power_before_distinct_options():
    raw = (
        "(1) A Board may make rules for carrying out this Part and, without limiting "
        "such general power, may make rules for all or any of the following purposes:\r\n"
        "  (a) accrediting café operators;\r\n"
        "  (b) maintaining registers.\r\n"
        "(2) Without limiting subsection (1), A Board may make rules to provide for "
        "the recognition of operators, including any requirements —\r\n"
        "  (a) relating to notices required by section 4; and\r\n"
        "  (b) that operators keep a register."
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    graph = project_for_rendering(result.validated)
    full = project(result.validated)
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert result.diagram == to_mermaid(graph)
    assert result.diagram.startswith("flowchart LR\n")
    assert "@-.->" in result.diagram
    assert result.source_map == source_map(graph)
    (heading,) = [node for node in graph.nodes if node.kind == "scope"]
    assert [source.recover_text(anchor) for anchor in heading.anchors] == [
        "A Board may make rules",
        "for all or any of the following purposes",
    ]
    assert heading.id in graph.roots and "all or any" in heading.label
    by_id = {node.id: node for node in graph.nodes}
    purpose_edges = [
        edge
        for edge in graph.edges
        if edge.kind == "scope" and edge.source == heading.id
    ]
    assert [by_id[e.target].label for e in purpose_edges] == [
        "accrediting café operators",
        "maintaining registers",
    ]
    for edge in purpose_edges:
        assert (
            source.recover_text(by_id[edge.target].anchors[0])
            == by_id[edge.target].label
        )
        assert by_id[edge.target].ast_id == edge.ast_id
        assert by_id[edge.target].id not in graph.roots
        assert set(heading.anchors).issubset(edge.anchors)
    (citation,) = [
        edge
        for edge in graph.edges
        if edge.kind == "refers_to" and edge.source == heading.id
    ]
    assert (
        source.recover_text(citation.anchors[0])
        == "without limiting such general power"
    )
    assert citation.target == full.roots[0]
    scopes = [
        edge
        for edge in graph.edges
        if edge.kind == "scope" and edge.source != heading.id
    ]
    assert len(scopes) == 2
    assert scopes[0].source == scopes[1].source
    assert scopes[0].source in graph.roots
    assert len(full.nodes) == len(graph.nodes) + 3
    assert len(full.edges) == len(graph.edges) + 3
    for edge, expected in zip(
        scopes, ("relating to notices", "that operators"), strict=True
    ):
        option = by_id[edge.target]
        original = next(node for node in full.nodes if node.id == option.id)
        assert set(original.anchors) == set(option.anchors)
        assert source.recover_text(option.anchors[0]).startswith(expected)
        assert expected in option.label
        assert by_id[edge.source].label.startswith("PERMIT: A Board may")
        assert edge.target not in graph.roots
        reference = next(node for node in full.nodes if node.ast_id == edge.ast_id)
        assert all(anchor in edge.anchors for anchor in reference.anchors)
    assert any(node.label == "outside selection: section 4" for node in graph.nodes)

    # An option with two distinct local targets needs both citation paths.
    owner = next(
        node for node in artifact.nodes if node.id == by_id[scopes[0].target].ast_id
    )
    ref = next(node for node in artifact.nodes if node.id == scopes[0].ast_id)
    assert isinstance(owner, Effect) and isinstance(ref, Reference) and ref.target
    extra = ref.model_copy(
        update={
            "id": "another_reference",
            "target": ref.target.model_copy(update={"to": artifact.roots[0]}),
        }
    )
    expanded = owner.model_copy(
        update={
            "references": (
                *owner.references,
                owner.references[0].model_copy(update={"to": extra.id}),
            )
        }
    )
    with_second_link = artifact.model_copy(
        update={
            "nodes": (
                *(expanded if node.id == owner.id else node for node in artifact.nodes),
                extra,
            ),
        }
    )
    display = project_for_rendering(validate_artifact(with_second_link))
    assert any(node.ast_id == extra.id for node in display.nodes)
    assert not any(
        edge.kind == "scope" and edge.target == scopes[0].target
        for edge in display.edges
    )


def test_reading_view_keeps_the_substantive_penalty_limit_in_a_long_label():
    terms = (
        "a fine not exceeding $37,500 or imprisonment for a term "
        "not exceeding 24 months or both"
    )
    raw = (
        "(1) The Board may make regulations for carrying out this Division and, "
        "without limiting such general power, may make regulations for the following purposes:\n"
        "  (a) licensing operators;\n"
        "  (b) prescribing forms.\n"
        "(2) Regulations made under this section may provide that a contravention of "
        "a specified provision shall be an offence and may provide penalties for "
        + terms
        + "."
    ).encode()
    result = analyze(raw)
    assert result.validated.artifact.status == "interpreted"
    (penalty,) = [
        node
        for node in project_for_rendering(result.validated).nodes
        if "may provide penalties for" in node.label
    ]
    assert penalty.label.endswith(terms)
    assert len(penalty.label) <= 160
