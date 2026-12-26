"""The laws a decision obeys, held against the encoded Acts and against Acts made at random.

docs/specification.md states each law; the names here follow it.
"""

import random
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest
import reference
from yuho.lang.compile import check_file, run_tests
from yuho.lang.evaluate import HOLDS, Key, decide, is_offence
from yuho.lang.ground import _FOLD, _GAP
from yuho.lang.library import acts
from yuho.lang.parse import parse
from yuho.lang.tree import Element, Member, Statute, elements_of

LIBRARY = Path(__file__).resolve().parents[2] / "library"
OUTCOMES = {
    "applies",
    "does_not_apply",
    "excepted",
    "undetermined",
    "breached",
    "complied",
}
Act = Mapping[str, Statute]


def _fold(text: str) -> str:
    return text.translate(_FOLD).casefold()


def _is_leaf(act: Act, element: Element) -> bool:
    """A condition whose value is a fact, not another provision's result."""
    return not element.refers or any(r.section not in act for r in element.refers)


def _reach(act: Act, trees: tuple[Member, ...], seen: set[str]) -> set[Key]:
    """Every fact these conditions can turn on, through the provisions they refer to."""
    found: set[Key] = set()
    for element in elements_of(trees):
        for ref in element.refers:
            if ref.section in act and ref.section not in seen:
                seen.add(ref.section)
                found |= _facts(act, act[ref.section], seen)
    return found


def _facts(act: Act, statute: Statute, seen: set[str]) -> set[Key]:
    """Every fact a provision can turn on: its own, and those of what it refers to."""
    trees = (*statute.elements, *(m for e in statute.exceptions for m in e.trees))
    own = {(statute.section, e.name) for e in elements_of(trees) if _is_leaf(act, e)}
    own |= {(statute.section, e.label) for e in statute.exceptions if not e.members}
    own |= {
        (statute.section, e.name)
        for e in statute.effects
        if e.force in {"obligation", "prohibition"}
    }
    return own | _reach(act, trees, seen)


def leaves(act: Act) -> list[Key]:
    return sorted({key for s in act.values() for key in _facts(act, s, {s.section})})


def defences(act: Act) -> set[Key]:
    """Facts that can raise or decide an exception, of a provision or of the Act."""
    found: set[Key] = set()
    for statute in act.values():
        if statute.kind == "general_exception":
            found |= _facts(act, statute, {statute.section})
        for exception in statute.exceptions:
            if not exception.members:
                found.add((statute.section, exception.label))
            found |= {
                (statute.section, e.name)
                for e in elements_of(exception.trees)
                if _is_leaf(act, e)
            }
            found |= _reach(act, exception.trees, {statute.section})
    return found


def _some(rng: random.Random, keys: list[Key], share: float) -> dict[Key, bool]:
    return {key: rng.random() < 0.6 for key in keys if rng.random() < share}


def _refines(before: str, after: str, statute: Statute) -> bool:
    """Whether a later outcome only adds to an earlier one."""
    duties = any(e.force in {"obligation", "prohibition"} for e in statute.effects)
    return (
        before == after
        or before == "undetermined"
        or (before == "applies" and duties and after in {"breached", "complied"})
        # an exception can be found before the conditions are settled: no effect either way
        or (before == "excepted" and after == "does_not_apply")
    )


def _random_act(rng: random.Random) -> dict[str, Statute]:
    """A small Act, well formed, with references, exceptions, provisos and duties."""
    text: list[str] = []
    with_duty: list[str] = []
    made: list[
        tuple[str, list[str]]
    ] = []  # each provision, and the names of its conditions

    def condition(names: list[str], depth: int, kinds: tuple[str, ...]) -> str:
        if depth < 2 and rng.random() < 0.3:
            inner = " ".join(
                condition(names, depth + 1, kinds) for _ in range(rng.randrange(1, 4))
            )
            return f"{rng.choice(('all_of', 'any_of'))} {{\n{inner}}}\n"
        name = f"c{len(names)}"
        names.append(name)
        refers = ""
        if made and rng.random() < 0.3:
            targets = []
            for _ in range(rng.randrange(1, 3)):
                other, parts = rng.choice(made)
                if other in with_duty and rng.random() < 0.4:
                    targets.append(f"{rng.choice(('', 'not '))}breach {other}")
                else:
                    part = f".{rng.choice(parts)}" if rng.random() < 0.3 else ""
                    targets.append(f"{rng.choice(('', '', 'not '))}{other}{part}")
            refers = " refers " + " or ".join(targets)
        return f'{rng.choice(kinds)} {name} := "words"{refers};\n'

    for number in range(1, rng.randrange(3, 7)):
        section, names = str(number), []
        general = rng.random() < 0.2
        kinds = ("condition",) if general or rng.random() < 0.4 else (
            "actus_reus", "mens_rea", "circumstance", "condition",
        )  # fmt: skip
        body = "".join(condition(names, 0, kinds) for _ in range(rng.randrange(1, 4)))
        part = f"conditions {{\n{body}}}\n"
        top = list(names)
        if not general and rng.random() < 0.4:
            force = rng.choice(("obligation", "prohibition"))
            part += (
                f'effects {{ {force} duty := "words"; permission may := "words"; }}\n'
            )
            with_duty.append(section)
        elif general:
            part += 'effects { consequence no_offence := "words"; }\n'
        for n in range(rng.randrange(0, 3) if not general else 0):
            if rng.random() < 0.4:
                inner = '"words"'
            else:
                inner = "".join(
                    condition(names, 1, ("condition",))
                    for _ in range(rng.randrange(1, 3))
                )
            unless = ""
            if rng.random() < 0.4:
                unless = f"unless {{\n{condition(names, 1, ('condition',))}}}\n"
            part += f"exception e{n} {{\n{inner}\n{unless}}}\n"
        kind = "general_exception" if general else "statute"
        text.append(f'{kind} {section} "Provision {section}" {{\n{part}}}\n')
        made.append((section, top))
    statutes, problems = parse("".join(text))
    assert not problems, problems
    return {statute.section: statute for statute in statutes}


def _acts() -> list[tuple[str, dict[str, Statute]]]:
    found = [(name, dict(act.provisions)) for name, act in acts(LIBRARY).items()]
    rng = random.Random(2026)
    return found + [(f"random {n}", _random_act(rng)) for n in range(40)]


ACTS = _acts()
EVERY = pytest.mark.parametrize("act", [a for _, a in ACTS], ids=[n for n, _ in ACTS])


def _names(statute: Statute) -> list[str]:
    """Every name a fact may be stated for, leaf or not."""
    trees = (*statute.elements, *(m for e in statute.exceptions for m in e.trees))
    duties = [
        e.name for e in statute.effects if e.force in {"obligation", "prohibition"}
    ]
    return [
        *(e.name for e in elements_of(trees)),
        *(e.label for e in statute.exceptions),
        *duties,
    ]


@EVERY
def test_the_evaluator_decides_exactly_as_the_specification_says(act: Act) -> None:
    rng = random.Random(0)
    keys = [(s, name) for s, statute in act.items() for name in _names(statute)]
    general = [s for s, statute in act.items() if statute.kind == "general_exception"]
    seen: set[str] = set()
    for _ in range(60):
        facts = _some(rng, keys, rng.choice((0.0, 0.1, 0.3, 0.6, 1.0)))
        weigh = frozenset(g for g in general if rng.random() < 0.3)
        for section in act:
            result = decide(act, section, facts, weigh=weigh).result
            assert result.outcome == reference.outcome(act, section, facts, weigh), (
                section,
                facts,
                weigh,
            )
            seen.add(result.outcome)
            base, values = reference.provision(act, section, facts)
            if result.outcome == base:  # no general exception stepped in
                for name, value in values.items():
                    assert result.values.get(name) is value, (section, name, facts)
    assert len(seen) >= 3  # the facts drawn reach more than one kind of outcome


@EVERY
def test_law_1_every_provision_is_decided_on_any_facts(act: Act) -> None:
    rng, keys = random.Random(1), leaves(act)
    for _ in range(12):
        facts = _some(rng, keys, rng.choice((0.0, 0.2, 0.6, 1.0)))
        for section, statute in act.items():
            first, again = (
                decide(act, section, facts),
                decide(act, section, dict(facts)),
            )
            result = first.result
            assert result.outcome in OUTCOMES and result.outcome == again.result.outcome
            assert result.outcome not in {"breached", "complied"} or statute.effects
            assert bool(result.penalties) <= result.holds  # no penalty unless it holds
            assert all(q.key not in facts for q in first.questions)  # never asks twice


@EVERY
def test_law_2_with_every_fact_stated_nothing_is_undetermined(act: Act) -> None:
    rng, keys = random.Random(2), leaves(act)
    for _ in range(12):
        facts = _some(rng, keys, 1.0)
        for section in act:
            decision = decide(act, section, facts)
            assert decision.result.outcome != "undetermined", section
            assert not decision.result.questions


@EVERY
def test_law_3_more_facts_only_add_to_an_outcome_unless_they_raise_a_defence(
    act: Act,
) -> None:
    rng, keys, raising = random.Random(3), leaves(act), defences(act)
    plain = [key for key in keys if key not in raising]
    for _ in range(40):
        facts = _some(rng, keys, rng.choice((0.2, 0.5, 0.8)))
        more = {**_some(rng, plain, rng.choice((0.3, 1.0))), **facts}
        for section, statute in act.items():
            before = decide(act, section, facts).result.outcome
            after = decide(act, section, more).result.outcome
            assert _refines(before, after, statute), (section, before, after)
            if before != "undetermined":  # whether it has effect never flips
                assert (before in HOLDS) == (after in HOLDS), (section, before, after)


@EVERY
def test_law_4_a_raised_exception_that_is_undecided_blocks_the_outcome(
    act: Act,
) -> None:
    rng, keys = random.Random(4), leaves(act)
    for _ in range(30):
        facts = _some(rng, keys, rng.choice((0.2, 0.5)))
        for section, statute in act.items():
            result = decide(act, section, facts).result
            for exception in statute.exceptions:
                names = {
                    exception.label,
                    *(e.name for e in elements_of(exception.trees)),
                }
                raised = any((section, name) in facts for name in names)
                if raised and result.values.get(exception.label) is None:
                    assert not result.holds, (section, exception.label)
                if (
                    result.values.get(exception.label)
                    and result.outcome != "does_not_apply"
                ):
                    assert result.outcome == "excepted"


@EVERY
def test_law_5_answering_every_question_reaches_a_decision(act: Act) -> None:
    rng = random.Random(5)
    for section in act:
        for _ in range(3):
            facts: dict[Key, bool] = {}
            decision = decide(act, section, facts, follow=False)
            for _ in range(400):
                if not decision.questions:
                    break
                key = decision.questions[0].key
                assert key not in facts
                facts[key] = rng.random() < 0.6
                decision = decide(act, section, facts, follow=False)
            assert not decision.questions
            assert decision.result.outcome != "undetermined", (section, facts)


@EVERY
def test_law_6_a_general_exception_excuses_only_an_offence_that_is_charged(
    act: Act,
) -> None:
    rng, keys = random.Random(6), leaves(act)
    general = [s for s, statute in act.items() if statute.kind == "general_exception"]
    for _ in range(20):
        facts = _some(rng, keys, 0.7)
        for section, statute in act.items():
            result = decide(act, section, facts, weigh=frozenset(general)).result
            excused = [label for label in result.raised if label.startswith("section ")]
            assert not excused or (is_offence(statute) and result.outcome == "excepted")
            unraised = {k: v for k, v in facts.items() if k[0] not in general}
            assert not decide(
                act, section, unraised
            ).result.outcome == "excepted" or any(
                not label.startswith("section ")
                for label in decide(act, section, unraised).result.raised
            )


def test_law_7_what_an_illustration_assumes_counts_exactly_as_what_it_states() -> None:
    ran = 0
    for act in acts(LIBRARY).values():
        for statute in act.provisions.values():
            if not any(i.expect for i in statute.illustrations):
                continue
            stated = replace(
                statute,
                illustrations=tuple(
                    replace(
                        i,
                        given=(*i.given, *i.assume),
                        without=(*i.without, *i.assume_not),
                        assume=(),
                        assume_not=(),
                    )
                    for i in statute.illustrations
                ),
            )
            assumed = replace(
                statute,
                illustrations=tuple(
                    replace(
                        i,
                        given=(),
                        without=(),
                        assume=(*i.given, *i.assume),
                        assume_not=(*i.without, *i.assume_not),
                    )
                    for i in statute.illustrations
                ),
            )
            outcomes = []
            for version in (statute, stated, assumed):
                provisions = {**act.provisions, statute.section: version}
                results, findings = run_tests(version, provisions)
                outcomes.append(
                    [(r.passed, r.got) for r in results if r.illustration]
                    + [f.code for f in findings if f.severity == "error"]
                )
                ran += sum(r.illustration for r in results)
            assert outcomes[0] == outcomes[1] == outcomes[2], statute.section
    assert ran > 200


def test_holds_is_the_outcomes_under_which_a_provision_has_effect() -> None:
    assert HOLDS == {"applies", "breached", "complied"}


def test_law_8_every_accepted_quotation_is_found_at_the_bytes_reported() -> None:
    checked_quotes = 0
    for path in sorted(LIBRARY.glob("*/*/statute.yh")):
        for grounding in check_file(path).groundings:
            data = grounding.source.text.encode()
            for quote in grounding.quotes.values():
                parts = [p for p in _GAP.split(quote.text.strip()) if p]
                assert len(parts) == len(quote.anchors), (path, quote.text)
                starts = [anchor.start for anchor in quote.anchors]
                assert starts == sorted(
                    starts
                )  # the parts are found in the Act's order
                for part, anchor in zip(parts, quote.anchors, strict=True):
                    found = data[anchor.start : anchor.end].decode()
                    assert _fold(found).split() == _fold(part).split(), (path, part)
                    checked_quotes += 1
    assert checked_quotes > 600
