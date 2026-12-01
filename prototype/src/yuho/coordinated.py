"""Grammar for a shared modal followed by a conjunctive list of actions."""

import re

from .rule_passage import Capture, Passage, Unmatched

# Only an affirmative modal can distribute over this list. For example,
# "must not both" and "must do one of" have scope over the combination.
_LEAD = re.compile(
    r"(?:(?P<before>(?:if|where|when|before|after|while|during|upon|on|with|subject\s+to)\s+[^,;:.—–]+),\s*)?"
    r"(?P<power>(?P<subject>(?:the|an?|every|any)\s+[\w’'‑-]+(?:[ \t\u00a0\u202f]+(?:[\w’'‑-]+|\(\d+[A-Z]?\)(?:\([a-z]+\))*))*)\s+"
    r"(?P<modal>may|must|shall)(?:\s+(?P<predicate>specify|state|indicate|record|list|identify|set\s+out))?)"
    r"(?:,\s*(?P<after>(?:subject\s+to|with|upon|on|by|within)\s+[^,;:.—–]+))?"
    r"\s*[—–:]",
    re.IGNORECASE,
)
_UNSAFE_SUBJECT = re.compile(
    r"\b(?:if|unless|except|otherwise|where|when|subject|only|either|neither|no|not|"
    r"must|shall|may|and|or|but|that|which|who|then|before|after|provided)\b",
    re.IGNORECASE,
)
_NESTED_SCOPE = re.compile(
    r"\b(?:if|when|where|unless|except|otherwise|however|provided|despite|"
    r"notwithstanding|subject\s+to|but|must|shall|may)\b",
    re.IGNORECASE,
)
# These familiar predicates may take a bare object, a particle or a complement.
_ACTION = re.compile(
    r"(?:accept|allow|amend|appoint|apply|approve|arrange|assess|authorise|be|cancel|"
    r"carry|certify|collect|conduct|consider|deliver|determine|direct|disclose|"
    r"engage|enter|establish|examine|execute|exercise|file|give|grant|hold|inspect|"
    r"invest|issue|keep|maintain|make|meet|notify|obtain|order|pay|perform|permit|"
    r"prepare|prescribe|produce|provide|publish|receive|record|recover|refuse|"
    r"register|remove|report|request|require|retain|return|revoke|send|serve|set|"
    r"sign|specify|state|submit|supply|suspend|take|transfer|vary|withdraw)\s+\S",
    re.IGNORECASE,
)
# After a shared modal, a lexical head followed by a determiner and an
# object supplies a verb phrase without assigning a meaning to the verb.
_TRANSITIVE = re.compile(
    r"(?P<head>[a-z]+)\s+(?:the|an?|any|its|their|his|her|our|this|these|those|such)\s+[^\W_]",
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
_PREFIX = re.compile(
    rf"(?P<condition>{_CUE}\s+[^,;:.—–]+?)\s*[,—–]\s*(?P<action>.+)", re.I
)
_SUFFIX = re.compile(
    rf"(?P<action>.+?)(?P<separator>,?\s+)(?P<condition>{_SUFFIX_CUE}\s+.+)", re.I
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


def lead_match(text: str) -> re.Match[str] | None:
    lead = _LEAD.fullmatch(text)
    if not lead or _UNSAFE_SUBJECT.search(lead["subject"]):
        return None
    for scope in (lead["before"], lead["after"]):
        if scope and not valid_condition(scope):
            return None
    return lead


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


def _valid_action(text: str) -> bool:
    return bool(
        _has_predicate(text)
        and not (
            _NESTED_SCOPE.search(text)
            or _CROSS_BRANCH.search(text)
            or _DANGLING.search(text)
        )
        and not re.search(
            r"[;:.—–\r\n]|(?:^|\s)\([a-z0-9]+\)(?=\s)|\b(?:only|never)\b", text, re.I
        )
    )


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


def branches(
    wording: tuple[Passage, ...],
    shared: list[Passage],
    *,
    inline: bool,
    stated_content: bool,
) -> list[tuple[Passage, list[Passage]]]:
    valid = _stated_content if stated_content else _valid_action
    branches = []
    for i, branch in enumerate(wording):
        conditions = shared.copy()
        action = branch
        local = _PREFIX.fullmatch(branch.text)
        if not local and not stated_content:
            local = _SUFFIX.fullmatch(branch.text)
        if i == len(wording) - 1 and re.search(
            r",\s*(?:if|when|where|unless|with|without|before|after|during|within|in\s+accordance\s+with|subject\s+to)\b[^,;]*$",
            branch.text,
            re.IGNORECASE,
        ):
            raise AttachmentAmbiguity
        if local:
            parts = Capture(branch, local)
            action, condition = parts["action"], parts["condition"]
            if not valid_condition(condition.text):
                raise Unmatched
            if local.start("condition") > local.start("action"):
                if _embedded_question(action.text, condition.text):
                    raise Unmatched
                conditional = re.match(
                    r"(?:if|unless|when)\b", condition.text, re.IGNORECASE
                )
                if i == len(wording) - 1 and (
                    conditional or inline or local["separator"].startswith(",")
                ):
                    raise AttachmentAmbiguity
                if not _SIMPLE_ACTION_OBJECT.fullmatch(action.text):
                    raise Unmatched
            conditions.append(condition)
        if not valid(action.text):
            raise Unmatched
        branches.append((action, conditions))

    return branches
