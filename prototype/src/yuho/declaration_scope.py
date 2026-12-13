"""Scope of an application rule, exclusion or attributed legal status."""

import re

from .citations import SUBSECTION_CITATION
from .modal import (
    LIABILITY_STATUS,
    MODAL_VERB,
    PASSIVE_LEGAL_ACTION,
    REPORT_VERB,
    WRITTEN_BEARER,
    complete_finite_test,
    fronted_setting,
    passive_effect_mode,
)
from .provision_lists import list_details
from .provision_parts import Dependency, Detail, Proposition
from .rule_passage import Capture, Passage

_CONTEXT = re.compile(
    r"^(?P<lead>(?P<cue>as\s+to|in\s+respect\s+of|in\s+relation\s+to|"
    r"except\s+as\s+(?:provided|specified)|subject\s+to|for\s+the\s+purposes?\s+of|"
    r"to\s+avoid\s+doubt|for\s+the\s+avoidance\s+of\s+doubt)\b[^,;]*)"
    r",\s*(?:(?P<contrast>however),\s*)?",
    re.IGNORECASE,
)
_END = re.compile(
    r",?\s+(?=(?P<limit>unless|except\s+(?:where|if|with|for)|only\s+if|"
    r"provided\s+that|subject\s+to|even\s+(?:if|where|though))\s+)",
    re.IGNORECASE,
)
_SUBJECT = r"(?:an?|the|this|that|such|any|each|every|neither|no|nothing|section|subsection)\s+[^,;]+?"
_INSTRUMENT = re.compile(
    r"(?:(?:an?|the|this|that|such|any|each|every|neither|no)\s+)?"
    r"(?:(?!(?:of|under|by|to|for|in)\b)[\w‑-]+\s+){0,3}"
    r"(?:act|part|section|subsection|paragraph|rule|law|order|requirement|"
    r"condition|provision|presumption|exception|exclusion|protection|privilege|"
    r"prohibition|restriction|exemption|defence|immunity|duty|power|regulation)s?\b",
    re.IGNORECASE,
)
_NESTED = re.compile(
    rf"{REPORT_VERB}|\b(?:who|which|whereby|whether|when|where|if|that|"
    r"unless|except|provided|asserts?|denies|alleged|said|may|must|shall|"
    r"is|are|was|were|has|have|had)\b",
    re.IGNORECASE,
)
_DECLARATION = re.compile(
    rf"(?P<head>(?P<subject>{_SUBJECT})\s+"
    r"(?:(?P<negative>(?:does|do)\s+not\s+(?:apply|extend))|"
    r"(?P<applies>appl(?:y|ies)|extends?)|"
    r"(?P<independent>(?:has|have)\s+no\s+effect)|"
    r"(?P<status>(?:is|are|shall\s+(?:not\s+)?be)\s+(?:not\s+)?"
    r"(?:(?:treated|regarded|considered)(?=\s+as\b)|"
    rf"taken(?=\s+to\s+(?:be|have|include|mean)\b)|deemed|{LIABILITY_STATUS}|(?:un)?available))|"
    r"(?P<remains>remains?\s+(?:payable|effective|valid|applicable|in\s+force))|"
    r"(?P<saving>renders?|affects?|prevents?|authorises?|requires?|limits?)))"
    r"(?:\s+(?P<terms>.+))?",
    re.IGNORECASE | re.DOTALL,
)
_PASSIVE = re.compile(
    rf"(?P<head>(?P<subject>{_SUBJECT})\s+(?P<modal>(?:may|must|shall)(?:\s+not)?)(?:\s+also)?\s+"
    r"(?P<act>be\s+[\w-]+))(?:\s+(?P<terms>[^,;]+))?\.?",
    re.IGNORECASE,
)
_INTRANSITIVE = re.compile(
    rf"(?:{WRITTEN_BEARER}|it|he|she)\s+(?!(?:is|has|was)\b)[a-z]{{2,}}(?<!s)s",
    re.IGNORECASE,
)


def _ending(part: Passage) -> tuple[Passage, tuple[Detail, ...]] | None:
    matches = list(_END.finditer(part.text))
    # “Subject to liability” can be the main predicate. A further
    # qualification after it still needs its own scope check.
    if matches and (main := _DECLARATION.fullmatch(part.text)) and main["status"]:
        matches = [m for m in matches if m.end("limit") != main.end("status")]
    if len(matches) != 1 or ";" in part.text:
        return part, ()
    end = matches[0]
    words = part.slice(end.end())
    if not re.match(
        r"(?:subject\s+to|except\s+(?:with|for))\b", words.text, re.IGNORECASE
    ):
        test = part.slice(end.end("limit")).text.removesuffix(".")
        if not (complete_finite_test(test) or _INTRANSITIVE.fullmatch(test)):
            return None
    cue = end["limit"].split()[0].casefold()
    relation = {
        "only": "necessary condition",
        "even": "still applies",
        "subject": "subject to",
        "provided": "proviso",
    }.get(cue, "exception")
    return part.slice(0, end.start()), (Detail(relation, words),)


def _target(words: Passage, relation: str) -> Dependency | None:
    citations = list(SUBSECTION_CITATION.finditer(words.text))
    if len(citations) == 1 and re.fullmatch(r"\(\d+[A-Z]?\)", citations[0]["labels"]):
        return Dependency(citations[0]["labels"][1:-1], relation, words)
    return None


def _terms(match: re.Match[str], terms: Passage) -> str | None:
    if match["negative"] or match["applies"]:
        if not _INSTRUMENT.match(match["subject"]) or not re.match(
            r"(?:only\s+)?(?:to|in|where|if|when|for)\b", terms.text, re.IGNORECASE
        ):
            return None
        if match["negative"] or re.match(
            r"(?:no|neither)\b", match["subject"], re.IGNORECASE
        ):
            return "excluded cases"
        return (
            "limited to" if re.match(r"only\b", terms.text, re.IGNORECASE) else "covers"
        )
    if match["independent"]:
        return "unaffected" if re.match(r"on\s", terms.text, re.IGNORECASE) else None
    if (
        match["status"]
        and match["status"].casefold().endswith("available")
        and not _INSTRUMENT.match(match["subject"])
    ):
        return None
    if match["saving"] and not re.match(r"nothing\s", match["subject"], re.IGNORECASE):
        return None
    return "legal effect"


def application_scope(terms: Passage, role: str) -> tuple[Detail, ...]:
    if role in {"covers", "excluded cases", "limited to"} and (
        relative := re.fullmatch(
            r"(?:only\s+)?to\s+[^,;]+\s+or\s+[^,;]+\s+"
            r"(?P<test>(?:to|under|for|in)\s+which\s+[^,;]+)",
            terms.text,
            re.IGNORECASE,
        )
    ):
        return (
            Detail(
                role,
                terms,
                question=(
                    Capture(terms, relative)["test"],
                    "Does this restriction cover both alternatives or only the last one?",
                ),
            ),
        )
    return list_details(terms, role)


def declaration(sentence: Passage) -> Proposition | None:
    """Keep restrictions with their own subject, including saved applications."""
    if not sentence.text.endswith(".") or re.search(r"[.!?]\s", sentence.text[:-1]):
        return None
    body = sentence
    context: tuple[Detail, ...] = ()
    reference = None
    if lead := _CONTEXT.match(body.text):
        p = Capture(body, lead)
        cue = lead["cue"].split()[0].casefold()
        context_role = {
            "except": "exception",
            "subject": "subject to",
            "as": "subject matter",
        }.get(cue, "scope")
        context = (
            Detail(
                context_role, p["lead"], p["contrast"] if lead["contrast"] else None
            ),
        )
        if cue in {"except", "subject"}:
            reference = _target(p["lead"], "subject to")
        body = body.slice(lead.end())
    if not (ending := _ending(body)):
        return None
    main, limits = ending
    if (match := _DECLARATION.fullmatch(main.text)) and not _NESTED.search(
        match["subject"]
    ):
        p = Capture(main, match)
        head = p["head"]
        if not match["terms"]:
            if not match["remains"] or not limits:
                return None
            return Proposition(
                sentence,
                "state",
                (),
                (sentence,),
                head,
                (*context, *limits),
                reference=reference,
            )
        terms = p["terms"]
        if MODAL_VERB.search(terms.text) or not (role := _terms(match, terms)):
            return None
        if reference is None and re.match(r"subsection\s*\(", head.text, re.IGNORECASE):
            reference = _target(head, "limits" if role == "limited to" else "refers to")
        return Proposition(
            sentence,
            "state",
            (),
            (sentence,),
            head,
            (*context, *application_scope(terms, role), *limits),
            reference=reference,
        )
    if not context and (setting := fronted_setting(main.text)):
        context = (Detail("setting", Capture(main, setting)["setting"]),)
        main = main.slice(setting.end())
    if (
        not (limits or context)
        or not (match := _PASSIVE.fullmatch(main.text))
        or _NESTED.search(match["subject"])
    ):
        return None
    p = Capture(main, match)
    action = main.slice(match.start("act"))
    if not re.fullmatch(
        PASSIVE_LEGAL_ACTION, action.text.removesuffix("."), re.IGNORECASE
    ):
        return None
    mode = passive_effect_mode(match["subject"], match["modal"], action.text)
    if mode not in {"require", "prohibit", "permit"}:
        return None
    scope = (Detail("scope", p["terms"]),) if match["terms"] else ()
    return Proposition(
        sentence,
        mode,
        (),
        (sentence,),
        p["head"],
        (*context, *scope, *limits),
        reference=reference,
    )
