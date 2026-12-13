"""Identify and check separate operative actions inside a bounded passage."""

import re
from collections.abc import Callable
from dataclasses import dataclass, replace

from .ast import (
    Artifact,
    Atom,
    Conditional,
    Effect,
    EnrichedArtifact,
    Issue,
    Node,
    Qualified,
    Reference,
    TemporalModifier,
)
from .citations import SECTION_CITATION, SUBSECTION_CITATION
from .coordinated import LEGAL_CHANGE
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS
from .modal import (
    MODAL_VERB,
    REPORT_VERB,
    complete_finite_test,
    complete_simple_test,
    permission_bearer,
    possible_observation,
)
from .numbered_scope import numbered_parts
from .rule_passage import Capture, Passage
from .source import Anchor, Source
from .temporal_scope import (
    TemporalFrame,
    sentence_regions,
    temporal_frame,
    timing_phrase,
)

_WORD = r"[^\W\d_][\w’'‑-]*"
_JOINS = re.compile(r";\s*(?:and\s+)?|,\s*and\b\s*,?\s*", re.I)
_RELATIVE_MODAL = re.compile(r"\b(?:who|which)\s+(?:may|must|shall)\b", re.I)
_MIXED_TEST = re.compile(
    r"(?P<test>(?:if|when|where)\s+[^,:;.!?]+),\s*(?P<action>[^;.!?]+)\.",
    re.I,
)
_TRAILING_TEST = re.compile(
    r"(?P<action>[^,;.!?]+?)\s+(?P<guard>if\s+(?P<test>[^,;.!?]+))\.",
    re.I,
)
_CONCRETE_ACTION = re.compile(
    rf"\b(?:must|shall|may)(?:\s+not)?\s+"
    rf"(?:close|deliver|file|index|lodge|lock|open|record|return|retain|seal|sign|store|submit)"
    rf"\s+(?:the|an?|its|their)(?:\s+{_WORD}){{1,5}}\Z",
    re.I,
)
_REACHES_OTHER_RULE = re.compile(
    r"\b(?:also\s+(?:appl\w*|qualif\w*)|appl\w*\s+(?:to|despite)|"
    r"both|either|otherwise|except|unless|provided|subject\s+to|"
    r"despite|notwithstanding|subsections?|foregoing|preceding|"
    r"waiv\w*|overrid\w*|exempt\w*|dispens\w*|suspend\w*|excuse\w*|cease\w*|"
    r"(?:duty|obligation|restriction|prohibition)\s+(?:may|must|shall)|"
    r"(?:this|that|the)\s+(?:duty|obligation|requirement|restriction|prohibition))\b",
    re.I,
)
_QUOTES = re.compile(r"""["“”‘]|(?<!\w)'(?=\S)""")
_AUTHORITY = (
    rf"the(?:\s+{_WORD}){{0,10}}\s+"
    r"(?:court|tribunal|board|commission|committee|registrar|magistrate|judge)"
)
_PROCESS_OBJECT = (
    rf"(?:the|an?|any|that|such)"
    rf"(?:\s+(?!(?:to|from|by|under|with|for)\b){_WORD}){{1,6}}"
)
_PROCESS = (
    rf"(?:appeal(?:\s+against\s+{_PROCESS_OBJECT})?|"
    rf"apply(?:\s+for\s+(?:leave|relief|review|{_PROCESS_OBJECT}))?|"
    rf"refer\s+{_PROCESS_OBJECT}|(?:submit|present)\s+(?:the|an?)\s+"
    r"(?:application|appeal|reference|claim|petition))\s+to"
)
_DISPOSITION = (
    r"(?:confirm|rescind|vary|affirm|reverse|quash|set\s+aside|remit|allow|"
    r"dismiss|determine|hear|decide|amend|cancel|modify|revoke)"
)
_HANDOFF = re.compile(
    rf"(?P<lead>(?P<actor>(?:the|an?|any|every|each)\s+[^,;]+?)\s+may)"
    r"(?:,\s*(?P<time>[^,;]+),)?\s+"
    rf"(?P<procedure>{_PROCESS}\s+(?P<authority>{_AUTHORITY}))"
    r"(?P<comma>\s*,)?\s+(?P<relative>(?:which|who)\s+"
    r"(?P<power>may)(?:,\s*(?P<power_time>[^,;]+),)?\s+"
    rf"(?P<remedy>{_DISPOSITION}(?:\s+or\s+{_DISPOSITION})?"
    r"\s+(?:the|that)\s+(?:order|decision|determination|direction|"
    r"appeal|application|reference|claim|petition|matter)))\.",
    re.I,
)
_TRANSFER = re.compile(
    rf"(?:deliver|forward|give|hand|present|provide|report|send|submit|transmit)"
    rf"\s+(?P<payload>{_PROCESS_OBJECT})\s+to\s+"
    rf"(?P<recipient>(?:the|an?)\s+{_WORD}(?:\s+{_WORD}){{0,8}})",
    re.I,
)
_AFTER_TRANSFER = re.compile(r"\S+\s+thereupon\b", re.I)
_TRANSFER_OBJECT = re.compile(
    r"(?:acknowledge|copy|examine|file|index|inspect|keep|log|mark|open|photograph|"
    r"read|record|register|retain|return|seal|sign|store|verify|weigh)\s+"
    r"(?:it\b|its\s+(?:colour|color|dimensions|size|weight)\b)",
    re.I,
)
_SINGULAR_PAYLOAD = re.compile(
    r"\b(?:card|copy|device|docket|document|exhibit|file|form|item|ledger|notice|"
    r"order|original|packet|receipt|record|report|specimen|statement|transcript)\Z",
    re.I,
)
_RECIPIENT_ATTACHMENT = re.compile(r"\b(?:of|for|under|in|on|with|by)\b", re.I)
_MATRIX_CUE = re.compile(
    r"\b(?:the|an?|any|reports?|says?|thinks?|believes?|expects?|knows?|finds?|"
    r"asserts?|claims?|supposes?|understands?|appears?|signs?|files?)\b",
    re.I,
)
_ACTOR_CONDITION = re.compile(
    r"\s+(?:who\s+(?:is|has|was)|aggrieved\s+by|affected\s+by)\s+", re.I
)
_TITLE_WORDS = {"of", "for", "the"}
_AUTHORITY_DESCRIPTORS = frozenset(
    (
        "appeal",
        "appellate",
        "designated",
        "disciplinary",
        "district",
        "licensing",
        "presiding",
        "review",
        "supervisory",
    )
)
_PROCEDURE_DEPENDENCY = re.compile(
    r"\b(?:and|or|unless|except|if|only|instead|rather|despite|notwithstanding)\b",
    re.I,
)
_OBSERVATION = re.compile(
    r"(?:(?:at|during|in|on|before|after)\s+[^,.;!?]+,\s*)?"
    r"(?P<subject>[^,.;!?]+?)\s+may\s+(?P<predicate>[^,.;!?]+)\.",
    re.I,
)
_CROSS_SENTENCE = re.compile(
    r"\b(?:it|its|he|his|she|her|they|them|their|then|thereupon|therefore|"
    r"accordingly|hence|consequently|such|said|both|either|above|below|"
    r"th(?:is|at|ese|ose)\s+\w+|another\s+case|the\s+same|in\s+consequence)\b",
    re.I,
)
_DESCRIPTION = re.compile(
    rf"(?:an?|the)(?:\s+{_WORD}){{1,4}}\s+"
    rf"(?:(?:is|are)\s+(?![\w-]{{2,}}ed\b){_WORD}|[a-z]{{2,}}s\s+(?:the|an?)(?:\s+{_WORD}){{1,5}})\.",
    re.IGNORECASE,
)
_OPERATIVE = re.compile(
    rf"{REPORT_VERB}|\b(?:must|shall|may|can|not|no|if|when|where|who|which|under|"
    r"prior|previous|following|without|before|after|until|means?|includes?|"
    rf"{_DISPOSITION}s?|conditions?|rules?|provisions?|sections?|orders?|decisions?|"
    r"restrictions?|prohibitions?|rights?|powers?|bans?|bars?|constitutes?|"
    r"defences?|offences?|liabilit(?:y|ies)|penalt(?:y|ies)|sanctions?|"
    r"convictions?|evidence|presumptions?|burdens?|admissible|liable|guilty|"
    r"necessary|sufficient|void|binding|punishable|immune|(?:un)?lawful|"
    r"(?:in)?(?:valid|applicable|eligible|operative))\b",
    re.IGNORECASE,
)


def independent_description(text: str) -> bool:
    """A simple description may be set aside, never a possible scope change."""
    return bool(
        _DESCRIPTION.fullmatch(text)
        and not _OPERATIVE.search(text)
        and not LEGAL_CHANGE.search(text)
        and not _CROSS_SENTENCE.search(text)
        and not _REACHES_OTHER_RULE.search(text)
        and not _PROCEDURE_DEPENDENCY.search(text)
        and complete_finite_test(text[:-1])
    )


def _simple_actor(text: str) -> bool:
    return not _MATRIX_CUE.search(" ".join(text.split(maxsplit=1)[1:]))


def _plain_bearer(text: str) -> bool:
    return permission_bearer(text) and _simple_actor(text)


def _identified_bearer(frame: TemporalFrame) -> bool:
    return bool(frame.actor and _plain_bearer(frame.actor.text))


def _named_authority(words: str, *, supplemental: bool) -> bool:
    title = words.split()[1:]
    if not supplemental and not title[-1][0].isupper():
        return False
    return all(
        word[0].isupper()
        or word.casefold() in _TITLE_WORDS
        or supplemental
        and word.casefold() in _AUTHORITY_DESCRIPTORS
        or supplemental
        and word == title[-1]
        for word in title
    ) and not _PROCEDURE_DEPENDENCY.search(words)


@dataclass(frozen=True, slots=True)
class ActionScope:
    wording: Passage
    first: TemporalFrame
    second: TemporalFrame | None
    unresolved: Passage | None = None
    handoff: bool = False

    @property
    def frames(self) -> tuple[TemporalFrame, ...]:
        return (self.first, self.second) if self.second is not None else (self.first,)

    def evidence(self) -> tuple[Passage, ...]:
        return tuple(
            piece
            for frame in self.frames
            for piece in (
                frame.wording,
                *frame.effect,
                *((frame.trigger,) if frame.trigger else ()),
                *((frame.timing.wording, frame.timing.event) if frame.timing else ()),
            )
        ) + ((self.unresolved,) if self.unresolved else ())


def _procedural_handoff(passage: Passage) -> ActionScope | None:
    match = _HANDOFF.fullmatch(passage.text)
    if match is None:
        return None
    pieces = Capture(passage, match)
    actor = _ACTOR_CONDITION.split(match["actor"], maxsplit=1)[0]
    if (
        not _plain_bearer(actor)
        or MODAL_VERB.search(match["actor"])
        or _REACHES_OTHER_RULE.search(
            SECTION_CITATION.sub("", SUBSECTION_CITATION.sub("", match["actor"]))
        )
        or (not match["comma"] and not match["procedure"].lower().startswith("appeal"))
        or not _named_authority(match["authority"], supplemental=bool(match["comma"]))
        or _PROCEDURE_DEPENDENCY.search(match["procedure"])
        or MODAL_VERB.search(match["procedure"])
    ):
        return None
    timing = timing_phrase(pieces["time"]) if match["time"] else None
    authority_timing = (
        timing_phrase(pieces["power_time"]) if match["power_time"] else None
    )
    if (match["time"] and timing is None) or (
        match["power_time"] and authority_timing is None
    ):
        return None
    first = passage.slice(0, match.end("procedure"))
    primary = (pieces["lead"], pieces["procedure"]) if timing else (first,)
    acts: tuple[Passage, ...]
    if authority_timing:
        acts = (pieces["power"], pieces["remedy"])
    else:
        acts = (passage.slice(match.start("power"), match.end("remedy")),)
    return ActionScope(
        passage,
        TemporalFrame(first, primary, None, timing, "permit", False),
        TemporalFrame(
            pieces["relative"],
            (pieces["authority"], *acts),
            pieces["procedure"],
            authority_timing,
            "permit",
            False,
        ),
        handoff=True,
    )


def _recipient_handoff(passage: Passage) -> ActionScope | None:
    # The overt transfer identifies the recipient. The relative clause needs
    # separate evidence that its action relates to the transferred matter.
    matches = tuple(_RELATIVE_MODAL.finditer(passage.text))
    if len(matches) != 1:
        return None
    (relative,) = matches
    before = passage.slice(0, relative.start())
    supplemental = before.text.endswith(",")
    if supplemental:
        before = before.slice(0, -1)
    first = temporal_frame(before, delimited=True)
    if not first or first.mode not in {"permit", "require"} or not first.action:
        return None
    if (
        not _identified_bearer(first)
        or not (transfer := _TRANSFER.fullmatch(first.action.text))
        or _PROCEDURE_DEPENDENCY.search(first.action.text)
        or _RECIPIENT_ATTACHMENT.search(transfer["recipient"])
        or not _plain_bearer(transfer["recipient"])
    ):
        return None
    recipient = Capture(first.action, transfer)["recipient"]
    relative_wording = passage.slice(relative.start(), -1)
    # The split occurs at the modal in the relative wording, before any punctuation.
    predicate = relative_wording.slice(len(relative[0].split()[0]))
    second = temporal_frame(predicate, delimited=True, inherited_actor=recipient)
    linked = _AFTER_TRANSFER.match(predicate.text)
    if (
        not second
        or not second.action
        or second.mode not in {"permit", "require", "prohibit"}
        or _REACHES_OTHER_RULE.search(second.action.text)
        or not (
            linked
            or supplemental
            and _SINGULAR_PAYLOAD.search(transfer["payload"])
            and _TRANSFER_OBJECT.match(second.action.text)
        )
    ):
        return None
    return ActionScope(
        passage,
        first,
        replace(second, wording=relative_wording, trigger=first.action),
        handoff=True,
    )


def action_scope(passage: Passage) -> ActionScope | None:
    text = passage.text
    if (
        len(text) > MAX_RULE_CHARACTERS
        or not text.endswith(".")
        or _QUOTES.search(text)
    ):
        return None
    if handoff := _procedural_handoff(passage) or _recipient_handoff(passage):
        return handoff
    joins = tuple(_JOINS.finditer(text))
    if len(joins) != 1:
        return None
    (join,) = joins
    left, right = passage.slice(0, join.start()), passage.slice(join.end())
    # A lead-in on the first action could also govern the second action.
    first = temporal_frame(left, delimited=True)
    if (
        first is None
        or (first.actor is not None and not _simple_actor(first.actor.text))
        or first.trigger
        or first.mode == "state"
        or (first.timing and first.timing.wording.start < first.effect[0].start)
    ):
        return None
    if _REACHES_OTHER_RULE.search(right.text):
        return None
    if second := temporal_frame(right):
        if (
            (second.actor is not None and not _simple_actor(second.actor.text))
            or second.mode == "state"
            or (
                join[0].startswith(",")
                and second.timing
                and second.timing.wording.start > second.effect[-1].start
            )
        ):
            return None
        return ActionScope(passage, first, second)
    if (
        join[0].startswith(";")
        and (trailing := _TRAILING_TEST.fullmatch(right.text))
        and _CONCRETE_ACTION.search(trailing["action"])
        and complete_simple_test(trailing["test"])
        and not re.search(r"\b(?:and|or|nor)\b", trailing["test"], re.I)
        and (
            second := temporal_frame(Capture(right, trailing)["action"], delimited=True)
        )
        and second.mode != "state"
        and _identified_bearer(second)
    ):
        second = replace(
            second, wording=right, trigger=Capture(right, trailing)["guard"]
        )
        return ActionScope(passage, first, second)
    # An affirmative duty with its own opening test can be withheld locally
    # when the grouping of that test is unknown.
    match = _MIXED_TEST.fullmatch(right.text)
    if (
        match
        and {
            term.casefold()
            for term in re.findall(r"\b(?:and|or)\b", match["test"], re.I)
        }
        == {"and", "or"}
        and _CONCRETE_ACTION.search(match["action"])
        and (second := temporal_frame(Capture(right, match)["action"], delimited=True))
        and second.mode == "require"
        and _identified_bearer(second)
    ):
        return ActionScope(passage, first, None, right)
    return None


def action_scopes(source: Source) -> tuple[ActionScope, ...]:
    if not (_JOINS.search(source.text) or _RELATIVE_MODAL.search(source.text)):
        return ()
    _, parts = numbered_parts(source)
    regions = (
        tuple(
            part.clause
            for part in parts
            if not (part.qualification or part.overrides or part.wider)
        )
        if parts
        else sentence_regions(source.text)
    )
    return tuple(scope for region in regions if (scope := action_scope(region)))


def independent_actions(source: Source) -> tuple[TemporalFrame | Passage, ...]:
    """Isolate a possible observation from complete neighboring rules."""
    if "may" not in source.text.casefold():
        return ()
    regions = sentence_regions(source.text)
    if len(regions) < 2 or numbered_parts(source)[1]:
        return ()
    result: list[TemporalFrame | Passage] = []
    has_action = has_withheld = False
    for region in regions:
        if (
            len(region.text) > MAX_RULE_CHARACTERS
            or _QUOTES.search(region.text)
            or _CROSS_SENTENCE.search(region.text)
            or _REACHES_OTHER_RULE.search(region.text)
        ):
            return ()
        if frame := temporal_frame(region):
            if frame.mode != "state" and not _identified_bearer(frame):
                return ()
            result.append(frame)
            has_action |= frame.mode != "state"
        elif (
            (observation := _OBSERVATION.fullmatch(region.text))
            and len(MODAL_VERB.findall(region.text)) == 1
            and not _PROCEDURE_DEPENDENCY.search(region.text)
            and possible_observation(observation["subject"], observation["predicate"])
        ):
            result.append(region)
            has_withheld = True
        else:
            return ()
    return tuple(result) if has_action and has_withheld else ()


def _match_frame(
    root: Node,
    frame: TemporalFrame,
    nodes: dict[str, Node],
    anchor: Callable[[Passage], Anchor],
    antecedent: str | None,
) -> tuple[str, str | None] | None:
    words = tuple(anchor(part) for part in frame.effect)
    target: Node = root
    if frame.trigger:
        event = (anchor(frame.trigger),)
        if (
            not isinstance(root, Conditional)
            or root.otherwise is not None
            or root.anchors != (anchor(frame.wording),)
        ):
            return None
        test = nodes[root.condition.to]
        if (
            not isinstance(test, Atom)
            or test.anchors != event
            or root.condition.anchors != event
        ):
            return None
        expected = (*words, anchor(frame.timing.wording)) if frame.timing else words
        if root.then.anchors != expected:
            return None
        if antecedent and not any(
            link.anchors == event
            and isinstance(reference := nodes[link.to], Reference)
            and reference.anchors == event
            and reference.target is not None
            and reference.target.anchors == event
            and reference.target.to == antecedent
            for link in test.references
        ):
            return None
        target = nodes[root.then.to]

    timing_id = None
    if frame.timing:
        if (
            not isinstance(target, Qualified)
            or len(target.modifiers) != 1
            or target.anchors != (anchor(frame.wording),)
        ):
            return None
        (link,) = target.modifiers
        modifier = nodes[link.to]
        wording = (anchor(frame.timing.wording),)
        reference_event = (anchor(frame.timing.event),)
        if (
            not isinstance(modifier, TemporalModifier)
            or modifier.relation != frame.timing.relation
            or modifier.anchors != wording
            or link.anchors != wording
            or target.target.anchors != words
            or modifier.event.anchors != reference_event
            or nodes[modifier.event.to].anchors != reference_event
        ):
            return None
        timing_id = modifier.id
        target = nodes[target.target.to]

    if (
        isinstance(target, Effect)
        and target.mode == frame.mode
        and target.anchors == words
    ):
        return target.id, timing_id
    return None


def check_action_scope(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> tuple[frozenset[str], tuple[tuple[int, int], ...]]:
    scopes = action_scopes(source)
    independent = independent_actions(source)
    if not (scopes or independent):
        return frozenset(), ()
    offsets = [0]
    for char in source.text:
        offsets.append(offsets[-1] + len(char.encode()))

    def anchor(passage: Passage) -> Anchor:
        return Anchor(
            source_id=source.id,
            start=offsets[passage.start],
            end=offsets[passage.start + len(passage.text)],
        )

    def contains(outer: Anchor, inner: Anchor) -> bool:
        return (
            outer.source_id == inner.source_id
            and outer.start <= inner.start < inner.end <= outer.end
        )

    def reject() -> None:
        raise CompilerError(
            Diagnostic(
                "EVIDENCE_SCOPE",
                "Keep each separate operative action, its legal force and its own scope on its own rule.",
                source_id=source.id,
            )
        )

    def touching(extent: Anchor) -> set[str]:
        return {
            node.id
            for node in artifact.nodes
            if isinstance(node, Effect)
            and any(
                a.source_id == source.id
                and a.start < extent.end
                and extent.start < a.end
                for a in node.anchors
            )
        }

    by_id = {node.id: node for node in artifact.nodes}
    roots = tuple(by_id[key] for key in artifact.roots)
    issues = tuple(a for root in roots if isinstance(root, Issue) for a in root.anchors)
    claimed_timing = set()
    local_warnings = []
    for scope in scopes:
        extent = anchor(scope.wording)
        if any(contains(a, extent) for a in (*excluded, *issues)):
            continue
        matched = set()
        first_owner = None
        for frame in scope.frames:
            for root in roots:
                if result := _match_frame(
                    root, frame, by_id, anchor, first_owner if scope.handoff else None
                ):
                    effect_id, timing_id = result
                    matched.add(effect_id)
                    if timing_id is not None:
                        claimed_timing.add(timing_id)
                    if first_owner is None:
                        first_owner = root.id
                    break
            else:
                # Borrowed evidence in a handoff must retain its antecedent.
                if scope.handoff or not any(
                    contains(a, anchor(frame.wording)) for a in issues
                ):
                    reject()
        if touching(extent) != matched or (
            scope.unresolved
            and not any(contains(a, anchor(scope.unresolved)) for a in issues)
        ):
            reject()
        if scope.unresolved:
            warning = anchor(scope.unresolved)
            local_warnings.append((warning.start, warning.end))
    for item in independent:
        if isinstance(item, TemporalFrame):
            extent = anchor(item.wording)
            if any(contains(a, extent) for a in (*excluded, *issues)):
                continue
            for root in roots:
                if result := _match_frame(root, item, by_id, anchor, None):
                    if touching(extent) != {result[0]}:
                        reject()
                    if result[1] is not None:
                        claimed_timing.add(result[1])
                    break
            else:
                reject()
            continue
        extent = anchor(item)
        if any(contains(a, extent) for a in (*excluded, *issues)):
            continue
        candidates = tuple(by_id[key] for key in touching(extent))
        if not (
            len(candidates) == 1
            and isinstance(observation := candidates[0], Effect)
            and observation.mode == "state"
            and any(contains(a, anchor(item.slice(0, -1))) for a in observation.anchors)
        ):
            reject()
    return frozenset(claimed_timing), tuple(local_warnings)
