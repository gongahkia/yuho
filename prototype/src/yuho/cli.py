import argparse
import json
import logging
import sys
from dataclasses import asdict
from pathlib import Path

from . import experiment
from .analysis import analyze, publish_bundle, render_analysis
from .diagnostics import CompilerError, Diagnostic
from .enrich import enrich
from .extract import MAX_PROPOSAL_BYTES, ReplayExtractor, extract
from .graph import project, source_map
from .review_compiler import compile_review
from .review_parser import parse_review
from .rule_draft import RULE_LOG
from .rules import RulesExtractor
from .source import MAX_SOURCE_BYTES, SourceMetadata, ingest_source
from .sso import MAX_HTML_BYTES, parse_capture, publish_capture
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


def _extract(args: argparse.Namespace) -> int:
    if (args.extractor == "replay") != (args.response is not None):
        return _report(
            2,
            Diagnostic(
                "EXTRACT_OPTIONS",
                "--response is required with replay and only allowed with replay.",
            ),
        )
    source = ingest_source("selection", _read_source(args.input))
    if args.extractor == "replay":
        with args.response.open("rb") as stream:
            result = extract(
                source, ReplayExtractor(stream.read(MAX_PROPOSAL_BYTES + 1))
            )
    else:
        result = extract(source, RulesExtractor())
    artifact = result.artifact
    payload = (artifact.model_dump_json() + "\n").encode("utf-8")
    if len(payload) > MAX_ARTIFACT_BYTES:
        raise CompilerError(
            Diagnostic("RESOURCE_LIMIT", "Extracted artifact exceeds 1 MiB.")
        )
    _publish(((args.output, payload),))
    sys.stdout.write(_json({"output": str(args.output), "status": artifact.status}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="yuho", description="Inspect and diagram source grounded semantic ASTs."
    )
    commands = parser.add_subparsers(dest="command", required=True)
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
    extraction = commands.add_parser(
        "extract", help="propose and validate an interpretation of raw text"
    )
    extraction.add_argument("input", help="raw UTF-8 file or - for stdin")
    extraction.add_argument("--extractor", choices=("rules", "replay"), required=True)
    extraction.add_argument(
        "--response", type=Path, help="versioned proposal for replay"
    )
    extraction.add_argument("--output", type=Path, required=True)
    analysis = commands.add_parser(
        "analyze", help="create a complete offline analysis bundle"
    )
    analysis.add_argument(
        "--trace-rules",
        action="store_true",
        help="write recognition decisions to stderr",
    )
    analysis.add_argument("input", help="raw UTF-8 file or - for stdin")
    analysis.add_argument(
        "--provision", help="known provision label for an excerpt, such as 175A(10)"
    )
    analysis.add_argument(
        "--output", type=Path, required=True, help="new ZIP archive path"
    )
    capture = commands.add_parser(
        "import-sso", help="index whole-Act HTML saved from Singapore Statutes Online"
    )
    capture.add_argument("input", type=Path, help="locally saved whole-Act HTML")
    capture.add_argument(
        "--output", type=Path, required=True, help="new ZIP archive path"
    )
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
        if args.command == "import-sso":
            with args.input.open("rb") as stream:
                statutory_capture = parse_capture(stream.read(MAX_HTML_BYTES + 1))
            publish_capture(args.output, statutory_capture)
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
        if args.command == "serve":
            serve(args.mermaid_bundle, args.port)
            return 0
        if args.command == "analyze":
            metadata = (
                SourceMetadata(provision=args.provision) if args.provision else None
            )
            level = RULE_LOG.level
            handler = logging.StreamHandler(sys.stderr)
            if args.trace_rules:
                RULE_LOG.setLevel(logging.INFO)
                RULE_LOG.addHandler(handler)
            try:
                bundle = analyze(_read_source(args.input), metadata=metadata)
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
