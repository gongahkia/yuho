"""Checked provisions and decisions as plain data, for agents, the web page and other programs."""

from collections.abc import Mapping

from .compile import Checked
from .evaluate import Case, Decision, Question, Result, describe, is_offence
from .ground import Grounding
from .tree import Bind, Cite, Expect, Fact, Group, Member, Statute, punishments_of

TRANSPILE_VERSION = "yuho.provisions/v2"

KEYWORDS = {
    "statute": "One section of an Act: its conditions, what follows from them, and its exceptions.",
    "definitions": "Terms the section itself defines, each quoted from the section.",
    "roles": "The other people and things the section speaks of besides the person it applies "
    'to, each by the section\'s words: `principal := "the person abetted"`. A test says who '
    "fills one with `given A as principal;`.",
    "of": "After a reference: it is decided for whoever fills that role, on that person's own "
    "facts: `refers 378 of principal`. `refers offence of principal` is any offence of the Act. "
    "With nobody in the role it is asked as a plain fact.",
    "as": "In a test: `given A as principal;` says the person named A fills that role. "
    "`given A as 107.principal;` is a role of another section.",
    "offence": "After `refers`, with `of`: any offence of the Act, made out by whoever fills the role.",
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
    "`refers breach 13` (that section's duty was broken), `refers 300.name` (it applies through "
    "that part) or `refers part 300.name` (that part alone is so, whatever becomes of 300). "
    "Several are joined by `or` (any one) or by `and` (every one). In a penalty, "
    "`refers offence of principal;` is the punishment of whichever offence is made out against "
    "that person, and `refers 193;` "
    "is the punishment section 193 provides.",
    "part": "After `refers`: only the named part of the section is asked about, not whether the "
    "section applies. It may name a part of this very provision.",
    "and": "Between sections an element refers to: every one of them is needed.",
    "includes": "Like `refers`, but one way: where the section named applies, this element is so; "
    "where it does not, the element is still open and is asked as a fact of its own. For words "
    'wider than the section named: `"the act abetted is committed" includes offence of principal`.',
    "cites": "The section that says what these words mean: `cites 23` or `cites 23.name`. "
    "It is a link for the reader and decides nothing; the fact is still stated.",
    "from": 'After a quotation: the words are another section\'s, `"words" from 255`. '
    "They are compared with that section's text.",
    "effects": "What follows when the conditions are met: duties, bans, powers and legal results.",
    "factors": "Facts that do not decide whether the section applies, only which penalty follows: "
    'a dwelling, a second conviction, trial on indictment. Each is `name := "the section\'s words"`.',
    "obligation": "Something the section says must be done. Not doing it is a breach.",
    "prohibition": "Something the section says must not be done. Doing it is a breach.",
    "permission": "Something the section allows.",
    "consequence": "A legal result the section declares, such as a status or a deemed fact.",
    "penalty": "The punishment this section itself provides. Its figures must appear in the section.",
    "otherwise": "In a penalty: it follows where no penalty with `when` does, as in "
    '"in any other case".',
    "when": "This penalty applies only where the named element or factor is so. "
    "`when not name` applies where it is not so; `when a, not b` needs both.",
    "illustration": "An example the Act gives, quoted from the section. With given and expect it is run against the encoding.",
    "general_exception": "A provision that, when it applies, means nothing done is an offence under the Act. It is weighed for every offence.",
    "exception": "A case the section carves out: its quoted words, or elements of its own.",
    "unless": "Inside an exception, its proviso: where every condition in it is so, the exception is lost.",
    "test": "A fact pattern checked against the section: given, without, then expect an outcome.",
    "scenario": "In a test: the facts told as a short story, in your own words, for a reader "
    "to work through before seeing the answer. It decides nothing.",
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
    if quote is None:  # the drafter's own wording, or no Act text to find it in
        written = getattr(node, "text", None)
        return {
            "in_statute": False,
            **({"text": written.value} if written is not None else {}),
        }
    return {
        "in_statute": True,
        "quote": quote.text,
        **({"from": quote.section} if quote.section else {}),
        "bytes": [[a.start, a.end] for a in quote.anchors],
        **({"note": quote.note} if quote.note else {}),
    }


def _cited(cites: tuple[Cite, ...]) -> dict[str, object]:
    """Sections that say what the words mean. They decide nothing."""
    listed = [{"section": c.section, "name": c.name} for c in cites]
    return {"cites": listed} if cites else {}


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
                ("refers_all_of" if member.joined == "and" else "refers_any_of"): [
                    {
                        "section": r.section,
                        "name": r.name,
                        "negated": r.negated,
                        "breach": r.breach,
                        **({"part": True} if r.part else {}),
                        **({"of": r.of} if r.of else {}),
                    }
                    for r in member.refers
                ]
            }
            if member.refers
            else {}
        ),
        **({"includes": True} if member.includes else {}),
        **_cited(member.cites),
    }


def _fact(fact: Fact) -> str:
    return f"{fact.section}.{fact.name}" if fact.section else fact.name


def _stated(binds: tuple[Bind, ...], **stated: tuple[Fact, ...]) -> dict[str, object]:
    """A test's facts: the unnamed person's under each word, other people under `people`."""
    people: dict[str, dict[str, list[str]]] = {}
    for bind in binds:
        people.setdefault(bind.who, {}).setdefault("as", []).append(bind.text)
    for word, facts in stated.items():
        for fact in facts:
            if fact.who:
                people.setdefault(fact.who, {}).setdefault(word, []).append(_fact(fact))
    return {
        **{w: [_fact(f) for f in facts if not f.who] for w, facts in stated.items()},
        **({"people": people} if people else {}),
    }


def _expect(expect: Expect) -> dict[str, object]:
    """`text` is what the source says; the rest is the same thing taken apart."""
    return {
        "text": expect.text,
        "section": expect.section,
        **({"who": expect.who} if expect.who else {}),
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
        "checked_against_statute": grounding.matches,
        "operative_words": grounding.words,
        "quoted_words": grounding.covered,
        **({"note": statute.note} if statute.note else {}),
        "definitions": [
            {"term": d.term, **_span(grounding, d)} for d in statute.definitions
        ],
        **(
            {"roles": [{"name": r.name, **_span(grounding, r)} for r in statute.roles]}
            if statute.roles
            else {}
        ),
        "conditions": {
            "all_of": [_tree(grounding, member) for member in statute.elements]
        },
        "effects": [
            {"name": e.name, "force": e.force, **_span(grounding, e)}
            for e in statute.effects
        ],
        "factors": [
            {"name": f.name, **_span(grounding, f), **_cited(f.cites)}
            for f in statute.factors
        ],
        "penalties": [
            {
                "when": p.when,
                "selectors": [
                    {
                        "name": s.name,
                        "so": s.so,
                        **(
                            {"or": [{"name": o.name, "so": o.so} for o in s.either]}
                            if s.either
                            else {}
                        ),
                    }
                    for s in p.selectors
                ],
                **({"otherwise": True} if p.otherwise else {}),
                "in_words": describe(p),
                **(
                    {"refers": referred}
                    if (
                        referred := [
                            m.section
                            for m in punishments_of(p.members)
                            if m.kind == "refers" and not m.of
                        ]
                    )
                    else {}
                ),
                **(
                    {"refers_offence_of": roles}
                    if (roles := [m.of for m in punishments_of(p.members) if m.of])
                    else {}
                ),
                "bytes": [[a.start, a.end] for a in grounding.punishment],
            }
            for p in statute.penalties
        ],
        "illustrations": [
            {
                **_span(grounding, i),
                **(
                    {
                        **_stated(
                            i.binds,
                            given=i.given,
                            without=i.without,
                            assume=i.assume,
                            assume_not=i.assume_not,
                        ),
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
                **({"scenario": t.scenario.value} if t.scenario else {}),
                **_stated(t.binds, given=t.given, without=t.without),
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
                "applies": "yes" if chosen else p.condition,
            }
            for p, chosen in result.penalties
        ],
        **(
            {
                "penalty_of_anothers_offence": [
                    {
                        "role": t.role,
                        "section": t.section,
                        "in_words": describe(t.penalty),
                        "applies": "yes" if t.follows else "not yet known",
                    }
                    for t in result.taken
                ]
            }
            if result.taken
            else {}
        ),
        "sections_not_encoded": result.unresolved,
        "general_exceptions_not_considered": result.general if result.holds else [],
        "trace": result.text(),
    }


def survey_data(results: list[Result], limit: int) -> dict[str, object]:
    """A checklist across an Act: what the facts make out, and what each offence still needs."""
    return {
        "offences": [
            {
                "section": r.section,
                "title": r.statute.title,
                "outcome": r.outcome,
                "in_words": r.wording(),
                "liability": liability(r),
                "exceptions_raised": r.raised,
                "penalty": [
                    {
                        "in_words": describe(p),
                        "applies": "yes" if chosen else p.condition,
                    }
                    for p, chosen in r.penalties
                ],
                "missing": [question_data(q) for q in r.questions],
                "sections_not_encoded": r.unresolved,
            }
            for r in results[:limit]
        ],
        "left_out": max(0, len(results) - limit),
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
            if not owner:
                raise ValueError(
                    f"Write “{written}” as section.name, such as 378.{name}."
                )
            if owner not in provisions:
                raise ValueError(f"Section {owner} is not encoded.")
            if name not in named(provisions[owner]):
                raise ValueError(
                    f"Section {owner} has nothing named “{name}”. It has: {', '.join(named(provisions[owner]))}."
                )
            facts[(owner, name)] = value
    return facts


def case_from(
    provisions: Mapping[str, Statute],
    section: str,
    others: Mapping[str, Mapping[str, list[str]]],
) -> Case:
    """The other people of a question, checked against what the provisions define.

    Each is `{"as": ["principal"], "given": ["378.takes"], "without": [...]}`. A role is written
    `role`, `section.role` or `role of PERSON`.
    """
    people: dict[str, dict[tuple[str, str], bool]] = {}
    roles: dict[tuple[str, str, str], str] = {}
    for who, said in others.items():
        if not who.isidentifier():
            raise ValueError(f"A person is named by one word, not “{who}”.")
        unknown = set(said) - {"as", "given", "without"}
        if unknown:
            raise ValueError(
                f"For {who}, say `as`, `given` or `without`, not {', '.join(sorted(unknown))}."
            )
        people[who] = facts_from(
            provisions,
            section,
            list(said.get("given", [])),
            list(said.get("without", [])),
        )
        for written in said.get("as", []):
            role, _, whose = (part.strip() for part in written.partition(" of "))
            owner, _, name = role.rpartition(".")
            owner = owner or section
            if owner not in provisions:
                raise ValueError(f"Section {owner or '?'} is not encoded.")
            known = [r.name for r in provisions[owner].roles]
            if name not in known:
                raise ValueError(
                    f"Section {owner} has no role “{name}”. "
                    + (
                        f"It has: {', '.join(known)}."
                        if known
                        else "It names no roles."
                    )
                )
            if roles.setdefault((whose, owner, name), who) != who:
                raise ValueError(
                    f"“{name}” is already {roles[(whose, owner, name)]}: one person fills a role."
                )
    return Case(people, roles)


def others_from(written: list[str]) -> dict[str, dict[str, list[str]]]:
    """Other people as typed on a command line: `A as principal: 378.takes, not 378.consent`."""
    others: dict[str, dict[str, list[str]]] = {}
    for line in written:
        head, _, facts = line.partition(":")
        who, _, filled = (part.strip() for part in head.partition(" as "))
        said = others.setdefault(who, {"as": [], "given": [], "without": []})
        said["as"] += [role.strip() for role in filled.split(",") if role.strip()]
        for fact in (f.strip() for f in facts.split(",")):
            if fact.startswith("not "):
                said["without"].append(fact[4:].strip())
            elif fact:
                said["given"].append(fact)
    return others
