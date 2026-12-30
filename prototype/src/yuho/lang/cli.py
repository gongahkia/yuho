"""Commands for `.yh` files: check, test, trace, ask, ladder, draft and the servers."""

import argparse
import json
import shlex
import sys
from pathlib import Path

from ..graph import source_map
from .ask import interview, summary
from .compile import Checked, bundle, check_file, stated
from .draft import claude, command, draft
from .english import english
from .evaluate import decide
from .export import (
    TRANSPILE_VERSION,
    case_from,
    decision_data,
    others_from,
    statute_data,
)
from .fmt import unparse
from .ladder import ladder
from .library import ACT_FILE, load
from .tree import LANGUAGE, named

COMMANDS = (
    "check",
    "test",
    "trace",
    "ask",
    "ladder",
    "transpile",
    "lsp",
    "mcp",
    "draft",
)
TARGETS = ("english", "json", "mermaid", "yh")


def register(commands) -> None:
    def add(
        name: str, help_text: str, what: str = "a .yh file"
    ) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text)
        command.add_argument("file", type=Path, help=what)
        command.add_argument(
            "--source",
            type=Path,
            help="the section's text; default: source.txt beside the file",
        )
        command.add_argument(
            "--strict",
            action="store_true",
            default=None,
            help="every string must be the Act's wording; default: what act.toml says",
        )
        return command

    add(
        "check",
        "check .yh provisions by the language's rules and run their tests",
        "a .yh file, or an Act folder",
    )
    add("test", "run the tests written in a .yh provision and show each trace")
    for name, help_text in (
        (
            "trace",
            "decide a provision on stated facts: outcome, penalty and the reasoning",
        ),
        (
            "ask",
            "answer questions about the facts; get the outcome, penalty and what follows",
        ),
        ("ladder", "draw a provision as a ladder diagram with a source map"),
    ):
        command = add(name, help_text)
        command.add_argument(
            "--section", help="which statute of the file; default: the first"
        )
        command.add_argument(
            "--given",
            default="",
            help="comma-separated facts that are so: name or section.name",
        )
        command.add_argument(
            "--without", default="", help="comma-separated facts that are not so"
        )
        command.add_argument(
            "--about",
            action="append",
            default=[],
            metavar="PERSON",
            help="another person, the role they fill and what is so of them: "
            '"A as principal: 378.moves_property, not 378.consent"; repeat for each',
        )
        command.add_argument(
            "--raise",
            dest="weigh",
            default="",
            help="comma-separated general exceptions to raise, by section: 82,94",
        )
        if name == "ladder":
            command.add_argument(
                "--output", type=Path, required=True, help="new Mermaid file"
            )
        else:
            command.add_argument(
                "--json", action="store_true", help="write the answer as JSON"
            )
    turning = add("transpile", "write a provision as plain English, JSON or a diagram")
    turning.add_argument("--to", choices=TARGETS, required=True, help="what to write")
    turning.add_argument("--section", help="one statute of the file; default: all")
    turning.add_argument("--output", type=Path, help="new file; default: print it")
    commands.add_parser("lsp", help="start the language server for .yh files on stdio")
    drafting = commands.add_parser(
        "draft",
        help="have a model draft a .yh file for a section, checked against its words",
    )
    drafting.add_argument("source", type=Path, help="the section's text")
    drafting.add_argument("--section", required=True, help="section number")
    drafting.add_argument("--title", required=True, help="the section's marginal note")
    drafting.add_argument("--output", type=Path, required=True, help="new .yh file")
    drafting.add_argument(
        "--act",
        type=Path,
        help="the Act folder, so the draft can refer to sections already encoded",
    )
    drafting.add_argument("--proposer", choices=("claude", "command"), required=True)
    drafting.add_argument("--model", default="sonnet", help="for --proposer claude")
    drafting.add_argument("--run", help="program to run for --proposer command")
    drafting.add_argument("--rounds", type=int, default=3)
    served = commands.add_parser(
        "mcp", help="serve checked provisions to AI agents over MCP on stdio"
    )
    served.add_argument(
        "--library",
        type=Path,
        required=True,
        help="an Act folder, or a folder of Act folders",
    )


def _show(checked: Checked) -> None:
    for finding in checked.findings:
        at = f"{finding.span.line}:{finding.span.col}: " if finding.span else ""
        sys.stderr.write(
            f"{checked.path}:{at}{finding.severity} {finding.code}: {finding.message}\n"
        )


def _draft(args) -> int:
    if args.proposer == "command" and not args.run:
        sys.stderr.write("--proposer command needs --run PROGRAM\n")
        return 2
    drafter = (
        claude(args.model)
        if args.proposer == "claude"
        else command(tuple(shlex.split(args.run)))
    )
    statute_text = args.source.read_text(encoding="utf-8")
    others = load(args.act).provisions if args.act else None
    attempts = draft(
        args.section, args.title, statute_text, drafter, args.rounds, others
    )
    last = attempts[-1]
    with args.output.open(
        "x", encoding="utf-8"
    ) as handle:  # kept even when refused, to edit by hand
        handle.write(last.text)
    _show(last.checked)
    summary_ = {
        "output": str(args.output),
        "requests": len(attempts),
        "passes_check": last.checked.ok,
        "reviewed": False,
        "next": "Read it against the section before relying on it: the check proves the "
        "quotations and tests, not the structure.",
    }
    sys.stdout.write(json.dumps(summary_, indent=2) + "\n")
    return 0 if last.checked.ok else 1


def _summary(checked: Checked) -> dict[str, object]:
    return {
        "file": checked.path,
        "ok": checked.ok,
        "statutes": [
            {"section": g.statute.section, "quotes": len(g.quotes)}
            for g in checked.groundings
        ],
        "operative_words": checked.groundings[0].words if checked.groundings else 0,
        "quoted_words": checked.groundings[0].covered if checked.groundings else 0,
        "tests": _tally([checked], False),
        "illustrations": _tally([checked], True),
        "errors": sum(f.severity == "error" for f in checked.findings),
        "warnings": sum(f.severity == "warning" for f in checked.findings),
    }


def _transpile(args: argparse.Namespace, checked: Checked) -> int:
    """One source, several readers: a person, a program, a diagram."""
    chosen = [
        g for g in checked.groundings if args.section in (None, g.statute.section)
    ]
    if not chosen:
        sys.stderr.write(f"This file has no statute {args.section}.\n")
        return 1
    if args.to == "english":
        general = any(
            p.kind == "general_exception" for p in checked.provisions.values()
        )
        text = "\n".join(english(g.statute, general) for g in chosen)
    elif args.to == "yh":  # the same provisions in the canonical layout
        text = "\n".join(unparse(g.statute) for g in chosen)
    elif args.to == "mermaid":
        text = "\n".join(
            f"%% Section {g.statute.section}: {g.statute.title}\n{ladder(g, None, checked.provisions)[1]}"
            for g in chosen
        )
    else:
        document = {
            "schema": TRANSPILE_VERSION,
            "language": LANGUAGE,
            "checked_against_statute": checked.ok,
            "provisions": [statute_data(g) for g in chosen],
        }
        text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    if not checked.ok:
        sys.stderr.write(
            "This file has errors against the Act's words: run `yuho check` before relying on it.\n"
        )
    if args.output is None:
        sys.stdout.write(text)
    else:
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(text)
    return 0


def _tally(results: list[Checked], illustrations: bool) -> dict[str, int]:
    """Tests the author wrote, or the section's own illustrations that carry facts."""
    ran = [t for c in results for t in c.tests if t.illustration is illustrations]
    tally = {"passed": sum(t.passed for t in ran), "total": len(ran)}
    if illustrations:
        quoted = sum(len(s.illustrations) for c in results for s in c.statutes)
        tally = {
            "passed": tally["passed"],
            "run": len(ran),
            "quoted": quoted,
            # run on the facts the illustration states, with nothing assumed
            "on_stated_facts": sum(bool(t.source and t.source.stated) for t in ran),
            # run against this provision's whole outcome, not one part or another section
            "whole_outcome": sum(t.test.expect.whole for t in ran),
        }
    return tally


def _check_folder(folder: Path, strict: bool | None = None) -> int:
    files = (
        sorted(folder.glob("*/*.yh"))
        if (folder / ACT_FILE).exists()
        else sorted(folder.rglob("*.yh"))
    )
    results = [check_file(path, strict=strict) for path in files]
    for checked in results:
        if not checked.ok:
            _show(checked)
    tests, shown = _tally(results, False), _tally(results, True)
    total = {
        "folder": str(folder),
        "files": len(results),
        "ok": sum(c.ok for c in results),
        "failing": [c.path for c in results if not c.ok],
        "tests": tests,
        "illustrations": shown,
        "operative_words": sum(c.groundings[0].words for c in results if c.groundings),
        "quoted_words": sum(c.groundings[0].covered for c in results if c.groundings),
    }
    sys.stdout.write(json.dumps(total, indent=2) + "\n")
    sys.stderr.write(
        f"{folder}: {sum(c.ok for c in results)} of {len(results)} files pass. "
        f"{tests['passed']} of {tests['total']} tests and {shown['passed']} of "
        f"{shown['run']} illustrations give what they expect.\n"
    )
    return 0 if results and all(c.ok for c in results) else 1


def _serve(args) -> int:
    try:
        if args.command == "lsp":
            from .lsp import main as serve_lsp

            serve_lsp()
        else:
            from .mcp import main as serve_mcp

            serve_mcp(args.library)
    except ImportError:
        sys.stderr.write(
            f"Install the extra first: pip install 'yuho-prototype[{args.command}]'\n"
        )
        return 2
    return 0


def run(args) -> int:
    if args.command == "draft":
        return _draft(args)
    if args.command in {"lsp", "mcp"}:
        return _serve(args)
    if args.command == "check" and args.file.is_dir():
        return _check_folder(args.file, args.strict)
    checked = check_file(args.file, args.source, args.strict)
    if args.command in {"check", "test"}:
        _show(checked)
        for result in checked.tests if args.command == "test" else ():
            trace = result.decision.result.text() if result.decision else "(not run)"
            sys.stdout.write(
                f"{'PASS' if result.passed else 'FAIL'}  {result.test.name}\n{trace}\n\n"
            )
        sys.stdout.write(json.dumps(_summary(checked), indent=2) + "\n")
        tests, shown = _tally([checked], False), _tally([checked], True)
        sys.stderr.write(
            f"{checked.path}: {'passes' if checked.ok else 'does not pass'}. "
            f"{tests['passed']} of {tests['total']} tests and {shown['passed']} of "
            f"{shown['run']} illustrations give what they expect.\n"
        )
        return 0 if checked.ok else 1
    if not checked.statutes or any(f.code == "SYNTAX" for f in checked.findings):
        _show(checked)
        return 1
    if args.command == "transpile":
        return _transpile(args, checked)
    statute = next(
        (s for s in checked.statutes if s.section == args.section),
        None if args.section else checked.statutes[0],
    )
    if statute is None:
        sys.stderr.write(f"{checked.path}: no statute {args.section} in this file\n")
        return 2
    given = [name for name in args.given.split(",") if name]
    without = [name for name in args.without.split(",") if name]
    if both := sorted(set(given) & set(without)):
        sys.stderr.write(
            f"{checked.path}: error TEST_NAME: {', '.join(both)} is both given and "
            "withheld. A fact is so or not so.\n"
        )
        return 2
    facts = stated(statute, given, without)
    for section, name in facts:
        if section not in checked.provisions or name not in named(
            checked.provisions[section]
        ):
            sys.stderr.write(
                f"{checked.path}: error TEST_NAME: section {section} has nothing named “{name}”\n"
            )
            return 2
    try:
        case = case_from(checked.provisions, statute.section, others_from(args.about))
    except ValueError as error:
        sys.stderr.write(f"{checked.path}: error TEST_NAME: {error}\n")
        return 2
    weigh = frozenset(number for number in args.weigh.split(",") if number)
    for number in weigh:
        other = checked.provisions.get(number)
        if other is None or other.kind != "general_exception":
            sys.stderr.write(
                f"{checked.path}: section {number} is not a general exception of this Act\n"
            )
            return 2
    if args.command == "trace":
        decision = decide(
            checked.provisions, statute.section, facts, frozenset(), True, weigh, case
        )
        text = (
            json.dumps(decision_data(decision), indent=2, ensure_ascii=False)
            if args.json
            else f"{decision.result.text()}\n\n{summary(decision)}"
        )
        sys.stdout.write(text + "\n")
        return 0
    if args.command == "ask":

        def answer(prompt: str) -> str | None:
            sys.stderr.write(prompt)
            sys.stderr.flush()
            return sys.stdin.readline() or None

        decision = interview(
            checked.provisions, statute.section, answer, facts, weigh, case
        )
        text = (
            json.dumps(decision_data(decision), indent=2, ensure_ascii=False)
            if args.json
            else summary(decision)
        )
        sys.stdout.write("\n" + text + "\n")
        if not checked.ok:
            sys.stderr.write(
                "This file has errors: run `yuho check` before relying on it.\n"
            )
        return 0
    if not checked.ok or not checked.groundings:
        _show(checked)
        return 1
    grounding = next(g for g in checked.groundings if g.statute is statute)
    decided = (
        decide(
            checked.provisions, statute.section, facts, frozenset(), True, weigh, case
        )
        if facts or weigh or args.about
        else None
    )
    graph, diagram = ladder(
        grounding, decided.result if decided else None, checked.provisions
    )
    map_path = Path(f"{args.output}.map.json")
    view_path = Path(f"{args.output}.workbench.json")  # open this in `yuho serve`
    view = bundle(args.file, args.source, given, without, args.strict)
    for path, text in (
        (args.output, diagram),
        (map_path, json.dumps(source_map(graph), indent=2) + "\n"),
        (view_path, json.dumps(view, indent=2, ensure_ascii=False) + "\n"),
    ):
        with path.open("x", encoding="utf-8") as handle:
            handle.write(text)
    written = {"output": args.output, "source_map": map_path, "workbench": view_path}
    sys.stdout.write(json.dumps({k: str(v) for k, v in written.items()}) + "\n")
    return 0
