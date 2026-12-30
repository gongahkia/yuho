"""What the web playground shows for a `.yh` file: every output of the compiler, as data.

The page runs this in the browser (Python on WebAssembly) and draws the result. It reads
no file and writes none: the text of the file, the section's words and the Act's other
provisions all come in as arguments.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .compile import Checked, TestResult, check_file, check_text
from .english import english
from .evaluate import describe, is_offence
from .export import TRANSPILE_VERSION, findings_data, statute_data
from .fmt import unparse_file
from .ground import Grounding
from .ladder import ladder
from .library import SOURCE_NAME, acts
from .parse import parse
from .tree import (
    LANGUAGE,
    Effect,
    Element,
    Exception_,
    Fact,
    Statute,
    elements_of,
    named,
)

LIBRARY_VERSION = "yuho.site-library/v1"
PRACTICE_VERSION = "yuho.site-practice/v1"
_ACTS: dict[str, dict[str, Statute]] = {}  # each Act's provisions, for references
_STRICT: set[str] = set()  # Acts whose files must use the Act's own wording


def _chars(grounding: Grounding, spans) -> list[list[int]]:
    data = grounding.source.text.encode()
    return [[len(data[: a.start].decode()), len(data[: a.end].decode())] for a in spans]


def _marks(grounding: Grounding) -> list[dict[str, object]]:
    """Where each named thing of a provision sits in the section's text, in characters."""
    statute = grounding.statute
    owners: list[tuple[str, object]] = [
        *((e.name, e) for e in elements_of(statute.elements)),
        *((e.name, e) for e in statute.effects),
        *((f.name, f) for f in statute.factors),
        *((d.term, d) for d in statute.definitions),
        *((r.name, r) for r in statute.roles),
    ]
    for exception in statute.exceptions:
        owners += [(exception.label, exception)] if exception.text is not None else []
        owners += [(e.name, e) for e in elements_of(exception.trees)]
    found: list[dict[str, object]] = [
        {"name": name, "role": quote.role, "spans": _chars(grounding, quote.anchors)}
        for name, node in owners
        if (quote := grounding.quotes.get(id(node))) is not None
    ]
    if statute.penalties and grounding.punishment:
        spans = _chars(grounding, grounding.punishment)
        found.append({"name": "penalty", "role": "penalty", "spans": spans})
    return found


def _name(fact: Fact) -> str:
    name = f"{fact.section}.{fact.name}" if fact.section else fact.name
    return f"{fact.who}: {name}" if fact.who else name


def _runs(checked: Checked, statute: Statute) -> list[dict[str, object]]:
    """The section's illustrations and the author's tests, each with what the encoding gave."""
    done: dict[int, TestResult] = {
        t.test.span.start: t for t in checked.tests if t.statute is statute
    }

    def row(kind: str, label: str, quote: str | None, start: int, line: int):
        ran = done.get(start)
        base = {"kind": kind, "label": label, "quote": quote, "line": line}
        if ran is None:  # an illustration that carries no facts
            return {**base, "run": False}
        source = ran.source
        assumed = [
            *(_name(f) for f in (source.assume if source else ())),
            *(f"not {_name(f)}" for f in (source.assume_not if source else ())),
        ]
        return {
            **base,
            "run": True,
            "given": [
                *(f"{b.who} as {b.text}" for b in ran.test.binds),
                *(_name(f) for f in (source.given if source else ran.test.given)),
            ],
            "without": [
                _name(f) for f in (source.without if source else ran.test.without)
            ],
            "assumed": assumed,
            "expect": ran.test.expect.text,
            "passed": ran.passed,
            "got": ran.got or None,
        }

    rows = [
        row("illustration", i.label or str(n), i.text.value, i.span.start, i.span.line)
        for n, i in enumerate(statute.illustrations, 1)
    ]
    return rows + [
        row(
            "test",
            t.name,
            t.scenario.value if t.scenario else None,
            t.span.start,
            t.span.line,
        )
        for t in statute.tests
    ]


def show(
    yh: str,
    source: str | None,
    others: Mapping[str, Statute] | None = None,
    strict: bool = False,
) -> dict[str, object]:
    """Check a file and give every output for it."""
    text = source.encode() if source and source.strip() else None
    checked = check_text(yh, "statute.yh", text, others, strict)
    general = any(p.kind == "general_exception" for p in checked.provisions.values())
    grounded = {id(g.statute): g for g in checked.groundings}
    provisions = []
    for statute in checked.statutes:
        grounding = grounded[id(statute)]
        provisions.append(
            {
                "section": statute.section,
                "title": statute.title,
                "kind": "offence" if is_offence(statute) else statute.kind,
                "line": statute.span.line,
                "english": english(statute, general),
                "runs": _runs(checked, statute),
                "general_exceptions": [
                    number
                    for number, other in checked.provisions.items()
                    if other.kind == "general_exception" and is_offence(statute)
                ],
                "data": statute_data(grounding),
                "mermaid": ladder(grounding, None, checked.provisions)[1],
                "marks": _marks(grounding),
            }
        )
    syntax = any(f.code == "SYNTAX" for f in checked.findings)
    ran = [t for t in checked.tests if t.illustration]
    return {
        "schema": TRANSPILE_VERSION,
        "language": LANGUAGE,
        "ok": checked.ok,
        "strict": strict,
        "findings": findings_data(checked),
        "provisions": provisions,
        "canonical": None if syntax else unparse_file(checked.statutes),
        "tests": {
            "passed": sum(t.passed for t in checked.tests if not t.illustration),
            "total": sum(not t.illustration for t in checked.tests),
        },
        "illustrations": {
            "passed": sum(t.passed for t in ran),
            "run": len(ran),
            "quoted": sum(len(s.illustrations) for s in checked.statutes),
            "on_stated_facts": sum(bool(t.source and t.source.stated) for t in ran),
        },
        "words": {
            "operative": checked.groundings[0].words if checked.groundings else 0,
            "quoted": checked.groundings[0].covered if checked.groundings else 0,
            "compared": text
            is not None,  # False: there was no Act text to compare with
        },
    }


def library_data(library: Path) -> dict[str, Any]:
    """Every encoded Act as data the page can load: each file with its section's words."""
    found = []
    for name, act in acts(library).items():
        files: dict[Path, list[str]] = {}
        for section, path in act.files.items():
            files.setdefault(path, []).append(section)
        entries = []
        for path, sections in files.items():
            text = path.with_name(SOURCE_NAME)
            first = act.provisions[sections[0]]
            entries.append(
                {
                    "id": path.parent.name,
                    "sections": sections,
                    "title": first.title,
                    "kind": "offence" if is_offence(first) else first.kind,
                    "yh": path.read_text(encoding="utf-8"),
                    "source": text.read_text(encoding="utf-8") if text.exists() else "",
                }
            )
        info = {key: str(act.info.get(key, "")) for key in ("source", "url", "version")}
        found.append(
            {
                "id": name,
                "title": act.title,
                **info,
                "strict": act.strict,
                "files": entries,
            }
        )
    return {"schema": LIBRARY_VERSION, "acts": found}


def _part(section: str, name: str, node: object) -> dict[str, object]:
    """One fact a reader marks: its name, what it is and the words it quotes."""
    if isinstance(node, Element):
        group, role, words = "element", node.kind, node.text.value
    elif isinstance(node, Exception_):
        group, role, words = (
            "exception",
            "exception",
            node.text.value if node.text else "",
        )
    elif isinstance(node, Effect):
        group, role, words = "duty", node.force, node.text.value
    else:
        group, role, words = "factor", "factor", node.text.value  # type: ignore[attr-defined]
    return {
        "section": section,
        "name": name,
        "group": group,
        "role": role,
        "words": words,
        "note": getattr(node, "note", None),
    }


def _problem(
    ran: TestResult, provisions: Mapping[str, Statute]
) -> dict[str, object] | None:
    """A test or illustration as an exercise: the story, each fact to mark, and the answer."""
    statute, test, source = ran.statute, ran.test, ran.source
    story = (
        source.text.value if source else test.scenario.value if test.scenario else None
    )
    if story is None or ran.decision is None or not test.expect.whole or not ran.passed:
        return None  # nothing to read, or it concludes about a part or another section
    if test.binds or any(f.who for f in (*test.given, *test.without)):
        return None  # the exercise marks one person's facts; this one is about several
    answers: dict[tuple[str, str], str] = {}
    marked = (
        ("so", source.given if source else test.given),
        ("not_so", source.without if source else test.without),
        ("assumed_so", source.assume if source else ()),
        ("assumed_not_so", source.assume_not if source else ()),
    )
    for answer, facts in marked:
        for fact in facts:
            answers[(fact.section or statute.section, fact.name)] = answer
    own = set(statute.exceptions)
    parts = []
    for name, node in named(statute).items():
        part = _part(statute.section, name, node)
        if isinstance(node, Element) and any(node in elements_of(e.trees) for e in own):
            part["group"] = (
                "exception"  # a condition of an exception, not of the provision
            )
        parts.append(part)
    for section, name in answers:
        other = provisions.get(section)
        if section != statute.section and other is not None and name in named(other):
            parts.append({**_part(section, name, named(other)[name]), "group": "other"})
    for part in parts:
        part["answer"] = answers.get(
            (str(part["section"]), str(part["name"])), "unstated"
        )
    result = ran.decision.result
    return {
        "section": statute.section,
        "title": statute.title,
        "kind": "illustration" if ran.illustration else "problem",
        "label": (source.label or "") if source else test.name,
        "story": story,
        "offence": result.criminal,
        "duty": any(e.force in {"obligation", "prohibition"} for e in statute.effects),
        "parts": parts,
        "outcome": result.outcome,
        "in_words": result.wording(),
        "exceptions_raised": result.raised,
        "penalty": [describe(p) for p, chosen in result.penalties if chosen],
        "trace": result.text(),
    }


def practice_data(library: Path) -> dict[str, Any]:
    """Exercises from the library: each Act's illustrations, and each test that tells a story."""
    found = []
    for name, act in acts(library).items():
        problems = []
        for path in dict.fromkeys(act.files.values()):
            checked = check_file(path)
            for ran in checked.tests:
                problem = _problem(ran, act.provisions)
                if problem is not None:
                    problems.append({"file": path.parent.name, **problem})
        if problems:
            found.append({"id": name, "title": act.title, "problems": problems})
    return {"schema": PRACTICE_VERSION, "acts": found}


def load(library_json: str) -> int:
    """Take in the site's library, so a file can refer to its Act's other provisions."""
    document = json.loads(library_json)
    if document.get("schema") != LIBRARY_VERSION:
        raise ValueError("This is not a Yuho site library.")
    _ACTS.clear()
    _STRICT.clear()
    for act in document["acts"]:
        if act.get("strict"):
            _STRICT.add(act["id"])
        provisions: dict[str, Statute] = {}
        for entry in act["files"]:
            for statute in parse(entry["yh"])[0]:
                provisions.setdefault(statute.section, statute)
        _ACTS[act["id"]] = provisions
    return sum(len(provisions) for provisions in _ACTS.values())


def run(yh: str, source: str | None, act: str | None = None) -> str:
    """The page's one call: the outputs for a file, as JSON. `act` names the Act it sits in."""
    shown = show(yh, source, _ACTS.get(act or ""), (act or "") in _STRICT)
    return json.dumps(shown, ensure_ascii=False)
