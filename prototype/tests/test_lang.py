"""The `.yh` language, on fictional sections so no statute text is needed."""

import asyncio
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
from yuho import cli
from yuho.diagnostics import CompilerError
from yuho.graph import source_map
from yuho.lang.ask import interview, summary
from yuho.lang.compile import check_file, check_text
from yuho.lang.draft import command, draft
from yuho.lang.english import english
from yuho.lang.evaluate import decide, describe
from yuho.lang.export import decision_data, statute_data
from yuho.lang.ground import locate
from yuho.lang.ladder import ladder
from yuho.lang.parse import parse
from yuho.workbench import _inspect_reading

TEXT = (
    "Whoever, being the keeper of a stall, knowingly sells stale bread or sour milk, "
    "and thereby causes illness to any person, is said to commit "
    "“unwholesome vending”, and shall be punished with imprisonment for a term which "
    "may extend to 2 years, or with fine which may extend to $3,000, or with both.\n"
    "Exception.—A keeper who sells to a person who asked for stale bread commits no "
    "offence.\n"
    "Illustration\n"
    "A, the keeper of a stall, knowing that his bread is stale, sells it to Z, who "
    "falls ill. A commits unwholesome vending.\n"
)
YH = """statute 9 "Unwholesome vending" {
    definitions {
        vending := "is said to commit “unwholesome vending”";
    }
    elements {
        all_of {
            /// only a stallkeeper can commit this
            circumstance keeper := "being the keeper of a stall";
            mens_rea knowingly := "knowingly";
            any_of sale {
                actus_reus bread := "sells stale bread";
                actus_reus milk := "sour milk";
            }
            actus_reus illness := "thereby causes illness to any person";
        }
    }
    penalty any_of {
        imprisonment up to 2 years;
        fine up to $3,000;
    }
    illustration a {
        "A, the keeper of a stall, knowing that his bread is stale, sells it to Z, who falls ill. A commits unwholesome vending."
        given keeper, knowingly, bread, illness;
        expect made_out;
    }
    exception asked {
        "A keeper who sells to a person who asked for stale bread"
    }
    test "the illustration" {
        given keeper, knowingly, bread, illness;
        expect made_out;
    }
    test "nobody fell ill" {
        given keeper, knowingly, milk;
        without illness;
        expect not_made_out;
    }
    test "the buyer asked for it" {
        given keeper, knowingly, bread, illness, asked;
        expect excepted;
    }
    test "we are not told what the keeper knew" {
        given keeper, bread, illness;
        expect undetermined;
    }
}
"""
# A second, non-criminal Act: a duty, its exception, and the offence for breaching it.
DUTY_TEXT = (
    "4.—(1)  A stallholder who sells cooked food to the public must display the "
    "stallholder’s licence at the stall.\n"
    "(2)  Subsection (1) does not apply to a stallholder who sells cooked food only at "
    "a private function.\n"
)
DUTY = """statute 4 "Display of licence" {
    conditions {
        condition stallholder := "A stallholder";
        /// selling to the public, not privately
        condition sells_food := "sells cooked food to the public";
    }
    effects {
        obligation display_licence := "must display the stallholder’s licence at the stall";
    }
    exception private_function {
        "does not apply to a stallholder who sells cooked food only at a private function"
    }
    test "a stall that shows its licence complies" {
        given stallholder, sells_food, display_licence;
        expect complied;
    }
    test "a stall that hides its licence is in breach" {
        given stallholder, sells_food;
        without display_licence;
        expect breached;
    }
    test "a private function is outside the duty" {
        given stallholder, sells_food, private_function;
        expect excepted;
    }
    test "not yet known whether the licence is shown" {
        given stallholder, sells_food;
        expect applies;
    }
}
"""
OFFENCE_TEXT = (
    "5.  Any stallholder who contravenes section 4(1) shall be guilty of an offence and "
    "shall be liable on conviction to a fine not exceeding $2,000 or to imprisonment "
    "for a term not exceeding 3 months or to both.\n"
)
OFFENCE = """statute 5 "Offence" {
    elements {
        circumstance stallholder := "Any stallholder";
        actus_reus contravenes := "contravenes section 4(1)" refers breach 4;
    }
    penalty any_of {
        fine up to $2,000;
        imprisonment up to 3 months;
    }
    test "hiding the licence is an offence" {
        given stallholder, 4.stallholder, 4.sells_food;
        without 4.display_licence;
        expect made_out;
    }
    test "showing the licence is no offence" {
        given stallholder, 4.stallholder, 4.sells_food, 4.display_licence;
        expect not_made_out;
    }
    test "nothing is known" {
        expect undetermined;
    }
}
"""


def _check(yh: str = YH, text: str | None = TEXT, others=None):
    return check_text(
        yh, "stall.yh", text.encode() if text is not None else None, others
    )


def _codes(checked) -> list[str]:
    return [finding.code for finding in checked.findings]


def _provisions() -> dict:
    return {s.section: s for text in (YH, DUTY, OFFENCE) for s in parse(text)[0]}


def _facts(**stated: bool) -> dict:
    """Facts as section_name=value: `s4_display_licence=False`."""
    return {tuple(name[1:].split("_", 1)): value for name, value in stated.items()}


def test_every_quotation_is_located_in_the_section() -> None:
    checked = _check()
    assert checked.ok and _codes(checked) == []
    grounding = checked.groundings[0]
    data = TEXT.encode()
    for quote in grounding.quotes.values():
        found = " … ".join(data[a.start : a.end].decode() for a in quote.anchors)
        assert found.casefold() == quote.text.casefold()
    assert grounding.covered < grounding.words  # joining words are left unquoted
    assert [t.passed for t in checked.tests] == [True] * 5
    assert [t.illustration for t in checked.tests] == [False] * 4 + [True]


def test_ellipsis_joins_two_parts_and_quotes_fold() -> None:
    assert locate(TEXT, "knowingly sells … to any person") == ((38, 53), (107, 120))
    assert locate(
        TEXT, 'commit "unwholesome vending"'
    )  # straight quotes match curly ones
    assert locate(TEXT, "knowingly vends") == ()


def test_a_paraphrase_is_refused_with_the_nearest_wording() -> None:
    checked = _check(
        YH.replace('"sells stale bread"', '"sells stale bread to the public"')
    )
    finding = next(f for f in checked.findings if f.code == "NOT_IN_STATUTE")
    assert not checked.ok and finding.span.line == 11
    assert "The statute has “sells stale bread”" in finding.message
    assert "/// comment" in finding.message


def test_penalty_must_be_stated_by_the_section() -> None:
    wrong = _check(YH.replace("2 years", "7 years"))
    assert "PENALTY_FIGURE" in _codes(wrong)
    assert "does not mention 7 years" in wrong.findings[0].message
    bare = TEXT.replace(
        ", and shall be punished with imprisonment for a term which may extend to 2 "
        "years, or with fine which may extend to $3,000, or with both",
        "",
    )
    assert "PENALTY_NOT_IN_SECTION" in _codes(_check(text=bare))
    assert "PENALTY_WHEN" in _codes(
        _check(YH.replace("penalty any_of {", "penalty any_of when theft {"))
    )


def test_penalties_read_as_plain_english() -> None:
    def said(body: str) -> str:
        statutes, problems = parse(f'statute 1 "P" {{ penalty {body} }}')
        assert problems == []
        return describe(statutes[0].penalties[0])

    assert (
        said("any_of { imprisonment up to 3 years; fine; }")
        == "imprisonment for up to 3 years, or a fine, or both"
    )
    assert said("{ death; }") == "death"
    assert said(
        "one_of { death; all_of { imprisonment for life; optional caning; } }"
    ) == ("either death; or imprisonment for life, and possibly caning")
    assert said(
        "all_of { imprisonment at least 2 years up to 10 years; caning at least 6 strokes; optional fine up to $5,000; }"
    ) == (
        "imprisonment for 2 to 10 years, and caning with at least 6 strokes, and possibly a fine of up to $5,000"
    )
    assert said('{ other "forfeiture of the stall"; }') == "“forfeiture of the stall”"


def test_all_of_over_a_written_or_is_refused() -> None:
    swapped = YH.replace("            any_of sale {\n", "            all_of sale {\n")
    finding = next(f for f in _check(swapped).findings if f.code == "JOINED_OTHERWISE")
    assert "joins these with “or”" in finding.message


def test_unquoted_operative_words_are_reported_once_and_not_refused() -> None:
    thin = YH.replace('            mens_rea knowingly := "knowingly";\n', "").replace(
        "knowingly, ", ""
    )
    checked = _check(thin)
    warning = next(f for f in checked.findings if f.code == "NOT_ENCODED")
    assert warning.severity == "warning" and "“knowingly”" in warning.message
    assert all(
        f.severity != "error" or f.code.startswith("TEST") for f in checked.findings
    )
    both = _check(DUTY + OFFENCE, DUTY_TEXT + OFFENCE_TEXT)  # two provisions, one text
    assert both.ok and _codes(both).count("NOT_ENCODED") <= 1


def test_no_statute_text_and_a_repeated_name_are_errors() -> None:
    assert _codes(_check(text=None))[0] == "NO_SOURCE"
    twice = _check(YH.replace("actus_reus illness", "actus_reus bread"))
    assert "DUPLICATE_NAME" in _codes(twice)


@pytest.mark.parametrize(
    ("broken", "message"),
    [
        (YH.replace("all_of {", "all_of", 1), "Expected “{” after all_of"),
        (
            YH.replace("circumstance keeper", "circumstanse keeper"),
            "Did you mean “circumstance”?",
        ),
        (YH.replace('"knowingly";', '"knowingly;'), "This quotation is never closed"),
        (
            YH.replace("expect made_out", "expect not made_out"),
            "`expect not` takes the name of a part",
        ),
        (YH.replace("expect made_out", "expect 9 guilty"), "expects one of made_out"),
        (YH.replace("expect made_out", "expect given"), "expects one of made_out"),
        (
            YH.replace("mens_rea knowingly", "mens_rea given"),
            "is a word of the language",
        ),
        (YH.replace("up to 2 years", "up to two years"), "Expected a number"),
        (YH + "}", "A file is a list of statutes"),
        (YH.rstrip()[:-1], "is never closed"),
    ],
)
def test_syntax_errors_say_what_to_do_and_where(broken: str, message: str) -> None:
    checked = _check(broken)
    finding = next(f for f in checked.findings if f.code == "SYNTAX")
    assert message in finding.message and finding.span is not None


def test_one_mistake_does_not_hide_the_rest_of_the_file() -> None:
    broken = YH.replace("fine up to $3,000;", "fine upto $3,000;").replace(
        "expect excepted", "expect 9 exempted"
    )
    statutes, problems = parse(broken)
    assert len(problems) == 2 and "Did you mean “excepted”?" in problems[1].message
    assert (
        len(statutes) == 1 and len(statutes[0].tests) == 3
    )  # the other tests still parse
    typo = DUTY.replace("condition sells_food", "conditon sells_food")
    statutes, problems = parse(typo)  # one bad line keeps the rest of its block
    assert len(problems) == 1 and "Did you mean “condition”?" in problems[0].message
    assert [e.name for e in statutes[0].elements] == ["stallholder"] and len(
        statutes[0].effects
    ) == 1


def test_a_wrong_test_fails_and_an_unknown_name_is_named() -> None:
    failed = _check(YH.replace("expect not_made_out", "expect made_out"))
    finding = next(f for f in failed.findings if f.code == "TEST_FAILED")
    assert "expects made out, but these facts give not made out" in finding.message
    unknown = _check(YH.replace("without illness;", "without sickness;"))
    assert "nothing named “sickness”" in next(
        f.message for f in unknown.findings if f.code == "TEST_NAME"
    )
    clash = _check(YH.replace("without illness;", "without milk;"))
    assert "both gives and withholds milk" in next(
        f.message for f in clash.findings if f.code == "TEST_NAME"
    )
    power = DUTY.replace(
        "obligation display_licence", "permission display_licence"
    )  # a power is not a fact
    assert "is what follows from the conditions, not a fact" in next(
        f.message for f in _check(power, DUTY_TEXT).findings if f.code == "TEST_NAME"
    )


def test_the_sections_own_illustration_is_run_against_the_encoding() -> None:
    wrong = _check(
        YH.replace(
            "illness;\n        expect made_out;\n    }\n    exception",
            "illness;\n        expect not_made_out;\n    }\n    exception",
        )
    )
    finding = next(f for f in wrong.findings if f.code == "ILLUSTRATION_FAILED")
    assert "illustration (a) is marked not made out" in finding.message and not wrong.ok
    assert "the encoding gives made out" in finding.message
    quoted = _check(
        YH.replace(
            "        given keeper, knowingly, bread, illness;\n        expect made_out;\n    }\n    exception",
            "    }\n    exception",
        )
    )
    idle = next(f for f in quoted.findings if f.code == "ILLUSTRATION_NOT_RUN")
    assert quoted.ok and idle.severity == "info" and "not run: a" in idle.message
    half = parse(
        YH.replace(
            "illness;\n        expect made_out;\n    }\n    exception",
            "illness;\n    }\n    exception",
        )
    )[1]
    assert (
        "to say what outcome the facts give" in half[0].message
    )  # facts need an outcome
    unknown = _check(
        YH.replace(
            "given keeper, knowingly, bread, illness;\n        expect made_out;\n    }\n    exception",
            "given keeper, cheese;\n        expect made_out;\n    }\n    exception",
        )
    )
    assert "nothing named “cheese”" in next(
        f.message for f in unknown.findings if f.code == "TEST_NAME"
    )


GENERAL_TEXT = (
    "2.  Nothing is an offence which is done by a child below 10 years of age.\n"
    "3.  Except aggravated vending, nothing is an offence which is done by a person who is compelled to do it by threats.\n"
    "9.  Whoever sells stale bread commits vending and shall be punished with fine which may extend to $100.\n"
    "10.  Whoever commits vending at a school commits aggravated vending and shall be punished with fine which may extend to $500.\n"
)
GENERAL = """general_exception 2 "Child" {
    conditions {
        condition child := "a child below 10 years of age";
    }
    effects {
        consequence no_offence := "Nothing is an offence which is done";
    }
    test "a child" {
        given child;
        expect applies;
    }
}
general_exception 3 "Duress" {
    conditions {
        condition compelled := "compelled to do it by threats";
    }
    exception aggravated {
        condition is_aggravated := "Except aggravated vending" refers 10;
    }
}
statute 9 "Vending" {
    elements {
        actus_reus sells := "sells stale bread";
    }
    penalty {
        fine up to $100;
    }
    test "a child who sells stale bread commits no offence" {
        given sells, 2.child;
        expect excepted;
    }
}
statute 10 "Aggravated vending" {
    elements {
        actus_reus vending := "commits vending" refers 9;
        circumstance school := "at a school";
    }
    penalty {
        fine up to $500;
    }
}
"""


def test_a_general_exception_excuses_the_offence_charged() -> None:
    checked = _check(GENERAL, GENERAL_TEXT)
    assert checked.ok and [t.passed for t in checked.tests] == [True, True]
    provisions = checked.provisions

    def outcome(section: str, **stated: bool):
        return decide(provisions, section, _facts(**stated)).result

    plain = outcome("9", s9_sells=True)
    assert plain.outcome == "applies" and plain.general == ["2", "3"]  # none raised
    assert "General exceptions not considered: sections 2, 3" in summary(
        decide(provisions, "9", _facts(s9_sells=True))
    )
    child = outcome("9", s9_sells=True, s2_child=True)
    assert (child.outcome, child.raised, child.penalties) == (
        "excepted",
        ["section 2"],
        [],
    )
    assert outcome("9", s9_sells=True, s2_child=False).outcome == "applies"
    assert (
        outcome("9", s9_sells=True, s3_compelled=True).outcome == "excepted"
    )  # duress excuses the plain offence
    forced = outcome("10", s9_sells=True, s10_school=True, s3_compelled=True)
    assert (
        forced.outcome == "applies" and forced.raised == []
    )  # but not the one it excludes,
    assert (
        forced.values["vending"] is True
    )  # though that one is built on the plain offence
    assert (
        outcome("10", s9_sells=True, s10_school=True, s2_child=True).outcome
        == "excepted"
    )
    defence = outcome("2", s2_child=True)
    assert (
        defence.outcome == "applies"
        and not defence.criminal
        and defence.wording() == "applies"
    )
    typo = parse(GENERAL.replace("general_exception 2", "general_exeption 2"))[1]
    assert "Did you mean “general_exception”?" in typo[0].message
    # raised by name, before any fact of it is known: it is asked about, and nothing is settled
    sold = _facts(s9_sells=True)
    named_ = decide(provisions, "9", sold, weigh=frozenset({"2"}))
    assert named_.result.outcome == "undetermined" and named_.result.penalties == []
    assert [(q.section, q.name) for q in named_.questions] == [("2", "child")]
    assert named_.result.general == ["3"] and named_.result.open_exceptions == [
        "section 2"
    ]
    half = outcome("9", s9_sells=True, s2_child=False)  # raised and answered: it fails
    assert half.outcome == "applies" and half.penalties
    with pytest.raises(ValueError, match="Section 9 is not a general exception"):
        decide(provisions, "9", sold, weigh=frozenset({"9"}))
    # the ladder gives an offence one box for the Act's general exceptions, and none to a defence
    offence = next(g for g in checked.groundings if g.statute.section == "9")
    drawn = ladder(offence, None, provisions)[1].replace("<br/>", " ")
    assert "UNLESS a general exception applies: sections 2, 3" in drawn
    raised = decide(provisions, "9", _facts(s9_sells=True, s2_child=True)).result
    coloured = ladder(offence, raised, provisions)[1].replace("<br/>", " ")
    assert "(raised: section 2)" in coloured
    assert "n_general_exceptions" in next(
        line for line in coloured.splitlines() if line.endswith(" yes")
    )
    unraised = ladder(offence, decide(provisions, "9", sold).result, provisions)[1]
    assert "n_general_exceptions" in next(
        line for line in unraised.splitlines() if line.endswith(" unknown")
    )
    excuse = next(g for g in checked.groundings if g.statute.section == "2")
    assert "general exception applies" not in ladder(excuse, None, provisions)[1]
    assert "general exception applies" not in ladder(offence)[1]  # a file on its own


def test_a_proviso_takes_an_exception_away() -> None:
    text = TEXT.replace(
        "commits no offence.",
        "commits no offence, but not where the bread was sold to a child.",
    )
    proviso = YH.replace(
        """"A keeper who sells to a person who asked for stale bread"
    }""",
        """"A keeper who sells to a person who asked for stale bread"
        unless {
            condition child := "the bread was sold to a child";
        }
    }""",
    )
    failed = _check(proviso, text)  # the old test now leaves the proviso unknown
    assert (
        "expects excepted, but these facts give undetermined"
        in failed.findings[0].message
    )
    proviso = proviso.replace(
        "illness, asked;", "illness, asked;\n        without child;"
    )
    checked = _check(proviso, text)
    assert checked.ok and all(t.passed for t in checked.tests)
    provisions = checked.provisions
    made = dict(s9_keeper=True, s9_knowingly=True, s9_bread=True, s9_illness=True)

    def outcome(**stated: bool):
        return decide(provisions, "9", _facts(**made, **stated))

    assert outcome(s9_asked=True, s9_child=False).result.outcome == "excepted"
    lost = outcome(s9_asked=True, s9_child=True).result
    assert lost.outcome == "applies" and lost.values["asked"] is False
    assert "UNLESS (the proviso)" in [s.label for s in lost.steps]
    open_ = outcome(s9_asked=True)  # the excuse is raised; only the proviso is unknown
    assert open_.result.outcome == "undetermined" and open_.result.open_exceptions == [
        "asked"
    ]
    assert [q.name for q in open_.questions] == ["child"]
    assert (
        outcome().result.outcome == "applies"
    )  # an exception nobody raised does not block
    assert outcome(s9_asked=False).questions == []  # nor is its proviso asked about
    assert "But the exception is lost when all of these are so:" in english(
        checked.statutes[0]
    )
    drawn = ladder(checked.groundings[0])[1].replace("<br/>", " ")
    assert "(BUT NOT WHERE: the bread was sold to a child)" in drawn
    data = statute_data(checked.groundings[0])["exceptions"][0]
    assert data["unless"]["all_of"][0]["name"] == "child"
    wrong = _check(proviso.replace("sold to a child", "sold to an infant"), text)
    assert "NOT_IN_STATUTE" in _codes(
        wrong
    )  # a proviso quotes the Act like everything else
    for broken, said in (
        (
            proviso.replace('condition child := "the bread was sold to a child";', ""),
            "A proviso needs at least one condition",
        ),
        (
            proviso.replace(
                '        }\n    }\n    test "the ill',
                '        }\n        unless { condition c := "x"; }\n    }\n    test "the ill',
            ),
            "An exception has one `unless` block",
        ),
    ):
        assert said in parse(broken)[1][0].message


def test_outcome_is_three_valued_and_carries_liability_and_penalty() -> None:
    provisions = _provisions()
    unknown = decide(
        provisions, "9", _facts(s9_keeper=True, s9_milk=True, s9_illness=True)
    )
    assert (
        unknown.result.outcome == "undetermined"
        and unknown.result.values["knowingly"] is None
    )
    assert unknown.result.values["sale"] is True  # the named limb
    assert [q.name for q in unknown.questions] == [
        "knowingly",
        "asked",
    ]  # bread no longer matters
    lines = unknown.result.text().splitlines()
    assert lines[0].split() == ["unknown", "ALL", "OF", "(each", "is", "needed)"]
    assert (
        "  yes     ANY OF (one is enough) sale" in lines
        and lines[-1] == "=> undetermined"
    )
    made = decision_data(
        decide(
            provisions,
            "9",
            _facts(s9_keeper=True, s9_knowingly=True, s9_milk=True, s9_illness=True),
        )
    )
    assert (made["outcome"], made["in_words"], made["liability"]) == (
        "applies",
        "made out",
        "liable",
    )
    assert made["penalty"] == [
        {
            "in_words": "imprisonment for up to 2 years, or a fine of up to $3,000, or both",
            "when": None,
            "applies": "yes",
        }
    ]
    assert (
        made["exceptions_not_known"] == ["asked"]
        and made["next_question"]["asks"] == "Does this exception apply?"
    )
    out = decision_data(decide(provisions, "9", _facts(s9_milk=True, s9_keeper=False)))
    assert (out["outcome"], out["liability"], out["penalty"], out["settled"]) == (
        "does_not_apply",
        "not liable",
        [],
        True,
    )
    excepted = decide(
        provisions,
        "9",
        _facts(
            s9_keeper=True,
            s9_knowingly=True,
            s9_milk=True,
            s9_illness=True,
            s9_asked=True,
        ),
    )
    assert (
        excepted.result.outcome == "excepted"
        and excepted.questions == []
        and excepted.result.penalties == []
    )


def test_a_duty_is_complied_with_or_breached_and_the_breach_is_an_offence() -> None:
    provisions = _provisions()
    met = _facts(s4_stallholder=True, s4_sells_food=True)
    open_ = decide(provisions, "4", met)
    assert open_.result.outcome == "applies" and [q.name for q in open_.questions][
        :2
    ] == ["private_function", "display_licence"]
    kept = decide(provisions, "4", {**met, ("4", "display_licence"): True})
    assert (
        kept.result.outcome == "complied" and kept.follow_on == []
    )  # no breach, so no offence follows
    broken = decide(provisions, "4", {**met, ("4", "display_licence"): False})
    assert broken.result.outcome == "breached" and broken.result.wording() == "breached"
    offence = broken.follow_on[0]
    assert (offence.section, offence.outcome) == ("5", "undetermined")
    assert [(q.section, q.name, q.phase) for q in broken.questions] == [
        ("4", "private_function", "exception"),
        ("5", "stallholder", "follow_on"),
    ]
    liable = decision_data(
        decide(
            provisions,
            "4",
            {**met, ("4", "display_licence"): False, ("5", "stallholder"): True},
        )
    )
    assert liable["liability"] is None and liable["duties"][0]["status"] == "breached"
    assert liable["follow_on"][0]["liability"] == "liable"
    assert (
        liable["follow_on"][0]["penalty"][0]["in_words"]
        == "a fine of up to $2,000, or imprisonment for up to 3 months, or both"
    )
    outside = decide(
        provisions,
        "5",
        {**met, ("5", "stallholder"): True, ("4", "private_function"): True},
    )
    assert (
        outside.result.outcome == "does_not_apply"
    )  # an excepted duty cannot be breached


def test_references_take_any_of_several_and_can_be_negated() -> None:
    text = "12.  A person who commits unwholesome vending, or who contravenes section 4(1), and is not a keeper, must pay a levy.\n"
    yh = """statute 12 "Levy" {
    conditions {
        condition wrongdoing := "commits unwholesome vending, or who contravenes section 4(1)" refers 9.milk or breach 4;
        condition outsider := "is not a keeper" refers not 9;
    }
    effects {
        obligation pay := "must pay a levy";
    }
}
"""
    others = _provisions()
    checked = _check(yh, text, others)
    assert checked.ok and "REF_NAME" not in _codes(checked)
    breach = _facts(
        s4_stallholder=True,
        s4_sells_food=True,
        s4_display_licence=False,
        s9_keeper=False,
    )
    result = decide(checked.provisions, "12", breach).result
    assert (result.values["wrongdoing"], result.values["outsider"], result.outcome) == (
        True,
        True,
        "applies",
    )
    assert [s.see for s in result.steps] == ["9 or 4", "9", None]
    neither = decide(
        checked.provisions, "12", _facts(s9_keeper=False, s4_stallholder=False)
    ).result
    assert neither.outcome == "does_not_apply"
    stated = decide(
        checked.provisions, "12", {("12", "wrongdoing"): True, ("12", "outsider"): True}
    ).result
    assert stated.outcome == "applies"  # a stated fact wins over the reference

    def codes(changed: str, provisions=others) -> list[str]:
        return _codes(_check(changed, text, provisions))

    assert "REF_NAME" in codes(yh.replace("9.milk", "9.cheese"))
    assert "REF_BREACH" in codes(yh.replace("breach 4", "breach 9"))
    assert "REF_SELF" in codes(yh.replace("refers not 9", "refers not 12"))
    unknown = _check(
        yh.replace("refers not 9", "refers not 77"), text, others
    )  # asked as a plain fact
    assert unknown.ok and "REF_NOT_ENCODED" in _codes(unknown)
    assert [
        q.name
        for q in decide(
            unknown.provisions, "12", {("12", "wrongdoing"): True}
        ).questions
    ] == ["outsider"]
    several = decide(
        checked.provisions, "12", _facts(s9_keeper=False)
    )  # several provisions behind one condition
    assert [(q.section, q.name) for q in several.questions] == [
        ("12", "wrongdoing")
    ]  # ask it, not all of them
    loop = parse(DUTY.replace('"A stallholder";', '"A stallholder" refers 12;'))[0][0]
    assert "REF_CYCLE" in codes(yh, {**others, "4": loop})


def test_a_provision_reads_as_plain_english_with_the_acts_words_quoted() -> None:
    offence = english(_check().statutes[0], general=True)
    assert "This is an offence. It is made out when all of these are so:" in offence
    assert "  - state of mind: “knowingly”" in offence
    assert "  - any one of these (sale):\n    - conduct: “sells stale bread”" in offence
    assert (
        "Unless one of these exceptions applies:\n  - asked: “A keeper who sells"
        in offence
    )
    assert "A general exception of the Act, if one applies, also excuses it." in offence
    assert (
        "Penalty: imprisonment for up to 2 years, or a fine of up to $3,000, or both."
        in offence
    )
    assert (
        "Read as: keeper, knowingly, bread, illness. So the offence is made out."
        in offence
    )
    duty = english(_check(DUTY, DUTY_TEXT).statutes[0])
    assert (
        "This provision applies when all of these are so:" in duty
        and "also excuses" not in duty
    )
    assert (
        "  - This must be done: “must display the stallholder’s licence at the stall”"
        in duty
    )
    levy = parse(
        'statute 12 "Levy" { conditions { condition w := "x" refers not 9 or breach 4; } }'
    )[0][0]
    assert (
        "(decided where it is not the case that section 9 applies or section 4 is breached)"
        in english(levy)
    )
    excuse = english(parse(GENERAL)[0][0])
    assert (
        "This is a general exception. When it applies, what was done is not an offence under the Act."
        in excuse
    )


def test_ladder_runs_all_of_in_series_and_any_of_in_parallel() -> None:
    checked = _check()
    grounding = checked.groundings[0]
    graph, diagram = ladder(grounding, checked.tests[0].decision.result)
    wires = {(edge.source, edge.target) for edge in graph.edges}
    assert {("n_knowingly", "n_bread"), ("n_knowingly", "n_milk")} <= wires  # parallel
    assert {("n_bread", "n_illness"), ("n_milk", "n_illness")} <= wires  # rejoin
    assert {("n_illness", "n_asked"), ("n_asked", "n_penalty_1")} <= wires
    assert diagram.startswith("flowchart LR\n")
    assert (
        "PENALTY: imprisonment for up to 2 years,<br/>or a fine of up to $3,000, or both"
        in diagram
    )
    assert "class n_penalty_1,n_keeper,n_knowingly,n_bread,n_illness yes" in diagram
    assert "class n_milk,n_asked unknown" in diagram
    mapped = {node["id"]: node for node in source_map(graph)["nodes"]}
    anchor = mapped["n_bread"]["anchors"][0]
    assert TEXT.encode()[anchor["start"] : anchor["end"]] == b"sells stale bread"
    assert mapped["n_start"]["anchors"] == [] and mapped["n_penalty_1"]["anchors"]
    duty = _check(DUTY, DUTY_TEXT)
    drawn = ladder(duty.groundings[0], duty.tests[1].decision.result)[1]
    assert (
        "MUST: must display the stallholder’s" in drawn
        and "class n_display_licence no" in drawn
    )
    assert "IF: A stallholder" in drawn and "n_end" not in drawn


def test_export_carries_the_quotation_the_note_and_the_reference() -> None:
    data = statute_data(_check().groundings[0])
    keeper = data["conditions"]["all_of"][0]["all_of"][0]
    assert keeper == {
        "name": "keeper",
        "kind": "circumstance",
        "in_statute": True,
        "quote": "being the keeper of a stall",
        "bytes": [[9, 36]],
        "note": "only a stallkeeper can commit this",
    }
    assert data["conditions"]["all_of"][0]["all_of"][2]["name"] == "sale"
    assert data["checked_against_statute"] and len(data["tests"]) == 4
    assert data["penalties"][0]["in_words"].startswith("imprisonment for up to 2 years")
    offence = statute_data(_check(OFFENCE, OFFENCE_TEXT, _provisions()).groundings[0])
    assert offence["conditions"]["all_of"][1]["refers_any_of"] == [
        {"section": "4", "name": None, "negated": False, "breach": True}
    ]
    assert offence["tests"][0]["without"] == ["4.display_licence"]


def test_questions_stop_when_the_answer_is_settled() -> None:
    provisions = _provisions()
    asked: list[str] = []

    def answers(replies: list[str]):
        queue = iter(replies)

        def answer(prompt: str) -> str | None:
            asked.append(prompt)
            return next(queue, None)

        return answer

    decision = interview(provisions, "4", answers(["y", "yes", "n", "N", "y"]))
    assert len(asked) == 5 and "“A stallholder”" in asked[0]
    assert (
        "selling to the public, not privately" in asked[1]
        and "Was this duty carried out?" in asked[3]
    )
    assert "(section 5)" in asked[4]  # the offence that follows from the breach
    assert summary(decision).splitlines() == [
        "Section 4 (Display of licence): breached",
        "  Obligation “must display the stallholder’s licence at the stall”: breached",
        "  Section 5 (Offence): made out",
        "    Liability: liable",
        "    Penalty: a fine of up to $2,000, or imprisonment for up to 3 months, or both",
    ]
    asked.clear()
    no = interview(
        provisions, "9", answers(["n"])
    )  # not a keeper: nothing else can matter
    assert len(asked) == 1 and summary(no).splitlines()[:2] == [
        "Section 9 (Unwholesome vending): not made out",
        "  Liability: not liable",
    ]
    asked.clear()
    skipped = interview(provisions, "9", answers(["y", "u", "y", "y", "n"]))
    assert len(asked) == 5  # milk is not asked once bread is yes
    assert (
        skipped.result.outcome == "undetermined"
        and "Still unknown: knowingly" in summary(skipped)
    )
    asked.clear()
    stopped = interview(provisions, "9", answers(["y", "s"]))
    assert len(asked) == 2 and stopped.result.outcome == "undetermined"


@pytest.fixture
def library(tmp_path: Path) -> Path:
    """A library with one Act of two sections, and a section on its own."""
    act = tmp_path / "library" / "stalls"
    for folder, yh, text in (
        ("s4_display", DUTY, DUTY_TEXT),
        ("s5_offence", OFFENCE, OFFENCE_TEXT),
        ("s9_vending", YH, TEXT),
    ):
        (act / folder).mkdir(parents=True)
        (act / folder / "statute.yh").write_text(yh)
        (act / folder / "source.txt").write_text(text)
    (act / "act.toml").write_text(
        'title = "Hawker Stalls Act 2099"\nversion = "Fictional"\n'
    )
    return tmp_path / "library"


def test_cli_checks_tests_traces_asks_and_draws(
    library: Path, capsys, tmp_path, monkeypatch
) -> None:
    section = library / "stalls" / "s9_vending" / "statute.yh"
    assert cli.main(["check", str(section)]) == 0
    assert json.loads(capsys.readouterr().out)["tests"] == {"passed": 4, "total": 4}
    assert (
        cli.main(["check", str(library / "stalls")]) == 0
    )  # a whole Act, with its references
    whole = json.loads(capsys.readouterr().out)
    assert (whole["files"], whole["ok"], whole["tests"]) == (
        3,
        3,
        {"passed": 11, "total": 11},
    )
    assert cli.main(["test", str(section)]) == 0
    assert "PASS  the buyer asked for it" in capsys.readouterr().out
    assert cli.main(["transpile", str(section), "--to", "english"]) == 0
    assert "This is an offence." in capsys.readouterr().out
    assert cli.main(["transpile", str(section), "--to", "json"]) == 0
    written = json.loads(capsys.readouterr().out)
    assert (
        written["schema"] == "yuho.provisions/v2"
        and written["provisions"][0]["kind"] == "offence"
    )
    target = tmp_path / "s9.mmd"
    assert (
        cli.main(
            ["transpile", str(section), "--to", "mermaid", "--output", str(target)]
        )
        == 0
    )
    assert target.read_text().startswith(
        "%% Section 9: Unwholesome vending\nflowchart LR"
    )
    assert (
        cli.main(["transpile", str(section), "--to", "english", "--section", "77"]) == 1
    )
    capsys.readouterr()
    assert cli.main(["trace", str(section), "--given", "keeper,bread"]) == 0
    assert "=> undetermined\n" in capsys.readouterr().out
    assert (
        cli.main(["trace", str(section), "--given", "keeper,asked"]) == 0
    )  # an exception settles it
    assert "Liability: not liable\n  Exception raised: asked" in capsys.readouterr().out
    assert cli.main(["trace", str(section), "--given", "nothing"]) == 2
    capsys.readouterr()
    offence = library / "stalls" / "s5_offence" / "statute.yh"
    argv = [
        "trace",
        str(offence),
        "--given",
        "stallholder,4.stallholder,4.sells_food",
        "--without",
        "4.display_licence",
    ]
    assert cli.main([*argv, "--json"]) == 0
    traced = json.loads(capsys.readouterr().out)
    assert (traced["outcome"], traced["liability"]) == ("applies", "liable") and traced[
        "penalty"
    ]
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\ny\nn\nn\ny\n"))
    assert cli.main(["ask", str(library / "stalls" / "s4_display" / "statute.yh")]) == 0
    answered = capsys.readouterr()
    assert (
        "Section 5 (Offence): made out" in answered.out
        and "Was this duty carried out?" in answered.err
    )
    output = tmp_path / "stall.mmd"
    assert cli.main(["ladder", str(offence), "--output", str(output), *argv[2:]]) == 0
    assert output.read_text().startswith("flowchart LR")
    assert json.loads((tmp_path / "stall.mmd.map.json").read_text())["nodes"]
    view = (tmp_path / "stall.mmd.workbench.json").read_bytes()
    reading = _inspect_reading(view)  # what the workbench draws when the file is opened
    assert reading["sources"] == {"selection": OFFENCE_TEXT} and reading["issues"] == []
    assert (
        reading["diagram"] == output.read_text()
        and "class n_penalty_1" in reading["diagram"]
    )
    with pytest.raises(
        CompilerError
    ):  # a bundle whose statute no longer checks is refused
        _inspect_reading(view.replace(b"Any stallholder", b"Any hawker", 1))
    section.write_text(YH.replace("sour milk", "spoilt milk"))
    assert cli.main(["check", str(section)]) == 1
    assert "NOT_IN_STATUTE" in capsys.readouterr().err
    assert cli.main(["check", str(library / "stalls")]) == 1
    assert json.loads(capsys.readouterr().out)["failing"] == [str(section)]
    assert check_file(section).findings


# Stands in for a model: paraphrases first, then quotes once it is sent the finding.
STUB = """
import json, pathlib, sys
request = json.load(sys.stdin)
assert set(request) == {"instructions", "input"} and "character for character" in request["instructions"]
asked = json.loads(request["input"])
assert asked["sections_already_encoded"]["4"]["names"] == ["stallholder", "sells_food", "private_function", "display_licence"]
good = pathlib.Path(sys.argv[1]).read_text()
if "findings" in asked:
    assert asked["findings"][0]["code"] == "NOT_IN_STATUTE" and asked["previous_draft"]
    sys.stdout.write("```yuho\\n" + good + "```\\n")
else:
    sys.stdout.write(good.replace("Any stallholder", "Any hawker"))
"""


def test_a_refused_draft_goes_back_with_the_findings(
    library: Path, tmp_path: Path, capsys
) -> None:
    (tmp_path / "stub.py").write_text(STUB)
    (tmp_path / "good.yh").write_text(OFFENCE)
    (tmp_path / "source.txt").write_text(OFFENCE_TEXT)
    run = (sys.executable, str(tmp_path / "stub.py"), str(tmp_path / "good.yh"))
    others = _provisions()
    attempts = draft("5", "Offence", OFFENCE_TEXT, command(run), others=others)
    assert [a.checked.ok for a in attempts] == [False, True]
    assert attempts[-1].text == OFFENCE  # the code fence is removed
    assert (
        len(draft("5", "Offence", OFFENCE_TEXT, command(run), rounds=1, others=others))
        == 1
    )
    argv = [
        "draft",
        str(tmp_path / "source.txt"),
        "--section",
        "5",
        "--title",
        "Offence",
    ]
    argv += ["--output", str(tmp_path / "out.yh"), "--act", str(library / "stalls")]
    argv += ["--proposer", "command", "--run", " ".join(run)]
    assert cli.main(argv) == 0
    summary_ = json.loads(capsys.readouterr().out)
    assert summary_["requests"] == 2 and summary_["passes_check"]
    assert summary_["reviewed"] is False  # a passing draft is still unreviewed
    assert (tmp_path / "out.yh").read_text() == OFFENCE


def test_mcp_serves_checked_sections_and_decides_them(library: Path) -> None:
    pytest.importorskip("mcp")
    from yuho.lang.mcp import build

    app = build(library)

    def call(name: str, **arguments):
        return asyncio.run(app.call_tool(name, arguments))[1]

    assert call("list_acts")["result"] == [
        {
            "act": "stalls",
            "title": "Hawker Stalls Act 2099",
            "sections": 3,
            "version": "Fictional",
        }
    ]
    listed = call("list_sections")["result"]
    assert listed[0] == {
        "section": "4",
        "title": "Display of licence",
        "kind": "statute",
        "checked": True,
        "tests": 4,
        "illustrations_run": 0,
    }
    assert (listed[2]["kind"], listed[2]["illustrations_run"]) == ("offence", 1)
    got = call("get_section", section="9")
    assert got["statute_text"] == TEXT and got["checked_against_statute"]
    assert got["illustrations"][0]["expect"] == {
        "text": "made_out",
        "section": None,
        "outcome": "made_out",
    }
    assert got["in_english"].startswith(
        "Section 9: Unwholesome vending\n\nThis is an offence."
    )
    first = call("decide_section", section="4")
    assert first["outcome"] == "undetermined" and not first["settled"]
    assert first["next_question"] == {
        "section": "4",
        "name": "stallholder",
        "kind": "condition",
        "asks": "Is this so?",
        "statute_words": "A stallholder",
        "about": "condition",
    }
    done = call(
        "decide_section",
        section="4",
        given=["stallholder", "sells_food", "5.stallholder"],
        without=["display_licence", "private_function"],
    )
    assert (done["outcome"], done["settled"]) == ("breached", True)
    assert (
        done["follow_on"][0]["liability"] == "liable"
        and "n_display_licence no" in done["ladder_mermaid"]
    )
    draft_check = call("check", yh=YH.replace("sour", "spoilt"), statute_text=TEXT)
    assert (
        not draft_check["ok"] and draft_check["findings"][0]["code"] == "NOT_IN_STATUTE"
    )
    with pytest.raises(Exception, match="nothing named “nobody”"):
        call("decide_section", section="9", given=["nobody"])
    with pytest.raises(Exception, match="Name one of these Acts: stalls"):
        call("list_sections", act="penal")


def test_the_playground_gives_every_output_for_a_file(library: Path) -> None:
    from yuho.lang import playground

    data = playground.library_data(library)
    assert data["acts"][0]["id"] == "stalls" and len(data["acts"][0]["files"]) == 3
    assert playground.load(json.dumps(data)) == 3
    offence = next(f for f in data["acts"][0]["files"] if f["sections"] == ["5"])
    alone = json.loads(playground.run(offence["yh"], offence["source"]))
    assert "REF_NOT_ENCODED" in [f["code"] for f in alone["findings"]]
    shown = json.loads(playground.run(offence["yh"], offence["source"], "stalls"))
    assert shown["ok"] and shown["tests"] == {"passed": 3, "total": 3}
    provision = shown["provisions"][0]
    assert (
        provision["kind"] == "offence" and "This is an offence." in provision["english"]
    )
    assert provision["mermaid"].startswith("flowchart LR")
    assert provision["data"]["conditions"]["all_of"][1]["refers_any_of"][0]["breach"]
    text = offence["source"]
    spans = {m["name"]: m["spans"] for m in provision["marks"]}
    start, end = spans["contravenes"][0]
    assert text[start:end] == "contravenes section 4(1)"  # characters, not bytes
    assert parse(shown["canonical"])[1] == [] and [
        r["passed"] for r in provision["runs"]
    ]
    assumed = json.loads(playground.run(ASSUMED, TEXT))
    run = assumed["provisions"][0]["runs"][0]
    assert (run["given"], run["assumed"]) == (
        ["keeper", "bread", "illness"],
        ["knowingly", "not asked"],
    )
    assert assumed["illustrations"]["on_stated_facts"] == 0
    broken = json.loads(playground.run(YH.replace("all_of {", "all_of", 1), TEXT))
    assert not broken["ok"] and broken["canonical"] is None
    assert broken["findings"][0]["code"] == "SYNTAX" and broken["findings"][0]["line"]
    empty = json.loads(playground.run(YH, "  "))
    assert "NO_SOURCE" in [f["code"] for f in empty["findings"]]
    with pytest.raises(ValueError, match="not a Yuho site library"):
        playground.load("{}")


def _frame(message: dict) -> bytes:
    body = json.dumps({"jsonrpc": "2.0", **message}).encode()
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


def _read(stream) -> dict:
    length = 0
    while line := stream.readline().strip():
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":")[1])
    return json.loads(stream.read(length))


def test_language_server_reports_shows_and_follows_references(library: Path) -> None:
    pytest.importorskip("pygls")
    section = library / "stalls" / "s5_offence" / "statute.yh"
    server = subprocess.Popen(
        [sys.executable, "-m", "yuho.cli", "lsp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    assert server.stdin and server.stdout
    uri = section.as_uri()

    def send(message: dict) -> None:
        server.stdin.write(_frame(message))
        server.stdin.flush()

    def wait(wanted) -> dict:
        while True:
            if wanted(message := _read(server.stdout)):
                return message

    def ask(number: int, method: str, line: int, character: int) -> dict:
        position = {
            "textDocument": {"uri": uri},
            "position": {"line": line, "character": character},
        }
        send({"id": number, "method": method, "params": position})
        return wait(lambda m: m.get("id") == number)["result"]

    try:
        send({"id": 1, "method": "initialize", "params": {"capabilities": {}}})
        wait(lambda m: m.get("id") == 1)
        send({"method": "initialized", "params": {}})
        document = {"uri": uri, "languageId": "yuho", "version": 1, "text": OFFENCE}
        send({"method": "textDocument/didOpen", "params": {"textDocument": document}})
        published = wait(lambda m: m.get("method") == "textDocument/publishDiagnostics")
        assert [d["code"] for d in published["params"]["diagnostics"]] == [
            "NOT_ENCODED"
        ]
        change = {
            "textDocument": {"uri": uri, "version": 2},
            "contentChanges": [
                {"text": OFFENCE.replace("Any stallholder", "Any hawker")}
            ],
        }
        send({"method": "textDocument/didChange", "params": change})
        published = wait(lambda m: m.get("method") == "textDocument/publishDiagnostics")
        first = published["params"]["diagnostics"][0]
        assert (
            first["code"] == "NOT_IN_STATUTE" and first["range"]["start"]["line"] == 2
        )
        change["contentChanges"] = [{"text": OFFENCE}]
        send({"method": "textDocument/didChange", "params": change})
        wait(lambda m: m.get("method") == "textDocument/publishDiagnostics")
        shown = ask(2, "textDocument/hover", 3, 22)["contents"]["value"]
        assert (
            "**actus reus** `contravenes`" in shown
            and "**contravenes section 4(1)**" in shown
        )
        refers = OFFENCE.splitlines()[3].index("breach 4") + 7
        assert (
            "**Section 4: Display of licence**"
            in ask(3, "textDocument/hover", 3, refers)["contents"]["value"]
        )
        target = ask(4, "textDocument/definition", 3, refers)
        assert (
            target["uri"].endswith("s4_display/statute.yh")
            and target["range"]["start"]["line"] == 0
        )
        names = [
            item["label"] for item in ask(5, "textDocument/completion", 10, 14)["items"]
        ]
        assert names == ["stallholder", "contravenes"]
        send(
            {
                "id": 6,
                "method": "textDocument/documentSymbol",
                "params": {"textDocument": {"uri": uri}},
            }
        )
        outline = wait(lambda m: m.get("id") == 6)["result"][0]
        assert outline["name"] == "5 Offence" and [
            c["name"] for c in outline["children"]
        ][:2] == ["stallholder", "contravenes"]
    finally:
        server.kill()
        server.wait()


ASSUMED = YH.replace(
    "        given keeper, knowingly, bread, illness;\n        expect made_out;\n    }\n    exception",
    "        given keeper, bread, illness;\n        assume knowingly, not asked;\n"
    "        expect made_out;\n    }\n    exception",
)


def test_an_illustration_marks_what_it_assumes_apart_from_what_it_states() -> None:
    checked = _check(ASSUMED)
    ran = next(t for t in checked.tests if t.illustration)
    assert checked.ok and ran.passed and ran.source is not None
    assert [f.name for f in ran.source.assume] == ["knowingly"]
    assert [f.name for f in ran.source.assume_not] == ["asked"]
    assert not ran.source.stated and ran.test.expect.whole
    plain = next(t for t in _check().tests if t.illustration)
    assert plain.source is not None and plain.source.stated
    # an assumed fact counts: without it the encoding cannot decide the illustration
    bare = _check(ASSUMED.replace("        assume knowingly, not asked;\n", ""))
    failed = next(f for f in bare.findings if f.code == "ILLUSTRATION_FAILED")
    assert "the encoding gives undetermined" in failed.message
    excepted = _check(
        ASSUMED.replace("assume knowingly, not asked;", "assume knowingly, asked;")
    )
    assert "the encoding gives excepted" in next(
        f.message for f in excepted.findings if f.code == "ILLUSTRATION_FAILED"
    )
    said = english(checked.statutes[0])
    assert "Read as: keeper, bread, illness." in said
    assert "Assuming, though it does not say so: knowingly, not asked." in said
    data = statute_data(checked.groundings[0])["illustrations"][0]
    assert (data["given"], data["assume"], data["assume_not"]) == (
        ["keeper", "bread", "illness"],
        ["knowingly"],
        ["asked"],
    )


@pytest.mark.parametrize(
    ("broken", "code", "message"),
    [
        (
            YH.replace("given keeper, bread, illness;", "assume knowingly;"),
            "SYNTAX",
            "Only an illustration can `assume`",
        ),
        (ASSUMED.replace("not asked;", "not cheese;"), "TEST_NAME", "“cheese”"),
        (
            ASSUMED.replace("not asked;", "not bread;"),
            "TEST_NAME",
            "both gives and withholds bread",
        ),
        (
            ASSUMED.replace("not asked;", "not;"),
            "SYNTAX",
            "the name of an element or exception",
        ),
    ],
)
def test_a_wrong_assume_line_is_reported(broken: str, code: str, message: str) -> None:
    checked = _check(broken)
    assert message in next(f.message for f in checked.findings if f.code == code)


def _with_test(body: str, yh: str = YH) -> str:
    return yh.rstrip()[:-1] + f'    test "extra" {{\n{body}\n    }}\n}}\n'


def test_a_test_can_expect_one_part_instead_of_the_whole_outcome() -> None:
    checked = _check(
        _with_test("given milk; expect sale;")
        .replace("given keeper, bread, illness;\n        expect undetermined;", "without bread, milk;\n        expect not sale;")
    )  # fmt: skip
    assert checked.ok and all(t.passed for t in checked.tests)
    by_name = {t.test.name: t for t in checked.tests}
    assert by_name["extra"].got == "sale so" and not by_name["extra"].test.expect.whole
    assert by_name["we are not told what the keeper knew"].got == "sale not so"
    data = statute_data(checked.groundings[0])["tests"]
    assert data[-1]["expect"] == {
        "text": "sale",
        "section": None,
        "part": "sale",
        "value": True,
    }
    assert (
        data[3]["expect"]["text"] == "not sale" and data[3]["expect"]["value"] is False
    )
    wrong = _check(_with_test("given illness; expect not illness;"))
    assert "expects illness to be not so, but these facts give illness so" in next(
        f.message for f in wrong.findings if f.code == "TEST_FAILED"
    )
    unknown = _check(_with_test("given bread; expect not illness;"))
    assert "give illness not known" in next(
        f.message for f in unknown.findings if f.code == "TEST_FAILED"
    )  # not stated is not the same as not so
    lost = next(
        f.message
        for f in _check(_with_test("expect cheese;")).findings
        if f.code == "TEST_NAME"
    )
    assert "no part named “cheese”" in lost and "Its parts are: keeper" in lost
    typo = next(
        f.message
        for f in _check(_with_test("expect mad_out;")).findings
        if f.code == "TEST_NAME"
    )
    assert "Did you mean the outcome “made_out”?" in typo
    exception = _check(_with_test("without asked; expect not asked;"))
    assert exception.ok  # an exception is a part too


def test_a_test_can_expect_the_outcome_or_a_part_of_another_section() -> None:
    duty = _check(DUTY, DUTY_TEXT).statutes[0]
    facts = "given stallholder, 4.stallholder, 4.sells_food; without 4.display_licence;"
    checked = _check(
        _with_test(f"{facts} expect 4 breached;", OFFENCE).replace(
            '    test "nothing is known" {\n        expect undetermined;',
            '    test "nothing is known" {\n        without 4.private_function;\n'
            "        expect not 4.private_function;",
        ),
        OFFENCE_TEXT,
        {"4": duty},
    )
    assert checked.ok and all(t.passed for t in checked.tests)
    assert checked.tests[-1].got == "section 4 breached"
    assert statute_data(checked.groundings[0])["tests"][-1]["expect"] == {
        "text": "4 breached",
        "section": "4",
        "outcome": "breached",
    }
    for body, message in (
        (f"{facts} expect 4 complied;", "expects section 4 to be complied, but these facts give section 4 breached"),
        ("expect 77 made_out;", "Section 77 is not encoded in this Act."),
        ("expect 4.display_licence;", "Section 4 has no part named “display_licence”"),
        (f"{facts} expect not 4.sells_food;", "give 4.sells_food so"),
    ):  # fmt: skip
        wrong = _check(_with_test(body, OFFENCE), OFFENCE_TEXT, {"4": duty})
        found = [f.message for f in wrong.findings if f.code.startswith("TEST_")]
        assert found and message in found[0], (body, found)


def test_an_illustration_about_one_part_runs_and_is_counted_apart(
    tmp_path: Path, capsys
) -> None:
    narrow = ASSUMED.replace(
        "        assume knowingly, not asked;\n        expect made_out;",
        "        expect sale;",
    )
    checked = _check(narrow)
    ran = next(t for t in checked.tests if t.illustration)
    assert checked.ok and ran.passed and ran.source.stated and not ran.test.expect.whole
    assert "So sale is so." in english(checked.statutes[0])
    folder = tmp_path / "s9"
    folder.mkdir()
    (folder / "statute.yh").write_text(narrow, encoding="utf-8")
    (folder / "source.txt").write_text(TEXT, encoding="utf-8")
    assert cli.main(["check", str(folder / "statute.yh")]) == 0
    assert json.loads(capsys.readouterr().out)["illustrations"] == {
        "passed": 1,
        "run": 1,
        "quoted": 1,
        "on_stated_facts": 1,
        "whole_outcome": 0,
    }
    (folder / "statute.yh").write_text(ASSUMED, encoding="utf-8")
    assert cli.main(["check", str(folder / "statute.yh")]) == 0
    tally = json.loads(capsys.readouterr().out)["illustrations"]
    assert (tally["on_stated_facts"], tally["whole_outcome"]) == (0, 1)
