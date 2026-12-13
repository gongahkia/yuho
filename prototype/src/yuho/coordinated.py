"""Grammar for a shared modal followed by a conjunctive list of actions."""

import re

from .rule_passage import Capture, Passage
from .source import Anchor

# Only an affirmative modal can distribute over this list. For example,
# "must not both" and "must do one of" have scope over the combination.
_POWER = re.compile(
    r"(?P<subject>(?:the|an?|every|any)\s+[\w’'‑-]+(?:[ \t\u00a0\u202f]+(?:[\w’'‑-]+|\(\d+[A-Z]?\)(?:\([a-z]+\))*))*)\s+"
    r"(?P<modal>may|must|shall)(?:\s+(?P<predicate>specify|state|indicate|record|list|identify|set\s+out))?",
    re.I,
)
_LEAD = re.compile(
    r"(?:(?P<before>(?:if|where|when|before|after|while|during|upon|on|with|subject\s+to)\s+[^,;:.—–]+),\s*)?"
    rf"(?P<power>{_POWER.pattern})"
    r"(?:,\s*(?P<after>(?:subject\s+to|with|upon|on|by|within)\s+[^,;:.—–]+))?"
    r"\s*[—–:]",
    re.IGNORECASE,
)
_UNSAFE_SUBJECT = re.compile(
    r"\b(?:if|unless|except|otherwise|where|when|subject|only|either|neither|no|not|"
    r"must|shall|may|and|or|but|that|which|who|whose|whom|then|before|after|provided)\b",
    re.IGNORECASE,
)
_RELATIVE = re.compile(r"\b(?:(?:on|to|by)\s+whom|whose|who|which|that)\b", re.I)
_FINITE = r"(?:is|are|was|were|has|have|holds?|applies|receives?|makes?|files?)"
_RELATIVE_PREDICATE = re.compile(rf"{_FINITE}\s+\S", re.I)
_NOMINAL_PREDICATE = re.compile(
    rf"(?:(?:the|an?)\s+)?(?:[\w’'‑-]+\s+){{1,4}}{_FINITE}\s+\S", re.I
)
# This embedded permission describes the required form of the submission.
_FORM_SPECIFICATION = re.compile(
    r"\bin\s+such\s+form\s+and\s+manner\s+as\s+the\s+"
    r"(?:[\w‑-]+\s+){1,8}(?P<modal>may)\s+(?:specify|prescribe)\Z",
    re.I,
)
_NESTED_SCOPE = re.compile(
    r"\b(?:if|when|where|unless|except|otherwise|however|provided|despite|"
    r"notwithstanding|subject\s+to|but|must|shall|may)\b",
    re.IGNORECASE,
)
# These familiar predicates may take a bare object, a particle or a complement.
_ACTION = re.compile(
    r"(?:accept|allow|amend|appoint|apply|approve|arrange|assess|authorise|be|cancel|"
    r"call|carry|certify|collect|conduct|consider|deliver|determine|direct|disclose|"
    r"engage|enter|establish|examine|execute|exercise|file|give|grant|hold|inspect|"
    r"invest|issue|keep|maintain|make|meet|notify|obtain|order|pay|perform|permit|"
    r"prepare|prescribe|produce|provide|publish|receive|record|recover|refuse|"
    r"register|remove|report|request|require|retain|return|revoke|send|serve|set|"
    r"sign|specify|state|submit|supply|suspend|take|transfer|vary|withdraw)\s+\S",
    re.IGNORECASE,
)
# After a shared modal, a lexical head followed by a determiner and an
# object supplies a verb phrase without assigning a meaning to the verb.
ACTIVE_OBJECT = r"(?:the|an?|any|its|their|his|her|our|this|these|those|such)\s+[^\W_]"
_TRANSITIVE = re.compile(
    rf"(?P<head>[a-z]+)\s+{ACTIVE_OBJECT}",
    re.IGNORECASE,
)
_NON_VERBAL_HEADS = frozenset(
    "a about above across after against all along although amid among an and another any around as at "
    "also am are aslant because been before behind below beneath beside besides between beyond both but by can concerning could despite did do does down "
    "during each either even every except following for from given had has have he her here his how however if in is "
    "inside instead into it its lest like near neither nor not of off on once only onto or other "
    "otherwise out outside over past pending per prior regarding since so than that the their them "
    "then there these they this those though through throughout till to together toward towards "
    "under underneath unless until unto up upon versus via was were what will would when whenever where whereas whereby "
    "wherever whether which while whilst who whoever whom whose with within without yet".split()
)


def _has_predicate(text: str) -> bool:
    if _ACTION.match(text):
        return True
    phrase = _TRANSITIVE.match(text)
    if not phrase:
        return False
    head = phrase["head"].casefold()
    return (
        head not in _NON_VERBAL_HEADS
        and not head.endswith(("ed", "ing", "ly"))
        and (not head.endswith("s") or head.endswith("ss"))
    )


_CUE = r"(?:if|where|when|before|after|while|unless|on\s+(?:the|an?)\s+application\s+of|for\s+the\s+purposes?\s+of|within|during)"
_SUFFIX_CUE = r"(?:if|when|unless|for\s+the\s+purposes?\s+of)"
CLOSING_ADJUNCT = (
    r"(?:if|when|where|unless|with|without|before|after|during|within|"
    r"in\s+accordance\s+with|subject\s+to)"
)
_PREFIX = re.compile(
    rf"(?P<condition>{_CUE}\s+[^,;:.—–]+?)\s*[,—–]\s*(?P<action>.+)", re.I
)
_SUFFIX = re.compile(
    rf"(?P<action>.+?)(?P<separator>,?\s+)(?P<condition>{_SUFFIX_CUE}\s+.+)", re.I
)
CLOSING_CONDITION = re.compile(
    r"(?P<body>[^;:.\r\n]+),(?:[^\S\r\n]*\r?\n)(?P<indent>[ \t]*)"
    r"(?P<condition>(?:if|when|unless)\s+[^,;:.\r\n]+)\.",
    re.I,
)
# A relative or infinitive clause before a suffix can change which verb it qualifies.
_SIMPLE_ACTION_OBJECT = re.compile(
    r"[\w-]+\s+(?:(?:the|an?|its|their)\s+)?[\w’'‑-]+", re.I
)
# An interrogative complement such as 'determine if' supplies the object of the verb.
_QUESTION = re.compile(
    r"(?:determine|decide|establish|check|ask|consider|assess|ascertain|verify|confirm|state|specify|record|report|find\s+out)\b",
    re.IGNORECASE,
)
_CROSS_BRANCH = re.compile(
    r"\b(?:in\s+(?:either|both|each|any)\s+case|either|neither|respectively|"
    r"(?:in|for)\s+all\s+cases|in\s+each\s+instance|the\s+(?:former|latter)|paragraphs?|foregoing|provided|otherwise)\b",
    re.IGNORECASE,
)
_TARGET = re.compile(
    r"subject\s+to\s+(?P<target>(?:(?:subsection\s+\(\d+[A-Z]?\)|section\s+\d+[A-Z]*)|(?:(?:any|the|a)\s+)?(?:[\w-]+\s+){0,5}"
    r"(?:approval|consent|directions?|instructions?|regulations?|conditions?)\b[^,;:.—–]*))",
    re.IGNORECASE,
)

_DANGLING = re.compile(
    r"\b(?:and|or|the|a|an|to|of|if|when|unless|with|for|by|not)$", re.I
)
_JOINS = re.compile(r"\b(?:and|or)\b", re.I)
_DOCUMENT_ACTION = re.compile(
    r"(?:copy|deliver|enter|file|keep|mark|notify|preserve|print|produce|publish|"
    r"record|register|retain|seal|send|serve|sign|stamp|store|submit|supply|write)\s+\S",
    re.I,
)
LEGAL_CHANGE = re.compile(
    r"\b(?:obligations?|dut(?:y|ies)|requirements?|exceptions?|waivers?|"
    r"(?:revok|rescind|disappl|suspend|repeal|exempt|dispens|cancel|reliev)\w*)\b",
    re.I,
)


def mixed_connectives(text: str) -> bool:
    return len({match[0].casefold() for match in _JOINS.finditer(text)}) > 1


def independently_scoped_action(text: str) -> bool:
    """Recognize actions whose wording supports isolating an unresolved branch."""
    return bool(_DOCUMENT_ACTION.match(text) and not LEGAL_CHANGE.search(text))


def _restricted_actor(subject: str) -> re.Match[str] | None:
    relative = _RELATIVE.search(subject)
    if not relative:
        return None
    noun = subject[: relative.start()].strip()
    clause = subject[relative.end() :].strip()
    if (
        len(noun.split()) < 2
        or _UNSAFE_SUBJECT.search(noun)
        or _UNSAFE_SUBJECT.search(clause)
    ):
        return None
    predicate = (
        _RELATIVE_PREDICATE
        if relative[0].casefold() in {"who", "which", "that"}
        else _NOMINAL_PREDICATE
    )
    return (
        relative if predicate.match(clause) and not _DANGLING.search(clause) else None
    )


def restriction_span(lead: re.Match[str]) -> tuple[int, int] | None:
    """Locate the supported relative clause within the original actor wording."""
    relative = _restricted_actor(lead["subject"])
    if relative:
        return lead.start("subject") + relative.start(), lead.end("subject")
    return None


def restricted_power(text: str) -> re.Match[str] | None:
    power = _POWER.fullmatch(text)
    return power if power and restriction_span(power) else None


def actor_restriction_anchor(actor: Anchor, modal: Anchor, raw: bytes) -> Anchor | None:
    """Confirm the source gap between a split actor and modal is the restriction."""
    if actor.source_id != modal.source_id or actor.end >= modal.start:
        return None
    power = _POWER.fullmatch(raw[actor.start : modal.end].decode())
    if not power or not (span := restriction_span(power)):
        return None
    start, end = span
    if actor.end != actor.start + len(
        power[0][:start].rstrip().encode()
    ) or modal.start != actor.start + len(power[0][: power.start("modal")].encode()):
        return None
    return Anchor(
        source_id=actor.source_id,
        start=actor.start + len(power[0][:start].encode()),
        end=actor.start + len(power[0][:end].encode()),
    )


def lead_match(opening: Passage) -> re.Match[str] | None:
    lead = _LEAD.fullmatch(opening.text)
    if not lead:
        return None
    if _UNSAFE_SUBJECT.search(lead["subject"]) and not restriction_span(lead):
        raise UnsupportedBranch(
            opening.slice(*lead.span("subject")),
            "The grammar cannot establish a single shared actor for these paragraphs.",
        )
    for scope in (lead["before"], lead["after"]):
        if scope and (not valid_condition(scope) or mixed_connectives(scope)):
            return None
    return lead


def unfinished_shared_proviso(text: str, paragraph_count: int) -> re.Match[str] | None:
    """Recognize an expressly list-wide proviso at the end of a clipped paste."""
    scope = r"(?:both|all)" if paragraph_count == 2 else "all"
    phrase = rf"for\s+{scope}(?:\s+the)?\s+paragraphs,"
    return re.fullmatch(
        rf"[^;.\r\n“”\"]+,\s*(?P<proviso>"
        rf"(?:provided,\s*{phrase}\s*that|provided\s+that,\s*{phrase})"
        r"(?:\s+[^;.!?]+)?)",
        text,
        re.I,
    )


def valid_condition(text: str) -> bool:
    rest = re.sub(r"^(?:subject\s+to|\w+)\s+", "", text, count=1, flags=re.IGNORECASE)
    return not (
        _NESTED_SCOPE.search(rest)
        or _CROSS_BRANCH.search(text)
        or _DANGLING.search(text)
        or re.search(r"[,;:.\r\n]", rest)
    ) and not (
        re.match(r"subject\s+to\b", text, re.IGNORECASE) and not _TARGET.fullmatch(text)
    )


def qualification_target(text: str) -> re.Match[str] | None:
    return _TARGET.fullmatch(text)


def valid_action(text: str) -> bool:
    form = _FORM_SPECIFICATION.search(text)
    # Check all the wording except the single modal in the proved relative.
    scope = text[: form.start("modal")] if form else text
    return bool(
        _has_predicate(text)
        and not (
            _NESTED_SCOPE.search(scope)
            or _CROSS_BRANCH.search(text)
            or _DANGLING.search(text)
        )
        and not re.search(
            r"[;:.—–\r\n]|(?:^|\s)\([a-z0-9]+\)(?=\s)|\b(?:only|never)\b", text, re.I
        )
    )


# A comma inside a determiner-led nominal series does not close a clause.
_SERIES_ITEM = (
    r"(?!(?:and|or|nor|is|are|was|were|has|have|if|when|where|"
    r"unless|except|may|must|shall)\b)[^\W\d_][\w’'‑-]*"
)
_SERIES_DETERMINER = r"(?:the|an?|any|each|every|such)"
_SERIES_MEMBER = rf"(?:{_SERIES_DETERMINER}\s+)?{_SERIES_ITEM}"
_NOMINAL_SERIES_WORDING = (
    rf"{_SERIES_DETERMINER}\s+{_SERIES_ITEM}"
    rf"(?:\s*,\s*{_SERIES_MEMBER}){{1,8}}(?:\s*,\s*|\s+)"
    rf"(?:and|or)\s+{_SERIES_MEMBER}\b"
)
NOMINAL_SERIES = re.compile(rf"\b{_NOMINAL_SERIES_WORDING}", re.IGNORECASE)

_NOMINAL_OBJECT_PAIR = re.compile(
    r"\b(?:any|the|an?|such)\s+[\w’-]+\s+(?:and|or)\s+"
    r"(?:(?P<possessive>its|his|her|their)\s+)?(?P<last>[\w’-]+)\Z",
    re.I,
)
_INTRANSITIVE_ACTION = re.compile(
    r"act|appear|attend|depart|escape|leave|testify", re.I
)


def has_separate_action(text: str) -> bool:
    """Check coordination for a possible second predicate rather than a paired object."""
    text = re.sub(
        r"\b(?:he\s+or\s+she|him\s+or\s+her|his\s+or\s+her)\b", "they", text, flags=re.I
    )
    pair = _NOMINAL_OBJECT_PAIR.search(text)
    if pair and (
        pair["possessive"] is not None
        or not (
            _ACTION.match(pair["last"] + " a copy")
            or _INTRANSITIVE_ACTION.fullmatch(pair["last"])
        )
    ):
        text = text[: pair.start()]
    return bool(re.search(r"\b(?:and|or|nor)\b", text, re.I))


def _stated_content(text: str) -> bool:
    # A modal within an expressly reported proposition or relative clause
    # belongs to the content of the notice. Keep it under the reporting verb.
    opening = re.match(r"(?:the|an?|its|that)\s+\w", text, re.IGNORECASE)
    if not opening or _DANGLING.search(text) or _CROSS_BRANCH.search(text):
        return False
    if re.search(
        r"[;:.—–\r\n]|\b(?:if|when|where|unless|except|otherwise|provided|subject\s+to|but)\b",
        text,
        re.IGNORECASE,
    ):
        return False
    modal = re.search(r"\b(?:may|shall|must)\b", text, re.IGNORECASE)
    return modal is None or bool(
        re.search(
            r"(?:^that\s|\b(?:in|within|by|for)\s+which\b)",
            text[: modal.start()],
            re.IGNORECASE,
        )
    )


def _embedded_question(action: str, condition: str) -> bool:
    return bool(condition.casefold().startswith("if ") and _QUESTION.match(action))


class AttachmentAmbiguity(Exception):
    """The final qualifier has two plausible scopes in this list."""

    def __init__(self, qualifier: Passage) -> None:
        self.qualifier = qualifier


class UnsupportedBranch(Exception):
    def __init__(self, wording: Passage, reason: str) -> None:
        self.wording = wording
        self.reason = reason


def branches(
    wording: tuple[Passage, ...],
    shared: list[Passage],
    *,
    inline: bool,
    stated_content: bool,
    truncated: bool = False,
) -> list[tuple[Passage, list[Passage]]]:
    valid = _stated_content if stated_content else valid_action
    branches = []
    for i, branch in enumerate(wording):
        conditions = shared.copy()
        action = branch
        local = _PREFIX.fullmatch(branch.text)
        if not local and not stated_content:
            local = _SUFFIX.fullmatch(branch.text)
        final = i == len(wording) - 1 and not truncated
        if final and (
            tail := re.search(
                rf",\s*({CLOSING_ADJUNCT}\b[^,;]*)$",
                branch.text,
                re.IGNORECASE,
            )
        ):
            raise AttachmentAmbiguity(branch.slice(*tail.span(1)))
        if local:
            parts = Capture(branch, local)
            action, condition = parts["action"], parts["condition"]
            if not valid_condition(condition.text) or mixed_connectives(condition.text):
                raise UnsupportedBranch(
                    condition,
                    "The grammar cannot separate the conditions in this paragraph.",
                )
            if local.start("condition") > local.start("action"):
                if _embedded_question(action.text, condition.text):
                    raise UnsupportedBranch(
                        branch,
                        "The grammar cannot separate a question inside the action from a condition on the paragraph.",
                    )
                conditional = re.match(
                    r"(?:if|unless|when)\b", condition.text, re.IGNORECASE
                )
                if final and (
                    conditional or inline or local["separator"].startswith(",")
                ):
                    raise AttachmentAmbiguity(condition)
                if not _SIMPLE_ACTION_OBJECT.fullmatch(action.text):
                    raise UnsupportedBranch(
                        branch,
                        "The grammar cannot establish which words the trailing qualification modifies.",
                    )
            conditions.append(condition)
        if not valid(action.text):
            raise UnsupportedBranch(
                action,
                "The grammar cannot identify the complete action or stated content in this paragraph.",
            )
        branches.append((action, conditions))

    return branches
