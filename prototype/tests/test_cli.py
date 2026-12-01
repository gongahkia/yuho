import json
import subprocess
import sys
from pathlib import Path

from test_mermaid import CONDITIONAL_DIAGRAM

FIXTURE = Path(__file__).with_name("fixtures") / "conditional.json"


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "yuho.cli", *map(str, args)],
        capture_output=True,
        text=True,
    )


def test_validate_and_inspect():
    checked = run_cli("validate", FIXTURE)
    assert checked.returncode == 0 and not checked.stderr
    assert json.loads(checked.stdout) == {
        "valid": True,
        "schema_version": "yuho.semantic-ast/v1",
        "status": "interpreted",
        "diagnostics": [],
    }
    inspected = run_cli("inspect", FIXTURE)
    assert inspected.returncode == 0
    overview = json.loads(inspected.stdout)
    anchors = overview["edges"][1]["anchors"]
    assert anchors == [
        {"source_id": "selection", "start": 0, "end": 2},
        {"source_id": "selection", "start": 22, "end": 47},
    ]


def test_render_outputs_exact_bytes_and_map(tmp_path):
    output = tmp_path / "result.mmd"
    result = run_cli("render", FIXTURE, "--output", output)
    assert result.returncode == 0, result.stderr
    mapping = tmp_path / "result.mmd.map.json"
    assert output.read_bytes() == CONDITIONAL_DIAGRAM.encode("utf-8")
    assert json.loads(result.stdout)["source_map"] == str(mapping)
    assert mapping.read_bytes() == run_cli("inspect", FIXTURE).stdout.encode("utf-8")


def test_existing_files_and_failed_second_output_are_safe(tmp_path):
    output = tmp_path / "result.mmd"
    mapping = tmp_path / "custom.json"
    mapping.write_text("user file")
    result = run_cli("render", FIXTURE, "--output", output, "--source-map", mapping)
    assert (
        result.returncode == 2
        and json.loads(result.stderr)["diagnostics"][0]["code"] == "OUTPUT_EXISTS"
    )
    assert mapping.read_text() == "user file" and not output.exists()
    output.write_text("existing diagram")
    result = run_cli("render", FIXTURE, "--output", output)
    assert result.returncode == 2 and output.read_text() == "existing diagram"
    assert not output.with_suffix(".mmd.map.json").exists()


def test_invalid_inputs_and_io_failures_are_diagnostics(tmp_path):
    source = tmp_path / "bad.json"
    source.write_bytes(b'{"schema_version": "old"}')
    output = tmp_path / "result.mmd"
    result = run_cli("render", source, "--output", output)
    assert (
        result.returncode == 1
        and json.loads(result.stderr)["diagnostics"][0]["code"] == "SCHEMA_VERSION"
    )
    assert not output.exists()
    result = run_cli("inspect", tmp_path / "missing.json")
    assert (
        result.returncode == 2
        and json.loads(result.stderr)["diagnostics"][0]["code"] == "IO_ERROR"
    )
    result = run_cli("render", FIXTURE, "--output", ".")
    assert (
        result.returncode == 2
        and json.loads(result.stderr)["diagnostics"][0]["code"] == "OUTPUT_EXISTS"
    )


def test_rule_trace_keeps_source_and_diagnostics_out_of_the_bundle(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("No person may enter.")
    quiet = tmp_path / "quiet.zip"
    traced = tmp_path / "traced.zip"
    result = run_cli("analyze", source, "--output", quiet)
    assert result.returncode == 0 and not result.stderr
    result = run_cli("analyze", source, "--trace-rules", "--output", traced)
    assert result.returncode == 0 and result.stderr.strip() == "Selected _statement"
    assert quiet.read_bytes() == traced.read_bytes()
