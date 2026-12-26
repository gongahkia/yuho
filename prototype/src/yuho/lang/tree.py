"""The syntax tree of a `.yh` file."""

from dataclasses import dataclass

ELEMENT_KINDS = ("actus_reus", "mens_rea", "circumstance", "condition")
FORCES = ("obligation", "prohibition", "permission", "consequence")
COMBINATORS = ("all_of", "any_of")
KINDS = ("statute", "general_exception")
PENALTY_COMBINATORS = ("all_of", "any_of", "one_of")
PUNISHMENTS = ("imprisonment", "fine", "caning", "death", "other")
# what a test may expect; the first two pairs are the same outcome in two vocabularies
OUTCOMES = (
    "made_out",
    "not_made_out",
    "applies",
    "does_not_apply",
    "excepted",
    "undetermined",
    "breached",
    "complied",
)


@dataclass(frozen=True, slots=True)
class Span:
    """Where something sits in the file: character offsets, and 1-based line and column."""

    start: int
    end: int
    line: int
    col: int
    end_line: int
    end_col: int


@dataclass(frozen=True, slots=True)
class Text:
    """A quoted string: words that must be found in the statute."""

    value: str
    span: Span


@dataclass(frozen=True, slots=True)
class Ref:
    """Another provision whose result decides this element: `refers [not] [breach] 300[.name]`.

    Several joined by `or` mean any one of them.
    """

    section: str
    name: str | None
    negated: bool
    breach: bool
    span: Span


@dataclass(frozen=True, slots=True)
class Element:
    kind: str
    name: str
    text: Text
    refers: tuple[Ref, ...]
    note: str | None
    span: Span


@dataclass(frozen=True, slots=True)
class Group:
    combinator: str
    members: tuple["Element | Group", ...]
    note: str | None
    span: Span
    name: str | None = None  # a named limb, so another provision can refer to it


Member = Element | Group


@dataclass(frozen=True, slots=True)
class Definition:
    term: str
    text: Text
    note: str | None
    span: Span


@dataclass(frozen=True, slots=True)
class Effect:
    """What follows when the conditions are met: a duty, a ban, a power or a legal result."""

    force: str
    name: str
    text: Text
    note: str | None
    span: Span


@dataclass(frozen=True, slots=True)
class Amount:
    value: int
    unit: str  # years, months, weeks, days, dollars or strokes


@dataclass(frozen=True, slots=True)
class Punishment:
    kind: str
    low: Amount | None  # "at least"
    high: Amount | None  # "up to"
    life: bool
    text: Text | None  # for `other`: the section's words
    span: Span
    optional: bool = False  # "shall also be liable to": the court may add it


@dataclass(frozen=True, slots=True)
class PunishmentGroup:
    combinator: str
    members: tuple["Punishment | PunishmentGroup", ...]
    span: Span
    optional: bool = False


@dataclass(frozen=True, slots=True)
class Penalty:
    combinator: str
    when: str | None  # the element that selects this penalty
    members: tuple[Punishment | PunishmentGroup, ...]
    note: str | None
    span: Span


@dataclass(frozen=True, slots=True)
class Expect:
    """What a test or illustration expects of its facts.

    `expect made_out` is this provision's outcome, `expect 378 not_made_out` another's, and
    `expect [not] name` or `expect [not] 378.name` is whether one named part is so.
    """

    outcome: str | None  # one of OUTCOMES, or None when a part is expected
    section: str | None  # another provision, or None for this one
    name: str | None  # the part: an element, a named group or an exception
    value: bool  # for a part: so, or not so
    span: Span

    @property
    def whole(self) -> bool:
        """Whether it is the outcome of the provision the test sits in."""
        return self.outcome is not None and self.section is None

    @property
    def text(self) -> str:
        """As written in the source, after `expect`."""
        if self.outcome is not None:
            return f"{self.section} {self.outcome}" if self.section else self.outcome
        part = f"{self.section}.{self.name}" if self.section else str(self.name)
        return part if self.value else f"not {part}"

    @property
    def words(self) -> str:
        """For a message: what is expected, in plain words."""
        if self.outcome is not None:
            said = self.outcome.replace("_", " ")
            return f"section {self.section} to be {said}" if self.section else said
        part = f"{self.section}.{self.name}" if self.section else str(self.name)
        return f"{part} to be {'so' if self.value else 'not so'}"


@dataclass(frozen=True, slots=True)
class Illustration:
    """An example the section itself gives. With facts and an expectation it is run like a test.

    `given` and `without` are what the illustration says. `assume` and `assume_not` are what it
    leaves unsaid and its conclusion needs: they count as facts, and are reported apart.
    """

    label: str | None
    text: Text
    span: Span
    given: "tuple[Fact, ...]" = ()
    without: "tuple[Fact, ...]" = ()
    expect: Expect | None = None
    assume: "tuple[Fact, ...]" = ()
    assume_not: "tuple[Fact, ...]" = ()

    @property
    def stated(self) -> bool:
        """Whether it runs on the facts it states alone."""
        return self.expect is not None and not (self.assume or self.assume_not)


@dataclass(frozen=True, slots=True)
class Exception_:
    """A carve-out: either one quoted condition, or its own tree of conditions."""

    label: str
    text: Text | None
    members: tuple[Member, ...]
    note: str | None
    span: Span
    unless: tuple[
        Member, ...
    ] = ()  # a proviso: where all of these are so, the exception is lost

    @property
    def trees(self) -> tuple[Member, ...]:
        return (*self.members, *self.unless)


@dataclass(frozen=True, slots=True)
class Fact:
    """A name in a test, optionally of another provision: `deception` or `415.deception`."""

    section: str | None
    name: str
    span: Span


@dataclass(frozen=True, slots=True)
class Test:
    name: str
    given: tuple[Fact, ...]
    without: tuple[Fact, ...]
    expect: Expect
    note: str | None
    span: Span


@dataclass(frozen=True, slots=True)
class Statute:
    section: str
    title: str
    definitions: tuple[Definition, ...]
    elements: tuple[Member, ...]
    effects: tuple[Effect, ...]
    penalties: tuple[Penalty, ...]
    illustrations: tuple[Illustration, ...]
    exceptions: tuple[Exception_, ...]
    tests: tuple[Test, ...]
    note: str | None
    span: Span
    kind: str = "statute"  # or "general_exception": when it applies, no offence of the Act is made out


def elements_of(members: tuple[Member, ...]) -> list[Element]:
    """Every element in a tree, in the order written."""
    found: list[Element] = []
    for member in members:
        found.extend(
            [member] if isinstance(member, Element) else elements_of(member.members)
        )
    return found


def groups_of(members: tuple[Member, ...]) -> list[Group]:
    found: list[Group] = []
    for member in members:
        if isinstance(member, Group):
            found += [member, *groups_of(member.members)]
    return found


def limbs(statute: Statute) -> dict[str, Group]:
    """The named groups of a provision: a reference may name one, a fact may not."""
    trees = (*statute.elements, *(m for e in statute.exceptions for m in e.trees))
    return {group.name: group for group in groups_of(trees) if group.name}


def named(statute: Statute) -> dict[str, Element | Exception_ | Effect]:
    """Everything in a provision that a fact may name.

    A permission or consequence is what follows, not a fact, so it is left out.
    """
    names: dict[str, Element | Exception_ | Effect] = {}
    for element in elements_of(statute.elements):
        names[element.name] = element
    for exception in statute.exceptions:
        names[exception.label] = exception
        for element in elements_of(exception.trees):
            names[element.name] = element
    for effect in statute.effects:
        if effect.force in {
            "obligation",
            "prohibition",
        }:  # whether it was done is a fact
            names[effect.name] = effect
    return names
