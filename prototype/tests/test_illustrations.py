import json
import os
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

from yuho.analysis import analyze, render_analysis
from yuho.ast import (
    All,
    Conditional,
    Effect,
    ExceptionModifier,
    Issue,
    Qualified,
    Reference,
    SubjectTo,
)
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


def test_an_illustration_cross_reference_is_a_source_note():
    note = "The last section is subject to the same illustration as section\u00a012A."
    data = (RULE + "\r\nIllustration\r\n    " + note + "\r\n").encode()
    result = analyze(data)
    assert result.validated.artifact.status == "interpreted"
    assert result.diagram == analyze(RULE.encode()).diagram
    illustration = result.illustrations
    assert illustration is not None
    heading, reference = illustration.source_map["nodes"]
    assert heading["kind"] == "heading" and reference["kind"] == "source_note"
    assert "same illustration as section 12A" in illustration.diagram
    anchor = Anchor.model_validate(reference["anchors"][0])
    (source,) = result.validated.artifact.sources
    assert source.original_bytes() == data
    assert source.recover_text(anchor) == note


@pytest.mark.parametrize(
    "coordination",
    [",\r\nand ", ", and\r\n", ",\nor ", ", or\n"],
)
def test_dropped_indentation_keeps_comma_linked_example_wording(coordination):
    example = "(a) A issues a café permit" + coordination + "records the date."
    second = "(b) B files a receipt."
    result = analyze(
        (RULE + "\nIllustrations\n  " + example + "\n  " + second).encode()
    )
    assert result.validated.artifact.status == "interpreted"
    assert result.diagram == analyze(RULE.encode()).diagram
    assert result.illustrations is not None
    source = result.validated.artifact.sources[0]
    assert [
        source.recover_text(Anchor.model_validate(node["anchors"][0]))
        for node in result.illustrations.source_map["nodes"]
        if node["kind"] == "example"
    ] == [example, second]


@pytest.mark.parametrize("lead", ["A files the notice.", "A files the notice,\n"])
def test_dropped_indentation_needs_punctuation_and_an_adjacent_line(lead):
    result = analyze(
        (RULE + "\nIllustrations\n  (a) " + lead + "\nand B waits.").encode()
    )
    assert result.validated.artifact.status == "unsupported"
    assert result.illustrations is not None
    assert "and B waits" not in result.illustrations.diagram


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


def test_attempt_examples_stay_distinct_from_the_substantial_step_test():
    raw = (
        "8.—(1) A person attempts to commit an offence punishable by this Act or by any "
        "other written law who, with the intention of committing that offence, takes a "
        "substantial step towards the commission of that offence.\r\n"
        "(2) For the purposes of subsection (1), an act is a substantial step towards "
        "the commission of an offence if it is strongly corroborative of an intention "
        "to commit the offence and the following are examples of acts which in the "
        "circumstances of each case may constitute taking a substantial step:\r\n"
        "  (a) forwarding a marked café notice;\r\n"
        "  (b) lodging a duplicate return.\r\n"
        "(3) A person may attempt the doing of a thing despite the existence of facts of "
        "which she is unaware which make the doing of the thing impossible.\r\n"
        "Illustration\r\n  The holder files a return the clerk cannot receive."
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    source = artifact.sources[0]
    assert artifact.status == "interpreted" and source.original_bytes() == raw
    assert result.illustrations is not None
    nodes = {node.id: node for node in artifact.nodes}
    attempt, criterion, examples, impossibility = [
        nodes[root] for root in artifact.roots
    ]
    assert isinstance(attempt, Conditional) and isinstance(criterion, Conditional)
    assert isinstance(examples, Conditional) and isinstance(impossibility, Effect)
    assert "strongly corroborative" in source.recover_text(
        criterion.condition.anchors[0]
    )
    assert "in the circumstances of each case may" in source.recover_text(
        examples.then.anchors[0]
    )
    assert impossibility.mode == "state"
    assert all(
        b"cannot receive" not in raw[a.start : a.end]
        for node in artifact.nodes
        for a in node.anchors
    )


@pytest.mark.parametrize("supported_provisos", [True, False])
def test_numbered_exception_after_illustration_preserves_qualifier_scope(
    supported_provisos,
):
    lead = (
        "51. Except in the cases hereinafter excepted a permit breach is serious —\r\n"
        "  (a) if the clerk acts intentionally; or\r\n"
        "  (b) if the holder knowingly omits a return.\r\n"
    )
    illustration = (
        "Illustrations\r\n   (a) If the café is closed, an inspector waits.\r\n"
    )
    heading = "When a permit breach is not serious\r\n"
    exception = "    Exception 1.—A permit breach is not serious if the holder files a correction.\r\n"
    tail = (
        "The above exception is subject to the following provisos:\r\n"
        "  (a) that the return remains open;\r\n"
        "  (b) that the holder notifies the clerk."
        if supported_provisos
        else "The above exception is subject to the notice requirement."
    )
    raw = (lead + illustration + heading + exception + tail).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert (source := artifact.sources[0]).original_bytes() == raw
    assert result.illustrations is not None
    assert "inspector waits" in result.illustrations.diagram
    start, end = len(lead.encode()), len((lead + illustration).encode())
    assert all(
        anchor["end"] <= start or anchor["start"] >= end
        for item in (*result.source_map["nodes"], *result.source_map["edges"])
        for anchor in item["anchors"]
    )
    nodes = {node.id: node for node in artifact.nodes}
    main, restricted = [nodes[root] for root in artifact.roots]
    assert isinstance(main, Qualified)
    exclusion = nodes[main.modifiers[0].to]
    assert isinstance(exclusion, ExceptionModifier)
    refs = [node for node in artifact.nodes if isinstance(node, Reference)]
    if supported_provisos:
        assert artifact.status == "interpreted" and isinstance(restricted, Qualified)
        assert any(ref.target and ref.target.to == restricted.id for ref in refs)
        limit = nodes[restricted.modifiers[0].to]
        assert isinstance(limit, SubjectTo)
        requirement = nodes[limit.reference.to]
        assert isinstance(requirement, Reference) and requirement.target
        requirements = nodes[requirement.target.to]
        branch = nodes[restricted.target.to]
        assert isinstance(requirements, All) and isinstance(branch, Conditional)
        assert branch.then.to != main.target.to
        assert [source.recover_text(span) for span in requirements.anchors] == [
            "that the return remains open",
            "that the holder notifies the clerk",
        ]
    else:
        assert artifact.status == "partial" and isinstance(restricted, Issue)
        assert any(ref.resolution == "unresolved" for ref in refs)
        assert source.recover_text(restricted.anchors[0]) == heading + exception + tail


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


FINDER_EXPLANATION = (
    "Whoever dishonestly misappropriates or converts to their own use movable property, "
    "shall be punished with a fine.\r\n"
    "Illustration\r\n   If the finder finds a café receipt, they keep it.\r\n"
    "   Explanation 1.—A dishonest misappropriation for a time only is a misappropriation "
    "within the meaning of this section.\r\n"
    "Illustration\r\n   This section applies to the finder’s receipt.\r\n"
    "   Explanation 2.—A person who finds property not in the possession of any other person, "
    "and takes such property for the purpose of protecting it for, or of restoring it to the owner, "
    "does not take or misappropriate it dishonestly, and is not guilty of an offence; "
    "but he is guilty of the offence above defined, if he uses it, when he knows the owner "
    "or has kept it for a reasonable time.\r\n"
    "   What are reasonable means, or what is a reasonable time in such a case, is a question of fact.\r\n"
    "   It is not necessary that the finder should know the owner’s name; it is sufficient if, "
    "at the time of appropriating it, he does not believe it to be his own property, "
    "or in good faith believe the owner cannot be found.\r\n"
    "Illustration\r\n   The finder reads a receipt stamped with a name."
).encode()


def test_finder_explanations_keep_supported_scope_and_narrow_withheld_regions():
    result = analyze(FINDER_EXPLANATION)
    artifact = result.validated.artifact
    assert artifact.status == "partial"
    (source,) = artifact.sources
    assert source.original_bytes() == FINDER_EXPLANATION
    nodes = {node.id: node for node in artifact.nodes}
    rule, inclusion, protected, liability, fact, identification, belief = (
        nodes[key] for key in artifact.roots
    )
    assert rule.kind == inclusion.kind == protected.kind == "conditional"
    assert fact.kind == identification.kind == "effect"
    assert liability.kind == belief.kind == "issue"
    assert liability.status == belief.status == "ambiguous"
    assert source.recover_text(liability.anchors[0]).startswith("but he is guilty")
    assert source.recover_text(identification.anchors[0]) == (
        "It is not necessary that the finder should know the owner’s name"
    )
    assert source.recover_text(belief.anchors[0]).startswith("it is sufficient if")
    refs = [node for node in artifact.nodes if node.kind == "reference"]
    assert [source.recover_text(node.anchors[0]) for node in refs] == [
        "this section",
        "misappropriate it dishonestly",
    ]
    assert all(node.target.to == rule.condition.to for node in refs)
    guard = nodes[protected.condition.to]
    assert guard.kind == "all" and nodes[guard.members[1].to].kind == "any"
    assert result.illustrations is not None
    illustrations = result.illustrations.source_map["nodes"]
    assert sum(node["kind"] == "example" for node in illustrations) == 3
    for entry in illustrations:
        for span in entry["anchors"]:
            assert all(
                a.end <= span["start"] or a.start >= span["end"]
                for node in artifact.nodes
                for a in node.anchors
            )


def test_unrecognised_finder_clause_keeps_first_explanation_and_withholds_second():
    raw = FINDER_EXPLANATION.replace(
        b"protecting it for, or", b"protecting it for, and"
    )
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "partial"
    nodes = {node.id: node for node in artifact.nodes}
    rule, inclusion, unresolved = (nodes[key] for key in artifact.roots)
    assert rule.kind == inclusion.kind == "conditional" and unresolved.kind == "issue"
    assert (
        artifact.sources[0]
        .recover_text(unresolved.anchors[0])
        .startswith("Explanation 2.")
    )


def test_contrasted_finder_scope_needs_the_retained_protective_consequence():
    source = analyze(FINDER_EXPLANATION).validated.artifact.sources[0]
    selection = prepare_selection(source)
    proposal = RulesExtractor().propose(selection)
    modified = tuple(
        node.model_copy(update={"value": "require"})
        if node.kind == "effect"
        and any("is not guilty" in anchor.excerpt for anchor in node.evidence)
        else node
        for node in proposal.nodes
    )
    with pytest.raises(CompilerError, match="WITHHELD_QUALIFIER_SCOPE"):
        ground_proposal(selection, proposal.model_copy(update={"nodes": modified}))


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
