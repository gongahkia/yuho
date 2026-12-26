"""Checked provisions and decisions as plain data, for agents, the web page and other programs."""

from collections.abc import Mapping

from .compile import Checked
from .evaluate import Decision, Question, Result, describe, is_offence
from .ground import Grounding
from .tree import Expect, Fact, Group, Member, Statute

TRANSPILE_VERSION = "yuho.provisions/v2"

KEYWORDS = {
    "statute": "One section of an Act: its conditions, what follows from them, and its exceptions.",
    "definitions": "Terms the section itself defines, each quoted from the section.",
    "elements": "What must be shown for the section to apply. Those listed directly are all needed.",
    "conditions": "The same as elements: what must be so for the section to apply.",
    "all_of": "Every item inside is needed. In a penalty: every punishment is imposed.",
    "any_of": "Any one item inside is enough. In a penalty: any of these, or several together.",
    "one_of": "In a penalty: exactly one of these.",
    "actus_reus": "A physical element of an offence: the conduct, or its result. Quote the section.",
    "mens_rea": "A mental element of an offence: intention, knowledge or another state of mind. Quote the section.",
    "circumstance": "A fact that must exist alongside the conduct. Quote the section.",
    "condition": "A fact that must be so for the section to apply. Quote the section.",
    "refers": "This element is decided by another section: `refers 300`, `refers not 300`, "
    "`refers breach 13` (that section's duty was broken) or `refers 300.name` (one element of it).",
    "effects": "What follows when the conditions are met: duties, bans, powers and legal results.",
    "obligation": "Something the section says must be done. Not doing it is a breach.",
    "prohibition": "Something the section says must not be done. Doing it is a breach.",
    "permission": "Something the section allows.",
    "consequence": "A legal result the section declares, such as a status or a deemed fact.",
    "penalty": "The punishment this section itself provides. Its figures must appear in the section.",
    "when": "This penalty applies only where the named element is made out.",
    "illustration": "An example the Act gives, quoted from the section. With given and expect it is run against the encoding.",
    "general_exception": "A provision that, when it applies, means nothing done is an offence under the Act. It is weighed for every offence.",
    "exception": "A case the section carves out: its quoted words, or elements of its own.",
    "unless": "Inside an exception, its proviso: where every condition in it is so, the exception is lost.",
    "test": "A fact pattern checked against the section: given, without, then expect an outcome.",
    "given": "Facts that are so. Write `300.name` for an element of another section.",
    "without": "Facts that are not so. A fact not mentioned stays unknown.",
    "assume": "In an illustration: facts its words leave unsaid and its conclusion needs. "
    "Write `not name` for one that is not so. They count as facts and are reported apart.",
    "expect": "What the facts give. An outcome: made_out or applies, not_made_out or "
    "does_not_apply, excepted, undetermined, breached or complied. Or another section's "
    "outcome, `expect 378 not_made_out`. Or whether one named part is so, `expect [not] name`.",
}


def _span(grounding: Grounding, node: object) -> dict[str, object]:
    quote = grounding.quotes.get(id(node))
    if quote is None:
        return {"in_statute": False}
    return {
        "in_statute": True,
        "quote": quote.text,
        "bytes": [[a.start, a.end] for a in quote.anchors],
        **({"note": quote.note} if quote.note else {}),
    }


def _tree(grounding: Grounding, member: Member) -> dict[str, object]:
    if isinstance(member, Group):
        named_ = {"name": member.name} if member.name else {}
        return {
            **named_,
            member.combinator: [_tree(grounding, inner) for inner in member.members],
        }
    return {
        "name": member.name,
        "kind": member.kind,
        **_span(grounding, member),
        **(
            {
                "refers_any_of": [
                    {
                        "section": r.section,
                        "name": r.name,
                        "negated": r.negated,
                        "breach": r.breach,
                    }
                    for r in member.refers
                ]
            }
            if member.refers
            else {}
        ),
    }


def _fact(fact: Fact) -> str:
    return f"{fact.section}.{fact.name}" if fact.section else fact.name


def _expect(expect: Expect) -> dict[str, object]:
    """`text` is what the source says; the rest is the same thing taken apart."""
    return {
        "text": expect.text,
        "section": expect.section,
        **(
            {"outcome": expect.outcome}
            if expect.outcome is not None
            else {"part": expect.name, "value": expect.value}
        ),
    }


def statute_data(grounding: Grounding) -> dict[str, object]:
    statute = grounding.statute
    return {
        "section": statute.section,
        "title": statute.title,
        "kind": "offence" if is_offence(statute) else statute.kind,
        "checked_against_statute": grounding.ok,
        "operative_words": grounding.words,
        "quoted_words": grounding.covered,
        **({"note": statute.note} if statute.note else {}),
        "definitions": [
            {"term": d.term, **_span(grounding, d)} for d in statute.definitions
        ],
        "conditions": {
            "all_of": [_tree(grounding, member) for member in statute.elements]
        },
        "effects": [
            {"name": e.name, "force": e.force, **_span(grounding, e)}
            for e in statute.effects
        ],
        "penalties": [
            {
                "when": p.when,
                "in_words": describe(p),
                "bytes": [[a.start, a.end] for a in grounding.punishment],
            }
            for p in statute.penalties
        ],
        "illustrations": [
            {
                **_span(grounding, i),
                **(
                    {
                        "given": [_fact(f) for f in i.given],
                        "without": [_fact(f) for f in i.without],
                        "assume": [_fact(f) for f in i.assume],
                        "assume_not": [_fact(f) for f in i.assume_not],
                        "expect": _expect(i.expect),
                    }
                    if i.expect is not None
                    else {}
                ),
            }
            for i in statute.illustrations
        ],
        "exceptions": [
            {
                "label": e.label,
                **(
                    _span(grounding, e)
                    if e.text is not None
                    else {"all_of": [_tree(grounding, m) for m in e.members]}
                ),
                **(
                    {"unless": {"all_of": [_tree(grounding, m) for m in e.unless]}}
                    if e.unless
                    else {}
                ),
            }
            for e in statute.exceptions
        ],
        "tests": [
            {
                "name": t.name,
                "given": [_fact(f) for f in t.given],
                "without": [_fact(f) for f in t.without],
                "expect": _expect(t.expect),
            }
            for t in statute.tests
        ],
        "findings": [
            {"severity": f.severity, "code": f.code, "message": f.message}
            for f in grounding.findings
        ],
    }


def findings_data(checked: Checked) -> list[dict[str, object]]:
    return [
        {
            "severity": f.severity,
            "code": f.code,
            "message": f.message,
            **(
                {
                    "line": f.span.line,
                    "column": f.span.col,
                    "end_line": f.span.end_line,
                    "end_column": f.span.end_col,
                }
                if f.span
                else {}
            ),
        }
        for f in checked.findings
    ]


def question_data(question: Question) -> dict[str, object]:
    asks = {
        "exception": "Does this exception apply?",
        "obligation": "Was this duty carried out?",
        "prohibition": "Was this forbidden thing done?",
    }.get(question.kind, "Is this so?")
    return {
        "section": question.section,
        "name": question.name,
        "kind": question.kind,
        "asks": asks,
        "statute_words": question.text,
        **({"explanation": question.note} if question.note else {}),
        "about": question.phase,
    }


def liability(result: Result) -> str | None:
    """For an offence: whether liability is made out on these facts. None for other provisions."""
    if not result.criminal:
        return None
    return {"applies": "liable", "undetermined": "unknown"}.get(
        result.outcome, "not liable"
    )


def result_data(result: Result) -> dict[str, object]:
    statute: Statute = result.statute
    return {
        "section": statute.section,
        "title": statute.title,
        "outcome": result.outcome,
        "in_words": result.wording(),
        "liability": liability(result),
        "exceptions_raised": result.raised,
        "exceptions_not_known": result.open_exceptions,
        "duties": [
            {
                "name": d.effect.name,
                "force": d.effect.force,
                "statute_words": d.effect.text.value,
                "status": d.status,
            }
            for d in result.duties
        ],
        "follows": [
            {"name": e.name, "force": e.force, "statute_words": e.text.value}
            for e in statute.effects
            if result.holds and e.force in {"permission", "consequence"}
        ],
        "penalty": [
            {
                "in_words": describe(p),
                "when": p.when,
                "applies": "yes" if chosen else "if " + str(p.when),
            }
            for p, chosen in result.penalties
        ],
        "sections_not_encoded": result.unresolved,
        "general_exceptions_not_considered": result.general if result.holds else [],
        "trace": result.text(),
    }


def decision_data(decision: Decision) -> dict[str, object]:
    """The answer so far, and the facts that could still change it."""
    return {
        **result_data(decision.result),
        "follow_on": [result_data(other) for other in decision.follow_on],
        "settled": not decision.unknown,
        "next_question": question_data(decision.next) if decision.next else None,
        "still_unknown": [question_data(q) for q in decision.unknown],
    }


def facts_from(
    provisions: Mapping[str, Statute],
    section: str,
    given: list[str],
    without: list[str],
) -> dict[tuple[str, str], bool]:
    """Facts written as `name` or `section.name`, checked against what the provisions define."""
    from .tree import named

    facts: dict[tuple[str, str], bool] = {}
    for value, names in ((True, given), (False, without)):
        for written in names:
            owner, _, name = written.rpartition(".")
            owner = owner or section
            if owner not in provisions:
                raise ValueError(f"Section {owner} is not encoded.")
            if name not in named(provisions[owner]):
                raise ValueError(
                    f"Section {owner} has nothing named “{name}”. It has: {', '.join(named(provisions[owner]))}."
                )
            facts[(owner, name)] = value
    return facts
