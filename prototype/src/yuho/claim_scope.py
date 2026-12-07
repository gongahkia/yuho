"""Recognize enclosing assertions before interpreting their contents."""

import re
from dataclasses import dataclass

from .ast import All, Any, Artifact, Atom, Conditional, Effect, EnrichedArtifact, Node
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS
from .modal import EffectMode, effect_mode, unresolved_active_may
from .ownership import SourceRanges, contains
from .rule_passage import Capture, Passage
from .source import Anchor, Source
from .temporal_scope import sentence_regions

_WORD = r"[^\W\d_][\w’'‑-]*"
_ACTOR_WORD = rf"(?!(?:must|shall|may|who|whom|whose|from)\b){_WORD}"
_BEARER = rf"(?:the|an?|each|every|any|no)\s+(?:{_ACTOR_WORD}\s+){{0,8}}{_ACTOR_WORD}"
_FORCE = r"(?:must\s+not|shall\s+not|must|shall|may)"
_SCOPE_CUE = re.compile(
    r"\b(?:unless|except|otherwise|provided|if|where|when|subject\s+to|"
    r"only\s+if|despite|notwithstanding)\b",
    re.IGNORECASE,
)
_LITERAL = re.compile(r'“[^”\r\n]+”|‘[^’\r\n]+’|"[^"\r\n]+"')
_ATTRIBUTED_VERB = (
    r"(?:say|says|state|states|specify|specifies|recite|recites|record|records|declare|declares|"
    r"certify|certifies|find|finds|believe|believes|determine|determines|"
    r"presume|presumes|be\s+satisfied|be\s+of\s+the\s+opinion|"
    r"(?:is|are)\s+(?:prima\s+facie\s+)?evidence|"
    r"contains?\s+(?:a|the)\s+statement)"
)
_ATTRIBUTION = re.compile(
    rf"(?P<actor>{_BEARER})\s+(?:(?P<force>{_FORCE})\s+)?"
    rf"(?:(?P<report>{_ATTRIBUTED_VERB})\s+(?:that|whether)\s+.+"
    r"|(?P<literal>contain|include|reproduce|set\s+out)\s+(?:the\s+)?(?:following\s+)?"
    r'(?:words|wording|text|statement)\s*[:—–]?\s*(?:“[^”]+”|‘[^’]+’|"[^"]+"))',
    re.IGNORECASE,
)
_RESTRICTED_BEARER = re.compile(
    rf"(?P<actor>{_BEARER}),\s*(?:other\s+than|excluding)\s+(?P<restriction>[^,;]+),"
    rf"\s*(?P<force>{_FORCE})\s+(?P<action>[^,;]+)",
    re.IGNORECASE,
)
_OFFENCE = re.compile(
    rf"(?P<condition>{_BEARER}\s+who\s+[^;:.!?]+?)\s+"
    r"(?P<effect>(?:commits|(?:is|shall\s+be)\s+guilty\s+of)\s+an?\s+offence)",
    re.IGNORECASE,
)
_EMBEDDED_PREDICATE = re.compile(r"\b(?:whether|shall|may|must)\b", re.IGNORECASE)
_LEADING_TEST = re.compile(
    r"(?P<cue>(?:if|where|when)\s+(?P<condition>[^,;:.!?]+)),\s*"
    rf"(?P<effect>(?P<actor>{_BEARER})\s+(?:(?:from\s+(?:whose|whom)|who|whose)\s+"
    rf"(?P<relative>[^,;:.!?]+?)\s+)?(?P<force>{_FORCE})\s+(?P<action>[^,;:.!?]+))",
    re.IGNORECASE,
)
_FINITE_ARM = re.compile(
    r"(?:\b(?:is|are|was|were|has|have|does|did|can)\s+\S|"
    r"\b(?:appears|applies|arrives|ceases|dies|escapes|expires|fails|"
    r"occurs|refuses|remains|returns)\b)",
    re.IGNORECASE,
)
_OPEN_END = re.compile(
    r"\b(?:and|or|nor|the|an?|of|to|by|at|with|without|if|is|are|was|were|has|have)$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class WrittenClaim:
    sentence: Passage
    effect: Passage
    mode: EffectMode
    condition: Passage | None = None
    cue: Passage | None = None


def leading_claim(sentence: Passage) -> WrittenClaim | None:
    """Read a complete conditional before attempting to divide its test."""
    body = sentence.slice(0, -1)
    if not (match := _LEADING_TEST.fullmatch(body.text)):
        return None
    parts = Capture(body, match)
    test, action = parts["condition"], parts["action"]
    if (
        not re.search(r"\b(?:and|or)\b", test.text, re.IGNORECASE)
        or _SCOPE_CUE.search(test.text + " " + action.text)
        or _LITERAL.search(body.text)
        or _OPEN_END.search(action.text)
        or not all(
            _FINITE_ARM.search(arm) and not _OPEN_END.search(arm)
            for arm in re.split(r"\s+(?:and|or)\s+", test.text, flags=re.IGNORECASE)
        )
    ):
        return None
    # Wider qualified actors have their own recognizers. The relative here
    # refers back to the already stated test without introducing another modal.
    relative = match["relative"]
    if relative and (
        _SCOPE_CUE.search(relative)
        or re.search(r"\b(?:shall|may|must)\b", relative, re.IGNORECASE)
        or not re.search(r"\b(?:that|such)\s+\w+\b", relative, re.IGNORECASE)
    ):
        return None
    mode = effect_mode(match["actor"], match["force"], action.text)
    if mode == "permit" and unresolved_active_may(match["actor"], action.text):
        return None
    return (
        WrittenClaim(sentence, parts["effect"], mode, test, parts["cue"])
        if mode in {"require", "permit", "prohibit"}
        else None
    )


def written_claim(sentence: Passage) -> WrittenClaim | None:
    """Establish a bounded assertion and the source wording that governs it."""
    body = sentence.slice(0, -1)
    if match := _ATTRIBUTION.fullmatch(body.text):
        if _SCOPE_CUE.search(body.text) and not match["literal"]:
            return None
        # The embedded modal describes content and does not classify the outer verb.
        action = match["report"] or match["literal"]
        mode = (
            effect_mode(match["actor"], match["force"], action)
            if match["force"]
            else "state"
        )
        return WrittenClaim(sentence, body, mode) if mode else None
    if match := _RESTRICTED_BEARER.fullmatch(body.text):
        mode = effect_mode(match["actor"], match["force"], match["action"])
        if mode and not _SCOPE_CUE.search(match["restriction"] + " " + match["action"]):
            return WrittenClaim(sentence, body, mode)
    if match := _OFFENCE.fullmatch(body.text):
        condition = Capture(body, match)["condition"]
        if not any(
            pattern.search(condition.text)
            for pattern in (_SCOPE_CUE, _LITERAL, _EMBEDDED_PREDICATE)
        ):
            return WrittenClaim(
                sentence, Capture(body, match)["effect"], "state", condition, condition
            )
    return leading_claim(sentence)


def source_claims(source: Source) -> tuple[WrittenClaim, ...]:
    if len(source.text) > MAX_RULE_CHARACTERS:
        return ()
    return tuple(
        claim
        for sentence in sentence_regions(source.text)
        if (claim := written_claim(sentence))
    )


def _complete_effect(
    node: Effect,
    claim: WrittenClaim,
    parent: Conditional | None,
    nodes: dict[str, Node],
    ranges: SourceRanges,
) -> bool:
    body = ranges.span(claim.sentence.slice(0, -1))
    if node.mode != claim.mode:
        return False
    if parent is None and ranges.covers(node.anchors, body):
        return True  # The entire proposition, including its subject, is quoted.
    if not claim.condition or not parent or parent.otherwise:
        return False
    guard = nodes[parent.condition.to]
    effect, condition = ranges.span(claim.effect), ranges.span(claim.condition)
    grouped = isinstance(guard, (All, Any))
    if not grouped and not (
        isinstance(guard, Atom)
        and ranges.covers(guard.anchors, condition)
        and ranges.covers(parent.condition.anchors, condition)
    ):
        return False
    extent = ranges.span(claim.sentence)
    return (
        ranges.covers(node.anchors, effect)
        and ranges.covers(parent.then.anchors, effect)
        and all(
            contains(extent, a)
            for a in (*guard.anchors, *parent.condition.anchors, *parent.then.anchors)
        )
    )


def check_claim_scope(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> None:
    claims = source_claims(source)
    if not claims:
        return
    ranges = SourceRanges(source)
    nodes = {node.id: node for node in artifact.nodes}
    owners = {
        node.then.to: node for node in nodes.values() if isinstance(node, Conditional)
    }
    for claim in claims:
        extent = ranges.span(claim.sentence)
        if any(contains(span, extent) for span in excluded):
            continue
        for node in nodes.values():
            if not isinstance(node, Effect) or not any(
                contains(extent, span) for span in node.anchors
            ):
                continue
            if not all(contains(extent, span) for span in node.anchors) or (
                not _complete_effect(node, claim, owners.get(node.id), nodes, ranges)
            ):
                raise CompilerError(
                    Diagnostic(
                        "EVIDENCE_ASSERTION",
                        f"An effect in bytes [{extent.start}, {extent.end}) must preserve "
                        "the enclosing assertion, bearer, and legal force.",
                        node_id=node.id,
                        source_id=source.id,
                    )
                )
