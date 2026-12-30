"""Have a model draft a `.yh` file for a section, checked against the section's words.

The checker only proves that the draft quotes the statute and that its own tests pass.
Whether the structure is right is for a person to decide: a draft is never marked reviewed.
"""

import json
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib.resources import files

from ..diagnostics import CompilerError, Diagnostic
from .compile import Checked, check_text
from .tree import Statute

DRAFT_PROMPT_VERSION = "yuho.draft-prompt/v5"
_FENCE = re.compile(r"^```\w*\n(.*?)\n```\s*$", re.S)
Drafter = Callable[[str, str], str]  # instructions, input -> the model's reply
MAX_OUTPUT_BYTES = 256 * 1024


def _error(code: str, reason: str) -> CompilerError:
    return CompilerError(Diagnostic(code, reason))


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
class Attempt:
    text: str
    checked: Checked


def instructions() -> str:
    name = DRAFT_PROMPT_VERSION.removeprefix("yuho.").replace("/", "-") + ".txt"
    return files("yuho").joinpath(name).read_bytes().decode("utf-8")


def _request(
    section: str,
    title: str,
    statute_text: str,
    others: Mapping[str, Statute],
    last: Attempt | None,
) -> str:
    request: dict[str, object] = {
        "section": section,
        "marginal_note": title,
        "text": statute_text,
        "sections_already_encoded": {  # what a `refers` may name
            number: {"title": other.title, "names": list(_names(other))}
            for number, other in others.items()
        },
    }
    if last is not None:
        request["previous_draft"] = last.text
        request["findings"] = [
            {
                "line": f.span.line if f.span else None,
                "code": f.code,
                "message": f.message,
            }
            for f in last.checked.findings
            if f.severity == "error"
        ]
    return json.dumps(request, ensure_ascii=False, indent=2)


def _names(statute: Statute) -> list[str]:
    from .tree import named

    return list(named(statute))


def draft(
    section: str,
    title: str,
    statute_text: str,
    drafter: Drafter,
    rounds: int = 3,
    others: Mapping[str, Statute] | None = None,
) -> list[Attempt]:
    """Ask for a draft, check it, and send back the checker's findings until it passes."""
    attempts: list[Attempt] = []
    others = {
        number: other for number, other in (others or {}).items() if number != section
    }
    for _ in range(rounds):
        payload = _request(
            section, title, statute_text, others, attempts[-1] if attempts else None
        )
        reply = drafter(instructions(), payload).strip()
        text = (fenced.group(1) if (fenced := _FENCE.match(reply)) else reply) + "\n"
        attempts.append(
            Attempt(
                text,
                check_text(
                    text, f"s{section}.yh", statute_text.encode(), others, strict=True
                ),
            )
        )
        if attempts[-1].checked.ok:
            break
    return attempts


def claude(
    model: str = "sonnet", executable: str = "claude", timeout: float = 600.0
) -> Drafter:
    """The local Claude Code CLI in print mode: no tools, no saved session."""

    def run(system: str, payload: str) -> str:
        argv = (
            executable, "--print", "--model", model, "--system-prompt", system, "--tools", "",
            "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
        )  # fmt: skip
        return _run(argv, payload, timeout).decode("utf-8")

    return run


def command(argv: tuple[str, ...], timeout: float = 600.0) -> Drafter:
    """Any program: it reads {"instructions", "input"} as JSON on stdin and writes the file."""

    def run(system: str, payload: str) -> str:
        request = json.dumps(
            {"instructions": system, "input": payload}, ensure_ascii=False
        )
        return _run(argv, request, timeout).decode("utf-8")

    return run
