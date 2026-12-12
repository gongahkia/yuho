"""Bound complete statutory propositions before interpreting their internal lists."""

import re
from dataclasses import dataclass, replace

from .conviction_wording import (
    adjacent_penalty,
    base_liability,
    conviction_pair,
    implied_penalty,
    recovery,
)
from .evidentiary_permission import evidentiary_permission
from .layout import MAX_RULE_CHARACTERS, MAX_SCOPE_BLOCKS
from .numbered_scope import numbered_parts
from .order_effects import order_effects
from .parallel_consequences import parallel_liabilities, related_consequence
from .presumption import document_inference, presumptions
from .procedural_access import access_claims, closure_question
from .procedural_windows import procedural_window
from .protections import protections
from .provision_parts import Dependency, Detail, Proposition
from .rule_passage import Capture, Passage
from .shared_lead import shared_actor
from .source import Source
from .temporal_scope import sentence_regions


@dataclass(frozen=True, slots=True)
class Enumeration:
    lead: Passage
    items: tuple[Passage, ...]
    connective: Passage
    markers: tuple[Passage, ...]


_OPEN = re.compile(r"[—–:]\s*\(a\)\s+")
_NEXT = re.compile(
    r";\s*(?:(?P<join>and|or)\s+)?\((?P<letter>[b-z])\)\s+", re.IGNORECASE
)
_START = re.compile(r"(?:where|if|when|whenever)\b", re.IGNORECASE)
_REPORT = re.compile(
    r"\b(?:says?|asks?|states?|claims?|alleges?|reports?|recites?|"
    r"whether|that|believes?|must|may|shall)\b",
    re.IGNORECASE,
)
_EVIDENCE = re.compile(
    r"(?P<head>(?:the|a|an)\s+[^,;.!?]{1,100}?\s+(?:is\s+to|must|shall)\s+presume)"
    r"(?P<facts>\s+(?:that\b|[—–:]).+)",
    re.IGNORECASE | re.DOTALL,
)
_ADMISSIBLE = re.compile(
    r"(?P<head>(?:the|a|an|such)\s+[^,;.!?]{1,100}?\s+(?:is|shall\s+be)\s+admissible)"
    r"\s+(?P<use>(?:only\s+)?(?:for|in|as|to|against)\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_JURISDICTION = re.compile(
    r"(?P<head>(?:the|a|an)\s+[^,;.!?]{1,80}?\s+has\s+jurisdiction)\s+"
    r"(?P<test>if\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_NECESSARY = re.compile(
    r"(?P<head>(?:the|an?)\s+(?:[\w-]+\s+){1,6}has\s+jurisdiction)\s+"
    r"(?P<scope>to\s+[^,;]+?)\s+(?P<conditions>only\s+if\s+[^;]+)",
    re.IGNORECASE,
)
_DOCUMENT_REPORT = re.compile(
    r"(?P<head>(?:an?|the|that)\s+(?:[\w’'‑-]+\s+){0,4}(?:report|notice|letter|certificate)\s+"
    r"(?:also\s+)?(?:says|reports|states|claims|recites|alleges))\s+"
    r"(?P<words>that\s+[^;]+)",
    re.IGNORECASE,
)
_REPORTED_POWER = re.compile(
    r"\bmay\s+(?:close|open|issue|enter|order|apply|require|refuse|grant|withdraw|inspect)\b",
    re.IGNORECASE,
)
_OFFENCE = re.compile(
    r"(?P<head>(?:the|an?|any|every|each)\s+[^,;.!?]{1,160}?\s+"
    r"(?:(?:shall\s+be|is)\s+guilty\s+of|commits)\s+an\s+offence)"
    r"\s+(?P<test>if\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_EXCEPTION = re.compile(
    r"(?P<head>subsection\s*\((?P<number>\d+[a-z]?)\)(?P<letter>\([a-z]\))?\s+does\s+not\s+apply)"
    r"\s+(?P<scope>(?:to|where|when|if)\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_DEFINED_LIST = re.compile(
    r"(?P<head>in\s+(?:subsection\s*\((?P<number>\d+[a-z]?)\)|this\s+(?:section|part|act))"
    r'(?:\s+and\s+section\s+\d+[a-z]?)?,\s*[“"][^“”"]+[”"]\s+(?:means|includes))'
    r"\s*(?P<list>[—–:].+)",
    re.IGNORECASE | re.DOTALL,
)
_DISQUALIFICATION = re.compile(
    r"(?:(?P<other>in\s+addition\s+to\s+[^,;]+),\s*)?"
    r"(?P<head>(?:an?|the|every|any)\s+(?:[\w-]+\s+){1,6}is\s+disqualified)\s+"
    r"(?P<scope>from\s+[^;]+?),\s*(?P<exception>except\s+with\s+(?:the\s+)?"
    r"(?:permission|consent|approval|leave)\s+of\s+[^,;]+)",
    re.IGNORECASE,
)
_CESSATION = re.compile(
    r"(?P<head>(?:an?|the|every|any)\s+(?:disqualification|prohibition|suspension|"
    r"restriction|requirement|obligation)\s+[^,;]+?\s+ceases)\s+"
    r"(?P<cases>when\s*[—–:].+)",
    re.IGNORECASE | re.DOTALL,
)
_DUTY = re.compile(
    r",\s*(?P<action>(?:must|shall)\s+(?:have|show|bear|include|contain|display|give)\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_SUBSTITUTION = re.compile(
    r"(?P<head>(?:an?|the|every|any)\s+[^,;]+?\s+(?:must|shall)\s+"
    r"comply\s+with\s+subsection\s*\((?P<number>\d+[a-z]?)\)),\s*"
    r"(?P<change>except\s+that\s+.+)",
    re.IGNORECASE | re.DOTALL,
)


_ORDER = re.compile(
    r"(?P<head>(?:an?|the)\s+(?:[\w-]+\s+){0,3}order\s+may\s+be\s+made)"
    r"\s*(?P<terms>[—–:].+)",
    re.IGNORECASE | re.DOTALL,
)
_APPEAL = re.compile(
    r"(?P<head>no\s+appeal\s+lies)\s+(?P<scope>(?:from|against|in)\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_CONSIDERATION = re.compile(
    r"(?P<purpose>in\s+(?:determining|considering|deciding)\s+[^,;]+),\s*"
    r"(?P<subject>[^,;]+?)\s+(?P<head>(?:is\s+to|must|shall)\s+be\s+taken\s+into\s+(?:account|consideration))\.?",
    re.IGNORECASE,
)
_FINAL_QUALIFIER = re.compile(
    r"(?<=,)\s*(?:unless|except|if|when|where|provided\s+that|subject\s+to)\s+.+",
    re.IGNORECASE | re.DOTALL,
)
_EVIDENCE_TAIL = re.compile(
    r"\bor\s+to\s+be\s+[^,;]+,\s*(?P<tail>(?:made|given|signed|taken|issued|"
    r"executed|lodged|kept|prepared|certified|delivered|produced|filed|sent)\s+.+)",
    re.IGNORECASE | re.DOTALL,
)
_LIST_SCOPE = (
    (
        re.compile(
            r"\b(?:materially|substantially|knowingly|wilfully|intentionally|recklessly)\s+"
            r"[a-z]+(?:ed|ing|s)(?:\s+to)?,?\s+or\s+[a-z]+(?:ed|ing|s)\b",
            re.IGNORECASE,
        ),
        "Does the opening adverb qualify both actions?",
    ),
    (
        re.compile(
            r"\b(?:the|an?)\s+[\w-]+\s+or\s+such\s+other\s+[\w-]+\s+as\s+"
            r"(?:is|may\s+be)\s+(?:named|specified|designated)\b",
            re.IGNORECASE,
        ),
        "Must the first role also be named or specified?",
    ),
)


def _scope_question(part: Passage) -> tuple[Passage, str] | None:
    for pattern, question in _LIST_SCOPE:
        if match := pattern.search(part.text):
            return part.slice(*match.span()), question
    return None


def enumeration(body: Passage) -> Enumeration | None:
    opening = _OPEN.search(body.text)
    if not opening:
        return None
    more = list(_NEXT.finditer(body.text, opening.end()))
    if not more or len(more) >= MAX_SCOPE_BLOCKS or not more[-1]["join"]:
        return None
    join = more[-1]["join"]
    if any(
        m["letter"] != chr(ord("b") + i)
        or m["join"]
        and m["join"].casefold() != join.casefold()
        for i, m in enumerate(more)
    ):
        return None
    items = tuple(
        body.slice(a.end(), b.start() if b else None)
        for a, b in zip([opening, *more], [*more, None], strict=True)
    )
    if any(
        not item.text or ";" in item.text or _OPEN.search(item.text) for item in items
    ):
        return None
    markers = tuple(
        body.slice(m.start() + m[0].rindex("("), m.end()) for m in [opening, *more]
    )
    return Enumeration(
        body.slice(0, opening.start()), items, Capture(body, more[-1])["join"], markers
    )


def _list_details(part: Passage, role: str) -> tuple[Detail, ...]:
    if not (listing := enumeration(part)):
        return (Detail(role, part),)
    if ending := _FINAL_QUALIFIER.search(listing.items[-1].text):
        qualifier = listing.items[-1].slice(*ending.span())
        return (
            Detail(
                role,
                part,
                question=(
                    qualifier,
                    "Does this qualification govern the whole list or only the last item?",
                ),
            ),
        )
    join = listing.connective
    kind = "All of the following" if join.text.casefold() == "and" else "Alternatives"
    head = listing.lead if listing.lead.text else join
    label = (
        kind
        if not listing.lead.text or listing.lead.text.casefold() == "if"
        else f"{kind} · {listing.lead.text}"
    )
    return (
        Detail(
            role,
            head,
            join,
            label=label,
            children=tuple(
                Detail(label.text, item, label, _scope_question(item))
                for item, label in zip(listing.items, listing.markers, strict=True)
            ),
        ),
    )


def _operative(
    sentence: Passage, body: Passage, guard: Passage | None = None
) -> Proposition | None:
    prefix = (guard,) if guard else ()
    when = (Detail("when", guard),) if guard else ()
    if guard and (entitlement := recovery(sentence, body, guard)):
        return entitlement
    if guard and (penalty := implied_penalty(sentence, body, guard)):
        return penalty
    if not guard and (match := _SUBSTITUTION.fullmatch(body.text)):
        capture = Capture(body, match)
        head = capture["head"]
        return Proposition(
            sentence,
            "require",
            (),
            (body,),
            head,
            (Detail("variation", capture["change"]),),
            reference=Dependency(match["number"].upper(), "incorporates", head),
        )
    if match := _EVIDENCE.fullmatch(body.text):
        capture = Capture(body, match)
        if guard and (tail := _EVIDENCE_TAIL.search(guard.text)):
            when = (
                Detail(
                    "when",
                    guard,
                    question=(
                        Capture(guard, tail)["tail"],
                        "Do these requirements apply to every document alternative or only the last?",
                    ),
                ),
            )
        facts = capture["facts"]
        details = document_inference(facts) or _list_details(facts, "facts presumed")
        return Proposition(
            sentence, "require", prefix, (body,), capture["head"], (*when, *details)
        )
    if guard and (match := _ADMISSIBLE.fullmatch(body.text)):
        capture = Capture(body, match)
        return Proposition(
            sentence,
            "state",
            prefix,
            (body,),
            capture["head"],
            (*when, Detail("evidential scope", capture["use"])),
        )
    if guard and (match := _ORDER.fullmatch(body.text)):
        capture = Capture(body, match)
        return Proposition(
            sentence,
            "permit",
            prefix,
            (body,),
            capture["head"],
            (*when, *_list_details(capture["terms"], "terms of order")),
        )
    if not guard and (match := _APPEAL.fullmatch(body.text)):
        capture = Capture(body, match)
        return Proposition(
            sentence,
            "state",
            (),
            (body,),
            capture["head"],
            (Detail("appeal barred", capture["scope"]),),
        )
    if not guard and (match := _CONSIDERATION.fullmatch(body.text)):
        capture = Capture(body, match)
        return Proposition(
            sentence,
            "require",
            (),
            (body,),
            capture["head"],
            (
                Detail("inquiry", capture["purpose"]),
                Detail("matter to consider", capture["subject"]),
            ),
        )
    if match := _JURISDICTION.fullmatch(body.text):
        capture = Capture(body, match)
        return Proposition(
            sentence,
            "state",
            prefix,
            (body,),
            capture["head"],
            (
                *when,
                *_list_details(capture["test"], "further test" if guard else "test"),
            ),
        )
    if not guard and (match := _NECESSARY.fullmatch(body.text)):
        capture = Capture(body, match)
        return Proposition(
            sentence,
            "state",
            (),
            (body,),
            capture["head"],
            (
                Detail("scope", capture["scope"]),
                Detail("necessary conditions", capture["conditions"]),
            ),
        )
    if (
        not guard
        and (match := _OFFENCE.fullmatch(body.text))
        and _OPEN.search(match["test"])
    ):
        capture = Capture(body, match)
        return Proposition(
            sentence,
            "state",
            (capture["test"],),
            (capture["head"],),
            capture["head"],
            _list_details(capture["test"], "offence condition"),
        )
    if not guard and (match := _EXCEPTION.fullmatch(body.text)):
        capture = Capture(body, match)
        return Proposition(
            sentence,
            "state",
            (),
            (body,),
            capture["head"],
            (Detail("excluded cases", capture["scope"]),),
            reference=Dependency(
                match["number"].upper(),
                "exception to",
                capture["head"],
                match["letter"] or "",
            ),
        )
    if not guard and (match := _DEFINED_LIST.fullmatch(body.text)):
        capture = Capture(body, match)
        head = capture["head"]
        ref = (
            Dependency(match["number"].upper(), "defines term for", head)
            if match["number"]
            else None
        )
        return Proposition(
            sentence,
            "state",
            (),
            (body,),
            head,
            _list_details(capture["list"], "meaning"),
            reference=ref,
        )
    if not guard and (match := _DISQUALIFICATION.fullmatch(body.text)):
        capture = Capture(body, match)
        other = (Detail("also subject to", capture["other"]),) if match["other"] else ()
        return Proposition(
            sentence,
            "state",
            (),
            (body,),
            capture["head"],
            (
                *other,
                Detail("scope", capture["scope"]),
                Detail("exception", capture["exception"]),
            ),
        )
    if not guard and (match := _CESSATION.fullmatch(body.text)):
        capture = Capture(body, match)
        return Proposition(
            sentence,
            "state",
            (capture["cases"],),
            (capture["head"],),
            capture["head"],
            _list_details(capture["cases"], "ends when"),
        )
    return None


def _listed_subject(body: Passage, listing: Enumeration) -> Proposition | None:
    """A single post-list predicate can govern all the recorded subjects."""
    tail = listing.items[-1]
    if not (match := _DUTY.search(tail.text)):
        return None
    action = Capture(tail, match)["action"]
    subjects = (*listing.items[:-1], tail.slice(0, match.start()))
    if any(
        not re.match(r"(?:each|every|all)\s+", s.text, re.IGNORECASE)
        or re.search(r"\b(?:must|may|shall)\b", s.text, re.IGNORECASE)
        for s in subjects
    ):
        return None
    items = tuple(
        Detail(marker.text, member, marker)
        for marker, member in zip(listing.markers, subjects, strict=True)
    )
    return Proposition(
        body,
        "require",
        (listing.lead,),
        (body.slice(listing.markers[0].start - body.start),),
        action,
        (
            Detail("when", listing.lead),
            Detail(
                "applies to",
                listing.connective,
                label="All of the following",
                children=items,
            ),
        ),
    )


def _sentence(body: Passage) -> tuple[Proposition, ...]:
    if not body.text.endswith(".") or re.search(r"[.!?](?:\s|$)", body.text[:-1]):
        return ()
    if pair := conviction_pair(body):
        return pair
    if permission := evidentiary_permission(body):
        return permission
    if inference := presumptions(body):
        return inference
    if effects := order_effects(body):
        return effects
    if bans := protections(body):
        return bans
    if access := access_claims(body):
        return access
    if window := procedural_window(body):
        return (window,)
    if consequence := related_consequence(body):
        return (consequence,)
    listing = enumeration(body)
    if listing and listing.connective.text.casefold() == "and":
        if liabilities := parallel_liabilities(body, listing.lead, listing.items):
            return liabilities
        if coordinated := shared_actor(
            body, listing.lead, listing.markers, listing.items
        ):
            return coordinated
    if _START.match(body.text):
        if listing and listing.connective.text.casefold() == "and":
            if listed := _listed_subject(body, listing):
                return (listed,)
            branches = tuple(
                rule
                for item in listing.items
                if (rule := _operative(body, item, listing.lead))
            )
            if len(branches) == len(listing.items):
                return branches
        # Only split where a complete main predicate follows. An opening
        # condition can itself contain commas and coordinated alternatives.
        for boundary in reversed(list(re.finditer(r",\s+", body.text))):
            guard = body.slice(0, boundary.start())
            if rule := _operative(body, body.slice(boundary.end()), guard):
                return (rule,)
        return ()
    if rule := _operative(body, body):
        return (rule,)
    return ()


def written_provisions(source: Source) -> tuple[Proposition, ...]:
    """Every selected subsection needs a complete, locally supported reading."""
    if len(source.text) > MAX_RULE_CHARACTERS:
        return ()
    _, sections = numbered_parts(source, nested_lists=True)
    parts = [(s.label, s.clause) for s in sections] or [
        ("", sentence) for sentence in sentence_regions(source.text)
    ]
    if len(parts) == 2 and (pair := adjacent_penalty(parts[0][1], parts[1][1])):
        return tuple(
            replace(rule, number=part[0])
            for rule, part in zip(pair, parts, strict=True)
        )
    rules = []
    for number, part in parts:
        if report := _DOCUMENT_REPORT.fullmatch(part.text):
            p = Capture(part, report)
            question = (
                (p["words"], "Does the report describe permission or a possible event?")
                if _REPORTED_POWER.search(p["words"].text)
                else None
            )
            rules.append(
                Proposition(
                    part,
                    "state",
                    (),
                    (part,),
                    p["head"],
                    (Detail("reported words", p["words"], question=question),),
                    number=number,
                )
            )
            continue
        statements: tuple[Proposition, ...]
        if len(parts) > 1 and (base := base_liability(part)):
            statements = (base,)
        elif not (statements := _sentence(part)):
            return ()
        for rule in statements:
            subject = re.split(
                r"^(?:shall|may|must)\b|\b(?:shall|may|must)$|"
                r"\b(?:shall|must)\s+(?:not\s+be|suffer|not\s+make\s+(?:any|a)\s+presumption)\b|"
                r"\b(?:is\s+to|must|shall|may)\s+presume|\b(?:shall|may)\s+be\b|"
                r"\bmay\s+(?:show|demonstrate|prove|establish|give|grant|close|request|recover|use|order)\b|"
                r"\b(?:must|shall)\s+(?:be|cause|comply|have|show|bear|include|contain|display|give)\b",
                rule.predicate.text,
                flags=re.IGNORECASE,
            )[0]
            if _REPORT.search(re.sub(r"^that\s+", "", subject, flags=re.IGNORECASE)):
                return ()
            rules.append(replace(rule, number=number))
    return closure_question(rules)
