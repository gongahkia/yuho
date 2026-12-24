"""Propose a reading, check it against the wording, and return refusals for repair."""

from dataclasses import dataclass
from typing import Literal, Protocol

from .diagnostics import CompilerError
from .extract import Selection, ground_proposal, load_proposal, prepare_selection
from .source import Source
from .validate import ValidatedArtifact

Tier = Literal["verified", "model reading", "stopped"]
REFUTED = "The written connectives contradict a group in this reading."


@dataclass(frozen=True, slots=True)
class Refusal:
    proposal: bytes
    reason: str


@dataclass(frozen=True, slots=True)
class Attempt:
    proposal: bytes
    tier: Tier
    reason: str
    verified: ValidatedArtifact | None = None  # the verified tier, possibly withheld
    reading: ValidatedArtifact | None = None  # kept only for a model reading

    @property
    def groups(self) -> int:  # a repair that flattens the reading shows up here
        shown = self.reading or self.verified
        nodes = shown.artifact.nodes if shown and self.tier != "stopped" else ()
        return sum(node.kind in ("all", "any") for node in nodes)


class Proposer(Protocol):
    def draft(self, selection: Selection, refused: tuple[Refusal, ...]) -> bytes: ...


@dataclass(slots=True)
class ScriptedProposer:
    """Replay saved proposals in order. It makes no request."""

    proposals: list[bytes]

    def draft(self, selection: Selection, refused: tuple[Refusal, ...]) -> bytes:
        return self.proposals[len(refused)]


def check(selection: Selection, proposal: bytes) -> Attempt:
    try:
        loaded = load_proposal(proposal)
        verified = ground_proposal(selection, loaded, generic=True)
        if verified.artifact.status == "interpreted":
            return Attempt(proposal, "verified", "Proven by the wording.", verified)
        reading = ground_proposal(selection, loaded, generic=True, unproven=True)
    except CompilerError as error:
        refusal = error.diagnostics[0]
        return Attempt(proposal, "stopped", f"{refusal.code}: {refusal.message}")
    if reading.artifact == verified.artifact:
        return Attempt(proposal, "stopped", REFUTED, verified)
    return Attempt(
        proposal,
        "model reading",
        "Grouping not proven by the wording.",
        verified,
        reading,
    )


def propose_and_verify(
    source: Source, proposer: Proposer, *, rounds: int = 3
) -> tuple[Attempt, ...]:
    """Ask for a reading until one is shown or the rounds run out.

    Only a refuted reading is sent back. An unproven grouping is kept as a model
    reading, so the loop never rewards deleting structure to pass a check.
    """
    if rounds < 1:
        raise ValueError("At least one round is required.")
    selection = prepare_selection(source)
    attempts: list[Attempt] = []
    while len(attempts) < rounds:
        refused = tuple(Refusal(a.proposal, a.reason) for a in attempts)
        attempts.append(check(selection, proposer.draft(selection, refused)))
        if attempts[-1].tier != "stopped":
            break
    return tuple(attempts)
