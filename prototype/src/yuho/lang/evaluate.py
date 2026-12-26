"""Decide a provision on stated facts: outcome, liability, penalty and what is still unknown.

Truth has three values. A fact nobody stated is unknown, never false, so an outcome can be
"undetermined". An element that refers to another provision takes that provision's result.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from .tree import (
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
)

Truth = bool | None
Key = tuple[str, str]  # section, name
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
    questions: list[Question] = field(default_factory=list)
    unresolved: list[str] = field(
        default_factory=list
    )  # sections referred to but not encoded
    general: list[str] = field(
        default_factory=list
    )  # general exceptions of the Act that no stated fact has raised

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
            f"${value.value:,}"
            if value.unit == "dollars"
            else f"{value.value} {value.unit if value.value != 1 else value.unit[:-1]}"
        )

    low, high = punishment.low, punishment.high
    if low and high and low == high:
        return said(low)
    if low and high:
        return f"{said(low).split()[0] if low.unit == high.unit and low.unit != 'dollars' else said(low)} to {said(high)}"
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
    ) -> None:
        self.provisions, self.facts, self.skipped = provisions, facts, skipped
        self.weigh = (
            weigh  # general exceptions raised though no fact of them is stated yet
        )
        self.done: dict[str, Result] = {}
        self.stack: list[str] = []
        self.charged: dict[str, Result] = {}
        self.charging: str | None = (
            None  # the offence a general exception is weighed for
        )
        self.weighed: dict[tuple[str, str], Result] = {}

    def result(self, section: str) -> Result | None:
        """The provision's result, or None if it is not encoded or refers back to itself."""
        statute = self.provisions.get(section)
        charge = (
            self.charging
            if statute is not None and statute.kind == "general_exception"
            else None
        )  # a general exception can come out differently for each offence charged
        if charge is not None and (section, charge) in self.weighed:
            return self.weighed[section, charge]
        if charge is None and section in self.done:
            return self.done[section]
        if statute is None or section in self.stack:
            return None
        self.stack.append(section)
        result = self._decide(statute)
        self.stack.pop()
        if charge is not None:
            self.weighed[section, charge] = result
            self.done.setdefault(section, result)
        else:
            self.done[section] = result
        return result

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
            if not ref.negated
            and not ref.breach  # a named part needs the whole to hold too
        )

    # every helper returns (value, settled, questions): settled means nothing unknown can change it

    def _refer(
        self, refs: tuple[Ref, ...], result: Result
    ) -> tuple[Truth, bool, list[Question]] | None:
        """Any one of the provisions referred to is enough."""
        parts = [self._one(ref, result) for ref in refs]
        if not parts or None in parts:
            return None
        found = [part for part in parts if part is not None]
        if any(value is True and settled for value, settled, _ in found):
            return True, True, []
        questions: list[Question] = []
        for _, _, asked in found:
            questions += [
                q for q in asked if q.key not in {seen.key for seen in questions}
            ]
        return _or([value for value, _, _ in found]), not questions, questions

    def _one(
        self, ref: Ref, result: Result
    ) -> tuple[Truth, bool, list[Question]] | None:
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
            if ref.section not in result.unresolved:
                result.unresolved.append(ref.section)
            return None
        if ref.breach:
            value: Truth = (
                True if target.outcome == "breached"
                else None if target.outcome in {"applies", "undetermined"}
                else False
            )  # fmt: skip
            questions = (
                [] if target.outcome == "breached" else target.questions
            )  # one broken duty settles it
        else:
            value = None if target.outcome == "undetermined" else target.holds
            if ref.name is not None:
                value = _and([value, target.values.get(ref.name)])
            questions = [q for q in target.questions if q.phase != "duty"]
        return (_not(value) if ref.negated else value), not questions, questions

    def _element(self, element: Element, depth: int, phase: str, result: Result):
        statute = result.statute
        key = (statute.section, element.name)
        stated = self.facts.get(key)
        role = _ROLE.get(element.kind, element.kind.upper())
        referred = (
            self._refer(element.refers, result)
            if stated is None and element.refers
            else None
        )
        value: Truth
        settled: bool
        questions: list[Question]
        if stated is not None:
            value, settled, questions = stated, True, []
        elif referred is not None:
            value, settled, questions = referred
            if (
                value is None and len(element.refers) > 1
            ):  # ask the condition itself, not every provision behind it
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
            " or ".join(dict.fromkeys(r.section for r in element.refers))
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
        if result.holds:
            for penalty in statute.penalties:
                selected = (
                    True if penalty.when is None else result.values.get(penalty.when)
                )
                if selected is not False:
                    result.penalties.append((penalty, selected))
        return result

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
            elif contested:  # a defence was raised and cannot be decided yet
                result.outcome, result.penalties = "undetermined", []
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


def followers(provisions: Mapping[str, Statute], section: str) -> list[str]:
    """Provisions that build on this one, directly or through another: where liability continues."""
    found: list[str] = []
    frontier = [section]
    while frontier:
        current = frontier.pop(0)
        for other in provisions.values():
            trees = (*other.elements, *(m for e in other.exceptions for m in e.trees))
            builds = any(
                ref.section == current for e in elements_of(trees) for ref in e.refers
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
) -> Decision:
    """`follow` also asks what the provisions that build on this one still need.

    `weigh` names general exceptions to raise: each is then weighed, and asked about.
    """
    for number in weigh:
        if number not in provisions or provisions[number].kind != "general_exception":
            raise ValueError(
                f"Section {number} is not a general exception of this Act."
            )
    evaluator = Evaluator(provisions, facts, skipped, weigh)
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
        decide(provisions, section, facts, frozenset(), follow, weigh).questions
        if skipped
        else questions
    )
    return Decision(result, follow_on, questions, evaluator.done, unknown)


def facts_of(section: str, given, without) -> dict[Key, bool]:
    """Facts as a test writes them: a bare name belongs to the provision being tested."""
    facts: dict[Key, bool] = {}
    for value, names in ((True, given), (False, without)):
        for fact in names:
            facts[(fact.section or section, fact.name)] = value
    return facts
