"""Bound complete statutory propositions before interpreting their internal lists."""

import re
from dataclasses import replace

from .action_scope import independent_description
from .claim_scope import evidentiary_use, reporting_instruction
from .conviction_wording import (
    adjacent_penalty,
    base_liability,
    conviction_pair,
    implied_penalty,
    recovery,
)
from .coordinated_directions import coordinated_directions
from .declaration_scope import declaration
from .earlier_rules import earlier_limit
from .evidential_relations import evidence_extent, evidence_rules
from .evidentiary_permission import evidentiary_permission
from .guarded_steps import copular_step, guarded_step, result_duty
from .layout import MAX_RULE_CHARACTERS
from .numbered_scope import numbered_parts
from .order_effects import order_effects
from .parallel_consequences import parallel_liabilities, related_consequence
from .presumption import document_inference, presumptions
from .procedural_access import access_claims, closure_question
from .procedural_steps import procedural_step, simple_action
from .procedural_windows import procedural_window
from .protections import protections
from .provision_lists import LIST_OPENING, Enumeration, enumeration, list_details
from .provision_parts import Dependency, Description, Detail, Proposition, Provision
from .rule_passage import Capture, Passage
from .shared_lead import decision_after_list, shared_actor
from .source import Source
from .temporal_scope import sentence_regions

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
_SCOPED_MEANING = re.compile(
    r"(?P<scope>in\s+this\s+(?:section|part|act)(?:\s+and\s+section\s+\d+[a-z]*)?)"
    r"\s+but\s+(?P<limit>subject\s+to\s+subsection\s*\((?P<number>\d+[a-z]?)\)),\s*"
    r'(?P<head>[“"][^“”"]+[”"]\s+(?:means|includes))\s+(?P<meaning>[^;]+)',
    re.IGNORECASE,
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
_EVIDENCE_TAIL = re.compile(
    r"\bor\s+to\s+be\s+[^,;]+,\s*(?P<tail>(?:made|given|signed|taken|issued|"
    r"executed|lodged|kept|prepared|certified|delivered|produced|filed|sent)\s+.+)",
    re.IGNORECASE | re.DOTALL,
)


def _operative(
    sentence: Passage, body: Passage, guard: Passage | None = None
) -> Proposition | None:
    prefix = (guard,) if guard else ()
    when = (Detail("when", guard),) if guard else ()
    if guard and (extent := evidence_extent(sentence, body, guard)):
        return extent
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
        details = document_inference(facts) or list_details(facts, "facts presumed")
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
            (*when, *list_details(capture["terms"], "terms of order")),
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
                *list_details(capture["test"], "further test" if guard else "test"),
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
        and LIST_OPENING.search(match["test"])
    ):
        capture = Capture(body, match)
        return Proposition(
            sentence,
            "state",
            (capture["test"],),
            (capture["head"],),
            capture["head"],
            list_details(capture["test"], "offence condition"),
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
    if not guard and (match := _SCOPED_MEANING.fullmatch(body.text)):
        p = Capture(body, match)
        return Proposition(
            sentence,
            "state",
            (),
            (body,),
            p["head"],
            (
                Detail("applies in", p["scope"]),
                Detail("limit", p["limit"]),
                Detail("meaning", p["meaning"]),
            ),
            reference=Dependency(match["number"].upper(), "subject to", p["limit"]),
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
            list_details(capture["list"], "meaning"),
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
            list_details(capture["cases"], "ends when"),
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
    if directions := coordinated_directions(body):
        return (directions,)
    if step := result_duty(body) or copular_step(body):
        return (step,)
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
    if proofs := evidence_rules(body, listing):
        return proofs
    if listing and (decision := decision_after_list(body, listing)):
        return (decision,)
    if listing and listing.connective.text.casefold() == "and":
        if liabilities := parallel_liabilities(body, listing.lead, listing.items):
            return liabilities
        if coordinated := shared_actor(body, listing):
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
    if statement := evidentiary_use(body) or declaration(body):
        return (statement,)
    return ()


def _reported_subject(rule: Proposition) -> bool:
    subject = re.split(
        r"^(?:shall|may|must|(?:is|are)\s+required\s+to)\b|\b(?:shall|may|must)(?:\s+(?:also|not))?$|"
        r"\b(?:shall|must)\s+(?:suffer|not\s+make\s+(?:any|a)\s+presumption)\b|"
        r"\b(?:is\s+to|must|shall|may)\s+presume|\b(?:shall|may|must)\s+(?:(?:also|not)\s+)?be\b|"
        r"\b(?:must|shall)\s+(?:not\s+)?(?:infer|conclude|prove|show|establish)\b|"
        r"\bmay\s+(?:show|demonstrate|prove|establish|give|grant|close|request|recover|use|order)\b|"
        r"\b(?:must|shall)\s+(?:be|cause|comply|have|show|bear|include|contain|display|give)\b",
        rule.predicate.text,
        flags=re.IGNORECASE,
    )[0]
    return bool(_REPORT.search(re.sub(r"^that\s+", "", subject, flags=re.IGNORECASE)))


def joint_propositions(part: Passage) -> tuple[Proposition, ...]:
    """Return the independently checkable group sharing this sentence."""
    statements = _sentence(part)
    if len(statements) < 2 or any(_reported_subject(r) for r in statements):
        return ()
    return statements


def written_provisions(source: Source) -> tuple[Provision, ...]:
    """Account for each sentence, including any independently withheld wording."""
    if len(source.text) > MAX_RULE_CHARACTERS:
        return ()
    _, sections = numbered_parts(source, nested_lists=True)
    if any(section.isolated_mixed_condition for section in sections):
        # Leave the unsettled branch to the numbered partial reading.
        return ()
    parts = [(s.label, s.clause) for s in sections] or [
        ("", sentence) for sentence in sentence_regions(source.text)
    ]
    cited = {ref.local_number for s in sections for ref in s.references}
    rules: list[Provision] = []
    remaining = iter(enumerate(parts))
    for index, (number, part) in remaining:
        if index and (limit := earlier_limit(part, rules)):
            rules.append(replace(limit, number=number))
            continue
        if index + 1 < len(parts) and (
            pair := adjacent_penalty(part, parts[index + 1][1])
        ):
            _, (next_number, _) = next(remaining)
            rules.extend(
                (replace(pair[0], number=number), replace(pair[1], number=next_number))
            )
            continue
        if instruction := reporting_instruction(part):
            rules.append(replace(instruction, number=number))
            continue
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
            if len(parts) < 2:
                return ()
            previous = rules[-1] if rules else None
            prior = previous if isinstance(previous, Proposition) else None
            if (
                step := guarded_step(part, prior)
                or procedural_step(part)
                or simple_action(part)
            ):
                statements = (step,)
            elif number not in cited and independent_description(part.text):
                rules.append(Description(part, number))
                continue
            else:
                return ()
        for rule in statements:
            if _reported_subject(rule):
                return ()
            rules.append(replace(rule, number=number))
    return (
        closure_question(rules)
        if any(isinstance(r, Proposition) for r in rules)
        else ()
    )
