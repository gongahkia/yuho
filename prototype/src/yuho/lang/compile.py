"""Read a `.yh` file, check it against its statute text and run the tests written in it."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from difflib import get_close_matches
from pathlib import Path

from ..diagnostics import CompilerError, Diagnostic
from ..source import Source, ingest_source
from .evaluate import CANON, Decision, decide, facts_of
from .ground import Finding, Grounding, coverage, ground
from .library import SOURCE_NAME, load, root_of
from .parse import parse
from .tree import (
    OUTCOMES,
    Expect,
    Illustration,
    Statute,
    Test,
    elements_of,
    limbs,
    named,
)


@dataclass(frozen=True, slots=True)
class TestResult:
    __test__ = False  # not a pytest class

    statute: Statute
    test: Test
    decision: Decision | None
    passed: bool
    illustration: bool = False  # the section's own example, not one the author wrote
    source: Illustration | None = (
        None  # that example, with what it states and what it assumes
    )
    got: str = ""  # what the facts gave, in the terms of what was expected


@dataclass(slots=True)
class Checked:
    path: str
    findings: list[Finding] = field(default_factory=list)
    groundings: list[Grounding] = field(default_factory=list)
    tests: list[TestResult] = field(default_factory=list)
    statutes: tuple[Statute, ...] = ()
    provisions: dict[str, Statute] = field(
        default_factory=dict
    )  # the whole Act, for references

    @property
    def ok(self) -> bool:
        return not any(f.severity == "error" for f in self.findings)


def find_source(path: Path) -> Path | None:
    beside = path.with_name(SOURCE_NAME)
    return beside if beside.exists() else None


def _references(statute: Statute, provisions: Mapping[str, Statute]) -> list[Finding]:
    """Check each `refers` against the provision it names."""
    findings: list[Finding] = []
    trees = (*statute.elements, *(m for e in statute.exceptions for m in e.trees))
    for element, ref in ((e, r) for e in elements_of(trees) for r in e.refers):
        target = provisions.get(ref.section)
        if ref.section == statute.section:
            findings.append(
                Finding(
                    "error", "REF_SELF", "A provision cannot refer to itself.", ref.span
                )
            )
        elif target is None:
            findings.append(
                Finding(
                    "info",
                    "REF_NOT_ENCODED",
                    f"Section {ref.section} is not encoded here, so “{element.name}” is asked as a plain fact.",
                    ref.span,
                )
            )
        elif ref.name is not None and ref.name not in {
            **named(target),
            **limbs(target),
        }:
            findings.append(
                Finding(
                    "error",
                    "REF_NAME",
                    f"Section {ref.section} has nothing named “{ref.name}”. "
                    f"It has: {', '.join({**named(target), **limbs(target)})}.",
                    ref.span,
                )
            )
        elif ref.breach and not any(
            e.force in {"obligation", "prohibition"} for e in target.effects
        ):
            findings.append(
                Finding(
                    "error",
                    "REF_BREACH",
                    f"Section {ref.section} sets no obligation or prohibition, so it cannot be breached.",
                    ref.span,
                )
            )
    return findings


def _cycles(statute: Statute, provisions: Mapping[str, Statute]) -> list[Finding]:
    def reaches(section: str, seen: frozenset[str]) -> bool:
        target = provisions.get(section)
        if target is None:
            return False
        trees = (*target.elements, *(m for e in target.exceptions for m in e.trees))
        nexts = {ref.section for e in elements_of(trees) for ref in e.refers}
        return statute.section in nexts or any(
            reaches(n, seen | {n}) for n in nexts - seen
        )

    if reaches(statute.section, frozenset({statute.section})):
        return [
            Finding(
                "error",
                "REF_CYCLE",
                f"Section {statute.section} refers to a provision that refers back to it.",
                statute.span,
            )
        ]
    return []


def _parts(statute: Statute) -> list[str]:
    """What `expect [not] name` may name: a fact, an exception or a named group."""
    duties = {e.name for e in statute.effects}
    return [n for n in (*named(statute), *limbs(statute)) if n not in duties]


def _expected(
    expect: Expect, statute: Statute, provisions: Mapping[str, Statute]
) -> list[Finding]:
    """What is wrong with an expectation before anything is run."""
    owner = provisions.get(expect.section) if expect.section else statute
    if owner is None:
        message = f"Section {expect.section} is not encoded in this Act."
    elif expect.name is None or expect.name in _parts(owner):
        return []
    else:
        where = f"Section {owner.section}" if expect.section else "This provision"
        near = get_close_matches(expect.name, OUTCOMES, n=1, cutoff=0.6)
        message = (
            f"{where} has no part named “{expect.name}” to expect. "
            + (f"Did you mean the outcome “{near[0]}”? " if near else "")
            + f"Its parts are: {', '.join(_parts(owner))}. "
            f"The outcomes are: {', '.join(OUTCOMES)}."
        )
    return [Finding("error", "TEST_NAME", message, expect.span)]


_TRUTH = {True: "so", False: "not so", None: "not known"}


def _met(
    expect: Expect,
    decision: Decision,
    provisions: Mapping[str, Statute],
    facts: Mapping[tuple[str, str], bool],
) -> tuple[bool, str]:
    """Whether the facts give what is expected, and what they do give."""
    result = decision.result
    if expect.section is not None:  # another provision, decided on the same facts
        result = decide(provisions, expect.section, facts, follow=False).result
    if expect.outcome is not None:
        got = result.wording()
        if expect.section is not None:
            got = f"section {expect.section} {got}"
        return result.outcome == CANON.get(expect.outcome, expect.outcome), got
    value = result.values.get(str(expect.name))
    part = f"{expect.section}.{expect.name}" if expect.section else str(expect.name)
    return value is expect.value, f"{part} {_TRUTH[value]}"


def run_tests(
    statute: Statute, provisions: Mapping[str, Statute]
) -> tuple[list[TestResult], list[Finding]]:
    results: list[TestResult] = []
    findings: list[Finding] = []
    examples = {
        Test(
            f"illustration ({i.label or n})",
            (*i.given, *i.assume),  # what it assumes counts as a fact
            (*i.without, *i.assume_not),
            i.expect,
            None,
            i.span,
        ): i
        for n, i in enumerate(statute.illustrations, 1)
        if i.expect is not None
    }
    for test in (*statute.tests, *examples):
        own, source = test in examples, examples.get(test)
        problems: list[Finding] = []
        problems += _expected(test.expect, statute, provisions)
        for fact in (*test.given, *test.without):
            owner = provisions.get(fact.section) if fact.section else statute
            if owner is None:
                problems.append(
                    Finding(
                        "error",
                        "TEST_NAME",
                        f"Section {fact.section} is not encoded in this Act.",
                        fact.span,
                    )
                )
            elif fact.name in {e.name for e in owner.effects} - set(named(owner)):
                problems.append(
                    Finding(
                        "error",
                        "TEST_NAME",
                        f"“{fact.name}” is what follows from the conditions, not a fact: leave it out of the test.",
                        fact.span,
                    )
                )
            elif fact.name not in named(owner):
                where = f"Section {owner.section}" if fact.section else "This provision"
                problems.append(
                    Finding(
                        "error",
                        "TEST_NAME",
                        f"{where} has nothing named “{fact.name}”. It has: {', '.join(named(owner))}.",
                        fact.span,
                    )
                )
        keys = [(f.section or statute.section, f.name) for f in test.given]
        for fact in test.without:
            if (fact.section or statute.section, fact.name) in keys:
                problems.append(
                    Finding(
                        "error",
                        "TEST_NAME",
                        f"This test both gives and withholds {fact.name}.",
                        fact.span,
                    )
                )
        if problems:
            findings += problems
            results.append(TestResult(statute, test, None, False, own, source))
            continue
        facts = facts_of(statute.section, test.given, test.without)
        decision = decide(provisions, statute.section, facts)
        passed, got = _met(test.expect, decision, provisions, facts)
        if not passed and own:
            findings.append(
                Finding(
                    "error",
                    "ILLUSTRATION_FAILED",
                    f"The section's {test.name} is marked {test.expect.words}, "
                    f"but on these facts the encoding gives {got}. "
                    "Either the facts chosen for it or the encoding is wrong.",
                    test.span,
                )
            )
        elif not passed:
            findings.append(
                Finding(
                    "error",
                    "TEST_FAILED",
                    f"Test “{test.name}” expects {test.expect.words}, "
                    f"but these facts give {got}.",
                    test.span,
                )
            )
        results.append(TestResult(statute, test, decision, passed, own, source, got))
    idle = [
        i.label or str(n)
        for n, i in enumerate(statute.illustrations, 1)
        if i.expect is None
    ]
    if idle:
        findings.append(
            Finding(
                "info",
                "ILLUSTRATION_NOT_RUN",
                f"{len(idle)} of the {len(statute.illustrations)} illustrations of section {statute.section} "
                f"carry no facts, so they are quoted but not run: {', '.join(idle)}. "
                "Add given, without and expect to run one.",
                statute.span,
            )
        )
    return results, findings


def check_text(
    text: str,
    path: str,
    statute_text: bytes | None,
    others: Mapping[str, Statute] | None = None,
) -> Checked:
    """Check one file. `others` are the Act's other provisions, which references may name."""
    checked = Checked(path)
    checked.statutes, problems = parse(text)
    checked.findings += [
        Finding("error", "SYNTAX", p.message, p.span) for p in problems
    ]
    checked.provisions = {**(others or {}), **{s.section: s for s in checked.statutes}}
    source: Source | None = None
    if statute_text is None:
        checked.findings.append(
            Finding(
                "error",
                "NO_SOURCE",
                f"There is no statute text to check against. Save the section's words as {SOURCE_NAME} "
                "beside this file, or pass --source.",
            )
        )
    else:
        try:
            source = ingest_source("selection", statute_text)
        except CompilerError as error:
            checked.findings += [
                Finding("error", d.code, d.message) for d in error.diagnostics
            ]
    for statute in checked.statutes:
        if source is not None:
            grounding = ground(statute, source)
            checked.groundings.append(grounding)
            checked.findings += grounding.findings
    if (unquoted := coverage(checked.groundings)) is not None:
        checked.findings.append(unquoted)
    for statute in checked.statutes:
        checked.findings += _references(statute, checked.provisions)
        checked.findings += _cycles(statute, checked.provisions)
        results, failed = run_tests(statute, checked.provisions)
        checked.tests += results
        checked.findings += failed
    return checked


def check_file(path: Path, source: Path | None = None) -> Checked:
    source = source or find_source(path)
    root = root_of(path)
    return check_text(
        path.read_text(encoding="utf-8"),
        str(path),
        source.read_bytes() if source else None,
        load(root).provisions if root else None,
    )


BUNDLE_VERSION = (
    "yuho.statute/v2"  # a .yh file with its statute text, for the workbench
)


def bundle(
    path: Path, source: Path | None, given: list[str], without: list[str]
) -> dict[str, object]:
    source = source or find_source(path)
    root = root_of(path)
    others = {
        section: file.read_text(encoding="utf-8")
        for section, file in (load(root).files.items() if root else ())
        if file.resolve() != path.resolve()
    }
    return {
        "schema_version": BUNDLE_VERSION,
        "yh": path.read_text(encoding="utf-8"),
        "source": source.read_text(encoding="utf-8") if source else None,
        "given": given,
        "without": without,
        "others": others,  # provisions this one may refer to
    }


def stated(
    statute: Statute, given: list[str], without: list[str]
) -> dict[tuple[str, str], bool]:
    """Facts written as `name` or `section.name`."""
    facts: dict[tuple[str, str], bool] = {}
    for value, names in ((True, given), (False, without)):
        for name in names:
            section, _, own = name.rpartition(".")
            facts[(section or statute.section, own)] = value
    return facts


def open_bundle(document: dict[str, object]) -> dict[str, object]:
    """The workbench's view of a bundle: the ladder, its source map and the statute text."""
    from ..graph import source_map
    from .ladder import ladder

    yh, text, others = (
        document.get("yh"),
        document.get("source"),
        document.get("others") or {},
    )
    given, without = document.get("given") or [], document.get("without") or []
    shaped = isinstance(yh, str) and isinstance(text, str) and isinstance(others, dict)
    if not shaped or not isinstance(given, list) or not isinstance(without, list):
        raise CompilerError(Diagnostic("BUNDLE", "This is not a Yuho statute bundle."))
    assert isinstance(yh, str) and isinstance(text, str) and isinstance(others, dict)
    provisions = {
        s.section: s for other in others.values() for s in parse(str(other))[0]
    }
    checked = check_text(yh, "statute.yh", text.encode(), provisions)
    if not checked.ok or not checked.groundings:
        raise CompilerError(
            *(
                Diagnostic(f.code, f.message)
                for f in checked.findings
                if f.severity == "error"
            )
        )
    grounding = checked.groundings[0]
    facts = stated(grounding.statute, list(map(str, given)), list(map(str, without)))
    decision = (
        decide(checked.provisions, grounding.statute.section, facts) if facts else None
    )
    graph, diagram = ladder(
        grounding, decision.result if decision else None, checked.provisions
    )
    return {
        "status": "interpreted",
        "diagram": diagram,
        "source_map": source_map(graph),
        "illustrations": None,
        "sources": {grounding.source.id: grounding.source.text},
        "unresolved_references": 0,
        "issues": [],
    }
