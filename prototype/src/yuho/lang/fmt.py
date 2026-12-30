"""Write a syntax tree back out as `.yh`, in one canonical layout.

Reading the result gives the same tree, so nothing the language means is lost on the way.
Plain `//` comments are not part of the tree and are not written.
"""

from .tree import (
    Bind,
    Cite,
    Role,
    Text,
    SYMBOLS,
    Amount,
    Definition,
    Effect,
    Factor,
    Element,
    Exception_,
    Fact,
    Illustration,
    Member,
    Penalty,
    Punishment,
    PunishmentGroup,
    Ref,
    Statute,
    Test,
    elements_of,
)

_PAD = "    "


def _quote(text: str) -> str:
    return '"' + "".join("\\" + c if c in '\\"\n' else c for c in text) + '"'


def _note(note: str | None, depth: int) -> list[str]:
    return [f"{_PAD * depth}/// {note}"] if note else []


def _fact(fact: Fact) -> str:
    return f"{fact.section}.{fact.name}" if fact.section else fact.name


def _said(text: Text) -> str:
    return _quote(text.value) + (f" from {text.source}" if text.source else "")


def _ref(ref: Ref) -> str:
    words = ("not " if ref.negated else "") + ("breach " if ref.breach else "")
    words += "part " if ref.part else ""
    return words + ref.target


def _cites(cites: tuple[Cite, ...]) -> str:
    listed = ", ".join(c.section + (f".{c.name}" if c.name else "") for c in cites)
    return f" cites {listed}" if cites else ""


def _member(member: Member, depth: int) -> list[str]:
    pad = _PAD * depth
    if isinstance(member, Element):
        refers = (
            (" includes " if member.includes else " refers ")
            + f" {member.joined} ".join(_ref(r) for r in member.refers)
            if member.refers
            else ""
        )
        refers += _cites(member.cites)
        line = f"{pad}{member.kind} {member.name} := {_said(member.text)}{refers};"
        return [*_note(member.note, depth), line]
    name = f" {member.name}" if member.name else ""
    inner = [line for m in member.members for line in _member(m, depth + 1)]
    return [
        *_note(member.note, depth),
        f"{pad}{member.combinator}{name} {{",
        *inner,
        f"{pad}}}",
    ]


def _amount(amount: Amount) -> str:
    if amount.unit in SYMBOLS:
        return f"{SYMBOLS[amount.unit]}{amount.value:,}"
    return f"{amount.value} {amount.unit}"


def _range(low: Amount | None, high: Amount | None) -> str:
    if low and high and low == high:
        return f" {_amount(low)}"
    if low and high:
        return f" at least {_amount(low)} up to {_amount(high)}"
    return (
        f" up to {_amount(high)}"
        if high
        else f" at least {_amount(low)}"
        if low
        else ""
    )


def _punishment(member: Punishment | PunishmentGroup, depth: int) -> list[str]:
    pad = _PAD * depth + ("optional " if member.optional else "")
    if isinstance(member, PunishmentGroup):
        inner = [line for m in member.members for line in _punishment(m, depth + 1)]
        return [f"{pad}{member.combinator} {{", *inner, f"{_PAD * depth}}}"]
    if member.kind == "other":
        said = " " + _quote(member.text.value if member.text else "")
    elif member.kind == "refers":
        said = f" {member.section}" + (f" of {member.of}" if member.of else "")
    elif member.life:
        said = " for life"
    else:
        said = _range(member.low, member.high)
    return [*_note(member.note, depth), f"{pad}{member.kind}{said};"]


def _penalty(penalty: Penalty) -> list[str]:
    combinator = f" {penalty.combinator}" if penalty.combinator != "all_of" else ""
    when = (
        " otherwise"
        if penalty.otherwise
        else f" when {penalty.when}"
        if penalty.when
        else ""
    )
    inner = [line for m in penalty.members for line in _punishment(m, 2)]
    return [
        *_note(penalty.note, 1),
        f"{_PAD}penalty{combinator}{when} {{",
        *inner,
        f"{_PAD}}}",
    ]


def _people(facts: tuple[Fact, ...]) -> list[str]:
    """The people facts are about, in the order the parser keeps them: unnamed first."""
    return list(dict.fromkeys(fact.who for fact in facts))


def _facts(word: str, facts: tuple[Fact, ...]) -> list[str]:
    lines = []
    for who in _people(facts):
        about = f"{who}: " if who else ""
        listed = ", ".join(_fact(f) for f in facts if f.who == who)
        lines.append(f"{_PAD * 2}{word} {about}{listed};")
    return lines


def _binds(binds: tuple[Bind, ...]) -> list[str]:
    lines = []
    for bind in binds:
        lines.append(f"{_PAD * 2}given {bind.who} as {bind.text};")
    return lines


def _illustration(illustration: Illustration) -> list[str]:
    label = f" {illustration.label}" if illustration.label else ""
    lines = [
        *_note(illustration.note, 1),
        f"{_PAD}illustration{label} {{",
        f"{_PAD * 2}{_said(illustration.text)}",
    ]
    if illustration.expect is not None:
        lines += _binds(illustration.binds)
        lines += _facts("given", illustration.given)
        lines += _facts("without", illustration.without)
        for who in sorted(_people((*illustration.assume, *illustration.assume_not))):
            assumed = [
                *(_fact(f) for f in illustration.assume if f.who == who),
                *(f"not {_fact(f)}" for f in illustration.assume_not if f.who == who),
            ]
            about = f"{who}: " if who else ""
            lines.append(f"{_PAD * 2}assume {about}{', '.join(assumed)};")
        lines.append(f"{_PAD * 2}expect {illustration.expect.text};")
    return [*lines, f"{_PAD}}}"]


def _exception(exception: Exception_) -> list[str]:
    lines = [*_note(exception.note, 1), f"{_PAD}exception {exception.label} {{"]
    if exception.text is not None:
        lines.append(f"{_PAD * 2}{_said(exception.text)}")
    lines += [line for m in exception.members for line in _member(m, 2)]
    if exception.unless:
        inner = [line for m in exception.unless for line in _member(m, 3)]
        lines += [f"{_PAD * 2}unless {{", *inner, f"{_PAD * 2}}}"]
    return [*lines, f"{_PAD}}}"]


def _test(test: Test) -> list[str]:
    return [
        *_note(test.note, 1),
        f"{_PAD}test {_quote(test.name)} {{",
        *(
            [f"{_PAD * 2}scenario {_quote(test.scenario.value)};"]
            if test.scenario
            else []
        ),
        *_binds(test.binds),
        *_facts("given", test.given),
        *_facts("without", test.without),
        f"{_PAD * 2}expect {test.expect.text};",
        f"{_PAD}}}",
    ]


def _block(word: str, lines: list[str]) -> list[str]:
    return [f"{_PAD}{word} {{", *lines, f"{_PAD}}}"] if lines else []


def _named(entry: Definition | Effect | Factor | Role) -> list[str]:
    head = (
        entry.term
        if isinstance(entry, Definition)
        else entry.name
        if isinstance(entry, (Factor, Role))
        else f"{entry.force} {entry.name}"
    )
    cites = _cites(entry.cites) if isinstance(entry, Factor) else ""
    return [*_note(entry.note, 2), f"{_PAD * 2}{head} := {_said(entry.text)}{cites};"]


def unparse(statute: Statute) -> str:
    """One provision as `.yh` text."""
    criminal = {e.kind for e in elements_of(statute.elements)} - {"condition"}
    parts = [
        _block(
            "definitions", [line for d in statute.definitions for line in _named(d)]
        ),
        _block("roles", [line for r in statute.roles for line in _named(r)]),
        _block(
            "elements" if criminal else "conditions",
            [line for m in statute.elements for line in _member(m, 2)],
        ),
        _block("effects", [line for e in statute.effects for line in _named(e)]),
        _block("factors", [line for f in statute.factors for line in _named(f)]),
        *(_penalty(p) for p in statute.penalties),
        *(_illustration(i) for i in statute.illustrations),
        *(_exception(e) for e in statute.exceptions),
        *(_test(t) for t in statute.tests),
    ]
    body = "\n\n".join("\n".join(part) for part in parts if part)
    head = "\n".join(
        [
            *_note(statute.note, 0),
            f"{statute.kind} {statute.section} {_quote(statute.title)} {{",
        ]
    )
    return f"{head}\n{body}\n}}\n" if body else f"{head}\n}}\n"


def unparse_file(statutes: tuple[Statute, ...]) -> str:
    return "\n".join(unparse(statute) for statute in statutes)
