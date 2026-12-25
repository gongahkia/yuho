"""Check a `.yh` provision against the words of the section it encodes."""

import re
from dataclasses import dataclass, field
from typing import Literal

from ..generic_evidence import _FUNCTION
from ..source import Anchor, Source
from .tree import (
    Effect,
    Element,
    Exception_,
    Group,
    Member,
    Penalty,
    Punishment,
    PunishmentGroup,
    Span,
    Statute,
    Text,
    elements_of,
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

    @property
    def ok(self) -> bool:
        return not any(f.severity == "error" for f in self.findings)


def _fold(text: str) -> str:
    return text.translate(_FOLD).casefold()


def locate(text: str, phrase: str, start: int = 0) -> tuple[tuple[int, int], ...]:
    """Character spans of `phrase` in `text`; an ellipsis in the phrase skips words."""
    spans: list[tuple[int, int]] = []
    folded, at = _fold(text), start
    for part in filter(None, _GAP.split(phrase.strip())):
        pattern = r"\s+".join(re.escape(token) for token in _fold(part).split())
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
            if amount.unit == "dollars":
                shown = f"${amount.value:,}"
                figures.append((shown, rf"\$\s?{re.escape(f'{amount.value:,}')}\b"))
            else:
                figures.append(
                    (
                        f"{amount.value} {amount.unit}",
                        rf"\b{amount.value}\s+{amount.unit[:-1]}s?\b",
                    )
                )
    return figures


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
                "error",
                "JOINED_OTHERWISE",
                f"The statute joins these with “{other}”, but {group.combinator} says {meaning}.",
                group.span,
            )
        )


def ground(statute: Statute, source: Source) -> Grounding:
    """Locate every quoted string of one provision in the section's own words."""
    grounding = Grounding(statute, source)
    text, cursor = source.text, 0

    def quote(
        node: object, role: str, name: str, value: Text, note: str | None = None
    ) -> None:
        nonlocal cursor
        spans = locate(text, value.value, cursor) or locate(text, value.value)
        if not spans:
            near = _nearest(text, value.value)
            hint = f" The statute has “{near}”." if near else ""
            grounding.findings.append(
                Finding(
                    "error",
                    "NOT_IN_STATUTE",
                    f"“{value.value}” is not the wording of section {statute.section}.{hint} "
                    "Quote the section, and put your own explanation in a /// comment above the line.",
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
    cursor = 0
    for effect in statute.effects:
        quote(effect, effect.force, effect.name, effect.text, effect.note)
    for number, illustration in enumerate(statute.illustrations, 1):
        quote(
            illustration,
            "illustration",
            illustration.label or f"illustration {number}",
            illustration.text,
        )
    for exception in statute.exceptions:
        cursor = 0
        if exception.text is not None:
            quote(
                exception, "exception", exception.label, exception.text, exception.note
            )
        members(exception.members)
    owners: list[Element | Effect | Exception_] = [
        *elements_of(statute.elements),
        *statute.effects,
        *statute.exceptions,
    ]
    owners += [
        e for exception in statute.exceptions for e in elements_of(exception.members)
    ]
    for owner in owners:
        name = owner.label if isinstance(owner, Exception_) else owner.name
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
    for penalty in statute.penalties:
        for punishment in _punishments(penalty.members):
            if punishment.text is not None:  # punishment the figures cannot express
                quote(punishment, "penalty", "penalty", punishment.text)
        if penalty.when and penalty.when not in conditions:
            grounding.findings.append(
                Finding(
                    "error",
                    "PENALTY_WHEN",
                    f"“when {penalty.when}” names no element of this statute.",
                    penalty.span,
                )
            )
        if not _PUNISHMENT.search(text):
            grounding.findings.append(
                Finding(
                    "error",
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
                        "error",
                        "PENALTY_FIGURE",
                        f"Section {statute.section} does not mention {shown}.",
                        penalty.span,
                    )
                )
    if statute.penalties and not any(
        f.code.startswith("PENALTY") for f in grounding.findings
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
    if not groundings:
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
