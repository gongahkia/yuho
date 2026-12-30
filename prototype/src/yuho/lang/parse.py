"""Read a `.yh` file into its syntax tree, with errors a law student can act on."""

import re
from dataclasses import dataclass, replace
from difflib import get_close_matches

from .tree import (
    ANY_OFFENCE,
    PUNISHMENTS,
    Bind,
    Role,
    Cite,
    COMBINATORS,
    CURRENCIES,
    ELEMENT_KINDS,
    FORCES,
    KINDS,
    OUTCOMES,
    PENALTY_COMBINATORS,
    Amount,
    Definition,
    Effect,
    Element,
    Exception_,
    Expect,
    Fact,
    Factor,
    Group,
    Illustration,
    Member,
    Penalty,
    Punishment,
    PunishmentGroup,
    Ref,
    Selector,
    Span,
    Statute,
    Test,
    Text,
)

MEMBERS = (
    "definitions",
    "elements",
    "conditions",
    "effects",
    "factors",
    "roles",
    "penalty",
    "illustration",
    "exception",
    "test",
)
RESERVED = frozenset(  # words a name may not be; punishment words stay free for names
    (
        *MEMBERS,
        *ELEMENT_KINDS,
        *FORCES,
        *PENALTY_COMBINATORS,
        *KINDS,
        "refers",
        "not",
    )
    + ("breach", "when", "given", "without", "assume", "expect", "optional", "or")
    + ("scenario", "otherwise", "and", "from", "cites", "as", "of", "includes")
)
_DURATIONS = {"year": "years", "month": "months", "week": "weeks", "day": "days"}
_TOKEN = re.compile(
    r"""(?P<space>[\s\ufeff]+)
      | (?P<doc>///[^\n]*)
      | (?P<comment>//[^\n]*|/\*.*?\*/)
      | (?P<string>"(?:[^"\\\n]|\\[^\n])*")
      | (?P<open_string>"[^\n]*)
      | (?P<money>[$£€₹¥]\d[\d,]*(?:\.\d+)?)
      | (?P<section>\d+[A-Z]*(?:\([0-9A-Za-z]+\))*)
      | (?P<word>[A-Za-z_][A-Za-z0-9_]*)
      | (?P<punct>:=|[{};,.:])
      | (?P<bad>.)""",
    re.S | re.X,
)


@dataclass(frozen=True, slots=True)
class Token:
    kind: str
    value: str
    span: Span
    first: bool  # the first token on its line


@dataclass(frozen=True, slots=True)
class SyntaxProblem:
    message: str
    span: Span
    # "breaks": what comes after it in the provision cannot be read aright;
    # "follows": the parser lost its place, which an earlier mistake usually explains
    cause: str = ""


class _Stop(Exception):
    def __init__(self, message: str, span: Span, cause: str = "") -> None:
        self.problem = SyntaxProblem(message, span, cause)


def tokens(text: str) -> tuple[list[Token], list[SyntaxProblem]]:
    found: list[Token] = []
    problems: list[SyntaxProblem] = []
    line, line_start, last_line = 1, 0, 0
    for match in _TOKEN.finditer(text):
        kind, value = match.lastgroup or "bad", match.group()
        start, end = match.span()
        end_line = line + value.count("\n")
        end_start = start + value.rfind("\n") + 1 if "\n" in value else line_start
        span = Span(
            start, end, line, start - line_start + 1, end_line, end - end_start + 1
        )
        if kind == "open_string":
            problems.append(
                SyntaxProblem(
                    'This quotation is never closed. Add a " at its end.',
                    span,
                    "breaks",
                )
            )
        elif kind == "bad":
            problems.append(
                SyntaxProblem(f"“{value}” does not belong in a .yh file.", span)
            )
        elif kind not in {"space", "comment"}:
            if kind == "string" and (wrong := re.search(r'\\[^"\\]', value)):
                problems.append(
                    SyntaxProblem(
                        f"“{wrong.group()}” means nothing in a quotation. A backslash goes "
                        'only before a " or another backslash: write \\" for a quotation '
                        "mark inside the words.",
                        span,
                    )
                )
            if kind == "money" and not re.fullmatch(r"\d{1,3}(,\d{3})+|\d+", value[1:]):
                problems.append(
                    SyntaxProblem(
                        f"“{value}” is not a whole amount. Write it as {value[0]}5000 or "
                        f"{value[0]}5,000, with no cents.",
                        span,
                    )
                )
            before = found[-1] if found else None
            if (
                kind == "word"
                and before is not None
                and before.kind in {"section", "money"}
                and before.span.end == start
            ):  # 3years, 300a
                problems.append(
                    SyntaxProblem(
                        f"“{before.value}{value}” runs a number into a word. Put a space "
                        f"between {before.value} and {value}; a section's letter is a "
                        "capital, as in 304A.",
                        span,
                    )
                )
            found.append(Token(kind, value, span, line != last_line))
            last_line = end_line
        line, line_start = end_line, end_start
    closing = Span(
        len(text),
        len(text),
        line,
        len(text) - line_start + 1,
        line,
        len(text) - line_start + 1,
    )
    found.append(Token("end", "", closing, True))
    return found, problems


def _unquote(raw: str) -> str:
    return re.sub(r"\\(.)", r"\1", raw[1:-1])


def _suggest(word: str, choices: tuple[str, ...]) -> str:
    near = get_close_matches(word, choices, n=1, cutoff=0.6)
    return f" Did you mean “{near[0]}”?" if near else ""


def _join(first: Span, last: Span) -> Span:
    return Span(
        first.start, last.end, first.line, first.col, last.end_line, last.end_col
    )


class _Parser:
    def __init__(self, text: str) -> None:
        self.tokens, self.problems = tokens(text)
        self.at = 0
        self.notes: list[Token] = []
        self.heads: list[int] = []  # where each provision that could be opened begins

    # --- reading tokens

    @property
    def now(self) -> Token:
        while self.tokens[self.at].kind == "doc":  # a /// line explains what follows it
            self.notes.append(self.tokens[self.at])
            self.at += 1
        return self.tokens[self.at]

    def note(self) -> str | None:
        _ = self.now
        said = " ".join(token.value[3:].strip() for token in self.notes)
        self.notes = []
        return said or None

    def stray(self) -> None:
        """A note with nothing after it to explain is said so, never quietly lost."""
        for token in self.notes:
            self.problems.append(
                SyntaxProblem(
                    "A /// note explains what follows it, and nothing after this one "
                    "carries a note. Put it above a provision, definition, role, factor, "
                    "element, group, effect, penalty, punishment, exception, illustration "
                    "or test, or write it as a // comment.",
                    token.span,
                )
            )
        self.notes = []

    def take(self) -> Token:
        token = self.now
        self.at += token.kind != "end"
        return token

    def names_someone(self) -> bool:
        """Whether a person is named here: a name followed by `:` or `as`."""
        token = self.now
        after = self.tokens[min(self.at + 1, len(self.tokens) - 1)]
        return (
            token.kind == "word"
            and token.value not in RESERVED
            and (after.value == ":" or (after.kind == "word" and after.value == "as"))
        )

    def is_word(self, *values: str) -> bool:
        return self.now.kind == "word" and self.now.value in values

    def accept(self, value: str) -> bool:
        if self.now.value == value and self.now.kind in {"word", "punct"}:
            self.at += 1
            return True
        return False

    def expect(self, value: str, why: str) -> Token:
        if self.now.value == value and self.now.kind in {"word", "punct"}:
            return self.take()
        raise _Stop(
            f"Expected “{value}” {why}, but found {self.found()}.", self.now.span
        )

    def found(self) -> str:
        return (
            "the end of the file" if self.now.kind == "end" else f"“{self.now.value}”"
        )

    def name(self, what: str) -> Token:
        token = self.now
        if token.kind != "word":
            raise _Stop(
                f"Expected {what}: a name in lowercase_with_underscores, but found {self.found()}.",
                token.span,
            )
        if token.value in RESERVED:
            raise _Stop(
                f"“{token.value}” is a word of the language, so it cannot be {what}.",
                token.span,
            )
        return self.take()

    def quotation(self, what: str, sourced: bool = False) -> Text:
        token = self.now
        if token.kind != "string":
            raise _Stop(
                f'Expected {what} in "quotation marks", but found {self.found()}.',
                token.span,
            )
        self.at += 1
        if sourced and self.accept("from"):  # the words are another section's
            section = self.section("the section these words are from")
            span = _join(token.span, section.span)
            return Text(_unquote(token.value), span, section.value)
        return Text(_unquote(token.value), token.span)

    def cites(self) -> tuple[Cite, ...]:
        found: list[Cite] = []
        while self.accept("," if found else "cites"):
            section = self.section("the section this cites")
            last, name = section.span, None
            if self.accept("."):
                token = self.name("a part of that section")
                name, last = token.value, token.span
            found.append(Cite(section.value, name, _join(section.span, last)))
        return tuple(found)

    def section(self, what: str) -> Token:
        if self.now.kind != "section":
            raise _Stop(
                f"Expected {what}, such as 300 or 304A, but found {self.found()}.",
                self.now.span,
            )
        return self.take()

    def closing(self, opened: Token) -> Token:
        if self.now.value == "}":
            self.stray()
            return self.take()
        raise _Stop(
            f"The {{ on line {opened.span.line} is never closed: expected “}}” but found {self.found()}.",
            self.now.span,
            "follows",
        )

    # --- the grammar

    def file(self) -> tuple[Statute, ...]:
        statutes: list[Statute] = []
        while self.now.kind != "end":
            try:
                if not self.is_word(*KINDS):
                    raise _Stop(
                        f"A file is a list of statutes: expected “statute” but found {self.found()}."
                        + _suggest(self.now.value, KINDS),
                        self.now.span,
                        "follows",
                    )
                statutes.append(self.statute())
            except _Stop as stop:
                self.problems.append(stop.problem)
                self.recover(KINDS)
        self.stray()
        return tuple(statutes)

    def recover(self, words: tuple[str, ...], close: int = 0) -> None:
        """Skip to the next line that starts something we can read again."""
        self.at += self.tokens[self.at].kind != "end"
        while True:
            token = self.tokens[self.at]
            ends = token.value == "}" and token.span.col <= close  # the statute's own }
            if token.kind == "end" or (token.first and (token.value in words or ends)):
                break
            self.at += 1
        self.notes = []

    def statute(self) -> Statute:
        note, first = self.note(), self.take()
        section = self.section(f"a section number after “{first.value}”")
        title = self.quotation("the section's marginal note")
        opened = self.expect("{", "to open the statute")
        self.heads.append(first.span.start)
        parts: dict[str, list] = {key: [] for key in MEMBERS}
        while (
            self.now.value != "}"
            and self.now.kind != "end"
            and not self.is_word(*KINDS)
        ):
            try:
                self.member(parts)
            except _Stop as stop:
                self.problems.append(stop.problem)
                self.recover((*MEMBERS, *KINDS), first.span.col)
        last = self.closing(opened)
        return Statute(
            section.value,
            title.value,
            tuple(parts["definitions"]),
            tuple(parts["elements"]),
            tuple(parts["effects"]),
            tuple(parts["penalty"]),
            tuple(parts["illustration"]),
            tuple(parts["exception"]),
            tuple(parts["test"]),
            note,
            _join(first.span, last.span),
            first.value,
            tuple(parts["factors"]),
            tuple(parts["roles"]),
        )

    def member(self, parts: dict[str, list]) -> None:
        word = self.now
        if word.kind != "word" or word.value not in MEMBERS:
            raise _Stop(
                f"A statute contains {', '.join(MEMBERS[:-1])} or {MEMBERS[-1]}, but found {self.found()}."
                + _suggest(word.value, MEMBERS),
                word.span,
                "follows",
            )
        if word.value == "definitions":
            parts["definitions"] += self.block(self.definition)
        elif word.value in {"elements", "conditions"}:
            parts["elements"] += self.block(self.item)
        elif word.value == "effects":
            parts["effects"] += self.block(self.effect)
        elif word.value == "factors":
            parts["factors"] += self.block(self.factor)
        elif word.value == "roles":
            parts["roles"] += self.block(self.role)
        elif word.value == "penalty":
            parts["penalty"].append(self.penalty())
        elif word.value == "illustration":
            parts["illustration"].append(self.illustration())
        elif word.value == "exception":
            parts["exception"].append(self.exception())
        else:
            parts["test"].append(self.test())

    def block(self, entry) -> list:
        self.take()
        opened, entries = self.expect("{", "to open this block"), []
        while self.now.value != "}":
            if self.now.kind == "end" or (
                self.now.first and self.now.value in (*MEMBERS, *KINDS)
            ):
                break
            try:
                entries.append(entry())
            except _Stop as stop:  # keep the block's other lines
                self.problems.append(stop.problem)
                self.at += self.now.kind != "end"
                while self.now.kind != "end" and not self.now.first:
                    self.at += 1
                self.notes = []
        self.closing(opened)
        return entries

    def definition(self) -> Definition:
        note, term = self.note(), self.name("the term being defined")
        self.expect(":=", "after the term")
        text = self.quotation("the section's words for this term", True)
        self.accept(";")
        return Definition(term.value, text, note, _join(term.span, text.span))

    def factor(self) -> Factor:
        note, name = self.note(), self.name("a name for this fact")
        self.expect(":=", "after the name")
        text = self.quotation("the section's words for this fact", True)
        cites = self.cites()
        self.accept(";")
        ending = cites[-1].span if cites else text.span
        return Factor(name.value, text, note, _join(name.span, ending), cites)

    def role(self) -> Role:
        note, name = self.note(), self.name("a name for this role")
        self.expect(":=", "after the name")
        text = self.quotation("the section's words for who or what this is", True)
        self.accept(";")
        return Role(name.value, text, note, _join(name.span, text.span))

    def item(self) -> Member:
        note, word = self.note(), self.now
        if word.kind == "word" and word.value in COMBINATORS:
            self.take()
            named = (
                self.now.kind == "word" and not self.now.first
            )  # a name sits on the same line
            name = self.name("a name for this group").value if named else None
            opened, members = self.expect("{", f"after {word.value}"), []
            while self.now.value != "}" and self.now.kind != "end":
                members.append(self.item())
            last = self.closing(opened)
            return Group(
                word.value, tuple(members), note, _join(word.span, last.span), name
            )
        if word.kind != "word" or word.value not in ELEMENT_KINDS:
            choices = (*ELEMENT_KINDS, *COMBINATORS)
            raise _Stop(
                f"Expected an element ({', '.join(ELEMENT_KINDS)}) or a group (all_of, any_of), "
                f"but found {self.found()}." + _suggest(word.value, choices),
                word.span,
            )
        self.take()
        called = self.name("the element's name")
        self.expect(":=", "after the element's name")
        text = self.quotation("the section's words for this element", True)
        refers: list[Ref] = []
        joined = "or"
        includes = self.is_word(
            "includes"
        )  # one way: it can show the element, not rule it out
        if self.is_word("refers", "includes"):
            refers.append(self.refers())
            if self.is_word("or", "and"):
                joined = self.now.value
            while self.is_word(joined):
                refers.append(self.refers())
            if self.is_word("or", "and"):
                raise _Stop(
                    "Join the sections an element refers to with “or” or with “and”, not both. "
                    "Put the others on an element of their own.",
                    self.now.span,
                )
        cites = self.cites()
        self.accept(";")
        ending = cites[-1].span if cites else refers[-1].span if refers else text.span
        return Element(
            word.value,
            called.value,
            text,
            tuple(refers),
            note,
            _join(word.span, ending),
            joined,
            cites,
            includes,
        )

    def refers(self) -> Ref:
        first = self.take()  # "refers", or the "or" or "and" before another
        negated = self.accept("not")
        breach = self.accept("breach")
        part = not breach and self.accept("part")
        if not breach and not part and self.is_word(ANY_OFFENCE):
            self.take()  # any offence of the Act, made out by whoever fills a role
            self.expect("of", "after “offence”, then the role of the person meant")
            role = self.name("a role of this provision")
            span = _join(first.span, role.span)
            return Ref(ANY_OFFENCE, None, negated, False, span, False, role.value)
        section = self.section("the section this refers to")
        last, name, of = section.span, None, None
        if part:
            self.expect(".", "after the section, then the name of its part")
        if part or self.accept("."):
            token = self.name("an element of that section")
            name, last = token.value, token.span
        if self.accept("of"):  # decided for whoever fills this role
            role = self.name("a role of this provision")
            of, last = role.value, role.span
        span = _join(first.span, last)
        return Ref(section.value, name, negated, breach, span, part, of)

    def effect(self) -> Effect:
        note, force = self.note(), self.now
        if force.kind != "word" or force.value not in FORCES:
            raise _Stop(
                f"An effect is one of {', '.join(FORCES)}, but found {self.found()}."
                + _suggest(force.value, FORCES),
                force.span,
            )
        self.take()
        name = self.name("the effect's name")
        self.expect(":=", "after the effect's name")
        text = self.quotation("the section's words for this effect", True)
        self.accept(";")
        return Effect(force.value, name.value, text, note, _join(force.span, text.span))

    def penalty(self) -> Penalty:
        note, first = self.note(), self.take()
        combinator = (
            self.take().value if self.is_word(*PENALTY_COMBINATORS) else "all_of"
        )

        def alternative() -> Selector:
            so = not self.accept("not")
            name = self.name("the element or factor this penalty depends on")
            return Selector(name.value, so)

        selectors: list[Selector] = []
        otherwise = bool(self.accept("otherwise"))
        while not otherwise and self.accept("," if selectors else "when"):
            head, either = alternative(), []
            while self.accept("or"):
                either.append(alternative())
            selectors.append(Selector(head.name, head.so, tuple(either)))
        opened = self.expect("{", "to open the penalty")
        members = self.punishments()
        last = self.closing(opened)
        return Penalty(
            combinator,
            tuple(selectors),
            tuple(members),
            note,
            _join(first.span, last.span),
            otherwise,
        )

    def punishments(self) -> list[Punishment | PunishmentGroup]:
        members: list[Punishment | PunishmentGroup] = []
        while self.now.value != "}" and self.now.kind != "end":
            optional = self.accept("optional")
            word = self.now
            if self.is_word(*PENALTY_COMBINATORS):
                self.take()
                opened = self.expect("{", f"after {word.value}")
                inner = self.punishments()
                last = self.closing(opened)
                members.append(
                    PunishmentGroup(
                        word.value, tuple(inner), _join(word.span, last.span), optional
                    )
                )
            else:
                note = self.note()  # one above a group waits for its first punishment
                members.append(replace(self.punishment(), optional=optional, note=note))
                self.accept(";")
        return members

    def punishment(self) -> Punishment:
        word, kinds = self.now, PUNISHMENTS
        if word.kind != "word" or word.value not in kinds:
            raise _Stop(
                f"A penalty lists {', '.join(kinds)}, or a group (all_of, any_of, one_of), each optionally after “optional”, "
                f"but found {self.found()}." + _suggest(word.value, kinds),
                word.span,
            )
        self.take()
        low = high = text = section = of = None
        life = False
        if word.value == "imprisonment":
            if self.accept("for"):
                self.expect("life", "after “imprisonment for”")
                life = True
            else:
                low, high = self.amounts(
                    "duration", "such as “up to 3 years” or “for life”", required=True
                )
        elif word.value == "fine":
            low, high = self.amounts("money", "such as “up to $5,000”")
        elif word.value == "caning":
            low, high = self.amounts("strokes", "such as “at least 6 strokes”")
        elif word.value == "other":
            text = self.quotation("the section's words for this punishment")
        elif word.value == "refers" and self.is_word(ANY_OFFENCE):
            self.take()  # the punishment of the offence made out against a role's filler
            self.expect("of", "after “offence”, then the role of the person meant")
            section, of = ANY_OFFENCE, self.name("a role of this provision").value
        elif word.value == "refers":  # the punishment another section provides
            section = self.section("the section whose punishment this is").value
        return Punishment(
            word.value,
            low,
            high,
            life,
            text,
            _join(word.span, self.tokens[self.at - 1].span),
            section=section,
            of=of,
        )

    def amounts(
        self, unit: str, example: str, required: bool = False
    ) -> tuple[Amount | None, Amount | None]:
        low = high = None
        if self.accept("at"):
            self.expect("least", "after “at”")
            low = self.amount(unit, example)
            if self.accept("up"):
                self.expect("to", "after “up”")
                high = self.amount(unit, example)
        elif self.accept("up"):
            self.expect("to", "after “up”")
            high = self.amount(unit, example)
        elif self.now.kind in {"section", "money"}:
            low = self.amount(unit, example)
            if self.accept("to"):
                high = self.amount(unit, example)
            else:
                high = low
        elif required:
            raise _Stop(
                f"Expected a length of time, {example}, but found {self.found()}.",
                self.now.span,
            )
        return low, high

    def amount(self, unit: str, example: str) -> Amount:
        token = self.now
        if unit == "money":
            if token.kind != "money":
                raise _Stop(
                    f"Expected an amount, {example}, but found {self.found()}.",
                    token.span,
                )
            self.take()
            unit = CURRENCIES[token.value[0]]
            whole = token.value[1:].replace(",", "").partition(".")[0]
            return Amount(int(whole), unit)  # a malformed amount is already reported
        if token.kind != "section" or not token.value.isdigit():
            raise _Stop(
                f"Expected a number, {example}, but found {self.found()}.", token.span
            )
        self.take()
        word = self.now
        if unit == "strokes":
            if word.value not in {"stroke", "strokes"}:
                raise _Stop(
                    f"Expected “strokes” after {token.value}, but found {self.found()}.",
                    word.span,
                )
            self.take()
            return Amount(int(token.value), "strokes")
        if word.value.removesuffix("s") not in _DURATIONS:
            raise _Stop(
                f"Expected years, months, weeks or days after {token.value}, but found {self.found()}.",
                word.span,
            )
        self.take()
        return Amount(int(token.value), _DURATIONS[word.value.removesuffix("s")])

    def illustration(self) -> Illustration:
        note, first = self.note(), self.take()
        label = self.take().value if self.now.kind == "word" else None
        opened = self.expect("{", "to open the illustration")
        text = self.quotation("the illustration, as the section gives it", True)
        self.accept(";")
        given, without, assume, assume_not, binds = self.facts(assuming=True)
        expect = None
        if given or without or assume or assume_not or self.is_word("expect"):
            expect = self.expectation(
                "An illustration with facts"
            )  # facts make it runnable
        last = self.closing(opened)
        span = _join(first.span, last.span)
        return Illustration(
            label, text, span, given, without, expect, assume, assume_not, binds, note
        )

    def exception(self) -> Exception_:
        note, first = self.note(), self.take()
        label = self.name("a name for this exception")
        opened = self.expect("{", "to open the exception")
        text = None
        members: list[Member] = []
        unless: list[Member] = []
        if self.now.kind == "string":
            text = self.quotation("the exception's words", True)
            self.accept(";")
        while self.now.value != "}" and self.now.kind != "end":
            if self.is_word("unless"):
                word = self.take()
                if unless:
                    raise _Stop(
                        "An exception has one `unless` block. Put every condition of the proviso in it.",
                        word.span,
                    )
                inner = self.expect("{", "to open the proviso")
                while self.now.value != "}" and self.now.kind != "end":
                    unless.append(self.item())
                self.closing(inner)
                if not unless:
                    raise _Stop(
                        "A proviso needs at least one condition: what takes the exception away.",
                        word.span,
                    )
            elif text is not None:
                break
            else:
                members.append(self.item())
        last = self.closing(opened)
        if text is None and not members:
            raise _Stop(
                "An exception needs the section's words, or elements of its own.",
                first.span,
            )
        return Exception_(
            label.value,
            text,
            tuple(members),
            note,
            _join(first.span, last.span),
            tuple(unless),
        )

    def test(self) -> Test:
        note, first = self.note(), self.take()
        name = self.quotation("a line saying what the facts are")
        opened = self.expect("{", "to open the test")
        scenario = None
        if self.accept("scenario"):
            scenario = self.quotation("the facts of this test, told as a story")
            self.accept(";")
        given, without, _, _, binds = self.facts(assuming=False)
        expect = self.expectation("A test")
        last = self.closing(opened)
        return Test(
            name.value,
            given,
            without,
            expect,
            note,
            _join(first.span, last.span),
            scenario,
            binds,
        )

    def facts(self, assuming: bool):
        """`given a, b;` and `without c;`, and in an illustration `assume d, not e;`.

        `given A: a, b;` states them about the person named A, and `given A as principal;`
        says A fills that role. Facts are kept grouped by person, in name order.
        """
        given: list[Fact] = []
        without: list[Fact] = []
        assume: list[Fact] = []
        assume_not: list[Fact] = []
        binds: list[Bind] = []
        while self.is_word("given", "without", "assume"):
            word = self.take()
            if word.value == "assume" and not assuming:
                raise _Stop(
                    "Only an illustration can `assume`: it marks a fact the Act's example leaves "
                    "unsaid. A test states its own facts with `given` and `without`.",
                    word.span,
                )
            who = ""
            if self.names_someone():
                person = self.take()
                who = person.value
                if self.accept("as"):
                    if word.value != "given":
                        raise _Stop(
                            "Say who fills a role with `given`, such as `given A as principal;`.",
                            word.span,
                        )
                    binds += self.binds(person)
                    self.accept(";")
                    continue
                self.expect(":", "after the person these facts are about")
            while True:
                if word.value == "assume":
                    target = assume_not if self.accept("not") else assume
                else:
                    target = given if word.value == "given" else without
                target.append(replace(self.fact(), who=who))
                if not self.accept(","):
                    break
            self.accept(";")

        def grouped(facts: list[Fact]) -> tuple[Fact, ...]:
            return tuple(sorted(facts, key=lambda fact: fact.who))

        return (
            grouped(given),
            grouped(without),
            grouped(assume),
            grouped(assume_not),
            tuple(binds),
        )

    def binds(self, person: Token) -> list[Bind]:
        """After `given A as`: the roles A fills, each `[SECTION.]role [of PERSON]`."""
        found: list[Bind] = []
        while True:
            section = self.take() if self.now.kind == "section" else None
            if section is not None:
                self.expect(".", "between a section number and the name of its role")
            role = self.name("a role of the section")
            last, of = role.span, ""
            if self.accept("of"):
                whose = self.name("the person whose role this is")
                of, last = whose.value, whose.span
            found.append(
                Bind(
                    person.value,
                    section.value if section else None,
                    role.value,
                    _join(person.span, last),
                    of,
                )
            )
            if not self.accept(","):
                return found

    def expectation(self, what: str) -> Expect:
        """`expect OUTCOME`, `expect SECTION OUTCOME`, or `expect [not] [SECTION.]NAME`."""
        first = self.expect("expect", "to say what outcome the facts give")
        who = ""
        if self.names_someone():  # `expect A: 378 excepted`
            who = self.take().value
            self.expect(":", "after the person this is expected of")
        negated = self.accept("not")
        section = self.take() if self.now.kind == "section" else None
        if section is not None and self.accept("."):
            name = self.name("a part of that section")
            found = Expect(
                None,
                section.value,
                name.value,
                not negated,
                _join(first.span, name.span),
            )
        elif self.now.kind == "word" and self.now.value in OUTCOMES:
            if negated:
                raise _Stop(
                    "`expect not` takes the name of a part, not an outcome. For the opposite "
                    "outcome write it out, such as `expect not_made_out` or `expect does_not_apply`. "
                    "For a part that is itself named like an outcome, add its section: "
                    "`expect not 300.applies`.",
                    self.now.span,
                )
            outcome = self.take()
            found = Expect(
                outcome.value,
                section.value if section else None,
                None,
                True,
                _join(first.span, outcome.span),
            )
        elif section is not None:
            raise _Stop(
                f"After a section, {what.lower()} expects one of {', '.join(OUTCOMES)}, "
                f"or `.` and the name of a part, but found {self.found()}."
                + _suggest(self.now.value, OUTCOMES),
                self.now.span,
            )
        elif self.now.kind == "word" and self.now.value not in RESERVED:
            name = self.take()
            found = Expect(
                None, None, name.value, not negated, _join(first.span, name.span)
            )
        else:
            raise _Stop(
                f"{what} expects one of {', '.join(OUTCOMES)}, or the name of a part, "
                f"but found {self.found()}." + _suggest(self.now.value, OUTCOMES),
                self.now.span,
            )
        self.accept(";")
        return replace(found, who=who)

    def fact(self) -> Fact:
        if self.now.kind == "section":
            section = self.take()
            self.expect(".", "between a section number and an element's name")
            name = self.name("an element of that section")
            return Fact(section.value, name.value, _join(section.span, name.span))
        name = self.name("the name of an element or exception")
        return Fact(None, name.value, name.span)


def parse(text: str) -> tuple[tuple[Statute, ...], list[SyntaxProblem]]:
    """Every statute that could be read, and every problem met on the way."""
    parser = _Parser(text)
    statutes = parser.file()
    kept: list[SyntaxProblem] = []
    for problem in sorted(parser.problems, key=lambda problem: problem.span.start):
        # earlier mistakes of the same provision: no provision was opened in between
        earlier = [
            k
            for k in kept
            if not any(k.span.start < h <= problem.span.start for h in parser.heads)
        ]
        lost = problem.cause == "follows" and earlier
        if not lost and not any(k.cause == "breaks" for k in earlier):
            kept.append(problem)  # a mistake of its own, not the echo of another
    return statutes, kept
