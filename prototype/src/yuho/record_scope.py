"""Source boundaries for independently scoped recordkeeping and document actions."""

import re
from dataclasses import dataclass
from typing import Literal

from .ast import Artifact, Atom, Conditional, Effect, EnrichedArtifact, Issue, Qualified
from .diagnostics import CompilerError, Diagnostic
from .layout import (
    MAX_RULE_CHARACTERS,
    MAX_SCOPE_BLOCKS,
    NUMBERED_SUBSECTION,
    SECTION_HEADING,
)
from .numbered_scope import numbered_parts
from .rule_passage import Capture, Passage
from .source import Anchor, Source

_ACTOR = r"(?:an?|the|each|every|any)(?:\s+[^\W\d_][\w’'‑-]*){1,8}?"
_VERB = r"(?:receive|return|file|lodge|deliver|issue|sign|serve|submit)"
_FINITE = rf"(?:{_VERB}s?|has\s+(?:received|returned|filed|lodged|delivered|issued|signed|served|submitted))"
_EVENT = (
    rf"(?:when|where|if)\s+{_ACTOR}\s+{_FINITE}\s+[^,.;!?]+"
    r"|(?:on|upon)\s+(?:receiving|returning|filing|lodging|delivering|issuing|signing|serving|submitting)\s+[^,.;!?]+"
)
_RECORD = r"(?:enter|log|note|record|register|write)"
_CLAIM = re.compile(
    rf"(?:(?P<trigger>{_EVENT}),\s*)?(?P<effect>{_ACTOR}\s+(?P<modal>must|shall|may)\s+"
    rf"(?P<action>{_RECORD}|release)\s+(?P<object>[^,.;!?]+))\.",
    re.I,
)
_CHANGE = re.compile(
    r"\b(?:after|although|and|before|but|despite|either|except|however|instead|neither|not|"
    r"notwithstanding|only|otherwise|or|preceding|provided|subsections?|these|those|unless|until|whether)\b"
    r"|\b(?:subject\s+to|in\s+either\s+case|the\s+(?:former|latter)|this\s+section)\b",
    re.I,
)
_CHOICE = re.compile(r"\s+(?:on|under|using)\s+whichever\s+", re.I)
_PARAGRAPH_BREAK = re.compile(r"\r?\n(?:[ \t]*\r?\n)+")
_COPY = re.compile(
    r"(?:the|an?|any)\s+(?:\w+\s+){0,4}(?:copy|duplicate|transcript)\b", re.I
)
_EXTRA_SCOPE = re.compile(
    r"\b(?:may|must|shall|if|when|where|while|during|who|that|which|"
    r"(?:on|upon)\s+\w+ing)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class RecordClaim:
    wording: Passage
    effect: Passage
    trigger: Passage | None
    mode: Literal["require", "permit"]
    unresolved: bool


def record_body(text: str) -> Passage:
    passage = Passage(0, text).slice(0)
    if passage.text.startswith("\ufeff"):
        passage = passage.slice(1)
    if heading := SECTION_HEADING.match(passage.text):
        passage = passage.slice(heading.end())
    if marker := NUMBERED_SUBSECTION.match(passage.text):
        passage = passage.slice(marker.end())
    return passage


def record_claim(passage: Passage) -> RecordClaim | None:
    if len(passage.text) > MAX_RULE_CHARACTERS or not (
        match := _CLAIM.fullmatch(passage.text)
    ):
        return None
    if _CHANGE.search(passage.text):
        return None
    parts = Capture(passage, match)
    actor, _, consequence = re.split(
        r"\s+(must|shall|may)\s+", match["effect"], maxsplit=1, flags=re.I
    )
    if _EXTRA_SCOPE.search(actor) or _EXTRA_SCOPE.search(consequence):
        return None
    criterion = _CHOICE.search(match["object"])
    if match["action"].casefold() == "release":
        # A permission concerning a copy can be isolated beside clerical records.
        # An unqualified release or a release of the original is outside this proof.
        if (
            match["modal"].casefold() != "may"
            or not criterion
            or not _COPY.match(match["object"])
        ):
            return None
    elif criterion is not None:
        return None
    return RecordClaim(
        passage,
        parts["effect"],
        parts["trigger"] if match["trigger"] else None,
        "permit" if match["modal"].casefold() == "may" else "require",
        criterion is not None,
    )


def record_paragraphs(source: Source) -> tuple[RecordClaim, ...]:
    """Separate complete statements, with a positive independence check on every block."""
    text = source.text
    boundaries = list(_PARAGRAPH_BREAK.finditer(text))
    if not 1 <= len(boundaries) < MAX_SCOPE_BLOCKS:
        return ()
    passage = Passage(0, text)
    starts = (0, *(boundary.end() for boundary in boundaries))
    ends = (*(boundary.start() for boundary in boundaries), len(text))
    if NUMBERED_SUBSECTION.search(text):
        return ()
    claims = []
    for start, end in zip(starts, ends, strict=True):
        part = passage.slice(start, end)
        if start == 0:
            body = record_body(part.text)
            part = Passage(part.start + body.start, body.text)
        claim = record_claim(part)
        if claim is None:
            return ()
        claims.append(claim)
    return tuple(claims) if any(claim.unresolved for claim in claims) else ()


def check_record_scope(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> None:
    _, units = numbered_parts(source)
    claims = record_paragraphs(source)
    if not claims:
        relevant = (
            (unit.clause for unit in units) if units else (record_body(source.text),)
        )
        claims = tuple(
            claim
            for part in relevant
            if (claim := record_claim(part)) and claim.trigger
        )
    if not claims:
        return
    nodes = {node.id: node for node in artifact.nodes}
    roots = [nodes[key] for key in artifact.roots]
    offsets = [0]
    for char in source.text:
        offsets.append(offsets[-1] + len(char.encode()))

    def interval(part: Passage) -> tuple[int, int]:
        return offsets[part.start], offsets[part.start + len(part.text)]

    def covers(anchors: tuple[Anchor, ...], part: Passage) -> bool:
        left, right = interval(part)
        return any(
            a.source_id == source.id and a.start <= left < right <= a.end
            for a in anchors
        )

    def within(anchors: tuple[Anchor, ...], part: Passage) -> bool:
        left, right = interval(part)
        return all(
            a.source_id == source.id and left <= a.start < a.end <= right
            for a in anchors
        )

    def supports(claim: RecordClaim) -> bool:
        start, end = interval(claim.wording)
        effects = {
            node.id
            for node in artifact.nodes
            if isinstance(node, Effect)
            and any(
                a.source_id == source.id and a.start < end and start < a.end
                for a in node.anchors
            )
        }
        for root in roots:
            if (
                isinstance(root, Issue)
                and not effects
                and covers(root.anchors, claim.wording)
            ):
                return True
            if claim.unresolved:
                continue
            while isinstance(root, Qualified):
                root = nodes[root.target.to]
            if claim.trigger:
                if not isinstance(root, Conditional) or root.otherwise is not None:
                    continue
                guard = nodes[root.condition.to]
                core = claim.trigger.slice(len(claim.trigger.text.split()[0]))
                if not (
                    isinstance(guard, Atom)
                    and covers(guard.anchors, core)
                    and within(guard.anchors, claim.trigger)
                    and covers(root.condition.anchors, claim.trigger)
                ):
                    continue
                root = nodes[root.then.to]
            if (
                isinstance(root, Effect)
                and effects == {root.id}
                and root.mode == claim.mode
                and covers(root.anchors, claim.effect)
                and within(root.anchors, claim.wording)
            ):
                return True
        return False

    for claim in claims:
        if not covers(excluded, claim.wording) and not supports(claim):
            raise CompilerError(
                Diagnostic(
                    "EVIDENCE_SCOPE",
                    "Preserve the written trigger on the record action or show the unresolved statement.",
                    source_id=source.id,
                )
            )
