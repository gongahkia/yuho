import argparse
import json
import logging
import shlex
import sys
from dataclasses import asdict, dataclass
from datetime import date
from importlib.metadata import version
from pathlib import Path

from pydantic import ValidationError

from . import experiment
from .analysis import analyze, publish_bundle, render_analysis
from .diagnostics import CompilerError, Diagnostic
from .enrich import enrich
from .ast import Artifact, EnrichedArtifact
from .extract import MAX_PROPOSAL_BYTES, ReplayExtractor, Selection, extract
from .graph import project, source_map
from .lang import cli as lang_cli
from .lang.library import ActError
from .lang.tree import LANGUAGE
from .proposers import ClaudeProposer, CommandProposer
from .repair import Attempt, Proposer, Refusal, propose_and_verify
from .review_compiler import compile_review
from .review_overlay import ReviewAttribution, build_review_overlay
from .review_parser import parse_review
from .rule_draft import RULE_LOG
from .rules import RulesExtractor
from .source import (
    MAX_SOURCE_BYTES,
    SourceMetadata,
    SourceProvenance,
    calendar_date,
    ingest_source,
)
from .sso import MAX_HTML_BYTES, load_capture_selection, parse_capture, publish_capture
from .validate import MAX_ARTIFACT_BYTES, load_artifact
from .workbench import serve


def _json(value: object) -> str:
    return json.dumps(value, indent=2) + "\n"


def _publish(files: tuple[tuple[Path, bytes], ...]) -> None:
    created: list[Path] = []
    try:
        for path, payload in files:
            with path.open("xb") as stream:
                created.append(path)
                stream.write(payload)
    except OSError:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise


def _report(code: int, *diagnostics: Diagnostic) -> int:
    sys.stderr.write(
        _json({"valid": False, "diagnostics": [asdict(d) for d in diagnostics]})
    )
    return code


def _read_source(input_path: str) -> bytes:
    if input_path == "-":
        return sys.stdin.buffer.read(MAX_SOURCE_BYTES + 1)
    with Path(input_path).open("rb") as stream:
        return stream.read(MAX_SOURCE_BYTES + 1)


def _add_source_context(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--sso-selection", help="selection ID when input is an SSO capture ZIP"
    )
    parser.add_argument("--statute", help="known title of the Act for a raw excerpt")
    parser.add_argument("--jurisdiction", help="known jurisdiction for a raw excerpt")
    parser.add_argument(
        "--provision", help="known provision label for a raw excerpt, such as 175A(10)"
    )
    parser.add_argument("--version-label", help="version as recorded by the source")
    parser.add_argument("--in-force-on", type=calendar_date, metavar="YYYY-MM-DD")
    parser.add_argument("--captured-on", type=calendar_date, metavar="YYYY-MM-DD")


def _read_context(args: argparse.Namespace) -> tuple[bytes, SourceMetadata | None]:
    identity = (args.statute, args.jurisdiction, args.provision)
    version = (args.version_label, args.in_force_on, args.captured_on)
    if args.sso_selection is not None:
        if args.input == "-" or any(
            value is not None for value in (*identity, *version)
        ):
            raise CompilerError(
                Diagnostic(
                    "SOURCE_CONTEXT",
                    "Use a local capture ZIP path with --sso-selection. The capture supplies its own source context.",
                )
            )
        return load_capture_selection(Path(args.input), args.sso_selection)
    metadata = (
        SourceMetadata(
            statute=args.statute,
            jurisdiction=args.jurisdiction,
            provision=args.provision,
            provenance=(
                SourceProvenance(
                    version_label=args.version_label,
                    in_force_on=args.in_force_on,
                    captured_on=args.captured_on,
                )
                if any(value is not None for value in version)
                else None
            ),
        )
        if any(value is not None for value in (*identity, *version))
        else None
    )
    return _read_source(args.input), metadata


def _extract(args: argparse.Namespace) -> int:
    if (args.extractor == "replay") != (args.response is not None):
        return _report(
            2,
            Diagnostic(
                "EXTRACT_OPTIONS",
                "--response is required with replay and only allowed with replay.",
            ),
        )
    if args.generic_checks and args.extractor != "replay":
        return _report(
            2,
            Diagnostic(
                "EXTRACT_OPTIONS", "--generic-checks is only allowed with replay."
            ),
        )
    if args.model_reading and not args.generic_checks:
        return _report(
            2,
            Diagnostic("EXTRACT_OPTIONS", "--model-reading requires --generic-checks."),
        )
    data, metadata = _read_context(args)
    source = ingest_source("selection", data, metadata)
    response = b""
    if args.extractor == "replay":
        with args.response.open("rb") as stream:
            response = stream.read(MAX_PROPOSAL_BYTES + 1)
        result = extract(source, ReplayExtractor(response), generic=args.generic_checks)
    else:
        result = extract(source, RulesExtractor())
    artifact = result.artifact
    files = [(args.output, _artifact_bytes(artifact))]
    summary: dict[str, object] = {"output": str(args.output), "status": artifact.status}
    if args.model_reading:
        # The same proposal, keeping groups the wording neither proves nor contradicts.
        try:
            reading = extract(
                source, ReplayExtractor(response), generic=True, unproven=True
            ).artifact
        except CompilerError as error:
            refusal = error.diagnostics[0]
            summary["model_reading"] = {"refused": f"{refusal.code}: {refusal.message}"}
        else:
            if reading == artifact:
                summary["model_reading"] = None  # nothing unproven to show
            else:
                files.append((args.model_reading, _artifact_bytes(reading)))
                summary["model_reading"] = {
                    "output": str(args.model_reading),
                    "status": reading.status,
                }
    _publish(tuple(files))
    sys.stdout.write(_json(summary))
    return 0


def _attempt_line(number: int, tier: str, reason: str) -> str:
    return f"round {number}  {tier.upper():14} {reason}\n"


@dataclass(slots=True)
class _Narrated:
    """Say what each round did as it happens. A draft can take a minute."""

    proposer: Proposer
    name: str

    def draft(self, selection: Selection, refused: tuple[Refusal, ...]) -> bytes:
        if refused:
            sys.stderr.write(_attempt_line(len(refused), "stopped", refused[-1].reason))
        sys.stderr.write(f"round {len(refused) + 1}  asking {self.name} ...\n")
        sys.stderr.flush()
        return self.proposer.draft(selection, refused)


def _read(args: argparse.Namespace) -> int:
    if (args.proposer == "command") != (args.run is not None):
        return _report(
            2,
            Diagnostic(
                "READ_OPTIONS",
                "--run is required with --proposer command and only allowed with it.",
            ),
        )
    data, metadata = _read_context(args)
    source = ingest_source("selection", data, metadata)
    proposer: ClaudeProposer | CommandProposer
    if args.proposer == "claude":
        proposer, name = ClaudeProposer(args.model), f"Claude Code ({args.model})"
    else:
        argv = tuple(shlex.split(args.run))
        proposer, name = CommandProposer(argv), Path(argv[0]).name
    args.output.mkdir(parents=True)  # fail fast instead of overwriting an earlier run
    attempts = propose_and_verify(source, _Narrated(proposer, name), rounds=args.rounds)
    last = attempts[-1]
    sys.stderr.write(_attempt_line(len(attempts), last.tier, last.reason))
    if isinstance(proposer, ClaudeProposer) and proposer.models:
        name = f"Claude Code ({', '.join(sorted(proposer.models))})"
    files = [
        (args.output / f"round{number}.proposal.json", attempt.proposal)
        for number, attempt in enumerate(attempts, 1)
    ]
    summary: dict[str, object] = {
        "output": str(args.output),
        "proposer": name,
        "tier": last.tier,
        "reason": last.reason,
        "rounds": [_round(attempt) for attempt in attempts],
    }
    shown = last.reading or last.verified
    if last.tier != "stopped" and shown is not None and last.verified is not None:
        analysis = render_analysis(shown)
        label = "" if last.tier == "verified" else "%% Model reading, not verified\n"
        document = _artifact_bytes(shown.artifact)
        if last.tier == "model reading":  # paired with what the verified tier withheld
            document = build_review_overlay(
                last.verified,
                shown,
                ReviewAttribution(
                    reviewer=name,
                    reviewer_kind="model",
                    reviewed_on=date.today().isoformat(),
                    review_status="provisional",
                ),
            )
        files += [
            (args.output / "reading.json", document),
            (args.output / "reading.mmd", (label + analysis.diagram).encode("utf-8")),
        ]
        summary |= {
            "reading": str(args.output / "reading.json"),
            "diagram": str(args.output / "reading.mmd"),
            "groups": last.groups,
            "longest_box_words": last.longest,
        }
    _publish(tuple(files))
    sys.stdout.write(_json(summary))
    return int(last.tier == "stopped")


def _round(attempt: Attempt) -> dict[str, object]:
    return {"tier": attempt.tier, "reason": attempt.reason}


def _artifact_bytes(artifact: Artifact | EnrichedArtifact) -> bytes:
    payload = (artifact.model_dump_json() + "\n").encode("utf-8")
    if len(payload) > MAX_ARTIFACT_BYTES:
        raise CompilerError(
            Diagnostic("RESOURCE_LIMIT", "Extracted artifact exceeds 1 MiB.")
        )
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="yuho",
        description="Write a section of a statute as a .yh file, then check it, "
        "decide fact patterns with it and draw it.",
        epilog="The commands from experiment onwards belong to the older compiler, which "
        "reads statutory English without a .yh file: see docs/operations.md.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"yuho {version('yuho-prototype')}, language version {LANGUAGE}",
    )
    commands = parser.add_subparsers(
        dest="command", required=True, metavar="COMMAND", title="commands"
    )
    lang_cli.register(commands)
    experiment.add_command(commands)
    review = commands.add_parser("parse", help="parse indented IF/THEN review notation")
    review.add_argument("input", help="review notation in a UTF-8 file or - for stdin")
    compiler = commands.add_parser(
        "compile", help="compile review notation to a semantic AST"
    )
    compiler.add_argument(
        "input", help="review notation in a UTF-8 file or - for stdin"
    )
    compiler.add_argument("--output", type=Path, required=True)
    overlay = commands.add_parser(
        "review-overlay",
        help="pair a compiler interpretation with an attributed review",
    )
    overlay.add_argument("prediction", type=Path, help="path to the analyzed AST JSON")
    overlay.add_argument(
        "reviewed", type=Path, help="path to a review anchored to that source"
    )
    overlay.add_argument("--reviewer", required=True)
    overlay.add_argument("--reviewer-kind", required=True, choices=("model", "human"))
    overlay.add_argument("--reviewed-on", required=True, type=calendar_date)
    overlay.add_argument(
        "--review-status",
        required=True,
        choices=("provisional", "independently_reviewed", "adjudicated", "unresolved"),
    )
    overlay.add_argument("--independent-of-predictions", action="store_true")
    overlay.add_argument("--output", type=Path, required=True)
    extraction = commands.add_parser(
        "extract", help="propose and validate an interpretation of raw text"
    )
    extraction.add_argument(
        "input", help="raw UTF-8, - for stdin, or an SSO capture ZIP"
    )
    extraction.add_argument("--extractor", choices=("rules", "replay"), required=True)
    extraction.add_argument(
        "--response", type=Path, help="versioned proposal for replay"
    )
    extraction.add_argument("--output", type=Path, required=True)
    extraction.add_argument(
        "--model-reading",
        type=Path,
        help="with --generic-checks, also write the reading that keeps unproven groups",
    )
    extraction.add_argument(
        "--generic-checks",
        action="store_true",
        help="with replay, verify groups, coverage and force without the rules grammar",
    )
    _add_source_context(extraction)
    reading = commands.add_parser(
        "read",
        help="have a model draft a reading, check it against the wording, and repair refusals",
        description="Sends the passage to the model you name. Nothing else leaves this machine.",
    )
    reading.add_argument("input", help="raw UTF-8, - for stdin, or an SSO capture ZIP")
    reading.add_argument(
        "--proposer",
        choices=("claude", "command"),
        required=True,
        help="claude: the local Claude Code CLI. command: any program named by --run",
    )
    reading.add_argument(
        "--model", default="sonnet", help="model name or alias for --proposer claude"
    )
    reading.add_argument(
        "--run",
        help="with --proposer command: a program that reads one JSON request "
        "(instructions, input, schema) on stdin and writes a proposal on stdout",
    )
    reading.add_argument(
        "--rounds", type=int, default=3, help="most drafts to ask for (default 3)"
    )
    reading.add_argument(
        "--output", type=Path, required=True, help="new directory for the results"
    )
    _add_source_context(reading)
    analysis = commands.add_parser(
        "analyze", help="create a complete offline analysis bundle"
    )
    analysis.add_argument(
        "--trace-rules",
        action="store_true",
        help="write recognition decisions to stderr",
    )
    analysis.add_argument("input", help="raw UTF-8, - for stdin, or an SSO capture ZIP")
    analysis.add_argument(
        "--output", type=Path, required=True, help="new ZIP archive path"
    )
    _add_source_context(analysis)
    capture = commands.add_parser(
        "import-sso", help="index whole-Act HTML saved from Singapore Statutes Online"
    )
    capture.add_argument("input", type=Path, help="locally saved whole-Act HTML")
    capture.add_argument(
        "--output", type=Path, required=True, help="new ZIP archive path"
    )
    capture.add_argument("--in-force-on", type=calendar_date, metavar="YYYY-MM-DD")
    capture.add_argument("--captured-on", type=calendar_date, metavar="YYYY-MM-DD")
    workbench = commands.add_parser("serve", help="open an offline browser workbench")
    workbench.add_argument("--mermaid-bundle", type=Path, required=True)
    workbench.add_argument("--port", type=int, default=8765)
    for name, help_text in (
        ("validate", "check an artifact"),
        ("inspect", "show interpreted nodes, links and source evidence"),
        ("render", "create a Mermaid diagram and its source map"),
        ("enrich", "add structured annotations to a grounded AST"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("artifact", type=Path)
        if name in {"render", "enrich"}:
            command.add_argument("--output", required=True, type=Path)
        if name == "render":
            command.add_argument(
                "--source-map", type=Path, help="defaults to OUTPUT.map.json"
            )
    args = parser.parse_args(argv)

    try:
        if args.command in lang_cli.COMMANDS:
            try:
                return lang_cli.run(args)
            except ActError as error:
                sys.stderr.write(f"error ACT_FILE: {error}\n")
                return 2
        if args.command == "import-sso":
            with args.input.open("rb") as stream:
                statutory_capture = parse_capture(stream.read(MAX_HTML_BYTES + 1))
            publish_capture(
                args.output,
                statutory_capture,
                in_force_on=args.in_force_on,
                captured_on=args.captured_on,
            )
            sys.stdout.write(
                _json(
                    {
                        "output": str(args.output),
                        "sections": len(statutory_capture.sections),
                        "schedules": len(statutory_capture.schedules),
                    }
                )
            )
            return 0
        if args.command == "experiment":
            return experiment.command(args)
        if args.command == "extract":
            return _extract(args)
        if args.command == "read":
            return _read(args)
        if args.command == "review-overlay":
            try:
                attribution = ReviewAttribution(
                    reviewer=args.reviewer,
                    reviewer_kind=args.reviewer_kind,
                    reviewed_on=args.reviewed_on,
                    review_status=args.review_status,
                    independent_of_predictions=args.independent_of_predictions,
                )
            except ValidationError as error:
                return _report(
                    2,
                    Diagnostic(
                        "REVIEW_SCHEMA", error.errors(include_input=False)[0]["msg"]
                    ),
                )
            with args.prediction.open("rb") as stream:
                prediction = load_artifact(stream.read(MAX_ARTIFACT_BYTES + 1))
            with args.reviewed.open("rb") as stream:
                reviewed = load_artifact(stream.read(MAX_ARTIFACT_BYTES + 1))
            _publish(
                (
                    (
                        args.output,
                        build_review_overlay(prediction, reviewed, attribution),
                    ),
                )
            )
            sys.stdout.write(
                _json(
                    {
                        "output": str(args.output),
                        "review_status": attribution.review_status,
                    }
                )
            )
            return 0
        if args.command == "serve":
            serve(args.mermaid_bundle, args.port)
            return 0
        if args.command == "analyze":
            data, metadata = _read_context(args)
            level = RULE_LOG.level
            handler = logging.StreamHandler(sys.stderr)
            if args.trace_rules:
                RULE_LOG.setLevel(logging.INFO)
                RULE_LOG.addHandler(handler)
            try:
                bundle = analyze(data, metadata=metadata)
            finally:
                if args.trace_rules:
                    RULE_LOG.removeHandler(handler)
                    RULE_LOG.setLevel(level)
            publish_bundle(args.output, bundle)
            sys.stdout.write(
                _json(
                    {
                        "output": str(args.output),
                        "status": bundle.validated.artifact.status,
                    }
                )
            )
            return 0
        if args.command == "parse":
            syntax = parse_review(_read_source(args.input))
            sys.stdout.write(syntax.model_dump_json(indent=2) + "\n")
            return 0
        if args.command == "compile":
            syntax = parse_review(_read_source(args.input))
            result = compile_review(syntax)
            payload = (result.artifact.model_dump_json() + "\n").encode("utf-8")
            if len(payload) > MAX_ARTIFACT_BYTES:
                raise CompilerError(
                    Diagnostic("RESOURCE_LIMIT", "Compiled artifact exceeds 1 MiB.")
                )
            _publish(((args.output, payload),))
            sys.stdout.write(
                _json({"output": str(args.output), "status": result.artifact.status})
            )
            return 0
        with args.artifact.open("rb") as stream:
            validated = load_artifact(stream.read(MAX_ARTIFACT_BYTES + 1))
        artifact = validated.artifact
        if args.command == "validate":
            sys.stdout.write(
                _json(
                    {
                        "valid": True,
                        "schema_version": artifact.schema_version,
                        "status": artifact.status,
                        "diagnostics": [],
                    }
                )
            )
            return 0

        if args.command == "enrich":
            enriched = enrich(artifact)
            payload = (enriched.model_dump_json() + "\n").encode("utf-8")
            if len(payload) > MAX_ARTIFACT_BYTES:
                raise CompilerError(
                    Diagnostic("RESOURCE_LIMIT", "Artifact exceeds 1 MiB.")
                )
            _publish(((args.output, payload),))
            sys.stdout.write(
                _json(
                    {
                        "output": str(args.output),
                        "schema_version": enriched.schema_version,
                    }
                )
            )
            return 0

        if args.command == "inspect":
            sys.stdout.write(_json(source_map(project(validated))))
            return 0

        diagrams = render_analysis(validated)
        map_path = (
            args.source_map
            if args.source_map is not None
            else Path(f"{args.output}.map.json")
        )
        files = [
            (args.output, diagrams.diagram.encode("utf-8")),
            (map_path, _json(diagrams.source_map).encode("utf-8")),
        ]
        output = {
            "output": str(args.output),
            "source_map": str(map_path),
            "status": artifact.status,
        }
        if illustrations := diagrams.illustrations:
            mindmap_path = Path(f"{args.output}.illustrations.mmd")
            mindmap_map = Path(f"{args.output}.illustrations.map.json")
            files.extend(
                (
                    (mindmap_path, illustrations.diagram.encode("utf-8")),
                    (mindmap_map, _json(illustrations.source_map).encode("utf-8")),
                )
            )
            output.update(
                illustrations=str(mindmap_path),
                illustration_source_map=str(mindmap_map),
            )
        _publish(tuple(files))
        sys.stdout.write(_json(output))
        return 0
    except CompilerError as error:
        return _report(1, *error.diagnostics)
    except FileExistsError as error:
        return _report(
            2, Diagnostic("OUTPUT_EXISTS", f"Refusing to overwrite {error.filename!r}.")
        )
    except OSError as error:
        return _report(2, Diagnostic("IO_ERROR", str(error)))


if __name__ == "__main__":
    raise SystemExit(main())
