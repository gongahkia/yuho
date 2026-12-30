"""Compare a `.yh` provision with the words of the section it encodes, where it has them."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from ..source import Anchor, Source, ingest_source
from .tree import (
    SYMBOLS,
    Effect,
    Element,
    Exception_,
    Factor,
    Role,
    Group,
    Member,
    Penalty,
    Punishment,
    PunishmentGroup,
    Span,
    Statute,
    Text,
    elements_of,
    groups_of,
)

Severity = Literal["error", "warning", "info"]
_GAP = re.compile(r"\s*(?:…|\.\.\.)\s*")
_FOLD = str.maketrans("“”‘’–—‑", "\"\"''---")
_WORD = re.compile(r"[^\W\d_]+|\d+")
_PUNISHMENT = re.compile(
    r"\b(?:punish\w*|imprisonment|fine|caning|death|penalty)\b", re.I
)
_SENTENCE = re.compile(  # from the punishing verb to the end of its sentence
    r"\b(?:shall(?:\s+\w+){0,6}?\s+)?(?:be\s+)?(?:punish\w*|liable\s+to)\b[^\n]*?(?:\.(?=\s|$)|$)",
    re.I | re.M,
)
_MARKER = re.compile(r"\(\w{1,4}\)")  # a list marker such as (a) or (ii)
_ANNEX = re.compile(
    rb"^[ \t]*(?:Explanation|Illustrations?|Exceptions?)\b", re.M
)  # after the operative words
_CONDITION_KINDS = {"actus_reus", "mens_rea", "circumstance", "condition"}
WORDING = frozenset(  # findings about the Act's words, not about the language
    {"NOT_IN_STATUTE", "JOINED_OTHERWISE", "PENALTY_NOT_IN_SECTION", "PENALTY_FIGURE"}
)
# Closed-class words: they join, point or subordinate, and none names a condition.
_FUNCTION = frozenset(
    """
    a an the this that these those such any each every either both all some other another same
    he she it they him her them his its their who whom whose which what whoever whichever whatever there
    of in to for with on at by from under over into upon within as about against between through
    during before after above below since until till towards toward per than out off up down
    along across behind beyond among amongst throughout onto via
    and or but if unless whether while whilst although though because where wherever when
    whenever once so lest then else provided except excepting save despite notwithstanding
    is are was were be been being has have had having do does did
    only also even
    case cases event extent fact far long soon respect regard relation accordance pursuant
    subject following namely insofar
    """.split()
)
_BLANK = ingest_source("selection", b"")  # stands in where a file has no Act text


@dataclass(frozen=True, slots=True)
class Finding:
    severity: Severity
    code: str
    message: str
    span: Span | None = None


@dataclass(frozen=True, slots=True)
class Quote:
    """One quoted string of the `.yh` file and where the statute says it."""

    role: str  # actus_reus, mens_rea, condition, definition, obligation, exception ...
    name: str
    text: str
    anchors: tuple[Anchor, ...]
    note: str | None = None
    span: Span | None = None
    section: str | None = (
        None  # the other section these words are from; then no anchors
    )


@dataclass(slots=True)
class Grounding:
    statute: Statute
    source: Source
    quotes: dict[int, Quote] = field(
        default_factory=dict
    )  # keyed by id() of the tree node
    findings: list[Finding] = field(default_factory=list)
    words: int = 0
    covered: int = 0
    punishment: tuple[Anchor, ...] = ()  # the sentences that state the penalty
    taken: bytearray = field(
        default_factory=bytearray
    )  # which bytes of the text this provision quotes
    has_text: bool = True  # False where there was no Act text to compare with
    strict: bool = False  # True where wording that is not the Act's is an error

    @property
    def ok(self) -> bool:
        return not any(f.severity == "error" for f in self.findings)

    @property
    def matches(self) -> bool:
        """Every string was found in the Act's text, and the penalty agrees with it."""
        return self.has_text and not any(f.code in WORDING for f in self.findings)

    @property
    def level(self) -> Severity:
        return "error" if self.strict else "warning"


def _fold(text: str) -> str:
    return text.translate(_FOLD).casefold()


def locate(text: str, phrase: str, start: int = 0) -> tuple[tuple[int, int], ...]:
    """Character spans of `phrase` in `text`; an ellipsis in the phrase skips words."""
    spans: list[tuple[int, int]] = []
    folded, at = _fold(text), start
    for part in filter(None, _GAP.split(phrase.strip())):
        pattern = r"\s+".join(re.escape(token) for token in _fold(part).split())
        if pattern[
            :1
        ].isalnum():  # whole words only: “uses” is not found inside “causes”
            pattern = r"(?<![^\W_])" + pattern
        if pattern[-1:].isalnum():
            pattern += r"(?![^\W_])"
        found = re.compile(pattern).search(folded, at)
        if found is None:
            return ()
        spans.append(found.span())
        at = found.end()
    return tuple(spans)


def _anchors(source: Source, spans: tuple[tuple[int, int], ...]) -> tuple[Anchor, ...]:
    def offset(position: int) -> int:
        return len(source.text[:position].encode())

    return tuple(
        Anchor(source_id=source.id, start=offset(a), end=offset(b)) for a, b in spans
    )


def _nearest(text: str, phrase: str) -> str:
    """The longest run of the phrase's opening words that the statute does contain."""
    tokens = phrase.split()
    for size in range(len(tokens) - 1, 2, -1):
        if spans := locate(text, " ".join(tokens[:size])):
            return text[spans[0][0] : spans[-1][1]]
    return ""


def _punishments(members: tuple[Punishment | PunishmentGroup, ...]) -> list[Punishment]:
    found: list[Punishment] = []
    for member in members:
        found.extend(
            _punishments(member.members)
            if isinstance(member, PunishmentGroup)
            else [member]
        )
    return found


def _figures(penalty: Penalty) -> list[tuple[str, str]]:
    """Each figure a penalty states, with a pattern for how a statute writes it."""
    figures: list[tuple[str, str]] = []
    for punishment in _punishments(penalty.members):
        if punishment.kind == "death":
            figures.append(("death", r"\bdeath\b"))
        elif punishment.life:
            figures.append(
                (
                    "imprisonment for life",
                    r"\bimprisonment\s+for\s+life\b|\bfor\s+life\b",
                )
            )
        elif punishment.kind in {"imprisonment", "fine", "caning"} and not (
            punishment.low or punishment.high
        ):
            figures.append((punishment.kind, rf"\b{punishment.kind}\b"))
        for amount in {punishment.low, punishment.high} - {None}:
            assert amount is not None
            if amount.unit in SYMBOLS:
                symbol = SYMBOLS[amount.unit]
                shown = f"{symbol}{amount.value:,}"
                figures.append(
                    (
                        shown,
                        rf"{re.escape(symbol)}\s?{re.escape(f'{amount.value:,}')}\b",
                    )
                )
            else:  # a statute may write the figure as a number or as a word
                number = rf"(?:{amount.value}|{re.escape(spelled(amount.value))})"
                figures.append(
                    (
                        f"{amount.value} {amount.unit}",
                        rf"\b{number}\s+{amount.unit[:-1]}s?\b",
                    )
                )
    return figures


_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen"
).split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()


def spelled(number: int) -> str:
    """A figure as a statute may write it in words: 7 is "seven", 21 is "twenty-one"."""
    if number < 20:
        return _ONES[number]
    if number < 100:
        tens, ones = divmod(number, 10)
        return _TENS[tens - 2] + (f"-{_ONES[ones]}" if ones else "")
    return str(number)  # larger figures are written as numbers


def _joined(group: Group, grounding: Grounding) -> None:
    """Compare a group's all_of or any_of with the word the statute puts between its members."""
    spans = []
    for member in group.members:
        anchors = [
            a
            for e in elements_of((member,))
            if id(e) in grounding.quotes
            for a in grounding.quotes[id(e)].anchors
        ]
        if anchors:
            spans.append((min(a.start for a in anchors), max(a.end for a in anchors)))
        if isinstance(member, Group):
            _joined(member, grounding)
    data, written = grounding.source.text.encode(), set()
    for (_, left), (right, _) in zip(sorted(spans), sorted(spans)[1:], strict=False):
        # only a bare connective between two members shows how the statute joins them
        between = _WORD.findall(
            _MARKER.sub(" ", data[left:right].decode(errors="ignore").casefold())
        )
        if left <= right and between in (["and"], ["or"]):
            written.update(between)
    wanted, other = ("or", "and") if group.combinator == "any_of" else ("and", "or")
    if written == {other}:
        meaning = "any one is enough" if wanted == "or" else "every one is needed"
        grounding.findings.append(
            Finding(
                grounding.level,
                "JOINED_OTHERWISE",
                f"The statute joins these with “{other}”, but {group.combinator} says {meaning}.",
                group.span,
            )
        )


def _start(text: str, section: str) -> int:
    """Where a provision numbered like 26C(2) begins in its section's words: at its “(2)”."""
    at, folded = 0, _fold(text)
    for marker in re.findall(r"\([0-9A-Za-z]+\)", section):
        found = re.compile(rf"(?:^|[\n.-])[ \t]*{re.escape(marker.casefold())}").search(
            folded, at
        )
        if found is None:
            break
        at = found.end()
    return at


def ground(
    statute: Statute,
    source: Source | None = None,
    strict: bool = False,
    texts: Callable[[str], bytes | None] | None = None,
) -> Grounding:
    """Locate every string of one provision in the section's own words, where there are any.

    Wording that is not the Act's is a warning, or an error when `strict`. Without a
    source nothing is compared, and only the language's own rules are checked.
    `texts` gives another section's words, for a string written `"words" from 255`.
    """
    grounding = Grounding(
        statute, source or _BLANK, has_text=source is not None, strict=strict
    )
    text = grounding.source.text
    start = cursor = _start(text, statute.section)
    source = grounding.source
    elsewhere: dict[str, str | None] = {}

    def borrowed(node: object, role: str, name: str, value: Text, note: str | None):
        section = str(value.source)
        if section not in elsewhere:
            raw = texts(section) if texts else None
            elsewhere[section] = None if raw is None else raw.decode(errors="replace")
        other = elsewhere[section]
        if (
            other is None
        ):  # nothing to compare with: an error only where the Act's texts are at hand
            grounding.findings.append(
                Finding(
                    "error" if strict and texts else "info",
                    "NO_SOURCE",
                    f"Section {section}'s words are not at hand, so “{value.value}” is compared with none.",
                    value.span,
                )
            )
        elif not locate(other, value.value):
            near = _nearest(other, value.value)
            hint = f" It has “{near}”." if near else ""
            grounding.findings.append(
                Finding(
                    grounding.level,
                    "NOT_IN_STATUTE",
                    f"“{value.value}” is not the wording of section {section}.{hint}",
                    value.span,
                )
            )
        else:
            grounding.quotes[id(node)] = Quote(
                role, name, value.value, (), note, value.span, section
            )

    def quote(
        node: object, role: str, name: str, value: Text, note: str | None = None
    ) -> None:
        nonlocal cursor
        if not grounding.has_text:
            return
        if value.source is not None:
            return borrowed(node, role, name, value, note)
        spans = locate(text, value.value, cursor) or locate(text, value.value)
        if not spans:
            near = _nearest(text, value.value)
            hint = f" The statute has “{near}”." if near else ""
            advice = (
                "Quote the section, and put your own explanation in a /// comment above the line."
                if strict
                else "It is read as your own wording."
            )
            grounding.findings.append(
                Finding(
                    grounding.level,
                    "NOT_IN_STATUTE",
                    f"“{value.value}” is not the wording of section {statute.section}.{hint} {advice}",
                    value.span,
                )
            )
            return
        if role in _CONDITION_KINDS:
            cursor = spans[0][
                0
            ]  # the same words can recur; later elements read onwards
        grounding.quotes[id(node)] = Quote(
            role, name, value.value, _anchors(source, spans), note, value.span
        )

    def members(tree: tuple[Member, ...]) -> None:
        for element in elements_of(tree):
            quote(element, element.kind, element.name, element.text, element.note)

    seen: dict[str, Span] = {}
    for definition in statute.definitions:
        quote(
            definition, "definition", definition.term, definition.text, definition.note
        )
    members(statute.elements)
    cursor = start
    for effect in statute.effects:
        quote(effect, effect.force, effect.name, effect.text, effect.note)
    for factor in statute.factors:
        quote(factor, "factor", factor.name, factor.text, factor.note)
    for role in statute.roles:
        quote(role, "role", role.name, role.text, role.note)
    for number, illustration in enumerate(statute.illustrations, 1):
        quote(
            illustration,
            "illustration",
            illustration.label or f"illustration {number}",
            illustration.text,
        )
    for exception in statute.exceptions:
        cursor = start
        if exception.text is not None:
            quote(
                exception, "exception", exception.label, exception.text, exception.note
            )
        members(exception.trees)
    owners: list[Element | Effect | Exception_ | Factor | Role | Group] = [
        *elements_of(statute.elements),
        *statute.effects,
        *statute.factors,
        *statute.roles,
        *statute.exceptions,
    ]
    owners += [
        e for exception in statute.exceptions for e in elements_of(exception.trees)
    ]
    owners += [
        g
        for g in groups_of(
            (*statute.elements, *(m for e in statute.exceptions for m in e.trees))
        )
        if g.name
    ]  # a reference or an expectation may name a group, so its name is one of them
    for owner in owners:
        name = str(owner.label if isinstance(owner, Exception_) else owner.name)
        if name in seen:
            grounding.findings.append(
                Finding(
                    "error",
                    "DUPLICATE_NAME",
                    f"“{name}” is already used on line {seen[name].line}. Give each element its own name.",
                    owner.span,
                )
            )
        seen.setdefault(name, owner.span)
    for group in (m for m in statute.elements if isinstance(m, Group)):
        _joined(group, grounding)

    taken = grounding.taken = bytearray(len(text.encode()))
    conditions = {e.name for e in elements_of(statute.elements)}
    conditions |= {factor.name for factor in statute.factors}
    conditions |= {g.name for g in groups_of(statute.elements) if g.name}
    for penalty in statute.penalties:
        for punishment in _punishments(penalty.members):
            if punishment.text is not None:  # punishment the figures cannot express
                quote(punishment, "penalty", "penalty", punishment.text)
        if penalty.otherwise and not any(p.selectors for p in statute.penalties):
            grounding.findings.append(
                Finding(
                    "error",
                    "PENALTY_WHEN",
                    "“penalty otherwise” follows where no penalty with `when` does, and this statute has none.",
                    penalty.span,
                )
            )
        for selector in (o for s in penalty.selectors for o in s.options):
            if selector.name not in conditions:
                grounding.findings.append(
                    Finding(
                        "error",
                        "PENALTY_WHEN",
                        f"“when {selector.name}” names no element, named group or factor of this statute.",
                        penalty.span,
                    )
                )
        if not grounding.has_text:
            continue
        if not _PUNISHMENT.search(text):
            grounding.findings.append(
                Finding(
                    grounding.level,
                    "PENALTY_NOT_IN_SECTION",
                    f"Section {statute.section} states no punishment. "
                    "Put the penalty on the section that provides it.",
                    penalty.span,
                )
            )
            continue
        for shown, pattern in _figures(penalty):
            if not re.search(pattern, text, re.I):
                grounding.findings.append(
                    Finding(
                        grounding.level,
                        "PENALTY_FIGURE",
                        f"Section {statute.section} does not mention {shown}.",
                        penalty.span,
                    )
                )
    if (
        grounding.has_text
        and statute.penalties
        and not any(f.code.startswith("PENALTY") for f in grounding.findings)
    ):
        spans = tuple(clause.span() for clause in _SENTENCE.finditer(text))
        grounding.punishment = _anchors(source, spans)
        for anchor in grounding.punishment:  # the penalty block encodes these words
            taken[anchor.start : anchor.end] = b"\x01" * (anchor.end - anchor.start)

    for located in grounding.quotes.values():
        for anchor in located.anchors:
            taken[anchor.start : anchor.end] = b"\x01" * (anchor.end - anchor.start)
    return grounding


def coverage(groundings: list[Grounding]) -> Finding | None:
    """How much of the operative text the provisions of one file quote between them."""
    if not groundings or not groundings[0].has_text:
        return None
    first = groundings[0]
    data = first.source.text.encode()
    taken = bytearray(len(data))
    for grounding in groundings:
        taken = bytearray(a | b for a, b in zip(taken, grounding.taken, strict=True))
    run: list[str] = []
    missed: list[str] = []
    words = covered = 0
    annex = _ANNEX.search(data)
    for word in re.finditer(
        rb"[^\W\d_]+|\d+", data[: annex.start() if annex else len(data)]
    ):
        words += 1
        if all(taken[word.start() : word.end()]):
            covered += 1
            if any(w.casefold() not in _FUNCTION for w in run):
                missed.append(" ".join(run))
            run = []
        else:
            run.append(word.group().decode())
    if any(w.casefold() not in _FUNCTION for w in run):
        missed.append(" ".join(run))
    for grounding in groundings:
        grounding.words, grounding.covered = words, covered
    if not missed:
        return None
    shown = "; ".join(f"“{m if len(m) < 80 else m[:77] + '…'}”" for m in missed[:4])
    more = f" and {len(missed) - 4} more passages" if len(missed) > 4 else ""
    span = first.statute.span
    return Finding(
        "warning",
        "NOT_ENCODED",
        f"{words - covered} of the {words} operative words of this section are quoted nowhere: {shown}{more}.",
        Span(span.start, span.start + 7, span.line, span.col, span.line, span.col + 7),
    )
