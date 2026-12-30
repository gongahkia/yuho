"""The syntax tree of a `.yh` file."""

from dataclasses import dataclass

LANGUAGE = "1"  # the version of the language this compiler reads: see the specification
ELEMENT_KINDS = ("actus_reus", "mens_rea", "circumstance", "condition")
FORCES = ("obligation", "prohibition", "permission", "consequence")
COMBINATORS = ("all_of", "any_of")
KINDS = ("statute", "general_exception")
PENALTY_COMBINATORS = ("all_of", "any_of", "one_of")
PUNISHMENTS = ("imprisonment", "fine", "caning", "death", "other", "refers")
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
ANY_OFFENCE = "offence"  # `refers offence of role`: any offence of the Act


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
    source: str | None = None  # `from 255`: the words are another section's


@dataclass(frozen=True, slots=True)
class Ref:
    """Another provision whose result decides this element: `refers [not] [breach] 300[.name]`.

    Several joined by `or` mean any one of them; joined by `and`, every one.
    `refers part 300.name` asks only whether that part is so, not whether 300 applies.
    `refers 378 of principal` decides 378 for whoever fills that role, on their own facts,
    and `refers offence of principal` asks whether any offence of the Act is made out by them.
    """

    section: str  # or ANY_OFFENCE
    name: str | None
    negated: bool
    breach: bool
    span: Span
    part: bool = False
    of: str | None = None  # a role of this provision: decided for whoever fills it

    @property
    def target(self) -> str:
        """As written: `378`, `378.name`, with ` of role` where it is another's."""
        said = self.section + (f".{self.name}" if self.name else "")
        return said + (f" of {self.of}" if self.of else "")


@dataclass(frozen=True, slots=True)
class Cite:
    """A section that says what these words mean, and decides nothing: `cites 23[.name]`."""

    section: str
    name: str | None
    span: Span


@dataclass(frozen=True, slots=True)
class Element:
    kind: str
    name: str
    text: Text
    refers: tuple[Ref, ...]
    note: str | None
    span: Span
    joined: str = "or"  # how several references combine: "or" or "and"
    cites: tuple[Cite, ...] = ()
    includes: bool = (
        False  # written `includes`: the reference can show it, never rule it out
    )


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
class Factor:
    """A fact that does not decide whether the provision applies, only which penalty follows.

    "Where the building is a dwelling, fourteen years; in any other case, ten years."
    """

    name: str
    text: Text
    note: str | None
    span: Span
    cites: tuple[Cite, ...] = ()


@dataclass(frozen=True, slots=True)
class Role:
    """Someone or something else the provision speaks of: "the person abetted".

    Facts can be stated about whoever fills a role, and a reference can be decided for them.
    """

    name: str
    text: Text
    note: str | None
    span: Span


CURRENCIES = {"$": "dollars", "£": "pounds", "€": "euros", "₹": "rupees", "¥": "yen"}
SYMBOLS = {unit: symbol for symbol, unit in CURRENCIES.items()}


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
    unit: str  # years, months, weeks, days, strokes, or a currency in CURRENCIES


@dataclass(frozen=True, slots=True)
class Punishment:
    kind: str
    low: Amount | None  # "at least"
    high: Amount | None  # "up to"
    life: bool
    text: Text | None  # for `other`: the section's words
    span: Span
    optional: bool = False  # "shall also be liable to": the court may add it
    section: str | None = None  # for `refers`: the section whose punishment this is
    of: str | None = None  # for `refers offence of role`: the role whose offence it is
    note: str | None = None


@dataclass(frozen=True, slots=True)
class PunishmentGroup:
    combinator: str
    members: tuple["Punishment | PunishmentGroup", ...]
    span: Span
    optional: bool = False


@dataclass(frozen=True, slots=True)
class Selector:
    """One name after `when`: an element or a factor, so or (`not name`) not so.

    `a or not b` is one selector with alternatives: it holds where any one of them does.
    """

    name: str
    so: bool = True
    either: tuple["Selector", ...] = ()  # the alternatives after `or`

    @property
    def options(self) -> tuple["Selector", ...]:
        return (Selector(self.name, self.so), *self.either)

    @property
    def text(self) -> str:
        return " or ".join(("" if s.so else "not ") + s.name for s in self.options)


@dataclass(frozen=True, slots=True)
class Penalty:
    combinator: str
    selectors: tuple[Selector, ...]  # each must hold for this penalty to follow
    members: tuple[Punishment | PunishmentGroup, ...]
    note: str | None
    span: Span
    otherwise: bool = (
        False  # follows where no penalty with `when` does: "in any other case"
    )

    @property
    def when(self) -> str | None:
        """As written after `when`: `on_indictment, not dwelling`."""
        return ", ".join(s.text for s in self.selectors) or None

    @property
    def conditional(self) -> bool:
        return bool(self.selectors) or self.otherwise

    @property
    def condition(self) -> str:
        """The condition in words, for a penalty that has one."""
        return "in any other case" if self.otherwise else f"if {self.when}"


def selected(penalty: Penalty, penalties: tuple[Penalty, ...], values) -> bool | None:
    """Whether a penalty follows: so, not so, or unknown while a fact it turns on is unknown.

    `values` maps a name to so, not so or unknown. `otherwise` follows where no penalty of the
    provision that has a `when` does.
    """

    def one(p: Penalty) -> bool | None:
        every = []
        for selector in p.selectors:
            options = [
                None if (v := values.get(o.name)) is None else v == o.so
                for o in selector.options
            ]
            every.append(
                True if True in options else None if None in options else False
            )
        return False if False in every else None if None in every else True

    if not penalty.otherwise:
        return one(penalty)
    others = [one(p) for p in penalties if p.selectors]
    return False if True in others else None if None in others else True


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
    who: str = ""  # `expect A: 378 excepted`: decided for that person

    @property
    def whole(self) -> bool:
        """Whether it is the outcome of the provision the test sits in, for the person it is about."""
        return self.outcome is not None and self.section is None and not self.who

    @property
    def text(self) -> str:
        """As written in the source, after `expect`."""
        who = f"{self.who}: " if self.who else ""
        if self.outcome is not None:
            return who + (
                f"{self.section} {self.outcome}" if self.section else self.outcome
            )
        part = f"{self.section}.{self.name}" if self.section else str(self.name)
        return who + (part if self.value else f"not {part}")

    @property
    def words(self) -> str:
        """For a message: what is expected, in plain words."""
        who = f" for {self.who}" if self.who else ""
        if self.outcome is not None:
            said = self.outcome.replace("_", " ")
            return (
                f"section {self.section} to be {said}" if self.section else said
            ) + who
        part = f"{self.section}.{self.name}" if self.section else str(self.name)
        return f"{part} to be {'so' if self.value else 'not so'}{who}"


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
    binds: "tuple[Bind, ...]" = ()
    note: str | None = None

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
    """A name in a test, optionally of another provision: `deception` or `415.deception`.

    `given A: 378.moves_property` states it about the person named A, not the one the test is about.
    """

    section: str | None
    name: str
    span: Span
    who: str = ""


@dataclass(frozen=True, slots=True)
class Bind:
    """Who fills a role: `given A as principal;`, or `given C as principal of A;`."""

    who: str
    section: str | None  # the provision whose role it is, or None for the one tested
    role: str
    span: Span
    of: str = ""  # whose role it is: the person the test is about, unless named

    @property
    def text(self) -> str:
        """As written in the source, after `as`."""
        role = f"{self.section}.{self.role}" if self.section else self.role
        return f"{role} of {self.of}" if self.of else role


@dataclass(frozen=True, slots=True)
class Test:
    name: str
    given: tuple[Fact, ...]
    without: tuple[Fact, ...]
    expect: Expect
    note: str | None
    span: Span
    scenario: Text | None = None  # the facts as a story, for a reader to work through
    binds: tuple[Bind, ...] = ()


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
    factors: tuple[Factor, ...] = ()
    roles: tuple[Role, ...] = ()


def elements_of(members: tuple[Member, ...]) -> list[Element]:
    """Every element in a tree, in the order written."""
    found: list[Element] = []
    for member in members:
        found.extend(
            [member] if isinstance(member, Element) else elements_of(member.members)
        )
    return found


def punishments_of(
    members: tuple["Punishment | PunishmentGroup", ...],
) -> list[Punishment]:
    found: list[Punishment] = []
    for member in members:
        found.extend(
            punishments_of(member.members)
            if isinstance(member, PunishmentGroup)
            else [member]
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


def named(statute: Statute) -> dict[str, Element | Exception_ | Effect | Factor]:
    """Everything in a provision that a fact may name.

    A permission or consequence is what follows, not a fact, so it is left out.
    """
    names: dict[str, Element | Exception_ | Effect | Factor] = {}
    for factor in statute.factors:
        names[factor.name] = factor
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
