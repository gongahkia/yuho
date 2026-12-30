"""The `yuho` command: the language's commands, and the importer for an Act saved as HTML."""

import argparse
import json
import sys
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from .diagnostics import CompilerError, Diagnostic
from .lang import cli as lang_cli
from .lang.library import ActError
from .lang.tree import LANGUAGE
from .source import calendar_date
from .sso import MAX_HTML_BYTES, parse_capture, publish_capture


def _json(value: object) -> str:
    return json.dumps(value, indent=2) + "\n"


def _report(code: int, *diagnostics: Diagnostic) -> int:
    sys.stderr.write(
        _json({"valid": False, "diagnostics": [asdict(d) for d in diagnostics]})
    )
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="yuho",
        description="Write a section of a statute as a .yh file, then check it, "
        "decide fact patterns with it and draw it.",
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
    capture = commands.add_parser(
        "import-sso", help="index whole-Act HTML saved from Singapore Statutes Online"
    )
    capture.add_argument("input", type=Path, help="locally saved whole-Act HTML")
    capture.add_argument(
        "--output", type=Path, required=True, help="new ZIP archive path"
    )
    capture.add_argument("--in-force-on", type=calendar_date, metavar="YYYY-MM-DD")
    capture.add_argument("--captured-on", type=calendar_date, metavar="YYYY-MM-DD")
    args = parser.parse_args(argv)

    try:
        if args.command in lang_cli.COMMANDS:
            try:
                return lang_cli.run(args)
            except ActError as error:
                sys.stderr.write(f"error ACT_FILE: {error}\n")
                return 2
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
