"""Recover one operative rule whose complete wording has a legible scope."""

import re
from dataclasses import dataclass

from .ast import (
    All,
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
)
from .citations import SECTION_CITATION, SUBSECTION_CITATION
from .diagnostics import CompilerError, Diagnostic
from .layout import MAX_RULE_CHARACTERS
from .modal import (
    REPORT_VERB,
    REQUEST_REPORT,
    WRITTEN_BEARER,
    EffectMode,
    complete_interrupted_test,
    complete_simple_test,
    complete_transitive_test,
    effect_mode,
    ordinary_modal_action,
    permission_bearer,
    shared_receipt,
)
from .record_scope import record_body
from .rule_passage import Capture, Passage
from .scope_wording import EVEN_IF
from .source import Anchor, Source

_WORD = r"[^\W\d_][\w’'‐‑-]*"
_DETERMINER = r"(?:the|an?|any|each|every|no)"
_PATIENT = re.compile(
    rf"{_DETERMINER}(?:\s+{_WORD}){{0,5}}\s+"
    r"(?:application|certificate|communication|copy|document|evidence|instrument|"
    r"notice|order|record|report|statement|summons|transcript|warrant)\b",
    re.I,
)
_ACTOR_RELATIVE = re.compile(
    r"\s+(?:who|which|that)\s+(?:is|are|was|were|has|have)\s+", re.I
)
_DOC_RELATIVE = re.compile(
    r"\s+(?:signed|issued|served|made|prepared|recorded|furnished|given|filed)\s+(?:by|under|in)\s+",
    re.I,
)
_MATRIX = re.compile(REPORT_VERB, re.IGNORECASE)
_COMMISSION = re.compile(r"[Tt]he\s+(?:[A-Z][a-z]+\s+)*Commission\Z")
_SUBORDINATE_MODAL = re.compile(
    r"\b(?:as|which|that)\s+may\s+be\s+(?:necessary|required|prescribed|"
    r"specified|authori[sz]ed|approved|permitted|applicable)\b",
    re.I,
)
_MODAL_RULE = re.compile(
    r"(?P<bearer>[^,.;!?]+?)\s+(?P<force>(?:may|must|shall)(?:\s+not)?)"
    r"(?:,\s*(?P<interruption>[^,.;!?]+),\s*|\s+)(?P<action>[^;]+)",
    re.I,
)
_MODAL_END = re.compile(r"\b(?:may|must|shall)(?:\s+not)?\Z", re.I)
_LEGAL_STATUS = re.compile(
    r"(?P<bearer>[^,.;!?]+?)\s+(?:is|are|constitutes?)\s+"
    r"(?P<status>(?:not\s+)?(?:equivalent\s+to\s+\S.+|"
    r"(?:prima\s+facie|conclusive)\s+evidence\s+of\s+\S.+|"
    r"(?:in)?admissible\s+in\s+evidence\b.*))",
    re.I,
)
_LEADING_TEST = re.compile(r"(?P<guard>(?:where|when|if)\s+(?P<test>[^,]+)),\s*", re.I)
_EXCLUSION = re.compile(r"\s+(?P<cue>unless\s+(?P<test>[^,.;!?]+))\Z", re.I)
_LEADING_EXCLUSION = re.compile(r"(?P<cue>unless\s+(?P<test>[^,]+)),\s*", re.I)
_APPLICABILITY_TEST = re.compile(
    r"\s+(?P<guard>in\s+(?:any|a)\s+case\s+where\s+(?P<test>[^,]+))\Z",
    re.I,
)
_REQUEST = re.compile(
    r"(?:at|on|upon)\s+(?:the\s+)?(?:request|application)\s+"
    r"(?:of|by|from)\s+(?:the|an?|any)\s+[^,.;!?]+",
    re.I,
)
_LEADING_REQUEST = re.compile(rf"(?P<guard>{_REQUEST.pattern}),\s*", re.I)
_FAILURE = re.compile(
    rf"{WRITTEN_BEARER}\s+(?:(?:refuses|fails|neglects)\s+or\s+)?"
    rf"(?:refuses|fails|neglects)\s+to\s+{_WORD}\s+\S.+",
    re.IGNORECASE,
)
_REQUEST_VERB = r"(?:issue|make|order|direct|review|revise|set\s+aside|vary)"
_PROCEDURAL_REQUEST = re.compile(
    r"(?P<permission>(?P<actor>(?:(?:the|an?|any|each|every)\s+)?"
    r"(?:(?:public|official|chief|deputy|judicial|registered|energy)\s+){0,2}"
    rf"(?P<role>{_WORD}))(?:\s+concerned)?\s+may\s+"
    r"(?P<verb>apply|appeal)\s+to\s+(?:the|a)\s+"
    r"(?:court|judge|magistrate|tribunal|minister|registrar|commissioner|comptroller|board))"
    r"(?:,\s*(?P<method>by\s+(?:a\s+)?(?:written\s+)?notice(?:\s+of\s+\w+)?),)?"
    rf"\s+(?P<matter>(?:against|for|to\s+{_REQUEST_VERB})\s+[^,]+)",
    re.IGNORECASE,
)
_NESTED_PAIR = re.compile(
    rf"\bto\s+{_REQUEST_VERB}\s+and\s+to\s+{_REQUEST_VERB}\b"
    rf"|\bfor\s+(?:the|that|an?)\s+(?:{_WORD}\s+){{1,4}}to\s+appear"
    rf"(?:\s+before\s+(?:the|a)\s+{_WORD})?\s+and\s+(?:show\s+cause|produce|give|bring)\b"
    r"|\bbe\s+\w+ed\s+or\s+\w+ed\b"
    r"|\b(?:against|of)\s+the\s+\w+(?:tion|sion|ment)\s+or\s+\w+(?:tion|sion|ment)\b",
    re.IGNORECASE,
)
_INTERRUPTED_TEST = re.compile(r"(?:if|when|where)\s+(?P<test>[^,]+)", re.I)
_NAMING = re.compile(
    r"such\s+(?:examination|hearing|inquiry|proceeding|application|evidence|testimony|"
    r"notice|decision|order)\s+is\s+(?:called|known\s+as|referred\s+to\s+as)\s+(?P<name>\S.+)",
    re.I,
)
_ABROGATION = re.compile(
    r"(?:any|the)\s+(?:rule\s+of\s+law\s+or\s+practice|rule\s+of\s+law|"
    r"rule|requirement)\s+(?:whereby|under\s+which|that)\s+"
    r"(?P<description>[^,]+?)\s+is\s+(?:abrogated|repealed|revoked)\Z",
    re.I,
)
_RULE_PREDICATE = re.compile(
    r"\b(?:(?:is|are|was|were)\s+(?:obligatory|required|prohibited|forbidden)|"
    r"(?:requires|prohibits|forbids)\s+\S)",
    re.I,
)
_APPLICATION = re.compile(
    r"(?:this\s+(?:act|part|division|section|subsection)|citation)\s+"
    r"(?:applies|does\s+not\s+apply)\s+to\s+(?P<range>\S.+)",
    re.I,
)
_GUARD_CUE = re.compile(r"(?:(?:in\s+(?:any|a)\s+case\s+)?(?:where|when|if))\s+", re.I)
_EXCEPTION_ACTION = re.compile(
    r"(?:be\s+(?:admitted|disclosed|produced|published|released|served|used)|"
    r"disclose|publish|release|serve|admit|use)\b",
    re.I,
)
_CONTENT_CLAUSE = re.compile(
    r"\b(?:who|whom|whose|which|that|where|when|whether|to\s+be|"
    r"(?:is|are|was|were|has|have))\b",
    re.I,
)
_INFINITIVE = re.compile(rf"\bto\s+(?!{_DETERMINER}\b){_WORD}", re.I)
_METHOD = re.compile(
    r"by\s+(?:means\s+of\s+)?(?:(?:an?|the)\s+)?"
    r"(?:(?:prior|written|sealed|electronic|registered|formal)\s+){0,3}"
    r"(?:direction|instrument|notice|order|regulations?|rules?|warrant)"
    r"(?:\s+(?:made|given|issued)\s+under\s+(?:citation|this\s+(?:act|part|section))"
    r"|\s+of\s+the\s+(?:[A-Z]+\s+){0,5}(?:board|commission|court|tribunal|magistrate|judge|"
    r"minister|registrar|director(?:[-‑]general)?))?\Z",
    re.I,
)
_METHOD_TAIL = re.compile(
    rf"\s+(?:in\s+accordance\s+with\s+(?:citation|this\s+(?:act|part|section)|"
    rf"the\s+(?:(?:{_WORD})\s+){{0,4}}(?:rules|regulations|order))(?:\Z)|{_METHOD.pattern})",
    re.I,
)
_PURPOSE = re.compile(r"(?:for\s+the\s+purpose\s+of|with\s+a\s+view\s+to)\s+\S.+", re.I)
_COMPLEMENT = re.compile(
    r"(?:authori[sz]e|cause|direct|empower|order|permit|require)\b", re.I
)
_DESCRIPTION = re.compile(
    r"\b(?:indicating|setting\s+out|specifying|stating)\s+(?:the\s+(?:manner|form|"
    r"terms|purposes|matters)\b|how\b)",
    re.I,
)
_COORDINATED_CLAUSE = re.compile(
    rf"\b(?:and|or)\s+(?:the|an?|any|each|every|no|it|they|he|she)"
    rf"(?:\s+{_WORD}){{0,8}}?\s+(?:is|are|was|were|has|have|will|ceases?|applies|"
    r"constitutes?|expires?|qualifies|remains?|takes?\s+effect)\b",
    re.I,
)
_CONSENT_TEST = re.compile(
    rf"{_DETERMINER}(?:\s+{_WORD}){{1,4}}\s+"
    r"(?:allows?|authori[sz]es?|approves?|permits?|consents?\s+to)\s+\S.+",
    re.I,
)
_FINITE_TEST = re.compile(
    rf"{_DETERMINER}(?:\s+{_WORD}){{1,10}}\s+"
    r"(?:has|have|was|were|is|are|had)\s+\S.+",
    re.I,
)
_ACTIVE = re.compile(
    r"(?:admit|apply|appoint|approve|authori[sz]e|cause|certify|deliver|direct|"
    r"disclose|enter|exclude|file|forbid|give|grant|inspect|issue|keep|lodge|make|notify|order|"
    r"permit|produce|provide|publish|record|refer|refuse|release|require|retain|"
    r"return|serve|sign|submit|transfer|vary|withhold)\s+\S",
    re.I,
)
_ENTER_PLACE = re.compile(
    rf"enter\s+(?:into\s+)?{_DETERMINER}(?:\s+{_WORD}){{0,5}}\s+"
    r"(?:building|dwelling|house|land|place|premises|property|room)\b",
    re.I,
)
_PASSIVE = re.compile(
    r"be\s+(?:admitted|disclosed|filed|given|issued|made|produced|published|"
    r"recorded|released|retained|served|signed|transferred|used|withheld)\b",
    re.I,
)
_TRAILING_ACTION = re.compile(
    r"(?P<verb>admit|disclose|file|produce|publish|record|release|retain|serve|transfer|use|withhold)"
    r"\s+(?P<object>.+)",
    re.I,
)
_TRAILING_PASSIVE = re.compile(
    r"be\s+(?:admitted(?:\s+in\s+evidence)?|disclosed|filed|produced|published|"
    r"recorded|released|retained|served|transferred|used|withheld)\Z",
    re.I,
)
_CAUSATIVE = re.compile(
    rf"cause\s+(?:{_DETERMINER}(?:\s+{_WORD}){{1,6}}\s+)?to\s+(?=\S)", re.I
)
_ACCIDENTAL = re.compile(
    r"\b(?:accidentally|inadvertently|unintentionally|by\s+mistake|in\s+error)\b", re.I
)
_UNRESOLVED = re.compile(
    r"\b(?:although|but|despite|except|however|if|must|may|notwithstanding|only|"
    r"otherwise|provided|respectively|shall|subject\s+to|unless|when|where|whether)\b",
    re.I,
)
_INCOMPLETE = re.compile(
    r"\b(?:a|an|the|its|their|of|for|to|by|in|under|and|or|with|is|are|be|been|having)\Z",
    re.I,
)
_CITED_SOURCE = re.compile(r"\b(?:this|that)\s+(?:act|part|section|subsection)\b", re.I)
_LEADING_MARK = re.compile(r"^[—–]\s*\([1-9]\d*[A-Z]?\)\s*", re.I)
_UNBALANCED_QUOTING = re.compile(r"""["“”‘«»‹›`]|(?<!\w)'(?=\S)""")


@dataclass(frozen=True, slots=True)
class ProceduralRequest:
    permission: Passage
    matter: Passage
    method: Passage | None
    appeal: bool


@dataclass(frozen=True, slots=True)
class SingleRule:
    wording: Passage
    effect: tuple[Passage, ...]
    mode: EffectMode
    guards: tuple[Passage, ...] = ()
    exception: Passage | None = None
    request: ProceduralRequest | None = None

    def evidence(self) -> tuple[Passage, ...]:
        return tuple(
            p
            for p in (self.wording, *self.effect, *self.guards, self.exception)
            if p is not None
        )


def _without_local_wording(text: str) -> str:
    return _SUBORDINATE_MODAL.sub(
        "qualified",
        SECTION_CITATION.sub("citation", SUBSECTION_CITATION.sub("citation", text)),
    )


def _complete(text: str) -> bool:
    return not (
        _UNRESOLVED.search(text)
        or _INCOMPLETE.search(text)
        or re.search(r"[()/：:;.!?—–]", text)
    )


def _simple_subject(text: str) -> bool:
    words = text.split()
    return bool(
        words
        and len(words) <= 12
        and all(re.fullmatch(_WORD, word) for word in words)
        and not _MATRIX.search(text)
        and not any(re.fullmatch(_DETERMINER, word, re.I) for word in words[1:])
    )


def _bearer(text: str, *, passive: bool) -> bool:
    if passive:
        head, *rest = _DOC_RELATIVE.split(text, maxsplit=1)
        if _PATIENT.fullmatch(head) is None or not _simple_subject(head):
            return False
    else:
        head, *rest = _ACTOR_RELATIVE.split(text, maxsplit=1)
        if not (
            permission_bearer(head) or _COMMISSION.fullmatch(head)
        ) or not _simple_subject(head):
            return False
    return not rest or _complete(_without_local_wording(rest[0]))


def _test(text: str) -> bool:
    wording = _without_local_wording(text)
    return (
        shared_receipt(text) is None
        and _complete(wording)
        and not _COORDINATED_CLAUSE.search(wording)
        and (
            complete_simple_test(wording)
            or _CONSENT_TEST.fullmatch(wording) is not None
            or _FINITE_TEST.fullmatch(wording) is not None
        )
    )


def _trailing_scope(guards: tuple[Passage, ...]) -> bool:
    return any(_APPLICABILITY_TEST.search(" " + guard.text) for guard in guards)


def _legal_status(passage: Passage, guards: tuple[Passage, ...]) -> SingleRule | None:
    if _trailing_scope(guards):
        return None
    if (
        guards
        and (name := _NAMING.fullmatch(passage.text))
        and _complete(name["name"])
        and not _COORDINATED_CLAUSE.search(name["name"])
    ):
        return SingleRule(passage, (passage,), "state", guards)
    if (
        (abrogation := _ABROGATION.fullmatch(passage.text))
        and _complete(_without_local_wording(abrogation["description"]))
        and not _COORDINATED_CLAUSE.search(abrogation["description"])
        and _RULE_PREDICATE.search(abrogation["description"])
        and not _MATRIX.search(abrogation["description"])
    ):
        return SingleRule(passage, (passage,), "state", guards)
    if (
        (application := _APPLICATION.fullmatch(_without_local_wording(passage.text)))
        and (
            passage.text.casefold().startswith("this ")
            or SECTION_CITATION.match(passage.text)
        )
        and _complete(application["range"])
        and not _COORDINATED_CLAUSE.search(application["range"])
    ):
        return SingleRule(passage, (passage,), "state", guards)
    match = _LEGAL_STATUS.fullmatch(passage.text)
    if not match or not _bearer(match["bearer"], passive=True):
        return None
    status = _without_local_wording(match["status"])
    if _complete(status) and not _COORDINATED_CLAUSE.search(status):
        return SingleRule(passage, (passage,), "state", guards)
    return None


def _operative(
    passage: Passage, guards: tuple[Passage, ...], exception: Passage | None
) -> SingleRule | None:
    leading_exception = exception is not None
    body = passage
    if unless := _EXCLUSION.search(passage.text):
        if exception or not _test(unless["test"]):
            return None
        exception = Capture(passage, unless)["cue"]
        body = passage.slice(0, unless.start())
    match = _MODAL_RULE.fullmatch(body.text)
    if match is None:
        return None
    bearer, action, interruption = (
        match["bearer"],
        match["action"],
        match["interruption"],
    )
    concession = EVEN_IF.search(action)
    main_action = action[: concession.start()].rstrip() if concession else action
    if concession and (
        exception
        or not _complete(_without_local_wording(action[concession.end() :]))
        or not action[concession.end() :].strip()
        or _MATRIX.search(main_action)
    ):
        return None
    passive = bool(_PASSIVE.match(action))
    if not (_bearer(bearer, passive=passive) and (passive or _ACTIVE.match(action))):
        return None
    effect: tuple[Passage, ...] = (body,)
    local_test = _INTERRUPTED_TEST.fullmatch(interruption) if interruption else None
    if local_test and not (
        complete_interrupted_test(interruption or "")
        and match["force"].casefold() in {"may", "must", "shall"}
        and not re.match(r"no\b", bearer, re.I)
        and ordinary_modal_action(action)
        and not re.search(r"\b(?:and|or|nor)\b", action, re.I)
    ):
        return None
    local_guard = bool(
        interruption
        and _REQUEST.fullmatch(interruption)
        and _complete(_without_local_wording(interruption))
        or local_test
        and _test(local_test["test"])
    )
    if local_guard:
        pieces = Capture(body, match)
        words = body.slice(0, match.end("force"))
        effect = (words, pieces["action"])
        guards = (*guards, pieces["interruption"])
    if (
        interruption
        and not local_guard
        and not (
            (
                _METHOD.fullmatch(_without_local_wording(interruption))
                or _PURPOSE.fullmatch(interruption)
            )
            and _complete(_without_local_wording(interruption))
        )
    ):
        return None
    screened = _without_local_wording(main_action)
    description = _DESCRIPTION.search(screened)
    if not _complete(screened) or (
        "," in screened
        and (description is None or "," in screened[: description.start()])
    ):
        return None
    if _COORDINATED_CLAUSE.search(screened):
        return None
    mode = effect_mode(bearer, match["force"], screened)
    if mode not in {"permit", "require", "prohibit"}:
        return None
    if mode == "permit" and _ACCIDENTAL.search(body.text):
        return None
    if re.match(r"enter\b", screened, re.I) and not _ENTER_PLACE.match(screened):
        return None
    if re.match(r"cause\b", screened, re.I) and not (
        (cause := _CAUSATIVE.match(screened))
        and (
            _ACTIVE.match(screened[cause.end() :])
            or _PASSIVE.match(screened[cause.end() :])
        )
    ):
        return None
    method = _METHOD_TAIL.search(screened)
    if (
        passive
        and mode == "permit"
        and not (
            method
            or concession
            and _TRAILING_PASSIVE.fullmatch(screened)
            or concession
            and re.fullmatch(r"be\s+made\s+against\s+\S.+", screened, re.I)
            or interruption
            and _METHOD.fullmatch(_without_local_wording(interruption))
        )
    ):
        return None
    if _trailing_scope(guards):
        tail = _TRAILING_ACTION.fullmatch(screened)
        if not (
            _TRAILING_PASSIVE.fullmatch(screened)
            or tail
            and _PATIENT.fullmatch(tail["object"])
            and _simple_subject(tail["object"])
        ):
            return None
    if (
        exception
        and not leading_exception
        and (
            guards
            or interruption
            or not _EXCEPTION_ACTION.match(action)
            or _CONTENT_CLAUSE.search(screened)
            or _INFINITIVE.search(screened)
        )
    ):
        return None
    if not (
        interruption
        or method
        or concession
        or exception
        or _SUBORDINATE_MODAL.search(body.text)
        or _ACTOR_RELATIVE.search(bearer)
        or _DOC_RELATIVE.search(bearer)
        or _COMPLEMENT.match(action)
        or any(
            _CITED_SOURCE.search(guard.text)
            or _REQUEST.fullmatch(guard.text)
            or _APPLICABILITY_TEST.search(" " + guard.text)
            for guard in guards
        )
    ):
        return None
    return SingleRule(passage, effect, mode, guards, exception)


def _procedural_request(test: str, effect: Passage) -> ProceduralRequest | None:
    """One permission to seek relief, even when that relief describes another act."""
    match = _PROCEDURAL_REQUEST.fullmatch(effect.text)
    if not match:
        return None
    actor = match["actor"]
    appeal = match["verb"].casefold() == "appeal"
    matter = _without_local_wording(match["matter"])
    applicant = permission_bearer(actor) or match["role"].casefold() in {
        "transferor",
        "transferee",
        "liquidator",
        "auditor",
    }
    if (
        not applicant
        or effect_mode(actor, "may", effect.text[match.start("verb") :]) != "permit"
        or appeal != bool(re.match(r"against\b", matter, re.IGNORECASE))
        or not _complete(matter)
        or _COORDINATED_CLAUSE.search(matter)
        or _ACCIDENTAL.search(effect.text)
    ):
        return None
    wording = _without_local_wording(test)
    if not _test(test) and not (
        _complete(wording)
        and not _COORDINATED_CLAUSE.search(wording)
        and (complete_transitive_test(wording) or _FAILURE.fullmatch(wording))
    ):
        return None
    parts = Capture(effect, match)
    return ProceduralRequest(
        parts["permission"],
        parts["matter"],
        parts["method"] if match["method"] else None,
        appeal,
    )


def single_rule(region: Passage) -> SingleRule | None:
    if (
        not region.text.endswith(".")
        or len(region.text) > MAX_RULE_CHARACTERS
        or re.search(r"[.;!?]|\n\s*\n", region.text[:-1])
        or _UNBALANCED_QUOTING.search(region.text)
    ):
        return None
    passage = region.slice(0, -1)
    guards: tuple[Passage, ...] = ()
    exception = None
    if front := _LEADING_EXCLUSION.match(passage.text):
        if not _test(front["test"]):
            return None
        exception = Capture(passage, front)["cue"]
        passage = passage.slice(front.end())
    elif leading := _LEADING_TEST.match(passage.text):
        guards = (Capture(passage, leading)["guard"],)
        passage = passage.slice(leading.end())
        report = REQUEST_REPORT.match(passage.text)
        request_body = passage.slice(report.end()) if report else passage
        if procedure := _procedural_request(leading["test"], request_body):
            if report:
                return SingleRule(region, (passage,), "state", guards)
            # A coordinated action may belong to the applicant instead of
            # the requested order. Keep the permission intact in that case.
            remaining = _NESTED_PAIR.sub("pair", procedure.matter.text)
            if re.search(r"\b(?:and|or|nor)\b", remaining, re.IGNORECASE):
                return SingleRule(region, (passage,), "permit", guards)
            return SingleRule(region, (passage,), "permit", guards, request=procedure)
        if not _test(leading["test"]):
            return None
    elif request := _LEADING_REQUEST.match(passage.text):
        guard = Capture(passage, request)["guard"]
        if not _complete(_without_local_wording(guard.text)):
            return None
        guards = (guard,)
        passage = passage.slice(request.end())
    if applicability := _APPLICABILITY_TEST.search(passage.text):
        if not _test(applicability["test"]) or exception:
            return None
        guards = (*guards, Capture(passage, applicability)["guard"])
        passage = passage.slice(0, applicability.start())
    status = _legal_status(passage, guards) if not exception else None
    if frame := status or _operative(passage, guards, exception):
        return SingleRule(
            region, frame.effect, frame.mode, frame.guards, frame.exception
        )
    return None


def selection_rule(source: Source) -> SingleRule | None:
    body = record_body(source.text)
    if mark := _LEADING_MARK.match(body.text):
        body = body.slice(mark.end())
    return single_rule(body)


def check_single_rule(
    artifact: Artifact | EnrichedArtifact, source: Source, excluded: tuple[Anchor, ...]
) -> frozenset[str]:
    if (frame := selection_rule(source)) is None:
        return frozenset()
    offsets = [0]
    for char in source.text:
        offsets.append(offsets[-1] + len(char.encode()))
    raw = source.original_bytes()

    def interval(span: Passage) -> tuple[int, int]:
        return offsets[span.start], offsets[span.start + len(span.text)]

    def covers(anchors: tuple[Anchor, ...], span: Passage) -> bool:
        start, end = interval(span)
        for item in sorted(anchors, key=lambda item: item.start):
            if item.source_id != source.id or item.end <= start:
                continue
            if item.start > start and raw[start : item.start].decode().strip():
                return False
            start = item.end
            if start >= end:
                return True
        return False

    def within(anchors: tuple[Anchor, ...], span: Passage) -> bool:
        start, end = interval(span)
        trailing = source.text[span.start + len(span.text) :].lstrip()[:1]
        return all(
            a.source_id == source.id
            and start <= a.start < end
            and (
                a.end <= end
                or trailing in {".", ","}
                and raw[end : a.end].decode().strip() == trailing
            )
            for a in anchors
        )

    def guard_matches(
        test: Atom | Not, anchors: tuple[Anchor, ...], span: Passage
    ) -> bool:
        cue = _GUARD_CUE.match(span.text)
        predicate = span.slice(cue.end()) if cue else span
        return bool(
            (isinstance(test, Atom) or re.search(r"\bnot\b", predicate.text, re.I))
            and covers(anchors, span)
            and covers(test.anchors, predicate)
            and within(test.anchors, span)
        )

    roots = {node.id: node for node in artifact.nodes}
    if covers(excluded, frame.wording) or any(
        isinstance(root, Issue) and covers(root.anchors, frame.wording)
        for key in artifact.roots
        for root in (roots[key],)
    ):
        return frozenset()

    def scoped_to(anchors: tuple[Anchor, ...], passages: tuple[Passage, ...]) -> bool:
        return all(any(within((item,), span) for span in passages) for item in anchors)

    def matches_guard(node: Conditional) -> bool:
        test = roots[node.condition.to]
        if frame.request and not (
            isinstance(test, Atom) and scoped_to(node.then.anchors, frame.effect)
        ):
            return False
        required = frame.effect
        if len(frame.effect) == 2 and (
            modal := _MODAL_END.search(frame.effect[0].text)
        ):
            required = (frame.effect[0].slice(modal.start()), frame.effect[1])
        if not (
            node.otherwise is None
            and all(covers(node.then.anchors, part) for part in required)
            and scoped_to(node.then.anchors, (*frame.effect, *frame.guards))
            and all(covers(node.condition.anchors, span) for span in frame.guards)
            and scoped_to(node.condition.anchors, frame.guards)
        ):
            return False
        if len(frame.guards) == 1 and isinstance(test, (Atom, Not)):
            return guard_matches(test, node.condition.anchors, frame.guards[0])
        return bool(
            isinstance(test, All)
            and len(frame.guards) == len(test.members)
            and all(
                isinstance(child := roots[link.to], (Atom, Not))
                and guard_matches(child, link.anchors, span)
                for link, span in zip(test.members, frame.guards, strict=True)
            )
        )

    def matches_exception(node: Qualified, effect: Effect, exception: Passage) -> bool:
        if len(node.modifiers) != 1 or node.target.to != effect.id:
            return False
        (link,) = node.modifiers
        modifier = roots[link.to]
        if not (
            isinstance(modifier, ExceptionModifier)
            and modifier.target.to == effect.id
            and covers(modifier.anchors, exception)
            and covers(link.anchors, exception)
            and all(covers(node.target.anchors, part) for part in frame.effect)
            and scoped_to(node.target.anchors, frame.effect)
        ):
            return False
        test = roots[modifier.condition.to]
        predicate = exception.slice(len(exception.text.split()[0]))
        return (
            isinstance(test, Atom)
            and covers(modifier.condition.anchors, predicate)
            and covers(test.anchors, predicate)
            and within(test.anchors, exception)
        )

    def matches_scope(node: Node, effect: Effect) -> bool:
        if frame.guards:
            if not isinstance(node, Conditional) or not matches_guard(node):
                return False
            node = roots[node.then.to]
        if frame.exception is not None:
            return isinstance(node, Qualified) and matches_exception(
                node, effect, frame.exception
            )
        return node.id == effect.id

    effects = [node for node in artifact.nodes if isinstance(node, Effect)]
    if len(effects) == 1 and len(artifact.roots) == 1:
        (effect,) = effects
        if (
            effect.mode == frame.mode
            and all(covers(effect.anchors, part) for part in frame.effect)
            and scoped_to(effect.anchors, frame.effect)
            and matches_scope(roots[artifact.roots[0]], effect)
        ):
            root = roots[artifact.roots[0]]
            if isinstance(root, Conditional) and isinstance(
                roots[root.condition.to], All
            ):
                return frozenset((root.condition.to,))
            return frozenset()
    message = "Keep the complete operative clause, legal force and governing condition on the same rule."
    if request := frame.request:
        message = "Keep one conditional permission to apply or appeal. Requested relief is not an independent effect."
        root = roots[artifact.roots[0]]
        if isinstance(root, Conditional):
            # A complete root quotation cannot supply words missing from a branch or link.
            for role, part, link in (
                ("trigger", frame.guards[0], root.condition),
                ("applicant and authority", request.permission, root.then),
                ("filing method", request.method, root.then),
                (
                    "appeal terms" if request.appeal else "relief sought",
                    request.matter,
                    root.then,
                ),
            ):
                if not part:
                    continue
                words = part
                if link == root.condition and (cue := _GUARD_CUE.match(part.text)):
                    words = part.slice(cue.end())
                if not covers(link.anchors, part) or not covers(
                    roots[link.to].anchors, words
                ):
                    start, end = interval(part)
                    message = f"Keep the complete {role} in bytes [{start}, {end}) with the permission, including its link."
                    break
    raise CompilerError(
        Diagnostic(
            "EVIDENCE_SCOPE",
            message,
            source_id=source.id,
        )
    )
