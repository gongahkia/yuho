import logging
from dataclasses import dataclass, field
from typing import Literal

from .extract import (
    PROPOSAL_VERSION,
    SANCTION_GROUP_PROPOSAL_VERSION,
    TEMPORAL_PROPOSAL_VERSION,
    Evidence,
    ExtractionProposal,
    ProposedKind,
    ProposedLink,
    ProposedNode,
    ProposedRole,
    Selection,
)

RULE_LOG = logging.getLogger("yuho.recognition")


@dataclass(slots=True)
class Draft:
    nodes: list[ProposedNode] = field(default_factory=list)
    links: list[ProposedLink] = field(default_factory=list)
    definition_scopes: dict[str, str | None] = field(default_factory=dict)
    segment: str = "s0"

    def node(
        self,
        kind: ProposedKind,
        text: str | Evidence,
        *,
        value: str | None = None,
        reason: str | None = None,
        excerpts: tuple[str | Evidence, ...] = (),
        term: str | Evidence | tuple[str | Evidence, ...] = "",
        meaning: tuple[str | Evidence, ...] = (),
    ) -> str:
        key = f"p{len(self.nodes) + 1}"
        if not isinstance(term, tuple):
            term = (term,) if term else ()
        self.nodes.append(
            ProposedNode(
                id=key,
                kind=kind,
                evidence=self._evidence(*(excerpts or (text,))),
                value=value,
                reason=reason,
                term=self._evidence(*term),
                meaning=self._evidence(*meaning),
            )
        )
        return key

    def link(
        self, owner: str, role: ProposedRole, to: str, *text: str | Evidence
    ) -> None:
        self.links.append(
            ProposedLink(owner=owner, role=role, to=to, evidence=self._evidence(*text))
        )

    def proposal(self, selection: Selection, *roots: str) -> ExtractionProposal:
        return ExtractionProposal(
            schema_version=(
                TEMPORAL_PROPOSAL_VERSION
                if any(node.kind == "temporal" for node in self.nodes)
                else SANCTION_GROUP_PROPOSAL_VERSION
                if any(node.kind == "sanction_group" for node in self.nodes)
                else PROPOSAL_VERSION
            ),
            source_sha256=selection.source.sha256,
            roots=roots,
            nodes=tuple(self.nodes),
            links=tuple(self.links),
        )

    def _evidence(self, *phrases: str | Evidence) -> tuple[Evidence, ...]:
        return tuple(
            phrase
            if isinstance(phrase, Evidence)
            else Evidence(segment=self.segment, excerpt=phrase)
            for phrase in phrases
        )


type Test = tuple[str, tuple[str | Evidence, ...]]


def leaf(draft: Draft, wording: str | Evidence) -> Test:
    return draft.node("atom", wording), (wording,)


def test_group(
    draft: Draft,
    kind: Literal["all", "any"],
    tests: list[Test],
    *,
    excerpts: tuple[str | Evidence, ...] = (),
) -> Test:
    phrases = excerpts or tuple(phrase for _, evidence in tests for phrase in evidence)
    root = draft.node(kind, phrases[0], excerpts=phrases)
    for test, evidence in tests:
        draft.link(root, "member", test, *evidence)
    return root, phrases


def guarded(
    draft: Draft,
    test: Test,
    effect: str,
    consequence: tuple[str | Evidence, ...],
    *,
    excerpts: tuple[str | Evidence, ...] = (),
) -> str:
    condition, evidence = test
    rule = draft.node(
        "conditional", evidence[0], excerpts=excerpts or (*evidence, *consequence)
    )
    draft.link(rule, "when", condition, *evidence)
    draft.link(rule, "then", effect, *consequence)
    return rule


def except_when(
    draft: Draft,
    target: str,
    cue: str | Evidence,
    test: Test,
    *,
    target_evidence: tuple[str | Evidence, ...] = (),
    excerpts: tuple[str | Evidence, ...] = (),
) -> str:
    qualifier = draft.node("qualified", cue, excerpts=excerpts)
    modifier = draft.node("exception", cue)
    condition, evidence = test
    draft.link(qualifier, "qualifies", target, *(target_evidence or (cue,)))
    draft.link(qualifier, "modifier", modifier, cue)
    draft.link(modifier, "exception_when", condition, *evidence)
    draft.link(modifier, "exception_to", target, cue, *target_evidence)
    return qualifier
