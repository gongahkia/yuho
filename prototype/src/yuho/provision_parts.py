"""Source positions for a predicate and each part of its complete wording."""

from dataclasses import dataclass

from .ast import Mode
from .rule_passage import Passage


@dataclass(frozen=True, slots=True)
class Detail:
    relation: str
    wording: Passage
    cue: Passage | None = None
    question: tuple[Passage | tuple[Passage, ...], str] | None = None
    children: tuple["Detail", ...] = ()
    label: str | None = None


@dataclass(frozen=True, slots=True)
class Dependency:
    number: str
    relation: str
    wording: Passage
    target: str = ""


@dataclass(frozen=True, slots=True)
class EarlierRules:
    indices: tuple[int, ...]
    wording: Passage


@dataclass(frozen=True, slots=True)
class Proposition:
    sentence: Passage
    mode: Mode
    condition: tuple[Passage, ...]
    outcome: tuple[Passage, ...]
    predicate: Passage
    details: tuple[Detail, ...]
    number: str = ""
    reference: Dependency | None = None
    conviction: Passage | None = None
    shared_force: tuple[Passage, ...] = ()
    follows: tuple[str, Passage] | None = None
    earlier: EarlierRules | None = None
    directions: tuple[Passage, Passage] | None = None


@dataclass(frozen=True, slots=True)
class Description:
    """An independently bounded sentence with no asserted legal effect."""

    sentence: Passage
    number: str


type Provision = Proposition | Description
