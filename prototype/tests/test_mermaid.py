import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from yuho.diagnostics import CompilerError
from yuho.graph import project, source_map
from yuho.mermaid import to_mermaid
from yuho.validate import load_artifact

CONDITIONAL_DIAGRAM = """flowchart TD
    n_rule["IF"]
    n_expiry["a licence expires"]
    n_return["REQUIRE: the holder must return it"]
    n_rule e_rule_1@-->|"when"| n_expiry
    n_rule e_rule_2@-->|"then"| n_return
"""


def test_conditional_output_has_no_invented_else(artifact):
    assert to_mermaid(project(artifact())) == CONDITIONAL_DIAGRAM


def test_order_of_node_table_is_not_render_order(raw_artifact):
    data = raw_artifact("conditional")
    data["nodes"].reverse()
    assert (
        to_mermaid(project(load_artifact(json.dumps(data).encode())))
        == CONDITIONAL_DIAGRAM
    )


def test_key_markers_remain_visible_in_serialization(artifact):
    assert '["ALL"]' in to_mermaid(project(artifact("nested")))
    assert '["ANY"]' in to_mermaid(project(artifact("nested")))
    assert '["NOT"]' in to_mermaid(project(artifact("nested")))
    assert 'n_unless e_unless_2@-->|"exception to"| n_display' in to_mermaid(
        project(artifact("exception"))
    )
    assert "outside selection: section 4" in to_mermaid(project(artifact("reference")))
    diagram = to_mermaid(project(artifact("partial")))
    assert "AMBIGUOUS:" in diagram and "UNSUPPORTED:" in diagram


def test_adversarial_label_stays_on_one_line(artifact):
    graph = project(artifact())
    label = 'é "quoted" ]\nflowchart TD\n%% label | & <b> #34; \\ : `\x00'
    changed = replace(
        graph, nodes=(replace(graph.nodes[0], label=label), *graph.nodes[1:])
    )
    diagram = to_mermaid(changed)
    line = diagram.splitlines()[1]
    assert "#34;quoted#34; #93; ⏎ flowchart TD ⏎ #37;#37; label" in line
    assert "#124; #38; #60;b#62; #35;34#59;" in line
    assert "#92; : #96;�" in line
    assert len(diagram.splitlines()) == len(CONDITIONAL_DIAGRAM.splitlines())
    assert "<b>" not in diagram and "\x00" not in diagram


def test_plain_labels_keep_statutory_punctuation_visible(artifact):
    graph = project(artifact())
    label = "PERMIT: $5,000 or 6\u00a0months (section 3) … $$formula$$"
    graph = replace(
        graph, nodes=(replace(graph.nodes[0], label=label), *graph.nodes[1:])
    )
    assert (
        "PERMIT: #36;5,000 or 6 months (section 3) … #36;#36;formula#36;#36;"
        in to_mermaid(graph)
    )
    ordinary = replace(
        graph,
        nodes=(replace(graph.nodes[0], label=label.split(" $$")[0]), *graph.nodes[1:]),
    )
    assert "PERMIT: $5,000 or 6 months (section 3) …" in to_mermaid(ordinary)


def test_renderer_refuses_unsafe_identifiers_and_invalid_endpoints(artifact):
    graph = project(artifact())
    bad_node = replace(graph.nodes[0], id="n_x\nflowchart TD")
    with pytest.raises(CompilerError, match="GRAPH_ID"):
        to_mermaid(replace(graph, nodes=(bad_node, *graph.nodes[1:])))
    bad_edge = replace(graph.edges[0], target="n_missing")
    with pytest.raises(CompilerError, match="GRAPH_ENDPOINT"):
        to_mermaid(replace(graph, edges=(bad_edge, *graph.edges[1:])))


@pytest.mark.parametrize(
    "name",
    [
        "conditional",
        "nested",
        "exception",
        "definition",
        "reference",
        "partial",
        "escaping",
    ],
)
def test_real_mermaid_parser(artifact, tmp_path, name):
    prefix = os.environ.get("YUHO_MERMAID_TEST_PREFIX")
    if prefix is None:
        pytest.skip(
            "set YUHO_MERMAID_TEST_PREFIX to run the optional Mermaid parser check"
        )
    graph = project(artifact("conditional" if name == "escaping" else name))
    if name == "escaping":
        graph = replace(
            graph,
            nodes=(
                replace(
                    graph.nodes[0], label='Café ]"\nflowchart TD\nn_fake[x] | #34; <b>'
                ),
                *graph.nodes[1:],
            ),
        )
    diagram = tmp_path / "diagram.mmd"
    mapping = tmp_path / "map.json"
    diagram.write_text(to_mermaid(graph), encoding="utf-8")
    mapping.write_text(json.dumps(source_map(graph)), encoding="utf-8")
    check = subprocess.run(
        [
            "node",
            Path(__file__).with_name("check_mermaid.mjs"),
            prefix,
            diagram,
            mapping,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert check.returncode == 0, check.stderr
