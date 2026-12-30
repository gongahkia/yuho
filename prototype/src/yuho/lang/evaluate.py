"""Decide a provision on stated facts: outcome, liability, penalty and what is still unknown.

Truth has three values. A fact nobody stated is unknown, never false, so an outcome can be
"undetermined". An element that refers to another provision takes that provision's result.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from .tree import (
    ANY_OFFENCE,
    selected,
    SYMBOLS,
    Bind,
    Fact,
    Effect,
    Element,
    Exception_,
    Member,
    Penalty,
    Punishment,
    PunishmentGroup,
    Ref,
    Statute,
    elements_of,
    groups_of,
    limbs,
    punishments_of,
)

Truth = bool | None
Key = tuple[str, str]  # section, name
Facts = Mapping[Key, bool]
Who = tuple[str, str]  # a person, and a provision being decided for them


@dataclass(frozen=True, slots=True)
class Case:
    """The other people a set of facts is about.

    The facts handed to `decide` are about one unnamed person. `people` holds what is so of
    each person named, and `roles` says who fills a role of a provision for whom:
    (whose, section, role) -> who.
    """

    people: Mapping[str, Facts] = field(default_factory=dict)
    roles: Mapping[tuple[str, str, str], str] = field(default_factory=dict)


@dataclass(slots=True)
class _Shared:
    """What the evaluators of one case have in common: one evaluator a person."""

    case: Case
    unnamed: Facts
    evaluators: dict[str, "Evaluator"] = field(default_factory=dict)
    active: list[Who] = field(
        default_factory=list
    )  # being decided now, outermost first
    loops: int = 0  # times a reference came back to something still being decided
    trail: list[set[Who]] = field(
        default_factory=list
    )  # what each of `active` has looked at


CANON = {"made_out": "applies", "not_made_out": "does_not_apply"}
HOLDS = {"applies", "breached", "complied"}
_SHOWN = {True: "yes", False: "no", None: "unknown"}
_ROLE = {
    "actus_reus": "ACTUS REUS",
    "mens_rea": "MENS REA",
    "circumstance": "CIRCUMSTANCE",
    "condition": "CONDITION",
}
_WORDING = {  # the same outcomes, said the way each kind of provision is talked about
    True: {"applies": "made out", "does_not_apply": "not made out"},
    False: {"applies": "applies", "does_not_apply": "does not apply"},
}


def is_offence(statute: Statute) -> bool:
    """A provision with conduct, a state of mind or a punishment. A general exception is not one."""
    if statute.kind == "general_exception":
        return False
    kinds = {e.kind for e in elements_of(statute.elements)}
    return bool(kinds & {"actus_reus", "mens_rea"} or statute.penalties)


@dataclass(frozen=True, slots=True)
class Step:
    """One line of an evaluation trace."""

    depth: int
    label: str
    value: Truth
    name: str | None = None
    see: str | None = None  # the provision this line's value came from


@dataclass(frozen=True, slots=True)
class Question:
    """A fact that is unknown and could still change the answer."""

    section: str
    name: str
    kind: str
    text: str
    note: str | None
    phase: str  # condition, exception, duty or follow_on

    @property
    def key(self) -> Key:
        return (self.section, self.name)


@dataclass(frozen=True, slots=True)
class Duty:
    effect: Effect
    status: str  # complied, breached or unknown


@dataclass(frozen=True, slots=True)
class Taken:
    """A penalty this person is liable to because it is the penalty of another's offence."""

    role: str  # the role of this provision whose filler committed the offence
    section: str  # the offence made out against that person
    penalty: Penalty
    follows: Truth  # so, or unknown while what selects either penalty is


@dataclass(slots=True)
class Result:
    statute: Statute
    outcome: str = "undetermined"
    steps: list[Step] = field(default_factory=list)
    values: dict[str, Truth] = field(default_factory=dict)
    raised: list[str] = field(default_factory=list)
    open_exceptions: list[str] = field(default_factory=list)
    duties: list[Duty] = field(default_factory=list)
    penalties: list[tuple[Penalty, Truth]] = field(default_factory=list)
    taken: list["Taken"] = field(
        default_factory=list
    )  # penalties of another person's offences, where a penalty `refers offence of role`
    questions: list[Question] = field(default_factory=list)
    unresolved: list[str] = field(
        default_factory=list
    )  # sections referred to but not encoded
    general: list[str] = field(
        default_factory=list
    )  # general exceptions of the Act that no stated fact has raised
    who: str = ""  # the person it was decided for; "" is the one the facts are about

    @property
    def section(self) -> str:
        return self.statute.section

    @property
    def criminal(self) -> bool:
        return is_offence(self.statute)

    @property
    def holds(self) -> bool:
        return self.outcome in HOLDS

    def wording(self) -> str:
        return _WORDING[self.criminal].get(self.outcome, self.outcome.replace("_", " "))

    def text(self) -> str:
        lines = []
        for step in self.steps:
            see = f"  (section {step.see})" if step.see else ""
            see = see.replace("section any offence", "any offence")
            lines.append(f"{'  ' * step.depth}{_SHOWN[step.value]:8}{step.label}{see}")
        return "\n".join([*lines, f"=> {self.wording()}"])


def _distinct(questions: list[Question]) -> list[Question]:
    first: dict[Key, Question] = {}
    for question in questions:
        first.setdefault(question.key, question)
    return list(first.values())


def _not(value: Truth) -> Truth:
    return None if value is None else not value


def _and(values: list[Truth]) -> Truth:
    return False if False in values else None if None in values else True


def _or(values: list[Truth]) -> Truth:
    return True if True in values else None if None in values else False


def amount(punishment: Punishment) -> str:
    def said(value) -> str:
        return (
            f"{SYMBOLS[value.unit]}{value.value:,}"
            if value.unit in SYMBOLS
            else f"{value.value} {value.unit if value.value != 1 else value.unit[:-1]}"
        )

    low, high = punishment.low, punishment.high
    if low and high and low == high:
        return said(low)
    if low and high:
        return f"{said(low).split()[0] if low.unit == high.unit and low.unit not in SYMBOLS else said(low)} to {said(high)}"
    return f"up to {said(high)}" if high else f"at least {said(low)}" if low else ""


def describe(penalty: Penalty | PunishmentGroup) -> str:
    """A penalty in plain English."""
    parts, extras = [], []
    for member in penalty.members:
        if member.optional:
            said = describe(
                PunishmentGroup(
                    "all_of", (replace(member, optional=False),), member.span
                )
            )
            extras.append(said)
        elif isinstance(member, PunishmentGroup):
            parts.append(describe(member))
        elif member.kind == "death":
            parts.append("death")
        elif member.kind == "other":
            parts.append(f"“{member.text.value}”" if member.text else "")
        elif member.kind == "refers" and member.of:
            role = member.of.replace("_", " ")
            parts.append(f"the punishment for the offence made out against the {role}")
        elif member.kind == "refers":
            parts.append(f"the punishment section {member.section} provides")
        elif member.life:
            parts.append("imprisonment for life")
        elif member.kind == "imprisonment":
            parts.append(f"imprisonment for {amount(member)}")
        elif member.kind == "fine":
            parts.append(f"a fine of {amount(member)}" if amount(member) else "a fine")
        else:
            said = amount(member)
            parts.append(f"caning with {said}" if said else "caning")
    plain = not any(
        ", " in part or " or " in part for part in parts
    )  # no part is itself a list
    if len(parts) < 2:
        said = "".join(parts)
    elif penalty.combinator == "one_of":
        said = " or ".join(parts) if plain else "either " + "; or ".join(parts)
    elif penalty.combinator == "any_of":
        more = "both" if len(parts) == 2 else "any combination of these"
        said = ", or ".join([*parts, more]) if plain else "; or ".join([*parts, more])
    else:
        said = ", and ".join(parts) if plain else "; and ".join(parts)
    if extras:  # punishments the court may add
        said += (", and possibly " if said else "possibly ") + " or ".join(extras)
    return said


class Evaluator:
    """Evaluates provisions of one Act on one set of facts."""

    def __init__(
        self,
        provisions: Mapping[str, Statute],
        facts: Mapping[Key, bool],
        skipped: frozenset[Key] = frozenset(),
        weigh: frozenset[str] = frozenset(),
        case: Case | None = None,
        who: str = "",
        shared: _Shared | None = None,
    ) -> None:
        """`facts` are those of the unnamed person; `who` is the person to decide for."""
        self.provisions, self.skipped, self.who = provisions, skipped, who
        self.shared = shared or _Shared(case or Case(), facts)
        self.shared.evaluators.setdefault(who, self)
        self.facts = facts if not who else self.shared.case.people.get(who, {})
        self.weigh = (
            weigh  # general exceptions raised though no fact of them is stated yet
        )
        self.done: dict[str, Result] = {}
        self.looked: dict[
            str, frozenset[Who]
        ] = {}  # what each of `done` was decided by
        self.stack: list[str] = []
        self.charged: dict[str, Result] = {}
        self.charging: str | None = (
            None  # the offence a general exception is weighed for
        )
        self.weighed: dict[tuple[str, str], Result] = {}
        self.parts: list[Key] = []  # parts of a provision being decided for itself

    def result(self, section: str) -> Result | None:
        """The provision's result, or None if it is not encoded or refers back to itself."""
        statute = self.provisions.get(section)
        charging = (
            self.charging
        )  # set while a general exception is weighed for a charge
        charge = (
            charging
            if statute is not None and statute.kind == "general_exception"
            else None
        )  # a general exception can come out differently for each offence charged
        shared, me = self.shared, (self.who, section)
        if charge is not None and (section, charge) in self.weighed:
            return self.weighed[section, charge]
        if statute is None:
            return None
        if me in shared.active:  # it comes back to what is still being decided
            shared.loops += 1
            return None
        if charging is None and section in self.done:
            # kept only while nothing it was decided by is being decided now: then deciding
            # it again here would go the same way
            if self.looked[section].isdisjoint(shared.active):
                if shared.trail:
                    shared.trail[-1] |= {me, *self.looked[section]}
                return self.done[section]
            return self._fresh(statute, me)[0]
        result, clean, looked = self._fresh(statute, me)
        if clean and charge is not None:
            self.weighed[section, charge] = result
        if (
            clean and charging is None
        ):  # what is decided for a charge is kept for it alone
            self.done[section], self.looked[section] = result, looked
        return result

    def _fresh(self, statute: Statute, me: Who) -> tuple[Result, bool, frozenset[Who]]:
        """Decide it now. Clean means no reference under it came back to something unfinished."""
        shared, loops = self.shared, self.shared.loops
        self.stack.append(statute.section)
        shared.active.append(me)
        shared.trail.append(set())
        result = self._decide(statute)
        looked = frozenset(shared.trail.pop())
        shared.active.pop()
        self.stack.pop()
        if shared.trail:
            shared.trail[-1] |= {me, *looked}
        result.who = self.who
        return result, shared.loops == loops, looked

    def other(self, who: str) -> "Evaluator":
        """The evaluator for another person of the same case."""
        found = self.shared.evaluators.get(who)
        if found is None:
            found = Evaluator(
                self.provisions, self.shared.unnamed, who=who, shared=self.shared
            )
        return found

    def filler(self, section: str, role: str | None) -> str | None:
        """Who fills a role of a provision for this person, if the facts say."""
        return self.shared.case.roles.get((self.who, section, str(role)))

    def _reaches(self, section: str, target: str, seen: frozenset[str]) -> bool:
        """Whether the provision is the target, or is built on it through a reference."""
        if section == target:
            return True
        statute = self.provisions.get(section)
        if statute is None or section in seen:
            return False
        return any(
            self._reaches(ref.section, target, seen | {section})
            for element in elements_of(statute.elements)
            for ref in element.refers
            if not element.includes  # it may be so without that provision
            and not ref.negated
            and not ref.breach  # a named part needs the whole to hold too
            and not ref.part  # unless it is asked for alone
            and not ref.of  # another person's offence is not this one's
        )

    # every helper returns (value, settled, questions): settled means nothing unknown can change it

    def _refer(
        self, element: Element, result: Result
    ) -> tuple[Truth, bool, list[Question]] | None:
        """Joined by `or`, any one of the provisions referred to is enough; by `and`, each is needed."""
        parts = [self._one(ref, result) for ref in element.refers]
        absent = [
            ref.section not in self.provisions and ref.section != ANY_OFFENCE
            for ref in element.refers
        ]  # not encoded: unknown, and the others still count
        if all(part is None for part in parts) or any(
            part is None and not gone for part, gone in zip(parts, absent, strict=True)
        ):
            return None
        found = [(None, False, []) if part is None else part for part in parts]
        closing = element.joined == "or"  # the value that settles it on its own
        if any(value is closing and settled for value, settled, _ in found):
            return closing, True, []
        questions: list[Question] = []
        for _, _, asked in found:
            questions += [
                q for q in asked if q.key not in {seen.key for seen in questions}
            ]
        value = (_or if closing else _and)([value for value, _, _ in found])
        return value, not questions, questions

    def _alone(
        self, ref: Ref, result: Result
    ) -> tuple[Truth, bool, list[Question]] | None:
        """`refers part N.name`: whether that part is so, whatever becomes of section N."""
        if ref.section == result.statute.section:  # a part of this very provision
            statute, key = result.statute, (ref.section, str(ref.name))
            trees = (
                *statute.elements,
                *(m for e in statute.exceptions for m in e.trees),
            )
            nodes: list[Member] = [*elements_of(trees), *groups_of(trees)]
            node = next((m for m in nodes if m.name == ref.name), None)
            if node is None or key in self.parts:
                return None
            self.parts.append(key)
            value, _, questions = self._member(node, 0, "condition", Result(statute))
            self.parts.pop()
        else:
            target = self.result(ref.section)
            if target is None or ref.name not in target.values:
                if ref.section not in (*result.unresolved, *self.provisions):
                    result.unresolved.append(ref.section)
                return None
            value = target.values[ref.name]
            questions = self._part(target, str(ref.name)) if value is None else []
        return (_not(value) if ref.negated else value), not questions, questions

    def _theirs(
        self, ref: Ref, result: Result
    ) -> tuple[Truth, bool, list[Question]] | None:
        """`refers 378 of principal`: the provision decided for whoever fills the role.

        It is decided on that person's facts and asks nothing about them: while it is
        unknown, the condition itself is what is asked.
        """
        who = self.filler(result.statute.section, ref.of)
        if who is None:
            return None  # nobody is said to fill the role
        them = self.other(who)
        if ref.section == ANY_OFFENCE:
            found = [
                them.result(section)
                for section, statute in self.provisions.items()
                if is_offence(statute)
            ]
            value = _or(
                [
                    None if f is None or f.outcome == "undetermined" else f.holds
                    for f in found
                ]
            )
            return (_not(value) if ref.negated else value), True, []
        target = them.result(ref.section)
        if target is None:
            if (
                ref.section not in self.provisions
                and ref.section not in result.unresolved
            ):
                result.unresolved.append(ref.section)
            return None
        if ref.part:
            if ref.name not in target.values:
                return None
            value = target.values[ref.name]
        elif ref.breach:
            value = broken(target, ref.name)
        else:
            value = None if target.outcome == "undetermined" else target.holds
            if ref.name is not None:
                value = _and([value, target.values.get(ref.name)])
        return (_not(value) if ref.negated else value), True, []

    def _one(
        self, ref: Ref, result: Result
    ) -> tuple[Truth, bool, list[Question]] | None:
        if ref.of:
            return self._theirs(ref, result)
        if ref.part:
            return self._alone(ref, result)
        named = self.provisions.get(ref.section)
        if (
            self.charging is not None
            and result.statute.kind == "general_exception"
            and named is not None
            and is_offence(named)
            and not ref.breach
            and ref.name is None
        ):  # "except murder" in a general exception is about the offence charged
            charged = self._reaches(self.charging, ref.section, frozenset())
            return (not charged if ref.negated else charged), True, []
        target = self.result(ref.section)
        if target is None:
            if ref.section not in (*result.unresolved, *self.provisions):
                result.unresolved.append(ref.section)
            return None
        if ref.breach:
            value: Truth = broken(target, ref.name)
            questions = (
                [] if value is not None else target.questions
            )  # one broken duty settles it
        else:
            value = None if target.outcome == "undetermined" else target.holds
            questions = [q for q in target.questions if q.phase != "duty"]
            if ref.name is not None:
                value = _and([value, target.values.get(ref.name)])
                if value is None and target.values.get(ref.name) is None:
                    asked = {q.key for q in questions}
                    questions += [
                        q for q in self._part(target, ref.name) if q.key not in asked
                    ]
        return (_not(value) if ref.negated else value), not questions, questions

    def _part(self, target: Result, name: str) -> list[Question]:
        """Questions for a named part that its own provision had no need to ask about.

        Once one member of an `any_of` is so the provision stops asking about the others,
        yet another provision may refer to one of them by name.
        """
        statute = target.statute
        trees = (*statute.elements, *(m for e in statute.exceptions for m in e.trees))
        found = [e for e in elements_of(trees) if e.name == name]
        if not found and name in (groups := limbs(statute)):
            found = elements_of(groups[name].members)
        return [
            Question(statute.section, e.name, e.kind, e.text.value, e.note, "condition")
            for e in found
            if target.values.get(e.name) is None
            and (statute.section, e.name) not in self.skipped
        ]

    def _element(self, element: Element, depth: int, phase: str, result: Result):
        statute = result.statute
        key = (statute.section, element.name)
        stated = self.facts.get(key)
        role = _ROLE.get(element.kind, element.kind.upper())
        referred = (
            self._refer(element, result) if stated is None and element.refers else None
        )
        value: Truth
        settled: bool
        questions: list[Question]
        if stated is not None:
            value, settled, questions = stated, True, []
        elif referred is not None:
            value, settled, questions = referred
            if element.includes and value is not True:
                value = None  # `includes` shows the condition when it is so, and otherwise leaves it open
            if (
                value is None
                and (
                    element.includes
                    or len(element.refers) > 1
                    or any(r.of for r in element.refers)
                )
            ):  # ask the condition itself, not every provision behind it or another's facts
                settled = key in self.skipped
                questions = (
                    []
                    if settled
                    else [
                        Question(
                            statute.section,
                            element.name,
                            element.kind,
                            element.text.value,
                            element.note,
                            phase,
                        )
                    ]
                )
        else:
            value, settled = None, key in self.skipped
            questions = (
                []
                if settled
                else [
                    Question(
                        statute.section,
                        element.name,
                        element.kind,
                        element.text.value,
                        element.note,
                        phase,
                    )
                ]
            )
        result.values[element.name] = value
        see = (
            f" {element.joined} ".join(dict.fromkeys(_seen(r) for r in element.refers))
            if referred is not None
            else None
        )
        result.steps.append(
            Step(depth, f"{role} {element.name}", value, element.name, see)
        )
        return value, settled, questions

    def _member(self, member: Member, depth: int, phase: str, result: Result):
        if isinstance(member, Element):
            return self._element(member, depth, phase, result)
        at = len(result.steps)
        value, settled, questions = self._group(
            member.combinator, member.members, depth + 1, phase, result
        )
        heading = (
            "ANY OF (one is enough)"
            if member.combinator == "any_of"
            else "ALL OF (each is needed)"
        )
        result.steps.insert(
            at, Step(depth, f"{heading} {member.name or ''}".rstrip(), value)
        )
        if member.name:
            result.values[member.name] = value
        return value, settled, questions

    def _group(self, combinator: str, members, depth: int, phase: str, result: Result):
        parts = [self._member(member, depth, phase, result) for member in members]
        closing = combinator == "any_of"  # the value that settles the group on its own
        if any(value is closing and settled for value, settled, _ in parts):
            return closing, True, []
        value = (_or if closing else _and)([value for value, _, _ in parts])
        questions = _distinct([q for _, _, found in parts for q in found])
        return value, not questions, questions

    def _decide(self, statute: Statute) -> Result:
        result = Result(statute)
        met, settled, questions = self._group(
            "all_of", statute.elements, 0, "condition", result
        )
        result.questions += questions
        contested = False  # an exception is raised, and whether its proviso defeats it is unknown
        for exception in statute.exceptions:
            value, open_questions, own = self._exception(exception, result)
            if met is not False or not settled:
                result.questions += open_questions
            if value:
                result.raised.append(exception.label)
            elif value is None and (own or self._stated(result.section, exception)):
                contested = True  # raised, and still undecided
                result.open_exceptions.append(exception.label)
            elif value is None and open_questions:
                result.open_exceptions.append(exception.label)
        result.questions = _distinct(result.questions)
        if met is False:
            result.outcome = "does_not_apply"
            if settled:
                result.questions = []
        elif result.raised:
            result.outcome, result.questions = "excepted", []  # one exception is enough
        elif met is None or contested:
            result.outcome = "undetermined"
        else:
            result.outcome = self._duties(statute, result)
        selectors = {
            o.name for p in statute.penalties for s in p.selectors for o in s.options
        }
        for (
            factor
        ) in statute.factors:  # they grade the penalty and never decide the outcome
            key = (statute.section, factor.name)
            value = result.values[factor.name] = self.facts.get(key)
            result.steps.append(Step(0, f"FACTOR {factor.name}", value, factor.name))
            if (
                value is None
                and result.holds
                and factor.name in selectors
                and key not in self.skipped
            ):
                result.questions.append(
                    Question(
                        statute.section,
                        factor.name,
                        "factor",
                        factor.text.value,
                        factor.note,
                        "factor",
                    )
                )
        if result.holds:
            for penalty in statute.penalties:
                follows = selected(penalty, statute.penalties, result.values)
                if follows is not False:
                    result.penalties.append((penalty, follows))
                    for punishment in punishments_of(penalty.members):
                        if punishment.of:
                            result.taken += self._taken(statute, punishment.of, follows)
        return result

    def _taken(self, statute: Statute, role: str, follows: Truth) -> list["Taken"]:
        """`refers offence of role` in a penalty: what that person's offences are punished with."""
        who = self.filler(statute.section, role)
        if who is None:
            return []
        them, found = self.other(who), []
        for section, other in self.provisions.items():
            theirs = them.result(section) if is_offence(other) else None
            if theirs is None or not theirs.holds:
                continue  # not made out for them, or it comes back to what is being decided
            for penalty, chosen in theirs.penalties:
                found.append(Taken(role, section, penalty, _and([follows, chosen])))
            for more in theirs.taken:  # their own punishment is someone else's again
                value = _and([follows, more.follows])
                found.append(Taken(role, more.section, more.penalty, value))
        return found

    def charge(self, section: str) -> Result | None:
        """The provision as the thing being decided: the Act's general exceptions are weighed too.

        A provision reached through `refers` is not weighed this way, or duress would excuse
        the culpable homicide inside a murder before the murder itself is looked at.
        """
        if section in self.charged:
            return self.charged[section]
        base = self.result(section)
        if base is None:
            return None
        result = base
        if base.criminal and base.outcome in {*HOLDS, "undetermined"}:
            result = replace(
                base,
                steps=list(base.steps),
                raised=list(base.raised),
                open_exceptions=list(base.open_exceptions),
                questions=list(base.questions),
            )
            contested = self._general(result)
            if result.raised:  # one exception is enough
                result.outcome, result.questions, result.penalties = "excepted", [], []
                result.taken = []
            elif contested:  # a defence was raised and cannot be decided yet
                result.outcome, result.penalties, result.taken = "undetermined", [], []
            result.questions = _distinct(result.questions)
        self.charged[section] = result
        return result

    def _general(self, result: Result) -> bool:
        """A general exception of the Act excuses any offence in it.

        One is weighed once it is raised: by name, or by stating a fact of it. Returns whether
        one that was raised is still undecided.
        """
        contested = False
        for section, other in self.provisions.items():
            if other.kind != "general_exception":
                continue
            stated = any(key[0] == section for key in (*self.facts, *self.skipped))
            if not stated and section not in self.weigh:
                result.general.append(section)
                continue
            self.charging = result.section
            found = self.result(section)
            self.charging = None
            if found is None:
                continue
            label = f"section {section}"
            value = (
                True
                if found.outcome == "applies"
                else None
                if found.outcome == "undetermined"
                else False
            )
            result.steps.append(
                Step(0, f"GENERAL EXCEPTION {label}", value, None, section)
            )
            if value:
                result.raised.append(label)
            elif value is None:
                contested = True
                result.open_exceptions.append(label)
                result.questions += [
                    Question(q.section, q.name, q.kind, q.text, q.note, "exception")
                    for q in found.questions
                ]
        return contested

    def _stated(self, section: str, exception: Exception_) -> bool:
        """Whether a fact of the exception has been stated: that is what raises it."""
        names = {exception.label, *(e.name for e in elements_of(exception.trees))}
        return any(key[0] == section and key[1] in names for key in self.facts)

    def _exception(
        self, exception: Exception_, result: Result
    ) -> tuple[Truth, list[Question], Truth]:
        """The exception's value, what is still to ask, and its value before any proviso."""
        key = (result.section, exception.label)
        stated, at = self.facts.get(key), len(result.steps)
        if exception.members:
            value, _, questions = self._group(
                "all_of", exception.members, 1, "exception", result
            )
        else:
            text = exception.text.value if exception.text else exception.label
            asked = Question(
                result.section,
                exception.label,
                "exception",
                text,
                exception.note,
                "exception",
            )
            value, questions = None, [] if key in self.skipped else [asked]
        if stated is not None:
            value, questions = stated, []
        own = value
        if exception.unless and own is not False:
            mark = len(result.steps)
            lost, _, asked_of = self._group(
                "all_of", exception.unless, 2, "exception", result
            )
            result.steps.insert(mark, Step(1, "UNLESS (the proviso)", lost))
            value = _and([own, _not(lost)])
            if value is None and own:  # only the proviso can still change it
                questions = questions + asked_of
        elif (
            exception.unless
        ):  # not reached, yet another provision may name a part of it
            aside = Result(result.statute)
            self._group("all_of", exception.unless, 2, "exception", aside)
            for name, found in aside.values.items():
                result.values.setdefault(name, found)
        result.values[exception.label] = value
        result.steps.insert(
            at, Step(0, f"EXCEPTION {exception.label}", value, exception.label)
        )
        return value, _distinct(questions), own

    def _duties(self, statute: Statute, result: Result) -> str:
        for effect in statute.effects:
            if effect.force not in {"obligation", "prohibition"}:
                continue
            done = self.facts.get((statute.section, effect.name))
            result.values[effect.name] = done
            if done is None:
                status = "unknown"
                if (statute.section, effect.name) not in self.skipped:
                    result.questions.append(
                        Question(
                            statute.section,
                            effect.name,
                            effect.force,
                            effect.text.value,
                            effect.note,
                            "duty",
                        )
                    )
            else:  # doing what is required complies; doing what is forbidden breaches
                status = (
                    "complied" if done == (effect.force == "obligation") else "breached"
                )
            result.duties.append(Duty(effect, status))
            result.steps.append(
                Step(
                    0,
                    f"{effect.force.upper()} {effect.name}: {status}",
                    done,
                    effect.name,
                )
            )
        statuses = {duty.status for duty in result.duties}
        return (
            "breached"
            if "breached" in statuses
            else "complied"
            if statuses == {"complied"}
            else "applies"
        )


def broken(target: Result, name: str | None) -> Truth:
    """`refers breach N`: a duty of it is broken. With a name, that duty and no other."""
    if name is None:
        return (
            True if target.outcome == "breached"
            else None if target.outcome in {"applies", "undetermined"}
            else False
        )  # fmt: skip
    if target.outcome not in {"applies", "breached", "complied"}:
        return None if target.outcome == "undetermined" else False  # no duty arises
    status = next((d.status for d in target.duties if d.effect.name == name), "unknown")
    return None if status == "unknown" else status == "breached"


def followers(provisions: Mapping[str, Statute], section: str) -> list[str]:
    """Provisions that build on this one, directly or through another: where liability continues."""
    found: list[str] = []
    frontier = [section]
    while frontier:
        current = frontier.pop(0)
        for other in provisions.values():
            trees = (*other.elements, *(m for e in other.exceptions for m in e.trees))
            builds = any(
                ref.section == current and not ref.of
                for e in elements_of(trees)
                for ref in e.refers
            )
            if builds and other.section != section and other.section not in found:
                found.append(other.section)
                frontier.append(other.section)
    return found


@dataclass(slots=True)
class Decision:
    """A provision's result, the provisions that follow from it, and the next thing to ask."""

    result: Result
    follow_on: list[Result]
    questions: list[Question]
    results: dict[str, Result] = field(
        default_factory=dict
    )  # every provision looked at
    unknown: list[Question] = field(
        default_factory=list
    )  # questions, and those answered "unknown"

    @property
    def next(self) -> Question | None:
        return self.questions[0] if self.questions else None


def decide(
    provisions: Mapping[str, Statute],
    section: str,
    facts: Mapping[Key, bool],
    skipped: frozenset[Key] = frozenset(),
    follow: bool = True,
    weigh: frozenset[str] = frozenset(),
    case: Case | None = None,
    who: str = "",
) -> Decision:
    """`follow` also asks what the provisions that build on this one still need.

    `weigh` names general exceptions to raise: each is then weighed, and asked about.
    `facts` are about one unnamed person. `case` holds what is so of anyone else and who
    fills which role; `who` names the person to decide for, when it is one of them.
    """
    for number in weigh:
        if number not in provisions or provisions[number].kind != "general_exception":
            raise ValueError(
                f"Section {number} is not a general exception of this Act."
            )
    evaluator = Evaluator(provisions, facts, skipped, weigh, case, who)
    result = evaluator.charge(section)
    if result is None:
        raise KeyError(section)
    follow_on: list[Result] = []
    questions = list(result.questions)
    if result.holds:
        for other in followers(provisions, section):
            found = evaluator.charge(other)
            if found is not None and found.outcome != "does_not_apply":
                follow_on.append(found)
                asked = [
                    Question(q.section, q.name, q.kind, q.text, q.note, "follow_on")
                    for q in found.questions
                ]
                questions = _distinct([*questions, *(asked if follow else [])])
    unknown = (
        decide(
            provisions, section, facts, frozenset(), follow, weigh, case, who
        ).questions
        if skipped
        else questions
    )
    return Decision(result, follow_on, questions, evaluator.done, unknown)


def reach(provisions: Mapping[str, Statute], section: str) -> set[str]:
    """The provision and every provision it is decided by, through its references."""
    found: set[str] = set()
    frontier = [section]
    while frontier:
        current = frontier.pop()
        statute = provisions.get(current)
        if current in found or statute is None:
            continue
        found.add(current)
        trees = (*statute.elements, *(m for e in statute.exceptions for m in e.trees))
        frontier += [
            ref.section for e in elements_of(trees) for ref in e.refers if not ref.of
        ]
    return found


_RANK = {"applies": 0, "excepted": 1, "undetermined": 2, "does_not_apply": 3}


def survey(
    provisions: Mapping[str, Statute], facts: Mapping[Key, bool]
) -> list[Result]:
    """Every offence the stated facts bear on: those made out first, then by how little is missing.

    An offence none of whose own words, or the words of a provision it is built on, has been
    stated is left out: nothing is known about it.
    """
    stated = {section for section, _ in facts}
    evaluator = Evaluator(provisions, facts)
    found = []
    for section, statute in provisions.items():
        if is_offence(statute) and stated & reach(provisions, section):
            result = evaluator.charge(section)
            if result is not None:
                found.append(result)
    return sorted(found, key=lambda r: (_RANK.get(r.outcome, 2), len(r.questions)))


def facts_of(section: str, given, without) -> dict[Key, bool]:
    """Facts as a test writes them: a bare name belongs to the provision being tested.

    Only those about the person the test is about; `case_of` gives the others.
    """
    facts: dict[Key, bool] = {}
    for value, names in ((True, given), (False, without)):
        for fact in names:
            if not fact.who:
                facts[(fact.section or section, fact.name)] = value
    return facts


def _seen(ref: Ref) -> str:
    """A reference in a trace: the section, and whose facts decided it."""
    where = "any offence" if ref.section == ANY_OFFENCE else ref.section
    return f"{where} for the {ref.of.replace('_', ' ')}" if ref.of else where


def case_of(
    section: str,
    given: tuple[Fact, ...],
    without: tuple[Fact, ...],
    binds: tuple[Bind, ...] = (),
) -> Case:
    """The other people of a test: what it states of each, and who fills which role."""
    people: dict[str, dict[Key, bool]] = {}
    for value, names in ((True, given), (False, without)):
        for fact in names:
            if fact.who:
                found = people.setdefault(fact.who, {})
                found[(fact.section or section, fact.name)] = value
    roles = {(b.of, b.section or section, b.role): b.who for b in binds}
    return Case(people, roles)
