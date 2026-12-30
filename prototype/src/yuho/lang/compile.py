"""Read a `.yh` file, check it by the language's rules and run the tests written in it.

Where the section's words are beside it, its strings are compared with them as well.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from difflib import get_close_matches
from pathlib import Path

from ..diagnostics import CompilerError, Diagnostic
from ..source import Source, ingest_source
from .evaluate import CANON, Case, Decision, case_of, decide, facts_of
from .ground import Finding, Grounding, coverage, ground
from .library import SOURCE_NAME, load, root_of
from .parse import parse
from .tree import (
    ANY_OFFENCE,
    OUTCOMES,
    Effect,
    Element,
    Expect,
    Factor,
    Illustration,
    Member,
    Statute,
    Test,
    elements_of,
    groups_of,
    limbs,
    named,
    punishments_of,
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


def _within(statute: Statute, name: str, seen: frozenset[str]) -> set[str]:
    """The conditions a named part of this provision is decided by, through its own parts."""
    trees = (*statute.elements, *(m for e in statute.exceptions for m in e.trees))
    found: set[str] = set()
    nodes: list[Member] = [*elements_of(trees), *groups_of(trees)]
    for node in nodes:
        if node.name != name:
            continue
        for element in elements_of((node,)):
            found.add(element.name)
            for ref in element.refers:
                if ref.part and ref.section == statute.section and ref.name not in seen:
                    found |= _within(statute, str(ref.name), seen | {name})
    return found


def _nameable(statute: Statute) -> list[str]:
    """What a reference or citation may name in a provision: a fact or a named group."""
    return [*named(statute), *limbs(statute)]


def _duties(statute: Statute) -> list[str]:
    return [e.name for e in statute.effects if e.force in {"obligation", "prohibition"}]


def _shape(statute: Statute) -> list[Finding]:
    """A general exception is conditions and what follows: it charges nothing itself."""
    if statute.kind != "general_exception":
        return []
    wrong = [
        f"{e.kind} {e.name}"
        for e in elements_of(statute.elements)
        if e.kind in {"actus_reus", "mens_rea"}
    ]
    wrong += ["a penalty"] * bool(statute.penalties)
    wrong += [f"factor {f.name}" for f in statute.factors]
    if not wrong:
        return []
    return [
        Finding(
            "error",
            "GENERAL_EXCEPTION_SHAPE",
            f"Section {statute.section} is a general exception, so it has no elements of "
            f"an offence, no factors and no penalty: write {', '.join(wrong)} as a "
            "condition, or make the provision a statute.",
            statute.span,
        )
    ]


_DAYS = {"years": 365, "months": 30, "weeks": 7, "days": 1}


def _ranges(statute: Statute) -> list[Finding]:
    """A punishment's least is no more than its most, and neither is nothing."""
    findings: list[Finding] = []
    for penalty in statute.penalties:
        for punishment in punishments_of(penalty.members):
            low, high = punishment.low, punishment.high
            sizes = [a.value * _DAYS.get(a.unit, 1) for a in (low, high) if a]
            if 0 in sizes:
                message = (
                    "A punishment of nothing is no punishment: write an amount above "
                    "0, or leave the punishment out."
                )
            elif low and high and sizes[0] > sizes[1]:
                message = (
                    f"The least ({low.value} {low.unit}) is more than the most "
                    f"({high.value} {high.unit}). Write the smaller one first."
                )
            else:
                continue
            findings.append(Finding("error", "PENALTY_RANGE", message, punishment.span))
    return findings


def _contradicted(
    test: Test,
    statute: Statute,
    provisions: Mapping[str, Statute],
    facts: Mapping[tuple[str, str], bool],
    case: Case,
) -> list[Finding]:
    """A fact stated against what the provision it refers to gives on the same facts.

    What is stated wins over a reference, so such a test decides nothing the Act would.
    """
    findings: list[Finding] = []
    for (section, name), stated in facts.items():
        owner = provisions.get(section)
        part = named(owner).get(name) if owner else None
        if not isinstance(part, Element) or not part.refers:
            continue
        rest = {key: value for key, value in facts.items() if key != (section, name)}
        given = decide(provisions, section, rest, follow=False, case=case).result
        value = given.values.get(name)
        if value is None or value is stated:
            continue
        where = name if section == statute.section else f"{section}.{name}"
        behind = (
            " or ".join(
                dict.fromkeys(f"section {r.section}" for r in part.refers if not r.of)
            )
            or "the provision it refers to"
        )
        findings.append(
            Finding(
                "error",
                "TEST_CONTRADICTS",
                f"Test “{test.name}” states {where} {_TRUTH[stated]}, but on its "
                f"other facts {behind} gives it {_TRUTH[value]}. What is stated wins, "
                "so the test no longer follows the Act: state one or the other.",
                test.span,
            )
        )
    return findings


def _references(statute: Statute, provisions: Mapping[str, Statute]) -> list[Finding]:
    """Check each `refers` against the provision it names."""
    findings: list[Finding] = []
    trees = (*statute.elements, *(m for e in statute.exceptions for m in e.trees))
    for penalty in statute.penalties:
        for punishment in punishments_of(penalty.members):
            target = provisions.get(str(punishment.section))
            if punishment.kind != "refers":
                continue
            if punishment.of:  # the punishment of a role's offence
                if punishment.of not in {role.name for role in statute.roles}:
                    findings.append(
                        Finding(
                            "error",
                            "REF_ROLE",
                            f"This provision declares no role “{punishment.of}”. "
                            "Name the person in a `roles` block first.",
                            punishment.span,
                        )
                    )
                continue
            if punishment.section == statute.section or (
                target is not None and not target.penalties
            ):
                findings.append(
                    Finding(
                        "error",
                        "REF_PENALTY",
                        f"Section {punishment.section} provides no punishment of its own to refer to.",
                        punishment.span,
                    )
                )
            elif target is None:
                findings.append(
                    Finding(
                        "info",
                        "REF_NOT_ENCODED",
                        f"Section {punishment.section} is not encoded here, so its punishment is not shown.",
                        punishment.span,
                    )
                )
    cited = [(e.name, c) for e in elements_of(trees) for c in e.cites]
    cited += [(f.name, c) for f in statute.factors for c in f.cites]
    for owner, cite in cited:
        target = provisions.get(cite.section)
        if target is None:
            findings.append(
                Finding(
                    "info",
                    "REF_NOT_ENCODED",
                    f"Section {cite.section} is not encoded here, so “{owner}” links to nothing.",
                    cite.span,
                )
            )
        elif cite.name is not None and cite.name not in _nameable(target):
            findings.append(
                Finding(
                    "error",
                    "REF_NAME",
                    f"Section {cite.section} has nothing named “{cite.name}”. "
                    f"It has: {', '.join(_nameable(target))}.",
                    cite.span,
                )
            )
    roles = [role.name for role in statute.roles]
    for element, ref in ((e, r) for e in elements_of(trees) for r in e.refers):
        target = provisions.get(ref.section)
        if ref.of and ref.of not in roles:
            have = (
                f"Its roles are: {', '.join(roles)}."
                if roles
                else 'Name one in a roles block: roles { name := "the section\'s words"; }'
            )
            findings.append(
                Finding(
                    "error",
                    "REF_ROLE",
                    f"This provision has no role named “{ref.of}”. {have}",
                    ref.span,
                )
            )
        if ref.section == ANY_OFFENCE:
            continue
        if ref.of and ref.section == statute.section:
            if ref.name is not None and ref.name not in _nameable(statute):
                findings.append(
                    Finding(
                        "error",
                        "REF_NAME",
                        f"This provision has nothing named “{ref.name}”. "
                        f"It has: {', '.join(_nameable(statute))}.",
                        ref.span,
                    )
                )
        elif ref.section == statute.section and ref.part:
            inside = _within(statute, str(ref.name), frozenset())
            if ref.name not in [e.name for e in elements_of(trees)] + list(
                limbs(statute)
            ):
                findings.append(
                    Finding(
                        "error",
                        "REF_NAME",
                        f"This provision has nothing named “{ref.name}”. "
                        f"It has: {', '.join(_nameable(statute))}.",
                        ref.span,
                    )
                )
            elif element.name in inside:
                findings.append(
                    Finding(
                        "error",
                        "REF_SELF",
                        f"“{element.name}” is inside “{ref.name}”, so it cannot be decided by it.",
                        ref.span,
                    )
                )
        elif ref.section == statute.section:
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
                    f"Section {ref.section} is not encoded here, so "
                    + (
                        f"it counts as not known in “{element.name}”."
                        if len(element.refers) > 1
                        else f"“{element.name}” is asked as a plain fact."
                    ),
                    ref.span,
                )
            )
        elif ref.name is not None and ref.name not in _nameable(target):
            findings.append(
                Finding(
                    "error",
                    "REF_NAME",
                    f"Section {ref.section} has nothing named “{ref.name}”. "
                    f"It has: {', '.join(_nameable(target))}.",
                    ref.span,
                )
            )
        elif ref.breach and ref.name is not None and ref.name not in _duties(target):
            have = ", ".join(_duties(target)) or "none"
            findings.append(
                Finding(
                    "error",
                    "REF_BREACH",
                    f"Section {ref.section} has no obligation or prohibition named "
                    f"“{ref.name}” to breach. Its duties are: {have}.",
                    ref.span,
                )
            )
        elif not ref.breach and isinstance(
            named(target).get(str(ref.name)), Factor | Effect
        ):
            factor = isinstance(named(target)[str(ref.name)], Factor)
            findings.append(
                Finding(
                    "error",
                    "REF_NAME",
                    f"“{ref.name}” is a factor of section {ref.section}: it grades the "
                    "penalty and decides nothing, so no condition can depend on it."
                    if factor
                    else f"“{ref.name}” is a duty of section {ref.section}. To ask whether "
                    f"it was broken, write `refers breach {ref.section}.{ref.name}`.",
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
        nexts = {
            ref.section
            for e in elements_of(trees)
            for ref in e.refers
            if not (ref.part and ref.section == section)  # a part of itself is no cycle
            and not ref.of  # nor is the same provision decided for someone else
        }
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
    case: Case | None = None,
) -> tuple[bool, str]:
    """Whether the facts give what is expected, and what they do give."""
    result = decision.result
    who = f" for {expect.who}" if expect.who else ""
    if expect.section is not None or expect.who:  # another provision, or another person
        section = expect.section or result.section
        result = decide(
            provisions, section, facts, follow=False, case=case, who=expect.who
        ).result
    if expect.outcome is not None:
        got = result.wording()
        if expect.section is not None:
            got = f"section {expect.section} {got}"
        return result.outcome == CANON.get(expect.outcome, expect.outcome), got + who
    value = result.values.get(str(expect.name))
    part = f"{expect.section}.{expect.name}" if expect.section else str(expect.name)
    return value is expect.value, f"{part} {_TRUTH[value]}{who}"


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
            None,
            i.binds,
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
        filled: dict[tuple[str, str, str], str] = {}
        for bind in test.binds:
            owner = provisions.get(bind.section) if bind.section else statute
            where = f"Section {bind.section}" if bind.section else "This provision"
            key = (bind.of, bind.section or statute.section, bind.role)
            if owner is None:
                message = f"Section {bind.section} is not encoded in this Act."
            elif filled.get(key, bind.who) != bind.who:
                message = (
                    f"“{bind.role}” is already {filled[key]}: one person fills a role. "
                    "For a second person, write a second test."
                )
            elif bind.role in {role.name for role in owner.roles}:
                filled[key] = bind.who
                continue
            elif owner.roles:
                have = ", ".join(role.name for role in owner.roles)
                message = (
                    f"{where} has no role named “{bind.role}”. Its roles are: {have}."
                )
            else:
                message = (
                    f"{where} names no roles, so nobody can be “{bind.role}” of it."
                )
            problems.append(Finding("error", "TEST_NAME", message, bind.span))
        people = {bind.who for bind in test.binds}
        strangers = {f.who: f.span for f in (*test.given, *test.without) if f.who}
        if test.expect.who:
            strangers.setdefault(test.expect.who, test.expect.span)
        for who, span in strangers.items():
            if who not in people:
                problems.append(
                    Finding(
                        "error",
                        "TEST_NAME",
                        f"Nobody named {who} fills a role in this test, so nothing is "
                        f"decided for {who}. Say who it is: `given {who} as role;`.",
                        span,
                    )
                )
        keys = [(f.who, f.section or statute.section, f.name) for f in test.given]
        for fact in test.without:
            if (fact.who, fact.section or statute.section, fact.name) in keys:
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
        case = case_of(statute.section, test.given, test.without, test.binds)
        decision = decide(provisions, statute.section, facts, case=case)
        passed, got = _met(test.expect, decision, provisions, facts, case)
        findings += _contradicted(test, statute, provisions, facts, case)
        still = [
            q.name if q.section == statute.section else f"{q.section}.{q.name}"
            for q in decision.result.questions
        ]
        if "undetermined" in got and still:
            got += f" (still unknown: {', '.join(dict.fromkeys(still))})"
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
    strict: bool = False,
    texts: Callable[[str], bytes | None] | None = None,
) -> Checked:
    """Check one file. `others` are the Act's other provisions, which references may name.

    `texts` gives the words of another section of the Act, for `"words" from 255`.

    The language's own rules always decide whether the file is right. With `strict`,
    every string must also be the Act's wording, and there must be Act text to compare.
    """
    checked = Checked(path)
    checked.statutes, problems = parse(text)
    checked.findings += [
        Finding("error", "SYNTAX", p.message, p.span) for p in problems
    ]
    checked.provisions = {**(others or {}), **{s.section: s for s in checked.statutes}}
    first: dict[str, Statute] = {}
    for statute in checked.statutes:
        if statute.section in first:
            checked.findings.append(
                Finding(
                    "error",
                    "DUPLICATE_SECTION",
                    f"Section {statute.section} is already written on line "
                    f"{first[statute.section].span.line} of this file. Give each provision "
                    "its own number.",
                    statute.span,
                )
            )
        first.setdefault(statute.section, statute)
        checked.findings += _shape(statute) + _ranges(statute)
    source: Source | None = None
    if statute_text is None:
        checked.findings.append(
            Finding(
                "error" if strict else "info",
                "NO_SOURCE",
                "There is no Act text beside this file, so its wording is compared with none. "
                f"Save the section's words as {SOURCE_NAME} beside it, or pass --source.",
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
        grounding = ground(statute, source, strict, texts)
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
    if (
        problems
    ):  # a file that cannot be read is wrong about everything else by accident
        checked.findings = [f for f in checked.findings if f.code == "SYNTAX"]
    return checked


def check_file(
    path: Path, source: Path | None = None, strict: bool | None = None
) -> Checked:
    """`strict` defaults to what the file's Act says in act.toml (`strict = true`)."""
    source = source or find_source(path)
    act = load(root) if (root := root_of(path)) else None
    checked = check_text(
        path.read_text(encoding="utf-8"),
        str(path),
        source.read_bytes() if source else None,
        act.provisions if act else None,
        (act is not None and act.strict) if strict is None else strict,
        act.words if act else None,
    )
    clashes = act.clashes if act else {}
    for statute in checked.statutes:
        others = [
            f"{other.parent.name}/{other.name}"
            for other in clashes.get(statute.section, [])
            if other.resolve() != path.resolve()
        ]
        if others:
            checked.findings.append(
                Finding(
                    "error",
                    "DUPLICATE_SECTION",
                    f"Section {statute.section} is also encoded in {', '.join(others)}. "
                    "One Act has one provision of each number.",
                    statute.span,
                )
            )
    return checked


BUNDLE_VERSION = (
    "yuho.statute/v2"  # a .yh file with its statute text, for the workbench
)


def bundle(
    path: Path,
    source: Path | None,
    given: list[str],
    without: list[str],
    strict: bool | None = None,
) -> dict[str, object]:
    source = source or find_source(path)
    act = load(root) if (root := root_of(path)) else None
    others = {
        section: file.read_text(encoding="utf-8")
        for section, file in (act.files.items() if act else ())
        if file.resolve() != path.resolve()
    }
    return {
        "schema_version": BUNDLE_VERSION,
        "yh": path.read_text(encoding="utf-8"),
        "source": source.read_text(encoding="utf-8") if source else None,
        "given": given,
        "without": without,
        "strict": (act is not None and act.strict) if strict is None else strict,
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
    strict = document.get("strict") is not False  # older bundles were always strict
    checked = check_text(yh, "statute.yh", text.encode(), provisions, strict)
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
