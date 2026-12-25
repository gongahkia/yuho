"""Build the request a model drafts from, and run proposers that live outside this process."""

import json
import subprocess
from dataclasses import dataclass, field
from importlib.resources import files

from .diagnostics import CompilerError, Diagnostic
from .extract import CompactExtractionProposal, Selection, extraction_prompt
from .repair import Refusal

MAX_INPUT_BYTES = 16 * 1024
MAX_OUTPUT_BYTES = 256 * 1024
REPAIR_PROMPT_VERSION = "yuho.repair-prompt/v1"
COVERAGE_PROMPT_VERSION = "yuho.coverage-prompt/v2"


@dataclass(frozen=True, slots=True)
class Request:
    instructions: str
    input: str
    schema: dict[str, object]


def _prompt(version: str) -> str:
    resource = version.removeprefix("yuho.").replace("/", "-") + ".txt"
    return files("yuho").joinpath(resource).read_bytes().decode("utf-8")


def _error(code: str, reason: str) -> CompilerError:
    return CompilerError(Diagnostic(code, reason))


def build_request(
    selection: Selection, refused: tuple[Refusal, ...] = (), *, checked: bool = False
) -> Request:
    """Build a request. `checked` adds what the wording check expects of a draft."""
    prompts = [extraction_prompt()]
    if checked:
        prompts.append(_prompt(COVERAGE_PROMPT_VERSION))
    if refused:
        prompts.append(_prompt(REPAIR_PROMPT_VERSION))
    fields: dict[str, object] = {
        "source_sha256": selection.source.sha256,
        "segments": [
            {"id": segment.id, "text": segment.text} for segment in selection.segments
        ],
    }
    if refused:  # the latest refusal is enough to repair and keeps the input bounded
        last = refused[-1]
        fields["refused"] = {
            "proposal": last.proposal.decode("utf-8", "replace"),
            "reason": last.reason,
        }
    payload = json.dumps(fields, ensure_ascii=False)
    if len(payload.encode("utf-8")) > MAX_INPUT_BYTES:
        raise _error("RESOURCE_LIMIT", "Provider selection and segments exceed 16 KiB.")
    return Request(
        "\n\n".join(prompts), payload, CompactExtractionProposal.model_json_schema()
    )


def _run(argv: tuple[str, ...], payload: str, timeout: float) -> bytes:
    try:
        done = subprocess.run(  # the caller names the program
            argv, input=payload.encode("utf-8"), capture_output=True, timeout=timeout
        )
    except FileNotFoundError:
        raise _error("PROPOSER_MISSING", f"“{argv[0]}” is not installed.") from None
    except subprocess.TimeoutExpired:
        raise _error(
            "PROVIDER_TIMEOUT", f"“{argv[0]}” gave no draft in {timeout:.0f} s."
        ) from None
    if done.returncode:
        detail = done.stderr.decode("utf-8", "replace").strip()[-300:]
        raise _error(
            "PROVIDER_ERROR", f"“{argv[0]}” exited {done.returncode}. {detail}"
        )
    if len(done.stdout) > MAX_OUTPUT_BYTES:
        raise _error("RESOURCE_LIMIT", f"“{argv[0]}” wrote more than 256 KiB.")
    return done.stdout


@dataclass(frozen=True, slots=True)
class CommandProposer:
    """Run any program once per draft.

    It reads one JSON object on stdin with `instructions`, `input` and `schema`, and
    writes the proposal as JSON on stdout. Wrap any model behind it.
    """

    argv: tuple[str, ...]
    timeout: float = 600.0

    def draft(self, selection: Selection, refused: tuple[Refusal, ...]) -> bytes:
        request = build_request(selection, refused, checked=True)
        payload = json.dumps(
            {
                "instructions": request.instructions,
                "input": request.input,
                "schema": request.schema,
            },
            ensure_ascii=False,
        )
        return _run(self.argv, payload, self.timeout)


@dataclass(slots=True)
class ClaudeProposer:
    """Draft with the local Claude Code CLI in print mode: no tools, no saved session."""

    model: str = "sonnet"
    executable: str = "claude"
    timeout: float = 600.0
    models: set[str] = field(default_factory=set)  # what the CLI resolved the alias to

    def draft(self, selection: Selection, refused: tuple[Refusal, ...]) -> bytes:
        request = build_request(selection, refused, checked=True)
        argv = (
            self.executable,
            "--print",
            "--model",
            self.model,
            "--system-prompt",
            request.instructions,
            "--tools",
            "",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(request.schema),
        )
        try:
            envelope = json.loads(_run(argv, request.input, self.timeout))
        except ValueError:
            raise _error(
                "PROVIDER_OUTPUT", "Claude Code did not return JSON."
            ) from None
        if not isinstance(envelope, dict) or envelope.get("is_error"):
            raise _error("PROVIDER_ERROR", "Claude Code reported a failed request.")
        self.models.update(envelope.get("modelUsage") or ())
        draft = envelope.get("structured_output")
        if not isinstance(draft, dict):
            raise _error("PROVIDER_OUTPUT", "Claude Code returned no structured draft.")
        return json.dumps(draft, ensure_ascii=False).encode("utf-8")
