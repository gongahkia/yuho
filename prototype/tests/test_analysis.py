import json
from hashlib import sha256
from zipfile import ZipFile

import pytest

from yuho.analysis import analyze
from yuho.ast import Reference
from yuho.cli import main
from yuho.layout import MAX_RULE_CHARACTERS
from yuho.validate import load_artifact


@pytest.mark.parametrize(
    ("text", "status"),
    [
        (
            "If the café permit is current,\r\n  the clerk must send the notice.\r\n",
            "interpreted",
        ),
        ("The clerk may not issue a permit.", "ambiguous"),
    ],
)
def test_analyze_writes_a_reproducible_complete_bundle(tmp_path, text, status):
    source = tmp_path / "input.txt"
    data = text.encode()
    source.write_bytes(data)
    first = tmp_path / "first.zip"
    second = tmp_path / "second.zip"
    assert main(["analyze", str(source), "--output", str(first)]) == 0
    assert main(["analyze", str(source), "--output", str(second)]) == 0
    assert first.read_bytes() == second.read_bytes()
    with ZipFile(first) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["status"] == status
        assert set(manifest["files"]) | {"manifest.json"} == set(bundle.namelist())
        for name, info in manifest["files"].items():
            payload = bundle.read(name)
            assert info == {
                "bytes": len(payload),
                "sha256": sha256(payload).hexdigest(),
            }
        assert bundle.read("source.txt") == data
        assert (
            load_artifact(bundle.read("ast.json")).artifact.sources[0].original_bytes()
            == data
        )
        assert json.loads(bundle.read("source-map.json"))["status"] == status
        assert bundle.read("diagram.mmd").startswith(b"flowchart TD\n")
    assert first.stat().st_mode & 0o077 == 0


def test_analyze_does_not_overwrite_or_publish_invalid_input(tmp_path):
    source = tmp_path / "source.txt"
    source.write_bytes(b"The clerk must file the notice.")
    archive = tmp_path / "report.zip"
    archive.write_bytes(b"existing")
    assert main(["analyze", str(source), "--output", str(archive)]) == 2
    assert archive.read_bytes() == b"existing"
    source.write_bytes(b"\xff")
    invalid = tmp_path / "invalid.zip"
    assert main(["analyze", str(source), "--output", str(invalid)]) == 1
    assert not invalid.exists()
    assert not list(tmp_path.glob(".yuho-*"))


def test_analyze_can_use_a_provision_label_without_changing_source(tmp_path):
    source = tmp_path / "source.txt"
    data = (
        b"(2) The holder must give notice.\r\n"
        b"(3) The clerk shall issue a certificate under section 8."
    )
    source.write_bytes(data)
    for context, resolution in (
        ([], "unresolved"),
        (["--provision", "9(2)"], "outside_selection"),
    ):
        archive = tmp_path / f"{resolution}.zip"
        assert main(["analyze", str(source), "--output", str(archive), *context]) == 0
        with ZipFile(archive) as bundle:
            assert bundle.read("source.txt") == data
            artifact = load_artifact(bundle.read("ast.json")).artifact
            (stored_source,) = artifact.sources
            assert stored_source.original_bytes() == data
            if context:
                assert stored_source.metadata.provision == "9(2)"
            else:
                assert stored_source.metadata is None
            (reference,) = (
                node for node in artifact.nodes if isinstance(node, Reference)
            )
            assert reference.resolution == resolution


def test_introduced_definition_group_preserves_exact_terms_and_meanings():
    raw = (
        "10.\u00a0The word “café” denotes a licensed café; "
        "“operator” includes any agent, whether paid or not."
    ).encode()
    artifact = analyze(raw).validated.artifact
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert artifact.status == "interpreted"
    assert [
        (
            node.mode,
            source.recover_text(node.term[0]),
            source.recover_text(node.meaning[0]),
        )
        for node in artifact.nodes
        if node.kind == "definition"
    ] == [
        ("means", "“café”", "a licensed café"),
        ("includes", "“operator”", "any agent, whether paid or not"),
    ]


def test_introduced_definitions_keep_borrowed_meaning_and_context_exception():
    data = (
        'The expression "licence" has the same meaning as in the Permits Act 2000; '
        '"agent" denotes a representative, unless the contrary appears from the context.'
    ).encode()
    artifact = analyze(data).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    first, second = (nodes[key] for key in artifact.roots)
    assert first.kind == "definition" and second.kind == "qualified"
    (source,) = artifact.sources
    reference = nodes[first.references[0].to]
    assert reference.kind == "reference" and reference.resolution == "outside_selection"
    assert source.recover_text(reference.anchors[0]) == "Permits Act 2000"
    assert nodes[second.target.to].kind == "definition"
    assert source.recover_text(second.modifiers[0].anchors[0]) == (
        "unless the contrary appears from the context"
    )


@pytest.mark.parametrize(
    "tail",
    [
        "if the registrar consents.",
        "subject to section 4.",
        "; the registrar may approve another operator.",
        "other than the licensee.",
    ],
)
def test_introduced_definition_does_not_choose_unresolved_scope(tail):
    assert analyze(
        f'The word "agent" means a representative {tail}'.encode()
    ).validated.artifact.status in {"unsupported", "ambiguous"}


def test_long_physical_subsections_keep_local_references_and_exact_source():
    parts = ["(1) The clerk must file the café record."]
    parts.append("(2) The registrar shall issue a receipt under subsection (1).")
    parts.extend(
        f"({index}) The clerk must retain ledger {index} "
        + "for the historical record " * 12
        + "permanently."
        for index in range(3, 13)
    )
    source = ("27.—" + "\r\n".join(parts)).encode()
    assert len(source.decode()) > MAX_RULE_CHARACTERS
    result = analyze(source)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    assert len(artifact.roots) == len(parts)
    (retained,) = artifact.sources
    assert retained.original_bytes() == source
    (reference,) = (node for node in artifact.nodes if node.kind == "reference")
    assert reference.resolution == "local" and reference.target.to == artifact.roots[0]
    assert retained.recover_text(reference.anchors[0]) == "subsection (1)"
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


def test_long_subsection_beyond_budget_yields_bounded_issues():
    first = "(1) The clerk must file the café record."
    long = (
        "(2) The registrar must retain "
        + "the ledger " * MAX_RULE_CHARACTERS
        + "permanently."
    )
    data = f"27.—{first}\n{long}".encode()
    artifact = analyze(data).validated.artifact
    assert artifact.status == "unsupported"
    (source,) = artifact.sources
    assert source.original_bytes() == data
    assert [source.recover_text(node.anchors[0]) for node in artifact.nodes] == [
        first,
        long,
    ]


@pytest.mark.parametrize("second_label", ["(1)", "(3)", "  (2)", "28.\n(2)"])
def test_long_selection_with_unclear_numbering_is_not_repartitioned(second_label):
    text = (
        "27.—(1) The clerk must file the record.\n"
        f"{second_label} The registrar must retain "
        + "the ledger " * MAX_RULE_CHARACTERS
        + "permanently."
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "unsupported"
    (source,) = artifact.sources
    (issue,) = artifact.nodes
    assert source.recover_text(issue.anchors[0]) == text
