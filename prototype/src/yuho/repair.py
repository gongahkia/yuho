"""Propose a reading, check it against the wording, and return refusals for repair."""

from dataclasses import dataclass
from typing import Literal, Protocol

from .ast import SCHEMA_VERSION, Anchor, Artifact, Issue, Node
from .diagnostics import CompilerError
from .extract import Selection, ground_proposal, load_proposal, prepare_selection
from .source import Source
from .validate import ValidatedArtifact, validate_artifact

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

    def _shown(self) -> tuple[Node, ...]:
        shown = self.reading or self.verified
        return shown.artifact.nodes if shown and self.tier != "stopped" else ()

    @property
    def groups(self) -> int:  # a repair that flattens the reading shows up here
        return sum(node.kind in ("all", "any") for node in self._shown())

    @property
    def longest(self) -> int:
        """Words quoted by the longest box. A reading can pass and still be one long box."""
        shown = self.reading or self.verified
        text = (
            {s.id: s.text.encode("utf-8") for s in shown.artifact.sources}
            if shown
            else {}
        )
        return max(
            (
                sum(
                    len(text[a.source_id][a.start : a.end].split())
                    for a in (
                        *n.anchors,
                        *getattr(n, "term", ()),
                        *getattr(n, "meaning", ()),
                    )
                )
                for n in self._shown()
                if n.kind in ("atom", "effect", "definition")
            ),
            default=0,
        )


class Proposer(Protocol):
    def draft(self, selection: Selection, refused: tuple[Refusal, ...]) -> bytes: ...


@dataclass(slots=True)
class ScriptedProposer:
    """Replay saved proposals in order. It makes no request."""

    proposals: list[bytes]

    def draft(self, selection: Selection, refused: tuple[Refusal, ...]) -> bytes:
        return self.proposals[len(refused)]


def _withheld(source: Source, reason: str) -> ValidatedArtifact:
    issue = Issue(
        id="unverified",
        kind="issue",
        status="unsupported",
        reason=reason,
        anchors=(
            Anchor(source_id=source.id, start=0, end=len(source.original_bytes())),
        ),
    )
    return validate_artifact(
        Artifact(
            schema_version=SCHEMA_VERSION,
            sources=(source,),
            status="unsupported",
            roots=(issue.id,),
            nodes=(issue,),
        )
    )


def check(selection: Selection, proposal: bytes) -> Attempt:
    try:
        loaded = load_proposal(proposal)
        try:
            verified = ground_proposal(selection, loaded, generic=True)
        except CompilerError as error:
            # The verified tier refused it. Keep it as a model reading only if the
            # checks that read the wording alone find nothing against it.
            reading = ground_proposal(
                selection, loaded, generic=True, unproven=True, lenient=True
            )
            why = error.diagnostics[0]
            reason = f"Not proven by the wording. {why.code}: {why.message}"
            return Attempt(
                proposal,
                "model reading",
                reason,
                _withheld(selection.source, reason),
                reading,
            )
        if verified.artifact.status == "interpreted":
            return Attempt(proposal, "verified", "Proven by the wording.", verified)
        reading = ground_proposal(selection, loaded, generic=True, unproven=True)
    except CompilerError as error:
        refusal = error.diagnostics[0]
        where = (
            f' Node "{refusal.node_id}".' if refusal.node_id else ""
        )  # name what to fix
        return Attempt(proposal, "stopped", f"{refusal.code}: {refusal.message}{where}")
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
