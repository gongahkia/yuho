import json
import os
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

from yuho.analysis import analyze, render_analysis
from yuho.cli import main
from yuho.diagnostics import CompilerError
from yuho.extract import Evidence, ground_proposal, prepare_selection
from yuho.rules import RulesExtractor
from yuho.source import Anchor
from yuho.validate import load_artifact


RULE = "The clerk must issue the café permit."
FIRST_SUBSECTION = f"71.—(1) {RULE}\r\n"
SECOND_SUBSECTION = "(2) The registrar shall issue a receipt under subsection (1)."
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


@pytest.mark.parametrize("long", [False, True])
def test_interleaved_subsections_preserve_rule_links_and_illustration_qualifiers(long):
    first = FIRST_SUBSECTION
    example = "If the café is closed, the clerk waits unless the manager opens it."
    illustrations = "Illustration\r\n  " + example + "\r\n"
    second = SECOND_SUBSECTION
    if long:
        second += "".join(
            f"\r\n({number}) The clerk must retain ledger {number} "
            + "for the historical record " * 12
            + "permanently."
            for number in range(3, 13)
        )
    raw = (first + illustrations + second).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    assert result.illustrations is not None
    assert result.diagram == analyze((first + second).encode()).diagram
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert all(
        anchor["end"] <= len(first.encode())
        or anchor["start"] >= len((first + illustrations).encode())
        for item in (*result.source_map["nodes"], *result.source_map["edges"])
        for anchor in item["anchors"]
    )
    assert any(
        source.recover_text(Anchor.model_validate(anchor)) == example
        for node in result.illustrations.source_map["nodes"]
        for anchor in node["anchors"]
    )
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    assert ground_proposal(selection, proposal).artifact == artifact
    node = proposal.nodes[0]
    forged = node.model_copy(
        update={"evidence": (*node.evidence, Evidence(segment="s0", excerpt=example))}
    )
    cites_illustration = proposal.model_copy(
        update={"nodes": (forged, *proposal.nodes[1:])}
    )
    with pytest.raises(CompilerError, match="UNACCOUNTED_QUALIFIER"):
        ground_proposal(selection, cites_illustration)


def test_operating_exception_after_illustration_remains_in_extraction_scope():
    source = (
        RULE
        + "\nIllustration\n  A clerk issued a permit.\n"
        + "Exception.—The duty does not apply if the permit has expired."
    )
    result = analyze(source.encode())
    artifact = result.validated.artifact
    assert artifact.status == "unsupported"
    (original,) = artifact.sources
    assert [original.recover_text(node.anchors[0]) for node in artifact.nodes] == [
        RULE,
        "Exception.—The duty does not apply if the permit has expired.",
    ]
    assert result.illustrations is not None


def test_partial_punishment_keeps_unresolved_explanation_and_example_separate():
    operative = "Whoever wrongfully retains or transfers a permit, shall be punished with a fine."
    example = "If a permit is expired, the holder sent it to the café."
    explanation = (
        "Explanation 1.—The liability only applies if the holder knew of the expiry."
    )
    raw = f"{operative}\r\nIllustration\r\n\u00a0\u00a0{example}\r\n\u00a0\u00a0{explanation}".encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "partial"
    nodes = {node.id: node for node in artifact.nodes}
    conditional, issue = (nodes[key] for key in artifact.roots)
    assert conditional.kind == "conditional" and issue.kind == "issue"
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert source.recover_text(issue.anchors[0]) == explanation
    assert (
        source.recover_text(conditional.then.anchors[0])
        == "shall be punished with a fine."
    )
    assert result.illustrations is not None
    assert any(
        source.recover_text(Anchor.model_validate(anchor)) == example
        for node in result.illustrations.source_map["nodes"]
        for anchor in node["anchors"]
    )


def test_plausible_but_incomplete_illustration_boundary_abstains_on_whole_selection():
    text = (
        "71.—(1) The clerk must issue the café permit.\n"
        "Illustration\n  An incomplete example\n"
        "(2) The registrar must file a receipt."
    )
    result = analyze(text.encode())
    assert result.validated.artifact.status == "unsupported"
    assert "could not be separated" in result.diagram


@pytest.mark.parametrize(
    "text",
    [RULE + "\n" + ILLUSTRATION, FIRST_SUBSECTION + ILLUSTRATION + SECOND_SUBSECTION],
)
def test_cli_produces_both_diagrams_and_source_maps(tmp_path, text):
    source = tmp_path / "selection.txt"
    source.write_bytes(text.encode())
    archive = tmp_path / "analysis.zip"
    assert main(["analyze", str(source), "--output", str(archive)]) == 0
    artifact_path = tmp_path / "ast.json"
    output = tmp_path / "rules.mmd"
    with ZipFile(archive) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["status"] == "interpreted"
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


@pytest.mark.parametrize(
    "text",
    [RULE + "\n" + ILLUSTRATION, FIRST_SUBSECTION + ILLUSTRATION + SECOND_SUBSECTION],
)
def test_mermaid_parser_accepts_the_rule_and_illustration_diagrams(tmp_path, text):
    prefix = os.environ.get("YUHO_MERMAID_TEST_PREFIX")
    if not prefix:
        pytest.skip("set YUHO_MERMAID_TEST_PREFIX to run Mermaid parser integration")
    result = analyze(text.encode())
    illustration = result.illustrations
    assert illustration is not None
    for view in (result, illustration):
        diagram = tmp_path / "diagram.mmd"
        mapping = tmp_path / "diagram.map.json"
        diagram.write_text(view.diagram)
        mapping.write_text(json.dumps(view.source_map))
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
