import json
import os
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

from yuho.analysis import analyze, render_analysis
from yuho.cli import main
from yuho.source import Anchor
from yuho.validate import load_artifact


RULE = "The clerk must issue the café permit."
ILLUSTRATION = (
    "Illustrations\r\n"
    "  (a) A clerk issues a café permit.\r\n"
    "      A second line in the same example.\r\n"
    '  (b) A clerk issues a licence marked "[C] & D".\r\n'
    "[Act 1 of 2000 wef 01/01/2001]\r\n"
)


def test_analysis_keeps_example_evidence_separate_from_rule_evidence():
    data = (RULE + "\r\n" + ILLUSTRATION).encode()
    result = analyze(data)
    assert result.validated.artifact.status == "interpreted"
    (source,) = result.validated.artifact.sources
    assert source.original_bytes() == data
    assert result.diagram == analyze(RULE.encode()).diagram
    assert all(
        anchor["end"] <= len(RULE.encode())
        for item in (*result.source_map["nodes"], *result.source_map["edges"])
        for anchor in item["anchors"]
    )
    illustration = result.illustrations
    assert illustration is not None
    assert illustration.diagram.startswith("mindmap\n")
    nodes = illustration.source_map["nodes"]
    assert [node["kind"] for node in nodes] == [
        "heading",
        "example",
        "example",
        "source_note",
    ]
    assert [node["parent"] for node in nodes] == [None, "i_0", "i_0", "i_0"]
    assert [
        source.recover_text(Anchor.model_validate(node["anchors"][0])) for node in nodes
    ] == [
        "Illustrations",
        "(a) A clerk issues a café permit.\r\n      A second line in the same example.",
        '(b) A clerk issues a licence marked "[C] & D".',
        "[Act 1 of 2000 wef 01/01/2001]",
    ]
    assert render_analysis(result.validated).illustrations == illustration


def test_interleaved_and_illustration_only_inputs_keep_the_map():
    interleaved = analyze((RULE + "\n" + ILLUSTRATION + "2. " + RULE).encode())
    assert interleaved.illustrations is not None
    assert interleaved.validated.artifact.status == "unsupported"
    assert "could not be separated" in interleaved.diagram
    in_table = analyze(
        (
            RULE + "\nIllustration\n  A clerk issued a permit.\n"
            "    Exception 2.—A temporary permit may be withheld.\n"
        ).encode()
    )
    assert in_table.illustrations is not None
    assert len(in_table.illustrations.source_map["nodes"]) == 2
    assert "temporary permit" not in in_table.illustrations.diagram
    just_example = analyze("Illustration.—\nA clerk issues a permit.".encode())
    assert just_example.illustrations is not None
    assert "contains illustrations only" in just_example.diagram
    assert analyze(b"The registrar must publish an illustration.").illustrations is None


def test_cli_produces_both_diagrams_and_source_maps(tmp_path):
    source = tmp_path / "selection.txt"
    source.write_bytes((RULE + "\n" + ILLUSTRATION).encode())
    archive = tmp_path / "analysis.zip"
    assert main(["analyze", str(source), "--output", str(archive)]) == 0
    artifact_path = tmp_path / "ast.json"
    output = tmp_path / "rules.mmd"
    with ZipFile(archive) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert {"illustrations.mmd", "illustrations.map.json"} <= manifest[
            "files"
        ].keys()
        artifact_path.write_bytes(bundle.read("ast.json"))
        assert main(["render", str(artifact_path), "--output", str(output)]) == 0
        assert Path(f"{output}.illustrations.mmd").read_bytes() == bundle.read(
            "illustrations.mmd"
        )
        assert json.loads(
            Path(f"{output}.illustrations.map.json").read_bytes()
        ) == json.loads(bundle.read("illustrations.map.json"))
        assert (
            load_artifact(artifact_path.read_bytes())
            .artifact.sources[0]
            .original_bytes()
            == source.read_bytes()
        )


def test_mermaid_parser_accepts_the_illustration_tree(tmp_path):
    prefix = os.environ.get("YUHO_MERMAID_TEST_PREFIX")
    if not prefix:
        pytest.skip("set YUHO_MERMAID_TEST_PREFIX to run Mermaid parser integration")
    illustration = analyze((RULE + "\n" + ILLUSTRATION).encode()).illustrations
    assert illustration is not None
    diagram = tmp_path / "illustrations.mmd"
    mapping = tmp_path / "illustrations.map.json"
    diagram.write_text(illustration.diagram)
    mapping.write_text(json.dumps(illustration.source_map))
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
