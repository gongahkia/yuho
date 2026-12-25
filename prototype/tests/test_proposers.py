import json
import sys
from pathlib import Path

import pytest
from yuho import cli
from yuho.diagnostics import CompilerError
from yuho.extract import prepare_selection
from yuho.proposers import ClaudeProposer, CommandProposer, build_request
from yuho.repair import Refusal
from yuho.source import ingest_source

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "verifier"
# Stands in for a model: a wrong first draft, then the faithful one once it is refused.
STUB = """
import json, pathlib, sys
request = json.load(sys.stdin)
assert set(request) == {"instructions", "input", "schema"}
name = "faithful" if "refused" in json.loads(request["input"]) else sys.argv[2]
sys.stdout.write(pathlib.Path(sys.argv[1], f"stall.{name}.json").read_text())
"""
# Stands in for the Claude Code CLI: records its arguments and answers with an envelope.
CLAUDE = """
import json, pathlib, sys
here = pathlib.Path(__file__).parent
(here / "argv.json").write_text(json.dumps(sys.argv[1:]))
(here / "stdin.json").write_text(sys.stdin.read())
sys.stdout.write((here / "envelope.json").read_text())
"""


def _stub(tmp_path, first):
    script = tmp_path / "stub.py"
    script.write_text(STUB)
    return f"{sys.executable} {script} {EXAMPLE} {first}"


def _read(tmp_path, capsys, first, *extra):
    code = cli.main(
        [
            "read",
            str(EXAMPLE / "stall.txt"),
            "--proposer",
            "command",
            "--run",
            _stub(tmp_path, first),
            "--output",
            str(tmp_path / "out"),
            *extra,
        ]
    )
    captured = capsys.readouterr()
    return code, json.loads(captured.out), captured.err


def test_read_repairs_a_refused_draft_and_writes_the_reading(tmp_path, capsys):
    code, summary, progress = _read(tmp_path, capsys, "rebuttal-dropped")
    assert code == 0 and summary["tier"] == "verified"
    assert [r["tier"] for r in summary["rounds"]] == ["stopped", "verified"]
    assert "round 1  STOPPED" in progress and "round 2  VERIFIED" in progress
    out = tmp_path / "out"
    assert sorted(p.name for p in out.iterdir()) == [
        "reading.json",
        "reading.mmd",
        "round1.proposal.json",
        "round2.proposal.json",
    ]
    assert (out / "reading.mmd").read_text().startswith("flowchart")
    assert json.loads((out / "reading.json").read_text())["status"] == "interpreted"


def test_read_reports_a_reading_it_could_not_repair(tmp_path, capsys):
    code, summary, _ = _read(tmp_path, capsys, "rebuttal-dropped", "--rounds", "1")
    assert code == 1 and summary["tier"] == "stopped"
    assert "reading" not in summary
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["round1.proposal.json"]


def test_read_labels_a_model_reading(tmp_path, capsys):
    script = tmp_path / "depot.py"
    script.write_text(
        f"import pathlib, sys; sys.stdout.write(pathlib.Path({str(EXAMPLE)!r}, 'depot.faithful.json').read_text())"
    )
    out = tmp_path / "out"
    code = cli.main(
        ["read", str(EXAMPLE / "depot.txt"), "--proposer", "command"]
        + ["--run", f"{sys.executable} {script}", "--output", str(out)]
    )
    assert code == 0 and json.loads(capsys.readouterr().out)["tier"] == "model reading"
    assert (
        (out / "reading.mmd").read_text().startswith("%% Model reading, not verified")
    )
    overlay = json.loads((out / "reading.json").read_text())
    assert (
        overlay["reviewer_kind"] == "model"
        and overlay["reviewer"] == Path(sys.executable).name
    )
    assert overlay["review_status"] == "provisional"


def test_read_needs_a_program_only_for_the_command_proposer(tmp_path, capsys):
    base = ["read", str(EXAMPLE / "stall.txt"), "--output", str(tmp_path / "out")]
    assert cli.main([*base, "--proposer", "command"]) == 2
    assert cli.main([*base, "--proposer", "claude", "--run", "true"]) == 2
    assert not (tmp_path / "out").exists()


def _selection():
    return prepare_selection(
        ingest_source("selection", (EXAMPLE / "stall.txt").read_bytes())
    )


def test_command_failure_is_raised_not_scored():
    with pytest.raises(CompilerError) as error:
        CommandProposer((sys.executable, "-c", "raise SystemExit('no key')")).draft(
            _selection(), ()
        )
    assert error.value.diagnostics[0].code == "PROVIDER_ERROR"
    assert "no key" in error.value.diagnostics[0].message
    with pytest.raises(CompilerError) as error:
        CommandProposer(("yuho-no-such-program",)).draft(_selection(), ())
    assert error.value.diagnostics[0].code == "PROPOSER_MISSING"


def _claude(tmp_path, envelope):
    fake = tmp_path / "claude"
    fake.write_text(f"#!{sys.executable}\n{CLAUDE}")
    fake.chmod(0o755)
    (tmp_path / "envelope.json").write_text(json.dumps(envelope))
    return ClaudeProposer("sonnet", executable=str(fake))


def test_claude_proposer_sends_the_request_with_no_tools(tmp_path):
    draft = json.loads((EXAMPLE / "stall.faithful.json").read_text())
    proposer = _claude(
        tmp_path,
        {"is_error": False, "structured_output": draft, "modelUsage": {"m-1": {}}},
    )
    selection = _selection()
    refused = (Refusal(b"{}", "EVIDENCE_SCOPE: a reason"),)
    assert json.loads(proposer.draft(selection, refused)) == draft
    assert proposer.models == {"m-1"}
    argv = json.loads((tmp_path / "argv.json").read_text())
    request = build_request(selection, refused, checked=True)
    assert argv[argv.index("--tools") + 1] == ""  # the model can only answer
    assert argv[argv.index("--system-prompt") + 1] == request.instructions
    assert json.loads(argv[argv.index("--json-schema") + 1]) == request.schema
    assert {"--print", "--strict-mcp-config", "--no-session-persistence"} <= set(argv)
    assert (tmp_path / "stdin.json").read_text() == request.input
    assert "a reason" in request.input and "yuho.repair-prompt" not in request.input


@pytest.mark.parametrize(
    "envelope,code",
    [
        ({"is_error": True, "result": "limit reached"}, "PROVIDER_ERROR"),
        ({"is_error": False, "result": "plain text"}, "PROVIDER_OUTPUT"),
    ],
)
def test_claude_proposer_raises_on_a_failed_or_unstructured_answer(
    tmp_path, envelope, code
):
    with pytest.raises(CompilerError) as error:
        _claude(tmp_path, envelope).draft(_selection(), ())
    assert error.value.diagnostics[0].code == code
