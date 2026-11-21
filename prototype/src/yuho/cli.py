import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .diagnostics import CompilerError, Diagnostic
from .graph import project, source_map
from .mermaid import to_mermaid
from .validate import MAX_ARTIFACT_BYTES, load_artifact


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="yuho", description="Inspect and diagram source grounded semantic ASTs."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("validate", "check an artifact"),
        ("inspect", "show interpreted nodes, links and source evidence"),
        ("render", "create a Mermaid diagram and its source map"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("artifact", type=Path)
        if name == "render":
            command.add_argument("--output", required=True, type=Path)
            command.add_argument(
                "--source-map", type=Path, help="defaults to OUTPUT.map.json"
            )
    args = parser.parse_args(argv)

    try:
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

        graph = project(validated)
        mapping = _json(source_map(graph))
        if args.command == "inspect":
            sys.stdout.write(mapping)
            return 0

        map_path = (
            args.source_map
            if args.source_map is not None
            else Path(f"{args.output}.map.json")
        )
        _publish(
            (
                (args.output, to_mermaid(graph).encode("utf-8")),
                (map_path, mapping.encode("utf-8")),
            )
        )
        sys.stdout.write(
            _json(
                {
                    "output": str(args.output),
                    "source_map": str(map_path),
                    "status": artifact.status,
                }
            )
        )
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
