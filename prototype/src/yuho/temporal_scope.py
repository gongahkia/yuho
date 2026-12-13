"""Bounded normative clauses with separately recoverable trigger and timing spans."""

import re
from dataclasses import dataclass
from typing import cast

from .ast import (
    Artifact,
    Atom,
    Conditional,
    Effect,
    EnrichedArtifact,
    Issue,
    Qualified,
    TemporalModifier,
    TemporalRelation,
)
from .citations import SECTION_CITATION, SUBSECTION_CITATION
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS, MAX_SCOPE_BLOCKS
from .modal import (
    EXPRESS_POWER,
    EffectMode,
    complete_finite_test,
    declared_state,
    effect_mode,
    factual_cause,
    passive_effect_mode,
    permission_bearer,
    reported_bearer,
    scoped_may_observation,
    unresolved_active_may,
    written_authority_mode,
)
from .numbered_scope import numbered_parts
from .quantity_wording import DURATION_UNIT_WORDING, NUMBER_WORDING
from .record_scope import record_body
from .rule_passage import Capture, Passage
from .source import Anchor, Source

_WORD = r"[^\W\d_][\w’'‑-]*"
_BEARER = rf"(?:(?:the|an?|each|every|any|no)(?:\s+{_WORD}){{1,12}}|{_WORD})"
_COPULA = (
    r"(?:is|are)\s+(?:required\s+to|legally\s+bound\s+to|under\s+a\s+duty\s+to|"
    r"entitled\s+to|at\s+liberty\s+to|permitted\s+to|authorized\s+to|"
    r"authorised\s+to|prohibited\s+from|forbidden\s+to)"
)
_FORCE = rf"(?:(?:must|shall|may)(?:\s+not)?|{_COPULA}|{EXPRESS_POWER})"
_NORM = re.compile(
    rf"(?P<actor>{_BEARER})\s+(?P<force>{_FORCE})\s+(?P<action>.+)",
    re.IGNORECASE | re.DOTALL,
)
_INTERRUPTED = re.compile(
    rf"(?P<head>(?P<actor>{_BEARER})\s+(?P<force>{_FORCE})),\s*"
    r"(?P<time>[^,]+),\s*(?P<action>[^,]+)",
    re.I,
)
_INHERITED_NORM = re.compile(
    rf"(?P<force>{_FORCE})\s+(?P<action>.+)", re.IGNORECASE | re.DOTALL
)
_INHERITED_INTERRUPTION = re.compile(
    rf"(?P<head>(?P<force>{_FORCE})),\s*(?P<time>[^,]+),\s*(?P<action>[^,]+)", re.I
)
_TRIGGER = re.compile(
    r"(?:if|when|where|once|on|upon)\s+(?P<event>.+)", re.IGNORECASE | re.DOTALL
)
_NOMINAL_TRIGGER = re.compile(
    r"(?:\w+ing|(?:(?:the|a|its|their)\s+)?(?:receipt|service|delivery|filing|"
    r"publication|submission|presentation|issue|return|registration|withdrawal)\b)",
    re.I,
)
# A comma inside a determiner-led nominal series does not close the condition.
_SERIES_ITEM = (
    rf"(?!(?:and|or|nor|is|are|was|were|has|have|if|when|where|"
    rf"unless|except|may|must|shall)\b){_WORD}"
)
_SERIES_DETERMINER = r"(?:the|an?|any|each|every|such)"
_SERIES_MEMBER = rf"(?:{_SERIES_DETERMINER}\s+)?{_SERIES_ITEM}"
_NOMINAL_SERIES_WORDING = (
    rf"{_SERIES_DETERMINER}\s+{_SERIES_ITEM}"
    rf"(?:\s*,\s*{_SERIES_MEMBER}){{1,8}}(?:\s*,\s*|\s+)"
    rf"(?:and|or)\s+{_SERIES_MEMBER}\b"
)
_NOMINAL_SERIES = re.compile(rf"\b{_NOMINAL_SERIES_WORDING}", re.I)
_FRONTED_TRIGGER = re.compile(r"(?:if|where|when|once|on|upon|after)\b", re.I)
_DIRECTION = r"(?:no|not)\s+later\s+than|before|after|until|during"
_TIMING = re.compile(
    rf"(?P<relation>{_DIRECTION}|by)\s+(?P<event>.+)", re.IGNORECASE | re.DOTALL
)
_WINDOW = re.compile(
    rf"within\s+(?:{NUMBER_WORDING})\s+"
    rf"(?:(?:clear|calendar|business|working)\s+)?(?:{DURATION_UNIT_WORDING})"
    r"\s+(?:after|before|from|of)\s+(?P<event>.+)",
    re.IGNORECASE | re.DOTALL,
)
_BY_EVENT = re.compile(
    r"(?:the\s+(?:time|end|close|expiry|start|beginning|date)\b|midnight\b|noon\b|"
    r"\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\b)",
    re.I,
)
_TIME_START = re.compile(
    rf"\b(?:(?:{_DIRECTION}|within)\b|by\s+(?={_BY_EVENT.pattern}))", re.I
)
_SENTENCE_END = re.compile(r"\.(?=\s|$)")
_TRIGGER_COMMA = re.compile(r"\s*,")
_ACTOR_CUE = re.compile(
    r"\b(?:and|or|not|shall|may|must|if|when|where|before|after|during|who|which|that|subject)\b",
    re.I,
)
_DEPENDENT = re.compile(
    r"\b(?:except|unless|provided|otherwise|despite|notwithstanding|subject\s+to|"
    r"as\s+the\s+case\s+may\s+be|the\s+(?:foregoing|preceding|former|latter)|"
    r"under\s+this\s+(?:section|subsection)|in\s+either\s+case|"
    r"only\s+if|whether|whichever|respectively|any\s+other\s+case)\b",
    re.I,
)
_DEICTIC_TIME = re.compile(
    r"(?:then|now|thereafter|earlier|later|today|tomorrow)\Z", re.I
)
_EMBEDDED = re.compile(
    r"\b(?:who|which|that|whose|whom|when|how|what|whether|if|on\s+being|while)\b",
    re.I,
)
_DISJUNCTION = re.compile(r"\b(?:and|or|nor)\b", re.I)
_INCOMPLETE = re.compile(
    r"\b(?:a|an|the|and|or|of|by|to|in|at|for|on|than|as|that|has|is|are|be|been)\Z",
    re.I,
)
_INSTITUTION = re.compile(
    r"\b(?:court|tribunal|judge|magistrate|registrar|minister|commissioner|authority|board|committee)\Z",
    re.I,
)
_FACTUAL = re.compile(
    r"(?:happen|occur|exist|arise|become|fail|break|deteriorate|contain|include|"
    r"have|seem|appear|remain|last|develop|suffer|expire|"
    r"(?:come\s+into\s+|cease\s+to\s+have\s+)(?:force|effect))\b",
    re.I,
)
_PASSIVE = re.compile(
    r"be\s+(?:\w+(?:ed|en)|made|set|held|kept|sent|given|taken|shown|put|read|sought|paid)\b",
    re.I,
)
_LINKABLE_PASSIVE_PERMISSION = re.compile(
    r"be\s+(?:admitted|given|produced|received|used)\s+(?:in|as)\s+evidence\b", re.I
)
_DIRECT_OBJECT = re.compile(
    rf"{_WORD}\s+(?:the|an?|any|each|every|this|its|their|such)\s+\S", re.I
)
_PROCEDURAL_APPEAL = re.compile(
    rf"appeal(?:\s+in\s+writing)?\s+to\s+the(?:\s+{_WORD}){{0,4}}\s+"
    r"(?:court|judge|magistrate|minister|tribunal|board|authority)\b\Z",
    re.I,
)
_OBJECT_PARTICIPLE = re.compile(
    r"\b(?:\w+(?:ed|ing)|made|sent|filed|given|held|kept|read|seen|taken|shown)\b",
    re.I,
)
_OBJECT_ATTACHMENT = re.compile(r"\b(?:of|for|in|from|to|under|by)\b", re.I)
_DETERMINER = r"the|an?|its|his|her|their|such|this|that"
_ARGUMENT_WORD = rf"(?!(?:of|for|in|from|to|under|by|with|on)\b){_WORD}"
_NOMINAL_ARGUMENT = rf"(?:{_DETERMINER})(?:\s+{_ARGUMENT_WORD}){{1,6}}"
# These written argument structures supply a governor for the final PP.
# Force recognition itself does not use this vocabulary.
_ACTIVE_COMPLEMENT = re.compile(
    rf"(?:(?:attach|deliver|give|hand|provide|furnish|return|send|submit|supply|transmit)"
    rf"\s+{_NOMINAL_ARGUMENT}\s+to"
    rf"|(?:deposit|file|lodge|serve)\s+{_NOMINAL_ARGUMENT}\s+with)"
    rf"\s+{_NOMINAL_ARGUMENT}",
    re.I,
)
_PASSIVE_AGENT = re.compile(rf"by\s+{_NOMINAL_ARGUMENT}", re.I)
_INFINITIVE = re.compile(rf"\bto\s+(?!(?:{_DETERMINER})\b){_WORD}", re.I)
_PREMODIFIER = re.compile(rf"\b(?:{_DETERMINER})\s+\Z", re.I)
_TIME_CLAUSE = re.compile(
    rf"(?:the|an?|either|each|any|its|his|her|their)\s+{_WORD}"
    rf"(?:\s+{_WORD}){{0,4}}?\s+(?:is|are|has|have|ends?|starts?|"
    r"begins?|leaves?|arrives?|expires?)\b",
    re.I,
)
_CLOCK_BOUNDARY = frozenset(("noon", "midnight", "dawn", "sunset"))


@dataclass(frozen=True, slots=True)
class Timing:
    wording: Passage
    event: Passage
    relation: TemporalRelation


@dataclass(frozen=True, slots=True)
class TemporalFrame:
    wording: Passage
    effect: tuple[Passage, ...]
    trigger: Passage | None
    timing: Timing | None
    mode: EffectMode
    copular: bool
    action: Passage | None = None
    actor: Passage | None = None

    @property
    def scoped(self) -> bool:
        return self.trigger is not None or self.timing is not None or self.copular


def _plain_event(text: str, *, compact: bool = False) -> bool:
    return bool(
        (
            len(text.split()) >= 2
            or text.casefold() in _CLOCK_BOUNDARY
            or (compact and re.fullmatch(_WORD, text) and not _DEICTIC_TIME.match(text))
        )
        and not _INCOMPLETE.search(text)
        and not _DEPENDENT.search(text)
        and not (re.search(r"\band\b", text, re.I) and re.search(r"\bor\b", text, re.I))
        and not re.search(
            r"\b(?:shall|must|may|will|except|if|when|where)\b|[;:?!]", text, re.I
        )
    )


def timing_phrase(part: Passage) -> Timing | None:
    if (match := _WINDOW.fullmatch(part.text)) and _single_time_event(match["event"]):
        return Timing(part, Capture(part, match)["event"], "within")
    match = _TIMING.fullmatch(part.text)
    if not match or not _single_time_event(match["event"]):
        return None
    cue = match["relation"].casefold().split()
    relation = "no_later_than" if len(cue) == 3 else cast(TemporalRelation, cue[0])
    if relation == "by" and not _BY_EVENT.match(match["event"]):
        return None
    if relation == "before" and permission_bearer(match["event"]):
        # A hearing before a decision-maker does not date the hearing.
        return None
    return Timing(part, Capture(part, match)["event"], relation)


def _single_time_event(text: str) -> bool:
    return _plain_event(text, compact=True) and not _DISJUNCTION.search(text)


def _force(
    actor: str, cue: str, body: str, *, qualified: bool = False
) -> EffectMode | None:
    cue = " ".join(cue.casefold().split())
    if (
        _ACTOR_CUE.search(actor)
        or _INCOMPLETE.search(body)
        or not re.match(rf"{_WORD}\b", body)
    ):
        return None
    # An unlabelled passive patient supplies no evidence about who must act.
    if (
        re.fullmatch(_WORD, actor)
        and len(actor) > 1
        and not (
            cue in {"must", "must not", "shall", "shall not"} and _PASSIVE.match(body)
        )
    ):
        return None
    if cue.startswith(("is ", "are ")):
        if re.match(r"no\b", actor, re.I):
            return None
        if declared_state(f"{actor} {cue} {body}"):
            return "state"
        if "prohibited" in cue or "forbidden" in cue:
            return "prohibit"
        if "required" in cue or "bound" in cue or "duty" in cue:
            return "require"
        return "permit"
    if cue.startswith(("has ", "have ")):
        return written_authority_mode(actor, cue, body)
    if reported_bearer(actor):
        return "state"
    if cue in {"may", "may not"}:
        if _FACTUAL.match(body) or factual_cause(actor, body):
            if (
                cue == "may"
                and not re.match(r"no\b", actor, re.I)
                and not re.match(r"have\s+to\b", body, re.I)
            ):
                return "state"
            return None
        if re.match(r"be\b", body, re.I):
            return (
                passive_effect_mode(actor, cue, body)
                if _LINKABLE_PASSIVE_PERMISSION.match(body)
                else (
                    "state"
                    if cue == "may" and effect_mode(actor, cue, body) == "state"
                    else None
                )
            )
        if qualified and (authority := written_authority_mode(actor, cue, body)):
            return authority
        if unresolved_active_may(actor, body) or not (
            _INSTITUTION.search(actor)
            or _DIRECT_OBJECT.match(body)
            or _PROCEDURAL_APPEAL.fullmatch(body)
        ):
            return None
        if re.match(r"no\b", actor, re.I):
            return "prohibit" if cue == "may" else None
        return "prohibit" if cue == "may not" else "permit"
    if re.match(r"be\b", body, re.I) and not _PASSIVE.match(body):
        return None
    if re.match(r"have\s+(?:been|had|to)\b", body, re.I):
        return None
    if cue.startswith("shall") and _FACTUAL.match(body):
        return None
    return effect_mode(actor, cue, body)


def _opaque_action(text: str) -> bool:
    bare = SECTION_CITATION.sub("citation", SUBSECTION_CITATION.sub("citation", text))
    if "," in bare:
        # Strip only the punctuation internal to the nominal series for this
        # boundary check. The effect still cites the original wording.
        if re.search(r"\band\b", bare, re.I) and re.search(r"\bor\b", bare, re.I):
            return False
        bare = _NOMINAL_SERIES.sub("the items", bare)
    return not (
        _DEPENDENT.search(bare)
        or re.search(
            r"[,:;!?—–()]|\b(?:may|must|shall|need\s+not|cannot|if|when|where|once|is\s+to\s+be)\b",
            bare,
            re.I,
        )
        or _INCOMPLETE.search(bare)
    )


def action_allows_trailing_time(text: str, timing: Timing) -> bool:
    if _EMBEDDED.search(text) or _DISJUNCTION.search(text) or _INFINITIVE.search(text):
        return False
    if passive := _PASSIVE.match(text):
        tail = text[passive.end() :].strip()
    else:
        tail = " ".join(text.split(maxsplit=1)[1:])
    # Distinguish an adjective within a noun phrase from a reduced relative
    # such as "the copy filed before the hearing".
    for part in _OBJECT_PARTICIPLE.finditer(tail):
        if not _PREMODIFIER.search(tail[: part.start()]):
            return False
        follows = tail[part.end() :].lstrip()
        if not permission_bearer(part[0]) and (
            not follows or _OBJECT_ATTACHMENT.match(follows)
        ):
            return False
    if not _OBJECT_ATTACHMENT.search(tail):
        return True
    return bool(
        (
            passive
            and _PASSIVE_AGENT.fullmatch(tail)
            or _ACTIVE_COMPLEMENT.fullmatch(text)
        )
        and (
            timing.relation in {"within", "no_later_than"}
            or _TIME_CLAUSE.match(timing.event.text)
        )
    )


def _leading_scope_comma(text: str) -> int:
    if _FRONTED_TRIGGER.match(text):
        start = 0
        for series in _NOMINAL_SERIES.finditer(text):
            if (comma := text.find(",", start, series.start())) >= 0:
                return comma
            start = series.end()
        return text.find(",", start)
    return text.find(",")


def temporal_frame(
    passage: Passage, *, delimited: bool = False, inherited_actor: Passage | None = None
) -> TemporalFrame | None:
    text = passage.text
    if (
        not (delimited or text.endswith("."))
        or not 8 <= len(text) <= MAX_RULE_CHARACTERS
        or _DEPENDENT.search(text)
    ):
        return None
    body = passage.slice(0, -1) if text.endswith(".") else passage
    if re.search(r"\n\s*\n|[.;!?]", body.text):
        return None
    trigger = None
    complete_trigger = False
    timing = None
    effect: tuple[Passage, ...]
    if "," in body.text and (separator := _leading_scope_comma(body.text)) >= 0:
        first = body.slice(0, separator)
        if leading := _TRIGGER.fullmatch(first.text):
            nominal = first.text.split(maxsplit=1)[0].casefold() in {"on", "upon"}
            if not _plain_event(leading["event"]) or (
                nominal and not _NOMINAL_TRIGGER.match(leading["event"])
            ):
                return None
            trigger = first
            event = _NOMINAL_SERIES.sub("the items", leading["event"])
            complete_trigger = nominal or complete_finite_test(event)
            if "," in first.text and not complete_trigger:
                return None
        elif (
            after := re.match(r"after\s+", first.text, re.IGNORECASE)
        ) and _plain_event(first.text[after.end() :]):
            trigger = first
            complete_trigger = True
        else:
            timing = timing_phrase(first)
        if trigger or timing:
            body = body.slice(separator + 1)
    ordinary, interruption = (
        (_INHERITED_NORM, _INHERITED_INTERRUPTION)
        if inherited_actor is not None
        else (_NORM, _INTERRUPTED)
    )
    if interrupted := interruption.fullmatch(body.text):
        parts = Capture(body, interrupted)
        if timing is not None or (timing := timing_phrase(parts["time"])) is None:
            return None
        effect = parts["head"], parts["action"]
        action = parts["action"]
        actor = inherited_actor if inherited_actor is not None else parts["actor"]
        cue = parts["force"]
    elif match := ordinary.fullmatch(body.text):
        parts = Capture(body, match)
        actor = inherited_actor if inherited_actor is not None else parts["actor"]
        cue, action = parts["force"], parts["action"]
        effect = (body,)
        if candidates := list(_TIME_START.finditer(action.text)):
            if timing is not None or len(candidates) > 2:
                return None
            start = candidates[0].start()
            text_before = action.text[:start]
            comma = text_before.rstrip().endswith(",")
            action, tail = (
                action.slice(0, len(text_before.rstrip().rstrip(","))),
                action.slice(start),
            )
            timing = timing_phrase(tail)
            if timing is None or not (
                comma or action_allows_trailing_time(action.text, timing)
            ):
                return None
            if _DISJUNCTION.search(action.text) or _EMBEDDED.search(action.text):
                return None
            effect = (body.slice(0, action.start + len(action.text) - body.start),)
    else:
        return None
    raw_cue = " ".join(cue.text.casefold().split())
    copular = raw_cue.startswith(("is ", "are ", "has ", "have "))
    if raw_cue.startswith(("has ", "have ")) and trigger and not complete_trigger:
        return None
    if not _opaque_action(action.text) or (
        timing is not None and _DISJUNCTION.search(action.text)
    ):
        return None
    predicate = (
        re.sub(r"\Athereupon\s+", "", action.text, count=1, flags=re.I)
        if inherited_actor is not None
        else action.text
    )
    observed = (
        complete_trigger
        and raw_cue == "may"
        and scoped_may_observation(actor.text, predicate)
    )
    mode = (
        "state"
        if observed
        else _force(
            actor.text,
            raw_cue,
            predicate,
            qualified=complete_trigger or timing is not None,
        )
    )
    if mode is None or (
        mode == "state" and (timing is not None or trigger is not None) and not observed
    ):
        return None
    if inherited_actor is not None:
        effect = (inherited_actor, *effect)
    return TemporalFrame(passage, effect, trigger, timing, mode, copular, action, actor)


def sentence_regions(text: str) -> tuple[Passage, ...]:
    body = record_body(text)
    matches = list(_SENTENCE_END.finditer(body.text))
    if not 1 <= len(matches) <= MAX_SCOPE_BLOCKS or matches[-1].end() != len(body.text):
        return ()
    starts = (0, *(match.end() for match in matches[:-1]))
    return tuple(
        body.slice(start, end.end()) for start, end in zip(starts, matches, strict=True)
    )


def frames_for_grounding(source: Source) -> tuple[TemporalFrame, ...]:
    _, parts = numbered_parts(source)
    if parts:
        regions = tuple(
            part.qualification.consequence if part.qualification else part.clause
            for part in parts
        )
    else:
        regions = sentence_regions(source.text)
        if not regions:
            return ()
    frames = tuple(
        frame
        for region in regions
        if (frame := temporal_frame(region)) and frame.scoped
    )
    return frames


def check_temporal_scope(
    artifact: Artifact | EnrichedArtifact,
    source: Source,
    excluded: tuple[Anchor, ...],
    composed_timing: frozenset[str] = frozenset(),
    verified_alternatives: frozenset[str] = frozenset(),
    verified_qualifications: frozenset[Passage] = frozenset(),
    verified_sentences: frozenset[Passage] = frozenset(),
) -> None:
    frames = frames_for_grounding(source)
    modifiers = {
        node.id for node in artifact.nodes if isinstance(node, TemporalModifier)
    }
    if not frames and not modifiers:
        return
    nodes = {node.id: node for node in artifact.nodes}
    roots = [nodes[key] for key in artifact.roots]
    data = source.original_bytes()
    offsets = [0]
    for char in source.text:
        offsets.append(offsets[-1] + len(char.encode()))

    def interval(part: Passage) -> tuple[int, int]:
        return offsets[part.start], offsets[part.start + len(part.text)]

    def covers(anchors: tuple[Anchor, ...], part: Passage) -> bool:
        left, right = interval(part)
        for anchor in anchors:
            if anchor.source_id != source.id or anchor.end <= left:
                continue
            if anchor.start > left and data[left : anchor.start].decode().strip():
                return False
            left = anchor.end
            if left >= right:
                return True
        return False

    def within(
        anchors: tuple[Anchor, ...], part: Passage, *, trailing_comma: bool = False
    ) -> bool:
        left, right = interval(part)
        if trailing_comma and (
            comma := _TRIGGER_COMMA.match(source.text, part.start + len(part.text))
        ):
            right = offsets[comma.end()]
        return all(
            a.source_id == source.id and left <= a.start < a.end <= right
            for a in anchors
        )

    def reject() -> None:
        raise CompilerError(
            Diagnostic(
                "EVIDENCE_SCOPE",
                "Keep the written legal force and temporal wording on the rule they govern.",
                source_id=source.id,
            )
        )

    claimed = set(composed_timing)
    for frame in frames:
        if frame.wording in verified_sentences:
            continue
        # A copular force-only frame can encompass an independently checked
        # exception. A time or trigger relationship still needs its own check.
        if (
            frame.timing is None
            and frame.trigger is None
            and frame.wording in verified_qualifications
        ):
            continue
        if covers(excluded, frame.wording):
            continue
        start, end = interval(frame.wording)
        overlaps = {
            node.id
            for node in artifact.nodes
            if isinstance(node, Effect)
            and any(
                a.source_id == source.id and a.start < end and start < a.end
                for a in node.anchors
            )
        }
        if not overlaps and any(
            isinstance(root, Issue) and covers(root.anchors, frame.wording)
            for root in roots
        ):
            continue
        matched = False
        for root in roots:
            timing_links: list[TemporalModifier] = []
            conditions = []
            while isinstance(root, (Conditional, Qualified)):
                if isinstance(root, Conditional):
                    if root.otherwise is not None:
                        break
                    conditions.append(root.condition)
                    root = nodes[root.then.to]
                else:
                    timing_links.extend(
                        modifier
                        for link in root.modifiers
                        if isinstance(modifier := nodes[link.to], TemporalModifier)
                    )
                    root = nodes[root.target.to]
            if (
                not isinstance(root, Effect)
                or overlaps != {root.id}
                or root.mode != frame.mode
                or not within(root.anchors, frame.wording)
                or not all(covers(root.anchors, part) for part in frame.effect)
            ):
                continue
            if frame.trigger:
                event = frame.trigger.slice(len(frame.trigger.text.split()[0]))
                if not any(
                    within(
                        (test := nodes[link.to]).anchors,
                        frame.trigger,
                        trailing_comma=True,
                    )
                    and (
                        test.id in verified_alternatives
                        or covers(link.anchors, event)
                        and covers(test.anchors, event)
                    )
                    for link in conditions
                ):
                    continue
            if frame.timing:
                extent = frame.timing
                if timing_links:
                    if len(timing_links) != 1 or not (
                        (modifier := timing_links[0]).relation == extent.relation
                        and covers(modifier.anchors, extent.wording)
                        and within(modifier.anchors, extent.wording)
                        and covers(modifier.event.anchors, extent.event)
                        and isinstance(reference := nodes[modifier.event.to], Atom)
                        and covers(reference.anchors, extent.event)
                        and within(reference.anchors, extent.event)
                    ):
                        continue
                    claimed.add(modifier.id)
                elif not covers(root.anchors, extent.wording):
                    continue
            elif timing_links:
                continue
            # A full legacy effect can carry the written timing in its source
            # wording. The check still rejects omitted or reattached timing.
            matched = True
            break
        if not matched:
            reject()
    if modifiers != claimed:
        reject()
