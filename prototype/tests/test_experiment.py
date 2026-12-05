import copy
import json
import os
import re
import shutil
from hashlib import sha256
from pathlib import Path

import pytest
from yuho.analysis import render_analysis
from yuho.cli import main
from yuho.diagnostics import CompilerError
from yuho.experiment import Settings, _parse_diagrams, run
from yuho.experiment_inputs import Manifest, Reference, load_record, prepare_cases
from yuho.experiment_score import compare, meaning
from yuho.experiment_score_v2 import compare as compare_v2
from yuho.experiment_score_v4 import compare as compare_v4
from yuho.extract import extract
from yuho.rules import RulesExtractor
from yuho.source import ingest_source
from yuho.validate import load_artifact

FIXTURES = Path(__file__).resolve().parents[1] / "experiments" / "synthetic"


def replace(root, path, data):
    (root / path).write_bytes(data)
    return {"path": path, "sha256": sha256(data).hexdigest()}


@pytest.fixture
def experiment_dir(tmp_path):
    return shutil.copytree(FIXTURES, tmp_path / "input")


@pytest.fixture
def manifest_data(experiment_dir):
    return json.loads((experiment_dir / "manifest.json").read_bytes())


def write_manifest(root, data):
    return root / replace(root, "manifest.json", json.dumps(data).encode())["path"]


def test_manifest_is_closed_bounded_and_requires_distinct_ids(manifest_data):
    load_record(Manifest, json.dumps(manifest_data).encode())
    for update in (
        {"schema_version": "unknown"},
        {"unexpected": True},
        {"cases": [manifest_data["cases"][0]] * 2},
        {
            "live": {
                "approved_models": ["gpt-6.2-sol"],
                "budget_microusd": 2_000_001,
                "max_requests": 4,
                "max_output_tokens": 4096,
            }
        },
    ):
        with pytest.raises(CompilerError, match="EXPERIMENT_SCHEMA"):
            load_record(Manifest, json.dumps(manifest_data | update).encode())


def test_checked_in_manifest_runs_rules_and_replay(
    experiment_dir, tmp_path, monkeypatch
):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("YUHO_ENABLE_LIVE", raising=False)
    manifest = experiment_dir / "manifest.json"
    rules = run(manifest, tmp_path / "rules", Settings("rules", ("segmented",)))
    replay = run(
        manifest, tmp_path / "replay", Settings("replay", ("direct", "segmented"))
    )
    assert rules["counts"] == {"interpreted": 3, "abstention": 4}
    assert replay["counts"] == {"interpreted": 11, "abstention": 3}
    assert not rules["budget"] and not replay["budget"]
    assert rules["comparisons"]["raw_vs_layout"][0]["ast_structure_agreement"]
    assert any(
        not pair["ast_structure_agreement"]
        for pair in replay["comparisons"]["direct_vs_segmented"]
    )
    assert all(
        row["technical"]["mermaid"] and not row["reviewed_reference"]
        for row in replay["rows"]
    )
    assert all(row["semantic"]["exact_match"] is None for row in replay["rows"])
    assert all(
        row["technical"]["product_mermaid"]
        and row["technical"]["product_mermaid_parser"] is None
        for row in replay["rows"]
    )
    partial = next(
        row for row in replay["rows"] if row["id"] == "partial/raw/replay/segmented"
    )
    assert partial["outcome"] == "abstention" and partial["ast_status"] == "partial"
    nested = next(
        row for row in replay["rows"] if row["id"] == "nested/raw/replay/segmented"
    )
    assets = nested["artifacts"]
    data = (tmp_path / "replay" / assets["ast"]["path"]).read_bytes()
    validated = load_artifact(data)
    ast = validated.artifact
    assert (
        ast.sources[0].original_bytes() == (experiment_dir / "nested.txt").read_bytes()
    )
    assert b"\r\n" in ast.sources[0].original_bytes()
    assert sha256(data).hexdigest() == assets["ast"]["sha256"]
    assert b'["ANY"]' in (tmp_path / "replay" / assets["mermaid"]["path"]).read_bytes()
    assert (tmp_path / "replay" / assets["product_mermaid"]["path"]).read_text() == (
        render_analysis(validated).diagram
    )


def test_configured_parser_checks_saved_product(
    experiment_dir, manifest_data, tmp_path
):
    prefix = os.environ.get("YUHO_MERMAID_TEST_PREFIX")
    if prefix is None:
        pytest.skip("Set YUHO_MERMAID_TEST_PREFIX for the Mermaid parser.")
    case = next(case for case in manifest_data["cases"] if case["id"] == "reference")
    manifest_data["cases"] = [case]
    path = write_manifest(experiment_dir, manifest_data)
    output = tmp_path / "checked"
    report = run(
        path, output, Settings("replay", ("segmented",)), mermaid_prefix=Path(prefix)
    )
    (row,) = report["rows"]
    assert row["technical"]["native_mermaid_parser"] is True
    assert row["technical"]["product_mermaid_parser"] is True
    assert row["technical"]["illustrations_mermaid_parser"] is None
    assert report["provenance"]["mermaid_parser"]["mermaid"]
    assets = row["artifacts"]
    product = output / assets["product_mermaid"]["path"]
    mapping = json.loads((output / assets["product_source_map"]["path"]).read_bytes())
    mapping["nodes"][0]["id"] = "n_wrong"
    bad_map = tmp_path / "wrong.json"
    bad_map.write_text(json.dumps(mapping))
    _, checks = _parse_diagrams(Path(prefix), product, bad_map)
    assert checks == [False]


@pytest.mark.parametrize(
    ("variable", "expected"),
    [
        ("YUHO_RULES_REGRESSION_MANIFEST", {"ia_s50", "la_s23", "la_s24b"}),
        (
            "YUHO_RULES_EXPANDED_REGRESSION_MANIFEST",
            {"coa_s175_1_2", "coa_s175a_10", "coa_s197_2_4", "ea_s114", "ea_s116a_5_7"},
        ),
        (
            "YUHO_RULES_BUILDING_CIVIL_REGRESSION_MANIFEST",
            {"bca_s5b", "bca_s25c", "bca_s48_1_2", "cla_s6", "cla_s32"},
        ),
        (
            "YUHO_RULES_NINE_ACT_REGRESSION_MANIFEST",
            {
                "iaa_s19b",
                "lta_s120",
                "irda_s440_1_3",
                "pha_s13_1",
                "ca_s37",
                "epma_s33e_1_3",
                "cons_a100",
                "wc_s10",
                "ita_s37b_3_5",
            },
        ),
        (
            "YUHO_RULES_PENAL_CODE_VALIDATION_MANIFEST",
            {"pc_s23", "pc_s24", "pc_s378", "pc_s379"},
        ),
    ],
)
def test_rules_match_frozen_statutory_regression_cases(tmp_path, variable, expected):
    path = os.environ.get(variable)
    if not path:
        pytest.skip(f"Set {variable} to the private frozen manifest.")

    report = run(Path(path), tmp_path / "rules", Settings("rules", ("segmented",)))
    assert len(report["rows"]) == len(expected)
    assert {row["case"] for row in report["rows"]} == expected
    for row in report["rows"]:
        assert row["reviewed_reference"], row["id"]
        assert row["semantic"]["exact_match"] is True, (
            row["id"],
            row["semantic"]["differences"],
        )
    manifest = Path(path)
    for case in prepare_cases(
        manifest, load_record(Manifest, manifest.read_bytes()), "rules", ("segmented",)
    ):
        original = case.source.text
        variants = [
            re.sub(r"(?<=\S) (?=\S)", space, original) for space in ("\u00a0", "\u202f")
        ]
        variants.extend(
            (original.replace("\n", "\r\n"), original.replace("\n", "\n\n"))
        )
        for text in variants:
            source = ingest_source(case.source.id, text.encode(), case.source.metadata)
            result = extract(source, RulesExtractor())
            assert result.artifact.sources[0].original_bytes() == text.encode()
            assert compare_v4(case.gold, result)["exact_match"] is True, case.case.id

        flattened_matches = {
            "ia_s50",
            "la_s23",
            "la_s24b",
            "coa_s175_1_2",
            "ea_s116a_5_7",
        }
        flattened_abstains = {"coa_s175a_10", "coa_s197_2_4", "ea_s114"}
        if case.case.id in flattened_matches | flattened_abstains:
            raw = " ".join(original.split()).encode()
            source = ingest_source(case.source.id, raw, case.source.metadata)
            result = extract(source, RulesExtractor())
            assert result.artifact.sources[0].original_bytes() == raw
            if case.case.id in flattened_matches:
                assert compare_v4(case.gold, result)["exact_match"] is True, (
                    case.case.id
                )
            else:
                assert result.artifact.status == "ambiguous"
                (issue,) = result.artifact.nodes
                assert source.recover_bytes(issue.anchors[0]) == raw


def test_replay_artifacts_are_byte_identical_and_cli_refuses_overwrite(
    experiment_dir, tmp_path, capsys
):
    manifest = experiment_dir / "manifest.json"
    args = ["experiment", str(manifest), "--mode", "replay", "--output"]
    assert main([*args, str(tmp_path / "first")]) == 0
    assert main([*args, str(tmp_path / "second")]) == 0
    for name in ("proposal.json", "ast.json", "diagram.mmd", "source-map.json"):
        relative = Path("definition/raw/replay/segmented") / name
        assert (tmp_path / "first" / relative).read_bytes() == (
            tmp_path / "second" / relative
        ).read_bytes()
    assert main([*args, str(tmp_path / "first")]) == 2
    assert "OUTPUT_EXISTS" in capsys.readouterr().err


@pytest.mark.parametrize(
    "replacement", ["must return it!", "mustreturn it.", "may return it."]
)
def test_layout_rejects_word_connective_and_punctuation_changes(
    experiment_dir, manifest_data, tmp_path, replacement
):
    case = manifest_data["cases"][0]
    layout = (experiment_dir / "conditional-layout.txt").read_text()
    case["layout"]["source"] = replace(
        experiment_dir,
        "changed.txt",
        layout.replace("must return it.", replacement).encode(),
    )
    path = write_manifest(experiment_dir, manifest_data)
    with pytest.raises(CompilerError, match="EXPERIMENT_LAYOUT"):
        run(path, tmp_path / "output", Settings("rules", ("segmented",)))
    assert not (tmp_path / "output").exists()


def test_source_digest_and_directory_boundary(experiment_dir, manifest_data, tmp_path):
    path = write_manifest(experiment_dir, manifest_data)
    (experiment_dir / "conditional.txt").write_bytes(b"modified")
    with pytest.raises(CompilerError, match="EXPERIMENT_DIGEST"):
        run(path, tmp_path / "output", Settings("rules", ("segmented",)))
    manifest_data["cases"][0]["raw"]["source"]["path"] = "../secret"
    with pytest.raises(CompilerError, match="EXPERIMENT_PATH"):
        run(
            write_manifest(experiment_dir, manifest_data),
            tmp_path / "output",
            Settings("rules", ("segmented",)),
        )


def test_unapproved_statutory_excerpt_is_rejected_even_offline(
    experiment_dir, manifest_data, tmp_path
):
    manifest_data["cases"][0]["origin"]["kind"] = "statutory"
    with pytest.raises(CompilerError, match="EXPERIMENT_SOURCE_USE"):
        run(
            write_manifest(experiment_dir, manifest_data),
            tmp_path / "output",
            Settings("rules", ("segmented",)),
        )


def test_independent_review_metadata_and_matching_source_required(
    experiment_dir, manifest_data, tmp_path
):
    reference = json.loads((experiment_dir / "conditional.reference.json").read_bytes())
    reference.update(
        status="independently_reviewed",
        reviewer="Test reviewer",
        reviewed_on="2026-01-01",
    )
    with pytest.raises(CompilerError, match="independent review"):
        load_record(Reference, json.dumps(reference).encode())
    reference["independent_of_predictions"] = True
    case = manifest_data["cases"][0]
    case["raw"]["reference"] = replace(
        experiment_dir, "approved-reference.json", json.dumps(reference).encode()
    )
    report = run(
        write_manifest(experiment_dir, manifest_data),
        tmp_path / "checked",
        Settings("rules", ("segmented",)),
    )
    assert report["rows"][0]["reviewed_reference"]
    semantic = report["rows"][0]["semantic"]
    assert semantic["legacy_v1"]["full_interpretation_match"]
    assert semantic["topology_match"] is True
    assert semantic["evidence_match"] is semantic["full_interpretation_match"] is False
    case["layout"]["reference"] = case["raw"]["reference"]
    with pytest.raises(CompilerError, match="REFERENCE_SOURCE"):
        run(
            write_manifest(experiment_dir, manifest_data),
            tmp_path / "no",
            Settings("rules", ("segmented",)),
        )


def test_comparison_ignores_node_ids_and_commutes_peers(raw_artifact):
    document = raw_artifact("nested")
    before = load_artifact(json.dumps(document).encode())
    modified = copy.deepcopy(document)
    names = {
        node["id"]: f"new{number}" for number, node in enumerate(document["nodes"])
    }

    def rename(item):
        if isinstance(item, dict):
            for key, value in item.items():
                item[key] = (
                    names.get(value, value)
                    if key in {"to", "id"} and isinstance(value, str)
                    else rename(value)
                )
        if isinstance(item, list):
            for value in item:
                rename(value)
        return item

    rename(modified)
    modified["roots"] = [names[node] for node in document["roots"]]
    for node in modified["nodes"]:
        if "members" in node:
            node["members"].reverse()
    after = load_artifact(json.dumps(modified).encode())
    assert compare(meaning(before), meaning(after))["full_interpretation_match"]
    assert compare_v2(before, after)["full_interpretation_match"]


@pytest.mark.parametrize(
    ("change", "critical"),
    [
        ("operator", "operator_scope"),
        ("modality", "modality"),
        ("resolution", "external_reference"),
    ],
)
def test_different_valid_asts_flag_critical_differences(raw_artifact, change, critical):
    data = raw_artifact("reference" if change == "resolution" else "nested")
    expected = load_artifact(json.dumps(data).encode())
    if change == "operator":
        next(n for n in data["nodes"] if n["kind"] == "any")["kind"] = "all"
    elif change == "resolution":
        next(n for n in data["nodes"] if n["kind"] == "reference")["resolution"] = (
            "unresolved"
        )
    else:
        next(n for n in data["nodes"] if n["kind"] == "effect")["mode"] = "permit"
    actual = load_artifact(json.dumps(data).encode())
    comparison = compare(meaning(expected), meaning(actual))
    assert (
        critical in comparison["critical_errors"] and comparison["manual_adjudication"]
    )


def test_correct_abstention_is_not_full_interpretation(artifact):
    prediction = meaning(artifact("partial"))
    result = compare(prediction, prediction)
    assert result["correct_abstention"] and not result["full_interpretation_match"]
    assert not compare(meaning(artifact()), prediction)["correct_abstention"]


def test_wrong_exception_target_can_pass_structural_validation(raw_artifact):
    data = raw_artifact("exception")
    expected = load_artifact(json.dumps(data).encode())
    rows = {node["id"]: node for node in data["nodes"]}
    data["roots"] = ["qualified", "display"]
    rows["qualified"]["target"] = {"to": "copy", "anchors": rows["copy"]["anchors"]}
    rows["unless"]["target"]["to"] = "copy"
    rows["unless"]["target"]["anchors"][0] = rows["copy"]["anchors"][0]
    actual = load_artifact(json.dumps(data).encode())
    comparison = compare(meaning(expected), meaning(actual))
    assert not comparison["full_interpretation_match"]
    assert comparison["critical_errors"] == ["attachment"]


def test_replay_grounding_and_schema_diagnostics_are_separate(
    experiment_dir, manifest_data, tmp_path
):
    case = manifest_data["cases"][0]
    case.pop("layout")
    manifest_data["cases"] = [case]
    raw = experiment_dir / "conditional.proposal.json"
    proposal = json.loads(raw.read_bytes())
    proposal["nodes"][0]["evidence"][0]["excerpt"] = "invented definition"
    for payload, stage in [
        (json.dumps(proposal).encode(), "source_grounding"),
        (b"{", "schema_conversion"),
    ]:
        case["raw"]["replay"]["segmented"] = replace(
            experiment_dir, "bad.json", payload
        )
        report = run(
            write_manifest(experiment_dir, manifest_data),
            tmp_path / stage,
            Settings("replay", ("segmented",)),
        )
        assert report["rows"][0]["failed_stage"] == stage
        assert report["counts"] == {"operational_failure": 1}


def test_layout_comparison_preserves_repeated_occurrence_and_unicode(artifact):
    raw = artifact("definition")
    text = raw.artifact.sources[0].text
    assert "Café" in text
    source = ingest_source("selection", (text + " " + text).encode())
    definition = raw.artifact.nodes[0]
    expected = meaning(raw)
    model = raw.artifact.model_dump(mode="json")
    model["sources"] = [source.model_dump(mode="json")]
    for key in ("anchors", "term", "meaning"):
        for anchor in model["nodes"][0][key]:
            shift = len(text.encode()) + 1
            anchor["start"] += shift
            anchor["end"] += shift
    shifted = meaning(load_artifact(json.dumps(model).encode()))
    assert expected.features["definition"] != shifted.features["definition"]
    assert definition.kind == "definition"
