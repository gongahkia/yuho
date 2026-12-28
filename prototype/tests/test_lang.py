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


def _check(yh: str = YH, text: str | None = TEXT, others=None, strict: bool = True):
    return check_text(
        yh, "stall.yh", text.encode() if text is not None else None, others, strict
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


def test_the_language_alone_decides_a_file_that_has_no_act_text() -> None:
    alone = _check(text=None, strict=False)
    assert alone.ok and [
        f.severity for f in alone.findings if f.code == "NO_SOURCE"
    ] == ["info"]
    assert (
        all(t.passed for t in alone.tests) and len(alone.tests) >= 2
    )  # tests still run
    grounding = alone.groundings[0]
    assert not grounding.has_text and not grounding.matches and not grounding.quotes
    data = statute_data(grounding)
    keeper = data["conditions"]["all_of"][0]["all_of"][0]
    assert (
        keeper["in_statute"] is False
        and keeper["text"] == "being the keeper of a stall"
    )
    assert data["checked_against_statute"] is False and data["operative_words"] == 0
    diagram = ladder(grounding)[
        1
    ]  # a box shows the drafter's wording, with nothing to open
    assert (
        "being the keeper of a stall" in diagram and "not in the statute" not in diagram
    )
    # the language's own rules are errors with or without the Act's words
    twice = _check(
        YH.replace("actus_reus illness", "actus_reus bread"), None, strict=False
    )
    assert not twice.ok and "DUPLICATE_NAME" in _codes(twice)
    wrong = _check(
        YH.replace("expect made_out;", "expect not_made_out;", 1), None, strict=False
    )
    assert not wrong.ok and "ILLUSTRATION_FAILED" in _codes(wrong)
    lost = _check(
        YH.replace("penalty any_of {", "penalty any_of when nobody {"),
        None,
        strict=False,
    )
    assert not lost.ok and "PENALTY_WHEN" in _codes(lost)


def test_own_wording_is_a_warning_and_an_error_only_when_strict() -> None:
    own = YH.replace("sour milk", "spoilt milk").replace(
        "up to 2 years", "up to 9 years"
    )
    lenient, strict = _check(own, strict=False), _check(own)
    for checked, level in ((lenient, "warning"), (strict, "error")):
        found = {f.code: f.severity for f in checked.findings}
        assert found["NOT_IN_STATUTE"] == found["PENALTY_FIGURE"] == level
    assert lenient.ok and not strict.ok
    assert "your own wording" in next(
        f.message for f in lenient.findings if f.code == "NOT_IN_STATUTE"
    )
    grounding = lenient.groundings[0]
    assert grounding.has_text and not grounding.matches
    assert not statute_data(grounding)["checked_against_statute"]
    assert _check(strict=False).groundings[0].matches  # every string is the Act's


GRADED_TEXT = (
    "12.  (1) A person who keeps a stall without a licence is guilty of an offence.\n"
    "(2) A person guilty of an offence under this section shall on conviction on "
    "indictment be liable to imprisonment for a term not exceeding—\n"
    "  (a) where the stall was kept in a market, fourteen years;\n"
    "  (b) in any other case, ten years, or to a fine not exceeding £5,000.\n"
)
GRADED = """statute 12 "Unlicensed stall" {
    elements {
        actus_reus keeps_stall := "keeps a stall";
        circumstance no_licence := "without a licence";
    }
    factors {
        /// tried by a jury
        on_indictment := "on conviction on indictment";
        market := "where the stall was kept in a market";
    }
    penalty when on_indictment, market {
        imprisonment up to 14 years;
    }
    penalty one_of when on_indictment, not market {
        imprisonment up to 10 years;
        fine up to £5,000;
    }
    test "where it was kept does not decide guilt" {
        given keeps_stall, no_licence;
        without market;
        expect made_out;
    }
    test "a licensed stall in a market" {
        given keeps_stall, market, on_indictment;
        without no_licence;
        expect not_made_out;
    }
}
"""


def test_factors_grade_the_penalty_without_deciding_the_outcome() -> None:
    checked = _check(GRADED, GRADED_TEXT)
    assert checked.ok, (
        checked.findings
    )  # "fourteen years" is found for 14 years, and £ is read
    statute = checked.statutes[0]
    assert [f.name for f in statute.factors] == ["on_indictment", "market"]
    assert [p.when for p in statute.penalties] == [
        "on_indictment, market",
        "on_indictment, not market",
    ]
    act, made = (
        {"12": statute},
        {("12", "keeps_stall"): True, ("12", "no_licence"): True},
    )

    def penalties(**factors: bool) -> list[tuple[str, object]]:
        facts = {**made, **{("12", name): value for name, value in factors.items()}}
        result = decide(act, "12", facts).result
        assert result.outcome == "applies"  # a factor never changes the outcome
        return [(describe(p), chosen) for p, chosen in result.penalties]

    fourteen, ten = (
        "imprisonment for up to 14 years",
        "imprisonment for up to 10 years or a fine of up to £5,000",
    )
    assert penalties() == [(fourteen, None), (ten, None)]  # unknown: both stay possible
    assert penalties(on_indictment=True) == [(fourteen, None), (ten, None)]
    assert penalties(on_indictment=True, market=True) == [(fourteen, True)]
    assert penalties(on_indictment=True, market=False) == [(ten, True)]
    assert (
        penalties(on_indictment=False) == []
    )  # the section's figures are for indictment only
    asked = decide(
        act, "12", made
    ).questions  # once liable, the interview asks what grades it
    assert [(q.name, q.phase, q.note) for q in asked] == [
        ("on_indictment", "factor", "tried by a jury"),
        ("market", "factor", None),
    ]
    assert not decide(
        act, "12", {("12", "keeps_stall"): False}
    ).questions  # not when it fails
    data = statute_data(checked.groundings[0])
    assert [f["name"] for f in data["factors"]] == ["on_indictment", "market"]
    assert data["penalties"][1]["when"] == "on_indictment, not market"
    assert data["penalties"][1]["selectors"] == [
        {"name": "on_indictment", "so": True},
        {"name": "market", "so": False},
    ]
    said = english(statute)
    assert "Which penalty follows depends on:" in said
    assert "where “on indictment” is met and “market” is not so" in said
    assert '|"when on indictment, not market"|' in ladder(checked.groundings[0])[1]
    assert "FACTOR market" in decide(act, "12", made).result.text()
    wrong = _check(
        GRADED.replace("when on_indictment, market", "when on_indictment, fair"),
        GRADED_TEXT,
    )
    assert "PENALTY_WHEN" in _codes(wrong)
    figure = _check(GRADED.replace("up to 14 years", "up to 15 years"), GRADED_TEXT)
    assert "PENALTY_FIGURE" in _codes(figure)
    twice = _check(GRADED.replace("market := ", "keeps_stall := "), GRADED_TEXT)
    assert "DUPLICATE_NAME" in _codes(twice)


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
        'title = "Hawker Stalls Act 2099"\nversion = "Fictional"\nstrict = true\n'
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
            "strict": True,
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
    assert [
        s["section"] for s in call("list_sections", search="licence display")["result"]
    ] == ["4"]
    assert call("list_sections", search="no such words")["result"] == []
    survey = call(
        "assess_facts",
        given=["4.stallholder", "4.sells_food"],
        without=["4.display_licence"],
    )
    offences = {o["section"]: o for o in survey["offences"]}
    assert (
        set(offences) == {"5"} and survey["left_out"] == 0
    )  # section 9 is untouched by these facts
    assert offences["5"]["outcome"] == "undetermined"
    assert [q["name"] for q in offences["5"]["missing"]] == ["stallholder"]
    made = call(
        "assess_facts",
        given=["4.stallholder", "4.sells_food", "5.stallholder"],
        without=["4.display_licence", "4.private_function"],
    )["offences"][0]
    assert (made["liability"], made["missing"]) == ("liable", []) and made["penalty"]
    with pytest.raises(Exception, match="as section.name"):
        call("assess_facts", given=["stallholder"])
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


def test_a_test_can_tell_its_facts_as_a_story_and_becomes_an_exercise(
    library: Path,
) -> None:
    from yuho.lang import playground
    from yuho.lang.fmt import unparse_file

    told = DUTY.replace(
        "given stallholder, sells_food, display_licence;",
        'scenario "Mei runs a noodle stall and sells food from it. Her licence hangs by the till.";\n'
        "        given stallholder, sells_food, display_licence;",
        1,
    )
    assert told != DUTY
    (statute,), problems = parse(told)
    assert not problems and statute.tests[0].scenario.value.startswith("Mei runs")
    assert 'scenario "Mei runs' in unparse_file((statute,))  # the layout keeps it
    assert parse(unparse_file((statute,)))[0][0].tests[0].scenario is not None
    assert parse(
        told.replace("given stallholder", 'scenario "twice"; given stallholder', 1)
    )[1]
    (library / "stalls" / "s4_display" / "statute.yh").write_text(told)
    (act,) = playground.practice_data(library)["acts"]
    kinds = [(p["section"], p["kind"]) for p in act["problems"]]
    assert kinds == [
        ("4", "problem"),
        ("9", "illustration"),
    ]  # a test with no story is no exercise
    problem = act["problems"][0]
    assert problem["story"].startswith("Mei runs") and problem["duty"]
    assert (problem["outcome"], problem["in_words"]) == ("complied", "complied")
    answers = {
        part["name"]: (part["group"], part["answer"]) for part in problem["parts"]
    }
    assert answers["stallholder"] == ("element", "so")
    assert answers["display_licence"] == ("duty", "so")
    assert answers["private_function"] == ("exception", "unstated")
    assert "=> complied" in problem["trace"]
    worked = act["problems"][1]
    assert worked["offence"] and worked["outcome"] == "applies"


FERRY = """statute 30 "Boarding" {
    elements {
        any_of way {
            actus_reus no_ticket := "boards without a ticket";
            actus_reus forged := "uses a forged ticket";
        }
        circumstance on_ferry := "on a ferry";
    }

    penalty when way {
        fine up to $100;
    }
}

statute 31 "Forged tickets" {
    conditions {
        condition forged_ticket := "the ticket is forged" refers part 30.forged;
        condition honest := "an honest traveller" refers not part 30.way;
        condition both := "boards and is caught" refers 30 and not 32;
        condition means := "intending to evade" cites 30.no_ticket, 32;
    }

    penalty {
        refers 30;
    }
}

statute 32 "Staff" {
    conditions {
        condition staff := "is a member of staff";
    }
}

statute 33 "Own part" {
    conditions {
        any_of harm {
            condition hurt := "causes hurt";
            condition loss := "causes loss";
        }
        condition none := "no such harm" refers not part 33.harm;
    }
}
"""


def test_a_reference_can_ask_for_a_part_alone_join_with_and_or_only_cite() -> None:
    from yuho.lang.fmt import unparse_file

    statutes, problems = parse(FERRY)
    assert not problems and unparse_file(statutes) == FERRY
    checked = _check(FERRY, None, strict=False)
    assert checked.ok and "PENALTY_WHEN" not in _codes(checked)  # `when` names a group
    act = checked.provisions

    def values(section: str, **stated: bool) -> dict:
        return decide(act, section, _facts(**stated)).result.values

    # the part alone: section 30 does not apply, yet its “forged” is so
    off_ferry = values("31", s30_forged=True, s30_on_ferry=False)
    assert (off_ferry["forged_ticket"], off_ferry["honest"]) == (True, False)
    assert values("31", s30_forged=False, s30_no_ticket=False)["honest"] is True
    # joined by `and`, every one is needed
    boarded = {"s30_no_ticket": True, "s30_on_ferry": True}
    assert values("31", **boarded, s32_staff=False)["both"] is True
    assert values("31", **boarded, s32_staff=True)["both"] is False
    assert values("31", **boarded)["both"] is None
    assert (
        values("31", s30_on_ferry=False)["both"] is False
    )  # one that fails settles it
    # a citation decides nothing: the fact is still asked
    rest = {"s31_forged_ticket": True, "s31_honest": True, "s31_both": True}
    asked = decide(act, "31", _facts(**rest)).result
    assert [q.name for q in asked.questions] == ["means"] and asked.values[
        "means"
    ] is None
    assert decide(act, "31", _facts(**rest, s31_means=True)).result.outcome == "applies"
    # a part of the provision itself
    assert values("33", s33_hurt=False, s33_loss=False)["none"] is True
    assert values("33", s33_hurt=True)["none"] is False
    assert values("33")["none"] is None

    said = english(act["31"])
    assert "the “forged” of section 30 is so" in said
    assert "section 30 applies and it is not the case that section 32 applies" in said
    assert "(see section 30, “no ticket” and section 32)" in said
    assert describe(act["31"].penalties[0]) == "the punishment section 30 provides"
    data = statute_data(
        next(g for g in checked.groundings if g.statute.section == "31")
    )
    by_name = {c["name"]: c for c in data["conditions"]["all_of"]}
    assert [r["section"] for r in by_name["both"]["refers_all_of"]] == ["30", "32"]
    assert by_name["forged_ticket"]["refers_any_of"][0]["part"] is True
    assert by_name["means"]["cites"] == [
        {"section": "30", "name": "no_ticket"},
        {"section": "32", "name": None},
    ]
    assert data["penalties"][0]["refers"] == ["30"]

    def codes(old: str, new: str) -> list[str]:
        return _codes(_check(FERRY.replace(old, new), None, strict=False))

    assert "REF_NAME" in codes("part 30.forged", "part 30.torn")
    assert "REF_NAME" in codes("cites 30.no_ticket", "cites 30.torn")
    assert "REF_NAME" in codes("part 33.harm", "part 33.damage")
    assert "REF_SELF" in codes("part 33.harm", "part 33.none")
    assert "REF_PENALTY" in codes("refers 30;", "refers 32;")
    assert "PENALTY_WHEN" in codes("when way", "when wayside")
    assert "SYNTAX" in codes("refers 30 and not 32", "refers 30 and not 32 or 33")
    assert "SYNTAX" in codes("refers part 30.forged", "refers part 30")


def test_words_can_be_quoted_from_another_section_and_are_found_in_their_own_subsection() -> (
    None
):
    text = (
        "5.—(1) Whoever does an act and causes harm or uses force shall be punished.\n"
        "(2) Whoever does an act in a place shall be punished with a fine.\n"
    ).encode()
    yh = """statute 5(1) "One" {
    elements {
        actus_reus acts := "does an act";
        actus_reus force := "uses";
    }
}

statute 5(2) "Two" {
    definitions {
        stamp := "a stamp includes a certificate" from 7;
    }

    elements {
        actus_reus acts_there := "does an act";
        circumstance place := "in a place";
    }
}
"""
    texts = {"7": b"7. In sections 5 and 6, a stamp includes a certificate."}
    checked = check_text(yh, "five.yh", text, None, True, texts.get)
    assert checked.ok and "NOT_IN_STATUTE" not in _codes(checked)
    first, second = checked.groundings
    spans = {
        q.name: (q.section, [(a.start, a.end) for a in q.anchors])
        for q in second.quotes.values()
    }
    assert spans["stamp"] == (
        "7",
        [],
    )  # found in section 7; nothing to mark in section 5
    assert spans["acts_there"][1][0][0] > text.index(b"(2)")  # its own subsection
    used = next(q for q in first.quotes.values() if q.name == "force").anchors[0]
    assert (
        text[used.start : used.end] == b"uses"
    )  # a whole word, not the end of “causes”
    assert "(section 7)" in english(checked.statutes[1])
    assert statute_data(second)["definitions"][0]["from"] == "7"

    def findings(changed: str, strict: bool, known=texts.get) -> list[tuple[str, str]]:
        found = check_text(changed, "five.yh", text, None, strict, known).findings
        return [(f.severity, f.code) for f in found]

    wrong = yh.replace("includes a certificate", "includes a licence")
    assert ("error", "NOT_IN_STATUTE") in findings(wrong, True)
    assert ("warning", "NOT_IN_STATUTE") in findings(wrong, False)
    absent = yh.replace("from 7", "from 9")
    assert ("error", "NO_SOURCE") in findings(absent, True)
    assert ("info", "NO_SOURCE") in findings(
        absent, True, None
    )  # no other texts at hand


ABET = """statute 10 "Theft" {
    elements {
        actus_reus moves := "moves the property";
        mens_rea dishonest := "dishonestly";
    }

    penalty {
        imprisonment up to 3 years;
    }

    test "plain theft" {
        given moves, dishonest;
        expect made_out;
    }
}

general_exception 20 "Act of a child" {
    conditions {
        condition child := "a child under 10";
    }

    effects {
        consequence no_offence := "Nothing is an offence";
    }
}

statute 30 "Abetment" {
    roles {
        /// the person abetted
        principal := "any person";
    }

    elements {
        actus_reus instigates := "instigates any person";
        circumstance committed := "the act abetted is committed" refers offence of principal;
    }

    penalty {
        refers offence of principal;
    }

    test "B sets A to steal" {
        given A as principal;
        given instigates;
        given A: 10.moves, 10.dishonest;
        expect made_out;
    }

    test "the child is excused" {
        given A as principal;
        given instigates;
        given A: 10.moves, 10.dishonest, 20.child;
        expect A: 10 excepted;
    }

    test "and the adult is not" {
        given A as principal;
        given instigates;
        given A: 10.moves, 10.dishonest, 20.child;
        expect made_out;
    }

    test "A took it honestly, and whether A did anything else is not said" {
        given A as principal;
        given instigates;
        given A: 10.moves;
        without A: 10.dishonest;
        expect undetermined;
    }

    test "A committed no offence of the Act: one part of each is not so" {
        given A as principal;
        given instigates;
        without A: 10.dishonest, instigates, 40.receives;
        expect not_made_out;
    }

    test "nobody is named" {
        given instigates;
        expect undetermined;
    }

    test "nobody is named, and the act is said to be committed" {
        given instigates, committed;
        expect made_out;
    }

    test "each abets the other" {
        given A as principal;
        given B as principal of A;
        given A: instigates;
        given B: instigates;
        expect B: undetermined;
    }
}

statute 40 "Receiving" {
    roles {
        taker := "the person who took it";
    }

    elements {
        actus_reus receives := "receives the property";
        circumstance stolen := "stolen property" refers 10 of taker;
        circumstance honest_taker := "taken without dishonesty" refers not part 10.dishonest of taker;
    }

    test "what the taker stole is stolen" {
        given T as taker;
        given receives;
        given T: 10.moves, 10.dishonest;
        expect stolen;
    }

    test "one part of the taker's theft" {
        given T as taker;
        without T: 10.dishonest;
        expect honest_taker;
    }
}
"""


def test_a_fact_is_about_a_person_and_a_role_says_whose_facts_decide() -> None:
    from yuho.lang.evaluate import Case
    from yuho.lang.fmt import unparse_file

    statutes, problems = parse(ABET)
    assert not problems and unparse_file(statutes) == ABET
    checked = _check(ABET, None, strict=False)
    assert checked.ok and len(checked.tests) == 11
    assert all(ran.passed for ran in checked.tests)
    acts = checked.provisions
    stole = {("10", "moves"): True, ("10", "dishonest"): True}
    told = {("30", "instigates"): True}
    filled = {("", "30", "principal"): "A"}

    made = decide(acts, "30", told, case=Case({"A": stole}, filled))
    assert made.result.outcome == "applies" and made.next is None
    assert made.result.values == {"instigates": True, "committed": True}

    # a child's defence is the child's: it excuses A and leaves the abettor liable
    child = Case({"A": {**stole, ("20", "child"): True}}, filled)
    assert decide(acts, "10", {}, case=child, who="A").result.outcome == "excepted"
    assert decide(acts, "30", told, case=child).result.outcome == "applies"
    # and what is so of A is not so of the person the question is about
    assert decide(acts, "10", {}, case=child).result.outcome == "undetermined"

    # with nobody in the role, the condition is asked as a plain fact of this person
    alone = decide(acts, "30", told)
    assert alone.result.outcome == "undetermined"
    assert [q.key for q in alone.questions] == [("30", "committed")]
    assert alone.next is not None and alone.next.text == "the act abetted is committed"
    said = decide(acts, "30", {**told, ("30", "committed"): True})
    assert said.result.outcome == "applies"

    # while A's facts leave it open, the question is still about this person, never about A
    open_ = decide(acts, "30", told, case=Case({"A": {("10", "moves"): True}}, filled))
    assert [q.key for q in open_.questions] == [("30", "committed")]

    # the abettor's punishment is that of the offence made out against the principal
    (taken,) = made.result.taken
    assert (taken.role, taken.section, taken.follows) == ("principal", "10", True)
    assert describe(taken.penalty) == "imprisonment for up to 3 years"
    assert [describe(p) for p, _ in made.result.penalties] == [
        "the punishment for the offence made out against the principal"
    ]
    assert (
        "Section 10, made out against the principal: imprisonment for up to 3 years"
        in (summary(made))
    )
    assert decision_data(made)["penalty_of_anothers_offence"] == [
        {
            "role": "principal",
            "section": "10",
            "in_words": "imprisonment for up to 3 years",
            "applies": "yes",
        }
    ]
    # it is taken though the principal is excused, and from nobody when nobody is named
    assert [t.section for t in decide(acts, "30", told, case=child).result.taken] == [
        "10"
    ]
    assert not said.result.taken and "penalty_of_anothers_offence" not in decision_data(
        said
    )
    # one who abets an abettor takes A's penalty, and through it the thief's
    chain = Case(
        {"A": told, "B": stole},
        {("", "30", "principal"): "A", ("A", "30", "principal"): "B"},
    )
    removed = decide(acts, "30", told, case=chain).result.taken
    assert [t.section for t in removed] == ["30", "10"]

    # each said to have abetted the other: neither can be decided from the other
    both = Case(
        {"A": told, "B": told},
        {("", "30", "principal"): "A", ("A", "30", "principal"): "B"},
    )
    assert decide(acts, "30", {}, case=both, who="B").result.outcome == "undetermined"


def test_people_and_roles_reach_every_output(tmp_path: Path, capsys) -> None:
    from yuho.lang.export import case_from, others_from

    checked = _check(ABET, None, strict=False)
    abetment = next(g for g in checked.groundings if g.statute.section == "30")
    said = english(abetment.statute)
    assert "It speaks of others besides the person it applies to:" in said
    assert "  - the principal: “any person”\n    That is: the person abetted" in said
    assert "(decided where an offence is made out against the principal)" in said
    receiving = next(g for g in checked.groundings if g.statute.section == "40")
    assert "(decided where section 10 applies, for the taker)" in english(
        receiving.statute
    )

    data = statute_data(abetment)
    assert data["roles"][0]["name"] == "principal"
    committed = data["conditions"]["all_of"][1]
    assert committed["refers_any_of"] == [
        {
            "section": "offence",
            "name": None,
            "negated": False,
            "breach": False,
            "of": "principal",
        }
    ]
    assert data["penalties"][0]["refers_offence_of"] == ["principal"]
    assert "refers" not in data["penalties"][0]
    assert (
        "Penalty: the punishment for the offence made out against the principal."
        in said
    )
    excused = data["tests"][1]
    assert excused["given"] == ["instigates"] and excused["without"] == []
    assert excused["people"] == {
        "A": {"as": ["principal"], "given": ["10.moves", "10.dishonest", "20.child"]}
    }
    assert excused["expect"] == {
        "text": "A: 10 excepted",
        "section": "10",
        "who": "A",
        "outcome": "excepted",
    }
    mutual = data["tests"][-1]["people"]
    assert mutual["B"] == {"as": ["principal of A"], "given": ["instigates"]}

    _, diagram = ladder(abetment, None, checked.provisions)
    assert "(see any offence for the principal)" in diagram
    assert "(see section 10 for the taker)" in ladder(receiving, None)[1]

    others = others_from(["A as principal: 10.moves, 10.dishonest, not 20.child"])
    assert others == {
        "A": {
            "as": ["principal"],
            "given": ["10.moves", "10.dishonest"],
            "without": ["20.child"],
        }
    }
    case = case_from(checked.provisions, "30", others)
    assert case.roles == {("", "30", "principal"): "A"}
    assert case.people["A"][("20", "child")] is False
    with pytest.raises(ValueError, match="has no role “victim”. It has: principal."):
        case_from(checked.provisions, "30", {"A": {"as": ["victim"]}})
    with pytest.raises(ValueError, match="one person fills a role"):
        case_from(
            checked.provisions,
            "30",
            {"A": {"as": ["principal"]}, "C": {"as": ["principal"]}},
        )

    path = tmp_path / "abet.yh"
    path.write_text(ABET)
    about = ["--about", "A as principal: 10.moves, 10.dishonest"]
    trace = ["trace", str(path), "--section", "30", "--given", "instigates", "--json"]
    assert cli.main([*trace, *about]) == 0
    assert json.loads(capsys.readouterr().out)["outcome"] == "applies"
    assert cli.main(trace) == 0
    alone = json.loads(capsys.readouterr().out)
    assert alone["outcome"] == "undetermined"
    assert alone["next_question"]["name"] == "committed"
    assert cli.main([*trace, "--about", "A as victim"]) == 2
    assert "has no role “victim”" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("broken", "code", "message"),
    [
        (
            'circumstance committed := "the act abetted is committed" refers offence of nobody;',
            "REF_ROLE",
            "nobody",
        ),
        ("refers offence of nobody;", "REF_ROLE", "nobody"),
        ("given A as victim;", "TEST_NAME", "has no role named “victim”"),
        ("given A as 10.principal;", "TEST_NAME", "Section 10 names no roles"),
        ("given A as 99.principal;", "TEST_NAME", "Section 99 is not encoded"),
        (
            "given A as principal;\n        given C as principal;",
            "TEST_NAME",
            "one person fills a role",
        ),
        ("without A as principal;", "SYNTAX", "Say who fills a role with `given`"),
        ("given A: 10.nothing;", "TEST_NAME", "nothing"),
    ],
)
def test_a_wrong_role_or_person_is_reported(
    broken: str, code: str, message: str
) -> None:
    if broken.startswith("refers"):
        yh = ABET.replace("refers offence of principal;\n    }", f"{broken}\n    }}")
    elif code == "REF_ROLE":
        yh = ABET.replace(
            'circumstance committed := "the act abetted is committed" refers offence of principal;',
            broken,
        )
    else:
        yh = ABET.replace(
            '    test "nobody is named" {\n        given instigates;',
            f'    test "nobody is named" {{\n        {broken}\n        given instigates;',
        )
    assert yh != ABET
    checked = _check(yh, None, strict=False)
    found = [f for f in checked.findings if f.code == code]
    assert found and any(message in f.message for f in found), [
        (f.code, f.message) for f in checked.findings if f.severity == "error"
    ]
    assert not checked.ok


def test_includes_shows_a_condition_and_never_rules_it_out() -> None:
    from yuho.lang.evaluate import Case
    from yuho.lang.fmt import unparse_file

    narrow = 'committed := "the act abetted is committed" refers offence of principal;'
    wide = ABET.replace(narrow, narrow.replace(" refers ", " includes "))
    assert wide != ABET
    statutes, problems = parse(wide)
    assert not problems and unparse_file(statutes) == wide
    acts = {s.section: s for s in statutes}
    exact = {s.section: s for s in parse(ABET)[0]}
    told = {("30", "instigates"): True}
    filled = {("", "30", "principal"): "A"}

    # an offence made out against the person abetted shows the act was committed
    stole = Case({"A": {("10", "moves"): True, ("10", "dishonest"): True}}, filled)
    assert decide(acts, "30", told, case=stole).result.outcome == "applies"

    # A moved it with no guilty mind and did nothing else: no offence of A's is made out
    honest = {("10", "moves"): True, ("10", "dishonest"): False}
    agent = Case(
        {"A": {**honest, ("30", "instigates"): False, ("40", "receives"): False}},
        filled,
    )
    assert decide(exact, "30", told, case=agent).result.outcome == "does_not_apply"
    # with `includes` the act may still have been committed, and that is asked
    open_ = decide(acts, "30", told, case=agent)
    assert open_.result.outcome == "undetermined"
    assert open_.result.values["committed"] is None
    assert [q.key for q in open_.questions] == [("30", "committed")]
    for answer, outcome in ((True, "applies"), (False, "does_not_apply")):
        facts = {**told, ("30", "committed"): answer}
        assert decide(acts, "30", facts, case=agent).result.outcome == outcome

    # every output says it is one way
    checked = _check(wide, None, strict=False)
    # the fixture's own test of that case now fails, and nothing else does
    (failed,) = [f for f in checked.findings if f.severity == "error"]
    assert failed.code == "TEST_FAILED" and "A committed no offence" in failed.message
    assert "these facts give undetermined" in failed.message
    abetment = next(g for g in checked.groundings if g.statute.section == "30")
    assert (
        "(so where an offence is made out against the principal; "
        "it may be so otherwise, as a fact of its own)"
    ) in english(abetment.statute)
    committed = statute_data(abetment)["conditions"]["all_of"][1]
    assert committed["includes"] is True and committed["refers_any_of"]
    plain = statute_data(
        next(
            g
            for g in _check(ABET, None, strict=False).groundings
            if g.statute.section == "30"
        )
    )
    assert "includes" not in plain["conditions"]["all_of"][1]
