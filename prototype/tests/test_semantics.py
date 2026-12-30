"""The laws a decision obeys, held against the encoded Acts and against Acts made at random.

docs/specification.md states each law; the names here follow it.
"""

import random
import re
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest
import reference
from yuho.lang.compile import check_file, run_tests
from yuho.lang.evaluate import HOLDS, Case, Evaluator, Key, decide, describe, is_offence
from yuho.lang.fmt import unparse_file
from yuho.lang.ground import _FOLD, _GAP
from yuho.lang.library import acts
from yuho.lang.parse import parse
from yuho.lang.tree import Element, Member, Statute, elements_of, groups_of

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
    return (
        not element.refers
        or element.includes  # what it includes can show it, and it is still a fact of its own
        or any(r.of for r in element.refers)
        or all(r.section not in act for r in element.refers)
    )  # one decided for another person is asked as a fact of this one


def _reach(act: Act, trees: tuple[Member, ...], seen: set[str]) -> set[Key]:
    """Every fact these conditions can turn on, through the provisions they refer to."""
    found: set[Key] = set()
    for element in elements_of(trees):
        for ref in element.refers:
            if ref.section in act and ref.section not in seen and not ref.of:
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
    own |= {(statute.section, factor.name) for factor in statute.factors}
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
            found |= _own_parts(act, statute, exception.trees, set())
    return found


def _own_parts(
    act: Act, statute: Statute, trees: tuple[Member, ...], seen: set[str]
) -> set[Key]:
    """Facts under the parts of this same provision that these conditions refer to."""
    found: set[Key] = set()
    every = (*statute.elements, *(m for e in statute.exceptions for m in e.trees))
    for element in elements_of(trees):
        for ref in element.refers:
            name = str(ref.name)
            if not ref.part or ref.section != statute.section or ref.of or name in seen:
                continue
            seen.add(name)
            part: tuple[Member, ...] = tuple(
                [g for g in groups_of(every) if g.name == name]
                + [e for e in elements_of(every) if e.name == name]
            )
            for exception in statute.exceptions:
                if exception.label == name:
                    found.add((statute.section, name))
                    part += exception.trees
            found |= {
                (statute.section, e.name) for e in elements_of(part) if _is_leaf(act, e)
            }
            found |= _reach(act, part, {statute.section})
            found |= _own_parts(act, statute, part, seen)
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

    count = rng.randrange(3, 7)
    roles: list[str] = []  # of the provision being written

    def another() -> str:
        """A reference decided for whoever fills a role: any provision, this one included."""
        role, words = rng.choice(roles), rng.choice(("", "", "not "))
        if rng.random() < 0.3:
            return f"{words}offence of {role}"
        if made and rng.random() < 0.5:
            other, parts = rng.choice(made)
            if other in with_duty and rng.random() < 0.3:
                return f"{words}breach {other} of {role}"
            if parts and rng.random() < 0.3:
                return f"{words}part {other}.{rng.choice(parts)} of {role}"
            part = f".{rng.choice(parts)}" if parts and rng.random() < 0.3 else ""
            return f"{words}{other}{part} of {role}"
        return (
            f"{words}{rng.randrange(1, count)} of {role}"  # itself or a later one too
        )

    def condition(names: list[str], depth: int, kinds: tuple[str, ...]) -> str:
        if depth < 2 and rng.random() < 0.3:
            inner = " ".join(
                condition(names, depth + 1, kinds) for _ in range(rng.randrange(1, 4))
            )
            return f"{rng.choice(('all_of', 'any_of'))} {{\n{inner}}}\n"
        name = f"c{len(names)}"
        names.append(name)
        refers = ""
        if roles and rng.random() < 0.3:
            targets = [another() for _ in range(rng.randrange(1, 3))]
            refers = " refers " + rng.choice((" or ", " and ")).join(targets)
        elif made and rng.random() < 0.3:
            targets = []
            for _ in range(rng.randrange(1, 3)):
                other, parts = rng.choice(made)
                if roles and rng.random() < 0.2:
                    targets.append(another())
                elif other in with_duty and rng.random() < 0.4:
                    targets.append(f"{rng.choice(('', 'not '))}breach {other}")
                elif rng.random() < 0.25:  # the named part alone
                    targets.append(
                        f"{rng.choice(('', 'not '))}part {other}.{rng.choice(parts)}"
                    )
                else:
                    part = f".{rng.choice(parts)}" if rng.random() < 0.3 else ""
                    targets.append(f"{rng.choice(('', '', 'not '))}{other}{part}")
            refers = " refers " + rng.choice((" or ", " or ", " and ")).join(targets)
        elif len(names) > 1 and rng.random() < 0.15:  # a part of this very provision
            earlier = rng.choice(names[:-1])
            refers = f" refers {rng.choice(('', 'not '))}part {section}.{earlier}"
        if (
            refers and rng.random() < 0.25
        ):  # one way: it can show the condition, not rule it out
            refers = refers.replace(" refers ", " includes ", 1)
        if made and rng.random() < 0.2:  # a link that decides nothing
            refers += f" cites {rng.choice(made)[0]}"
        return f'{rng.choice(kinds)} {name} := "words"{refers};\n'

    for number in range(1, count):
        section, names = str(number), []
        general = rng.random() < 0.2
        roles[:] = [f"r{n}" for n in range(rng.choice((0, 0, 1, 2)))]
        kinds = ("condition",) if general or rng.random() < 0.4 else (
            "actus_reus", "mens_rea", "circumstance", "condition",
        )  # fmt: skip
        body = "".join(condition(names, 0, kinds) for _ in range(rng.randrange(1, 4)))
        part = "".join(f'roles {{ {role} := "words"; }}\n' for role in roles)
        part += f"conditions {{\n{body}}}\n"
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
        if not general and rng.random() < 0.4:  # a fact that only grades the penalty
            part += 'factors { grade := "words"; }\n'
            part += "penalty when grade { imprisonment up to 2 years; }\n"
            part += "penalty when not grade { fine; }\n"
            if top and rng.random() < 0.5:
                part += f"penalty when grade, not {rng.choice(top)} {{ death; }}\n"
            if top and rng.random() < 0.5:
                part += f"penalty when {rng.choice(top)} {{ caning; }}\n"
            if top and rng.random() < 0.5:
                part += f"penalty when not grade or {rng.choice(top)}, grade or not {rng.choice(top)} {{ fine up to $5; }}\n"
            if rng.random() < 0.5:
                part += "penalty otherwise { imprisonment for life; }\n"
            if roles and rng.random() < 0.5:  # punished as another person's offence is
                part += (
                    f"penalty when grade {{ refers offence of {rng.choice(roles)}; }}\n"
                )
        elif not general and roles and rng.random() < 0.5:
            part += f"penalty {{ fine; refers offence of {rng.choice(roles)}; }}\n"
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
        *(f.name for f in statute.factors),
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
            chosen = [(act[section].penalties.index(p), v) for p, v in result.penalties]
            assert chosen == reference.penalties(act, section, facts, weigh), section
            base, values = reference.provision(act, section, facts)
            if result.outcome == base:  # no general exception stepped in
                for name, value in values.items():
                    assert result.values.get(name) is value, (section, name, facts)
    assert len(seen) >= 3  # the facts drawn reach more than one kind of outcome


PEOPLE = ("", "A", "B")


def _case(rng: random.Random, act: Act, keys: list[Key]) -> Case:
    """Two more people with facts of their own, and roles filled at random, loops included."""
    slots = [(s, role.name) for s, statute in act.items() for role in statute.roles]
    return Case(
        {who: _some(rng, keys, rng.choice((0.1, 0.4, 0.8))) for who in PEOPLE[1:]},
        {
            (whose, section, role): rng.choice(PEOPLE)
            for whose in PEOPLE
            for section, role in slots
            if rng.random() < 0.7
        },
    )


def _with_roles(act: Act) -> list[str]:
    """The provisions worth deciding for several people: all of a small Act, else those with roles."""
    return [s for s, statute in act.items() if len(act) < 20 or statute.roles]


def _same(first, second) -> bool:
    return (
        first.outcome == second.outcome
        and first.values == second.values
        and [q.key for q in first.questions] == [q.key for q in second.questions]
        and [(describe(p), so) for p, so in first.penalties]
        == [(describe(p), so) for p, so in second.penalties]
    )


@EVERY
def test_the_evaluator_decides_for_each_person_exactly_as_the_specification_says(
    act: Act,
) -> None:
    rng = random.Random(11)
    keys = [(s, name) for s, statute in act.items() for name in _names(statute)]
    looped = lent = 0
    for _ in range(24 if len(act) < 20 else 4):
        facts = _some(rng, keys, rng.choice((0.0, 0.1, 0.3, 0.6, 1.0)))
        case = _case(rng, act, keys)
        for who in PEOPLE:
            for section in _with_roles(act):
                evaluator = Evaluator(act, facts, case=case, who=who)
                result = evaluator.charge(section)
                assert result is not None
                looped += evaluator.shared.loops > 0
                wanted = reference.outcome(act, section, facts, frozenset(), case, who)
                assert result.outcome == wanted, (section, who, facts, case)
                chosen = [
                    (act[section].penalties.index(p), v) for p, v in result.penalties
                ]
                assert chosen == reference.penalties(
                    act, section, facts, frozenset(), case, who
                ), (section, who)
                # and the penalties it takes from the offences of the people its roles name
                took = [
                    (t.section, act[t.section].penalties.index(t.penalty), t.follows)
                    for t in result.taken
                ]
                wanted_taken = reference.taken(
                    act, section, facts, frozenset(), case, who
                )
                assert sorted(took, key=repr) == sorted(wanted_taken, key=repr), (
                    section,
                    who,
                )
                assert result.holds or not took
                lent += len(took)
                base, values = reference.provision(act, section, facts, None, case, who)
                if result.outcome == base:
                    for name, value in values.items():
                        assert result.values.get(name) is value, (section, who, name)
    LOOPED[id(act)], LENT[id(act)] = looped, lent


LOOPED: dict[int, int] = {}
LENT: dict[int, int] = {}


def test_the_roles_drawn_do_lead_back_to_what_is_being_decided() -> None:
    """Run after the test above: some case must have met a loop, or loops go untested.

    The same for a penalty taken from another person's offence.
    """
    if LOOPED:
        assert sum(LOOPED.values()) > 20
        assert sum(LENT.values()) > 20


@EVERY
def test_law_11_people_are_separate(act: Act) -> None:
    rng = random.Random(12)
    keys = [(s, name) for s, statute in act.items() for name in _names(statute)]
    for _ in range(12 if len(act) < 20 else 2):
        facts = _some(rng, keys, rng.choice((0.1, 0.4, 0.8)))
        case = _case(rng, act, keys)
        stranger = Case({**case.people, "Z": _some(rng, keys, 0.8)}, case.roles)
        names = {"": "", "A": "X", "B": "Y"}
        renamed = Case(
            {names[who]: found for who, found in case.people.items()},
            {(names[w], s, r): names[who] for (w, s, r), who in case.roles.items()},
        )
        alone = Case(case.people, {})
        for section in _with_roles(act):
            for who in PEOPLE:
                found = decide(act, section, facts, case=case, who=who)
                # a person no role leads to changes nothing
                again = decide(act, section, facts, case=stranger, who=who).result
                assert _same(found.result, again), (section, who)
                # nor does what people are called
                again = decide(act, section, facts, case=renamed, who=names[who]).result
                assert _same(found.result, again), (section, who)
                # every question is about the person decided, and is not one already answered
                mine = facts if not who else case.people[who]
                assert all(q.key not in mine for q in found.questions), (section, who)
            # with no role filled, nobody else's facts are read
            plain = decide(act, section, facts).result
            assert _same(plain, decide(act, section, facts, case=alone).result), section
            # and the interview still ends, asking only about the person decided
            stated = dict(facts)
            decision = decide(act, section, stated, follow=False, case=case)
            for _ in range(400):
                if not decision.questions:
                    break
                stated[decision.questions[0].key] = rng.random() < 0.6
                decision = decide(act, section, stated, follow=False, case=case)
            assert not decision.questions, section
            assert decision.result.outcome != "undetermined" or any(
                decision.result.open_exceptions
            ), section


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
    shown = {  # a fact stated wins, so "not so" can take back what an `includes` showed
        (s, e.name)
        for s, statute in act.items()
        for e in elements_of(
            (*statute.elements, *(m for x in statute.exceptions for m in x.trees))
        )
        if e.includes
    }
    plain = [key for key in keys if key not in raising and key not in shown]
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
def test_law_9_a_factor_grades_the_penalty_and_never_changes_the_outcome(
    act: Act,
) -> None:
    rng, keys = random.Random(9), leaves(act)
    for section, statute in act.items():
        for _ in range(12 if statute.factors else 0):
            grading = {(section, factor.name) for factor in statute.factors}
            facts = _some(rng, [k for k in keys if k not in grading], 0.8)
            base = decide(act, section, facts, follow=False).result
            for factor in statute.factors:
                assert base.values[factor.name] is None  # not stated: unknown
                for value in (True, False):
                    told = {**facts, (section, factor.name): value}
                    graded = decide(act, section, told, follow=False).result
                    assert graded.outcome == base.outcome, (section, facts)
                    chosen = [p for p, _ in graded.penalties]
                    for penalty in statute.penalties:
                        if [s.text.removeprefix("not ") for s in penalty.selectors] != [
                            factor.name
                        ]:
                            continue  # this law looks at a penalty that turns on the factor alone
                        (only,) = penalty.selectors
                        if graded.holds:
                            assert (penalty in chosen) == (value == only.so)
                        if base.holds:
                            assert (penalty, None) in base.penalties  # still possible


@EVERY
def test_law_10_a_citation_and_borrowed_words_decide_nothing(act: Act) -> None:
    written = unparse_file(tuple(act.values()))
    plain = re.sub(r" cites [^;]*", "", written)
    plain = re.sub(r'(") from [0-9][^ ;]*', r"\1", plain)
    if plain == written:
        return  # this Act cites nothing
    bare = {s.section: s for s in parse(plain)[0]}
    assert list(bare) == list(act)
    rng, keys = random.Random(10), leaves(act)
    for _ in range(12):
        facts = _some(rng, keys, 0.6)
        for section in act:
            cited = decide(act, section, facts).result
            without = decide(bare, section, facts).result
            assert (cited.outcome, cited.values) == (without.outcome, without.values)
            assert [q.key for q in cited.questions] == [
                q.key for q in without.questions
            ]
            assert [(describe(p), so) for p, so in cited.penalties] == [
                (describe(p), so) for p, so in without.penalties
            ]


SHOWN: dict[int, int] = {}


@EVERY
def test_law_12_includes_only_shows_a_condition_and_never_rules_it_out(
    act: Act,
) -> None:
    written = unparse_file(tuple(act.values()))
    plain = re.sub(r'("(?: from [0-9][^ ;]*)?) includes ', r"\1 refers ", written)
    if plain == written:
        return  # this Act has no `includes`
    two_way = {s.section: s for s in parse(plain)[0]}
    assert list(two_way) == list(act)
    one_way = [
        (section, e.name)
        for section, statute in act.items()
        for e in elements_of(
            (*statute.elements, *(m for x in statute.exceptions for m in x.trees))
        )
        if e.includes
    ]
    assert one_way
    rng, keys = random.Random(12), leaves(act)
    shown = 0
    for _ in range(40 if len(act) < 20 else 12):
        facts = _some(rng, keys, rng.choice((0.3, 0.6, 0.9)))
        settled = True
        for section, name in one_way:  # never not so, unless a fact says so
            # the reference evaluator values every part, where the evaluator stops early
            value = reference.provision(act, section, facts)[1].get(name)
            met = decide(act, section, facts).result.values.get(name)
            assert met is None or met is value
            assert value is not False or facts.get((section, name)) is False
            settled &= value is True or (section, name) in facts
        if not settled:
            continue  # some reference is not so: there the two words differ
        shown += 1
        for section in act:  # each one stated or shown: `includes` is then `refers`
            with_it = decide(act, section, facts).result
            as_refers = decide(two_way, section, facts).result
            assert (with_it.outcome, with_it.values) == (
                as_refers.outcome,
                as_refers.values,
            )
            assert [q.key for q in with_it.questions] == [
                q.key for q in as_refers.questions
            ]
    SHOWN[id(act)] = shown


def test_some_condition_was_shown_by_what_it_includes() -> None:
    """Run after the test above: an `includes` that never shows anything tests nothing."""
    if SHOWN:
        assert sum(SHOWN.values()) > 20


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
                if quote.section:
                    assert (
                        quote.anchors == ()
                    )  # another section's words report no bytes
                    continue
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
