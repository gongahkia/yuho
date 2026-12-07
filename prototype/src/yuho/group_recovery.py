"""Recover the written test when its internal branch structure cannot be established."""

from __future__ import annotations

import re
from dataclasses import dataclass
from textwrap import shorten
from typing import TYPE_CHECKING

from .ast import (
    All,
    Any,
    Artifact,
    Atom,
    Conditional,
    Effect,
    EnrichedArtifact,
    ExceptionModifier,
    Issue,
    Node,
    Not,
    Qualified,
    Reference,
    containment,
    cross_links,
)
from .citations import GROUPED_SECTION_CITATION, SECTION_CITATION, SUBSECTION_CITATION
from .claim_scope import written_claim
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS, MAX_SCOPE_BLOCKS
from .modal import TRAILING_MODAL_CONDITION, complete_simple_test, effect_mode
from .ownership import SourceRanges, contains, overlaps
from .record_scope import record_body
from .rule_passage import Capture, Passage
from .source import Anchor, Source
from .temporal_scope import sentence_regions, temporal_frame

if TYPE_CHECKING:
    from .extract import Evidence, ExtractionProposal, Selection
    from .validate import ValidatedArtifact


_LEADING = re.compile(
    r"(?P<link>(?:if|where|when)\s+(?P<test>[^,]+)),\s*(?P<effect>.+)",
    re.IGNORECASE | re.DOTALL,
)
_PERSON_OFFENCE = re.compile(
    r"(?P<test>(?:any|every|each|an?|the)\s+(?:[\w’'-]+\s+){1,8}who\b.+?)\s+"
    r"(?P<effect>(?:commits|(?:is|shall\s+be)\s+guilty\s+of)\s+an?\s+offence"
    r"(?:\s+and\s+(?:is|shall\s+be)\s+liable\s+on\s+conviction\s+to\s+(?P<penalty>.+))?)",
    re.IGNORECASE | re.DOTALL,
)
_PROCEEDINGS = re.compile(
    r"(?P<effect>no\s+(?:prosecution|proceedings?)\s+(?:shall|may)\s+be\s+"
    r"(?:commenced|instituted|brought)(?:\s+(?:for|in\s+respect\s+of|under)\s+.+?)?)\s+"
    r"(?P<link>(?:except|unless)\s+(?P<test>(?:at\s+the\s+instance|with\s+"
    r"(?:the\s+)?(?:prior\s+|written\s+)?(?:approval|consent|permission|leave))\b.+))",
    re.IGNORECASE | re.DOTALL,
)
_PROOF_EXCEPTION = re.compile(
    r"(?P<effect>(?:an?|the|any|those)\s+(?:presumptions?|defen[cs]es?|statements?|documents?|records?|copies|copy)"
    r"(?:\s+(?:provided\s+for\s+in|referred\s+to\s+in|under)\s+(?P<basis>.+?))?"
    r"\s+(?:is|are)\s+not\s+(?:rebutted|displaced|available|admissible))\s+"
    r"(?P<link>unless\s+(?P<test>(?:the|an?|any)\s+(?:[\w’'-]+\s+){1,5}?"
    r"(?:proves?|shows?|establish(?:es)?)\s+(?:(?:on\s+(?:a|the)\s+balance\s+of\s+probabilities|"
    r"beyond\s+(?:a\s+)?reasonable\s+doubt)\s+)?that\s+.+))",
    re.IGNORECASE | re.DOTALL,
)
_NESTED = re.compile(
    r"\b(?:whether|if|where|when|provided|but|except|unless|otherwise|must|shall|may)\b",
    re.IGNORECASE,
)
_CLIPPED = re.compile(
    r"\b(?:and|or|of|the|to|has|have|is|are|with|without)\s*$", re.IGNORECASE
)
_QUOTATION = re.compile(r"""["“”‘«»]|(?<!\w)'(?=\S)""")
_CROSS_RULE = re.compile(
    r"\b(?:above|below|foregoing|preceding|following|former|latter|instead|however|"
    r"both\s+(?:rules|duties|requirements)|(?:those|these|such|that|this)\s+"
    r"(?:rules?|dut(?:y|ies)|requirements?|subsections?|paragraphs?)|subsections?|"
    r"paragraphs?|despite|notwithstanding|subject\s+to|do\s+so)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _Guard:
    test: Anchor
    link: Anchor
    clause: Anchor


_TEST_DELIMITER = re.compile(r"(\(|\)|\b(?:and|or)\b)", re.IGNORECASE)
_MATERIAL_TEST = re.compile(
    r"\b(?:and|or|nor|proves?|shows?|establish(?:es)?)\b", re.IGNORECASE
)


def _incomplete_arm(text: str) -> bool:
    from .group_evidence import incomplete_group_arm

    return any(
        incomplete_group_arm(part.strip()) for part in _TEST_DELIMITER.split(text)
    )


def _complete_condition(text: str) -> bool:
    if _incomplete_arm(text):
        return False
    if complete_simple_test(text):
        return True
    if "(" not in text:
        return False
    # Parentheses may enclose a connective between complete tests. Numbered
    # list markers or a parenthesized fragment do not establish this reading.
    depth = 0
    need_test = True
    for token in _TEST_DELIMITER.split(text):
        token = token.strip()
        if not token:
            continue
        if token == "(":
            if not need_test or depth >= MAX_SCOPE_BLOCKS:
                return False
            depth += 1
        elif token == ")":
            if need_test or not depth:
                return False
            depth -= 1
        elif token.casefold() in {"and", "or"}:
            if need_test:
                return False
            need_test = True
        elif need_test and complete_simple_test(token):
            need_test = False
        else:
            return False
    return depth == 0 and not need_test


# With a personal addressee, these verbs can take an embedded yes/no question.
# A document or an expressly completed message supplies a different object.
_SPEECH = r"(?:tell|advise|inform|notify|ask|remind|show|teach|question|consult|confirm|report|explain|indicate|signal|specify|communicate|check|verify)"
_RECIPIENT_NOUN = r"(?:[\w’'‑-]+(?:\s+[\w’'‑-]+){0,3})"
_QUESTION_ACTION = re.compile(
    rf"(?P<verb>{_SPEECH})\s+(?:(?P<prep>to|with|of)\s+)?"
    rf"(?P<recipient>(?:(?:the|an?|each|any|every|his|her|their)\s+{_RECIPIENT_NOUN}|him|her|them|us))",
    re.IGNORECASE,
)
_CONTENT_OBJECT = re.compile(
    r"\b(?:notice|order|warrant|report|copy|record|entry|signature|letter|document|application|"
    r"form|decision|content|date|time|amount|result|receipt|certificate|statement|declaration)\Z",
    re.IGNORECASE,
)
_AMBIGUOUS_SUFFIX = re.compile(
    r"(?P<effect>(?P<actor>(?:(?:an?|the|any|every|each|no)\s+(?:[\w’'‑-]+\s+){0,4}[\w’'‑-]+|[A-Z]))"
    rf"\s+(?P<modal>(?:must|shall)(?:\s+not)?|may)\s+(?P<action>{_SPEECH}\s+[^,;:.!?]+?))"
    r"\s+(?P<cue>if|whether)\s+(?P<test>[^;:.!?]+)\.",
    re.IGNORECASE,
)
_CLOSED_ACTION = re.compile(
    r"(?:accept|admit|amend|approve|arrest|attach|cancel|close|collect|copy|deliver|destroy|detain|"
    r"discharge|dismiss|distribute|enter|exclude|execute|file|grant|issue|keep|lodge|make|obtain|"
    r"open|pay|preserve|print|produce|publish|refuse|register|reject|release|remove|retain|return|"
    r"seize|seal|send|serve|sign|stamp|store|submit|surrender|suspend|transfer|vary|withdraw)\s+"
    r"(?:the|an?|any|its)\s+[\w’'‑-]+",
    re.IGNORECASE,
)


def _question_recipient(action: str) -> bool:
    hit = _QUESTION_ACTION.fullmatch(action)
    return hit is not None and not _CONTENT_OBJECT.search(hit["recipient"])


def _closed_action(action: str) -> bool:
    # A simple transitive legal act has a complete object before the trailing test.
    return bool(
        _CLOSED_ACTION.fullmatch(action)
        or (_QUESTION_ACTION.fullmatch(action) and _CONTENT_OBJECT.search(action))
    )


def _guard_for(
    region: Passage,
    owner: Conditional | ExceptionModifier,
    effect: Effect,
    ranges: SourceRanges,
) -> _Guard | None:
    if (
        isinstance(owner, Conditional)
        and (claim := written_claim(region))
        and claim.qualification is None
        and claim.condition
        and claim.cue
        and claim.mode
    ):
        return _paired_guard(
            region,
            effect,
            owner,
            ranges,
            claim.condition,
            claim.cue,
            claim.effect,
            claim.mode,
        )
    text = region.text[:-1]
    if (
        len(text) > MAX_RULE_CHARACTERS
        or _QUOTATION.search(text)
        or re.search(r"[;:.!?—–]|\n\s*\n", text)
    ):
        return None
    body = region.slice(0, -1)
    if isinstance(owner, ExceptionModifier):
        if match := _PROCEEDINGS.fullmatch(body.text):
            if _NESTED.search(match["effect"].split(maxsplit=3)[-1]) or _NESTED.search(
                match["test"]
            ):
                return None
            mode = "prohibit"
        elif match := _PROOF_EXCEPTION.fullmatch(body.text):
            if _NESTED.search(match["test"]) or (
                match["basis"]
                and not any(
                    citation.fullmatch(match["basis"])
                    for citation in (
                        SUBSECTION_CITATION,
                        SECTION_CITATION,
                        GROUPED_SECTION_CITATION,
                    )
                )
            ):
                return None
            mode = "state"
        else:
            return None
    elif match := _PERSON_OFFENCE.fullmatch(body.text):
        if (
            _NESTED.search(match["test"])
            or len(re.findall(r"\bwho\b", match["test"], re.IGNORECASE)) != 1
            or match["penalty"]
            and _NESTED.search(match["penalty"])
        ):
            return None
        mode = "state"
    else:
        match = _LEADING.fullmatch(body.text)
        if match:
            parts = Capture(body, match)
            test, link, action = parts["test"], parts["link"], parts["effect"]
        else:
            match = TRAILING_MODAL_CONDITION.fullmatch(region.text)
            if not match or not _closed_action(match["action"]):
                return None
            link = region.slice(*match.span("condition"))
            test = link.slice(len(link.text.split(maxsplit=1)[0]))
            action = region.slice(0, match.end("action"))
        frame = temporal_frame(action, delimited=True)
        if (
            not frame
            or frame.scoped
            or _NESTED.search(test.text)
            or not _complete_condition(test.text)
        ):
            return None
        return _paired_guard(
            region, effect, owner, ranges, test, link, action, frame.mode
        )

    parts = Capture(body, match)
    test = parts["test"]
    link = parts["link"] if "link" in match.groupdict() else test
    return _paired_guard(
        region, effect, owner, ranges, test, link, parts["effect"], mode
    )


def _paired_guard(
    region: Passage,
    effect: Effect,
    owner: Conditional | ExceptionModifier,
    ranges: SourceRanges,
    test: Passage,
    link: Passage,
    action: Passage,
    mode: str,
) -> _Guard | None:
    if effect.mode != mode or _CLIPPED.search(test.text):
        return None
    extent = ranges.span(action)
    allowed = {extent}
    if action.start + len(action.text) == region.start + len(region.text) - 1:
        allowed.add(ranges.span(region.slice(action.start - region.start)))
    if len(effect.anchors) != 1 or effect.anchors[0] not in allowed:
        return None
    if isinstance(owner, Conditional):
        # Some deterministic conditionals cite both sides on the consequence
        # edge. Each extra span must be the exact source test or its cue.
        condition = {ranges.span(test), ranges.span(link)}
        then = set(owner.then.anchors)
        if owner.otherwise or not then & allowed or then - allowed - condition:
            return None
    if isinstance(owner, ExceptionModifier):
        cue = ranges.span(link)
        if owner.anchors != (cue,) or not (
            ranges.covers(owner.target.anchors, cue)
            or ranges.covers(owner.target.anchors, extent)
        ):
            return None
    return _Guard(ranges.span(test), ranges.span(link), ranges.span(region))


@dataclass(frozen=True)
class _GuardSearch:
    nodes: dict[str, Node]
    regions: dict[str, Passage]
    ranges: SourceRanges


def _written_guard(
    search: _GuardSearch, owner: Conditional | ExceptionModifier
) -> _Guard | None:
    nodes = search.nodes
    if isinstance(owner, Conditional):
        if owner.id not in search.regions:
            return None
        root_id = owner.id
        effect = nodes[owner.then.to]
    else:
        effect = nodes[owner.target.to]
        wrappers = [
            node
            for node in nodes.values()
            if isinstance(node, Qualified)
            and node.id in search.regions
            and node.target.to == effect.id
            and len(node.modifiers) == 1
            and node.modifiers[0].to == owner.id
        ]
        if (
            len(wrappers) != 1
            or wrappers[0].target.anchors != effect.anchors
            or wrappers[0].modifiers[0].anchors != owner.anchors
        ):
            return None
        root_id = wrappers[0].id
    return (
        _guard_for(search.regions[root_id], owner, effect, search.ranges)
        if isinstance(effect, Effect)
        else None
    )


def complete_group_guard(
    artifact: Artifact | EnrichedArtifact,
    source: Source,
    owner: Conditional | ExceptionModifier,
) -> Anchor | None:
    """The full condition body when its legal force and operative target are evidenced."""
    search = _guard_search(artifact, source)
    frame = _written_guard(search, owner) if search else None
    return frame.test if frame else None


def check_unsettled_condition_ownership(
    artifact: Artifact | EnrichedArtifact, source: Source
) -> None:
    """Distinguish a condition on an action from the question the person must communicate."""
    if len(source.text) > MAX_RULE_CHARACTERS * MAX_SCOPE_BLOCKS or not re.search(
        r"\b(?:if|where|when|whether)\b", source.text, re.IGNORECASE
    ):
        return
    nodes = {node.id: node for node in artifact.nodes}
    ranges = None
    for region in sentence_regions(source.text):
        if len(region.text) > MAX_RULE_CHARACTERS or _QUOTATION.search(region.text):
            continue
        speech = _AMBIGUOUS_SUFFIX.fullmatch(region.text)
        content = bool(speech and _question_recipient(speech["action"]))
        issue = "The trailing words could state what must be communicated or when the action is required."
        if content:
            assert speech is not None
            if speech["cue"].casefold() == "whether":
                issue = "The question belongs to the communication. Its answer cannot be made a prerequisite."
        else:
            front = _LEADING.fullmatch(region.text[:-1])
            tail = (
                TRAILING_MODAL_CONDITION.fullmatch(region.text) if not front else None
            )
            guard = (
                front["test"]
                if front
                else tail["condition"][2:].strip()
                if tail
                else ""
            )
            if not _MATERIAL_TEST.search(guard) or not _incomplete_arm(guard):
                continue
            issue = "A condition ends mid-phrase. Its alternatives and their attachment cannot be established."
        if ranges is None:
            ranges = SourceRanges(source)
        extent = ranges.span(region)
        for node in nodes.values():
            if not isinstance(node, Effect) or not any(
                overlaps(a, extent) for a in node.anchors
            ):
                continue
            if (
                content
                and speech is not None
                and speech["cue"].casefold() == "whether"
                and node.id in artifact.roots
                and node.mode
                == effect_mode(speech["actor"], speech["modal"], speech["action"])
                and node.anchors in ((extent,), (ranges.span(region.slice(0, -1)),))
            ):
                continue
            raise CompilerError(
                Diagnostic(
                    "UNRESOLVED_CONDITION_OWNER",
                    issue,
                    node_id=node.id,
                    source_id=source.id,
                )
            )


def check_complete_guard_atoms(
    artifact: Artifact | EnrichedArtifact, source: Source
) -> None:
    """A quoted condition must still convey its complete shared test and proof bearer."""
    if len(
        source.text
    ) > MAX_RULE_CHARACTERS * MAX_SCOPE_BLOCKS or not _MATERIAL_TEST.search(
        source.text
    ):
        return
    nodes = {node.id: node for node in artifact.nodes}
    owners = [
        n
        for n in nodes.values()
        if isinstance(n, (Conditional, ExceptionModifier))
        and isinstance(nodes[n.condition.to], Atom)
    ]
    if not owners or not (search := _guard_search(artifact, source)):
        return
    first_clause = search.ranges.offsets[record_body(source.text).start]
    for owner in owners:
        guard = _written_guard(search, owner)
        if not guard or not _MATERIAL_TEST.search(source.recover_text(guard.test)):
            continue
        condition = nodes[owner.condition.to]
        # A single full test can include its written cue or terminal stop.
        # Every substantive word in the quotation must belong to the test.
        allowed = guard.link
        if allowed.end == guard.clause.end - 1:
            allowed = allowed.model_copy(update={"end": guard.clause.end})
        clause = guard.clause
        if clause.start == first_clause:
            # The relationship may also cite the section and subsection markers.
            clause = clause.model_copy(update={"start": 0})
        if not (
            search.ranges.covers(condition.anchors, guard.test)
            and all(contains(allowed, a) for a in condition.anchors)
            and search.ranges.covers(owner.condition.anchors, guard.test)
            and all(contains(clause, a) for a in owner.condition.anchors)
        ):
            raise CompilerError(
                Diagnostic(
                    "EVIDENCE_SCOPE",
                    f"The quoted condition at bytes [{guard.test.start}, {guard.test.end}) "
                    "needs its complete source wording on the condition and its governing link.",
                    node_id=condition.id,
                    source_id=source.id,
                )
            )


def _evidence(selection: Selection, span: Anchor) -> Evidence | None:
    from .extract import Evidence

    source = selection.source
    excerpt = source.recover_text(span)
    for segment in selection.segments:
        if segment.start <= span.start:
            pos = segment.text.find(excerpt)
            if (
                pos >= 0
                and segment.start + len(segment.text[:pos].encode()) == span.start
                and segment.text.find(excerpt, pos + 1) == -1
            ):
                return Evidence(segment=segment.id, excerpt=excerpt)
    return None


def _subtree(nodes: dict[str, Node], root: str) -> set[str]:
    pending = [root]
    ids = set()
    while pending:
        key = pending.pop()
        ids.add(key)
        pending.extend(link.to for _, link in containment(nodes[key]))
    return ids


def _separate_statement(
    nodes: dict[str, Node], node: Node, region: Passage, ranges: SourceRanges
) -> bool:
    extent = ranges.span(region)
    if isinstance(node, Issue):
        return node.anchors == (extent,)
    if isinstance(node, Conditional):
        target = nodes[node.then.to]
        return (
            isinstance(target, Effect)
            and _guard_for(region, node, target, ranges) is not None
        )
    if isinstance(node, Qualified) and len(node.modifiers) == 1:
        modifier = nodes[node.modifiers[0].to]
        target = nodes[node.target.to]
        return (
            isinstance(modifier, ExceptionModifier)
            and isinstance(target, Effect)
            and target.id == modifier.target.to
            and _guard_for(region, modifier, target, ranges) is not None
        )
    frame = temporal_frame(region)
    return bool(
        frame
        and not frame.scoped
        and isinstance(node, Effect)
        and frame.mode == node.mode
        and node.anchors in ((ranges.span(region.slice(0, -1)),), (extent,))
    )


def _guard_search(
    artifact: Artifact | EnrichedArtifact, source: Source
) -> _GuardSearch | None:
    """Assign distinct complete sentences to roots before preserving neighboring rules."""
    if len(source.text) > MAX_RULE_CHARACTERS * MAX_SCOPE_BLOCKS:
        return None
    regions = sentence_regions(source.text)
    roots = artifact.roots
    if len(regions) != len(roots):
        return None
    ranges = SourceRanges(source)
    nodes = {n.id: n for n in artifact.nodes}
    if len(roots) == 1:
        return _GuardSearch(nodes, {roots[0]: regions[0]}, ranges)
    if _CROSS_RULE.search(source.text):
        return None
    located: dict[str, Passage] = {}
    unchecked = set()
    for root in roots:
        subtree = _subtree(nodes, root)
        if any(
            link.to not in subtree
            for key in subtree
            for _, link in cross_links(nodes[key])
        ):
            return None
        evidence = [
            a
            for key in subtree
            for a in (
                *nodes[key].anchors,
                *(a for _, link in containment(nodes[key]) for a in link.anchors),
            )
        ]
        for region in regions:
            extent = ranges.span(region)
            if not all(contains(extent, a) for a in evidence):
                continue
            if region in located.values():
                return None
            if not _separate_statement(nodes, nodes[root], region, ranges):
                unchecked.add(root)
            located[root] = region
            break
        else:
            return None
    if len(unchecked) > 1:
        return None
    if unchecked:
        key = next(iter(unchecked))
        located = {key: located[key]}
    return _GuardSearch(nodes, located, ranges)


def _fold_guard(
    selection: Selection,
    proposal: ExtractionProposal,
    nodes: dict[str, Node],
    subtree: set[str],
    owner: Conditional | ExceptionModifier,
    frame: _Guard,
) -> ExtractionProposal | None:
    quote = _evidence(selection, frame.test)
    relation = _evidence(selection, frame.link)
    if not quote or not relation:
        return None
    replaced = owner.condition.to
    removed = subtree - {replaced}
    retained_mentions: dict[str, str] = {}
    seen: set[tuple[Reference, tuple[Anchor, ...]]] = set()
    for key, leaf in nodes.items():
        if key not in subtree or not isinstance(leaf, Atom):
            continue
        for mention in leaf.references:
            ref = nodes[mention.to]
            if not isinstance(ref, Reference) or (
                ref.target and ref.target.to in subtree
            ):
                return None
            if not (
                mention.anchors == ref.anchors
                and all(contains(frame.test, a) for a in ref.anchors)
            ):
                return None
            # Two branches can cite the same physical occurrence. Folding them
            # retains one mention, without merging two occurrences of the same words.
            signature = (ref.model_copy(update={"id": replaced}), mention.anchors)
            if signature not in seen:
                retained_mentions[ref.id] = key
                seen.add(signature)
                removed.remove(ref.id)
    folded_links = []
    for link in proposal.links:
        if link.owner == owner.id and link.to == replaced:
            folded_links.append(link.model_copy(update={"evidence": (relation,)}))
        elif retained_mentions.get(link.to) == link.owner and link.role == "mentions":
            folded_links.append(link.model_copy(update={"owner": replaced}))
        elif link.owner not in removed and link.owner != replaced:
            if link.to in removed or link.to == replaced:
                return None
            folded_links.append(link)
    return proposal.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(update={"kind": "atom", "evidence": (quote,)})
                if n.id == replaced
                else n
                for n in proposal.nodes
                if n.id not in removed
            ),
            "links": tuple(folded_links),
        }
    )


def recover_group_scope(
    selection: Selection,
    proposal: ExtractionProposal,
    validated: ValidatedArtifact,
    group_id: str,
    *,
    quote_guard: bool = True,
    reason: str | None = None,
) -> ExtractionProposal | None:
    """Replace an unverified group. The caller must ground the returned proposal anew."""
    artifact = validated.artifact
    nodes = {node.id: node for node in artifact.nodes}
    if group_id not in nodes or (
        quote_guard and not isinstance(nodes[group_id], (All, Any))
    ):
        return None
    parents = {
        link.to: node for node in nodes.values() for _, link in containment(node)
    }
    root_id = group_id
    while root_id in parents:
        root_id = parents[root_id].id
    search = _guard_search(artifact, selection.source)
    extent = (
        Anchor(
            source_id=selection.source.id,
            start=0,
            end=len(selection.source.original_bytes()),
        )
        if len(artifact.roots) == 1
        else search.ranges.span(search.regions[root_id])
        if search and root_id in search.regions
        else None
    )
    if search and extent and quote_guard:
        condition_id = group_id
        while isinstance(parents[condition_id], (All, Any, Not)):
            condition_id = parents[condition_id].id
        owner = parents[condition_id]
        removed = _subtree(nodes, condition_id)
        if (
            isinstance(owner, (Conditional, ExceptionModifier))
            and owner.condition.to == condition_id
            and all(
                isinstance(nodes[n], (All, Any, Not, Atom, Reference)) for n in removed
            )
        ):
            frame = _written_guard(search, owner)
            if frame and contains(extent, frame.clause):
                folded = _fold_guard(selection, proposal, nodes, removed, owner, frame)
                if folded is not None:
                    return folded
    if not extent or not (evidence := _evidence(selection, extent)):
        return None
    removed = _subtree(nodes, root_id)
    # Cross-links cannot be silently orphaned or rebound to an issue.
    if any((link.owner in removed) != (link.to in removed) for link in proposal.links):
        return None
    explanation = (
        shorten(
            f"Condition grouping is unresolved. {reason}", width=240, placeholder="…"
        )
        if reason
        else "The source does not establish the proposed grouping of conditions on this rule."
    )
    return proposal.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(
                    update={
                        "kind": "issue",
                        "evidence": (evidence,),
                        "value": "ambiguous",
                        "reason": explanation,
                    }
                )
                if n.id == root_id
                else n
                for n in proposal.nodes
                if n.id == root_id or n.id not in removed
            ),
            "links": tuple(
                link for link in proposal.links if link.owner not in removed
            ),
        }
    )
