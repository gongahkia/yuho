"""What an outside review of the language found: each case here once gave a wrong answer or passed in silence."""

from pathlib import Path

import pytest
from yuho.lang.compile import check_file, check_text
from yuho.lang.evaluate import decide
from yuho.lang.parse import parse


def _act(text: str) -> dict:
    statutes, problems = parse(text)
    assert not problems, [p.message for p in problems]
    return {s.section: s for s in statutes}


def _check(text: str):
    return check_text(text, "review.yh", None)


def _errors(text: str) -> list[str]:
    return [f.code for f in _check(text).findings if f.severity == "error"]


def _messages(text: str) -> str:
    return "\n".join(f.message for f in _check(text).findings)


CHARGES = """statute 1 "M" { elements { actus_reus m := "m"; } }
statute 2 "C: built on M, or made out another way" {
    elements { any_of { actus_reus via_m := "v" refers 1; actus_reus alt := "alt"; } }
    penalty { fine; }
}
general_exception 9 "G: a defence, except to M" {
    conditions { condition g := "g"; }
    exception not_for_m { condition is_m := "except M" refers 1; }
}
statute 3 "F: follows from C, and needs the defence G to hold" {
    elements {
        actus_reus on_c := "c" refers 2;
        circumstance had_defence := "d" refers 9;
    }
    penalty { death; }
}
"""


def test_a_general_exception_weighed_for_one_charge_is_not_reused_for_another() -> None:
    act = _act(CHARGES)
    facts = {("2", "alt"): True, ("9", "g"): True, ("1", "m"): False}
    alone = decide(act, "3", facts).result
    assert alone.outcome == "applies"
    charged = decide(
        act, "2", facts
    )  # weighs section 9 for a charge built on section 1
    assert charged.result.outcome == "applies"
    assert [(r.section, r.outcome) for r in charged.follow_on] == [("3", "applies")]


DUTIES = """statute 10 "Two duties" {
    conditions { condition holder := "a holder"; }
    effects {
        obligation notify := "must notify";
        prohibition disclose := "must not disclose";
    }
}
statute 11 "Failing to notify" {
    elements { actus_reus fails := "fails to notify" refers breach 10.notify; }
    penalty { fine; }
}
"""


def test_a_named_breach_is_of_that_duty_and_no_other() -> None:
    act = _act(DUTIES)
    held = {("10", "holder"): True}

    def fails(**stated: bool):
        facts = {**held, **{("10", name): value for name, value in stated.items()}}
        return decide(act, "11", facts).result.values["fails"]

    assert (
        fails(notify=True, disclose=True) is False
    )  # the other duty is the broken one
    assert fails(notify=False, disclose=False) is True
    assert fails(disclose=True) is None  # whether it was notified is not known
    assert decide(act, "11", {("10", "holder"): False}).result.values["fails"] is False
    wrong = DUTIES.replace("breach 10.notify", "breach 10.holder")
    assert "no obligation or prohibition named “holder”" in _messages(wrong)
    assert "write `refers breach 10.notify`" in _messages(
        DUTIES.replace("refers breach 10.notify", "refers part 10.notify")
    )


PROVISO = """statute 1 "An exception with a proviso" {
    conditions { condition c := "c"; }
    exception e {
        condition own := "own";
        unless { condition p := "p"; }
    }
}
statute 2 "Reads the proviso's part alone" {
    conditions { condition x := "x" refers part 1.p; }
}
"""


def test_a_part_of_a_proviso_is_valued_whatever_becomes_of_its_exception() -> None:
    act = _act(PROVISO)
    facts = {("1", "c"): True, ("1", "own"): False, ("1", "p"): True}
    assert decide(act, "1", facts).result.values["p"] is True
    assert decide(act, "2", facts).result.values["x"] is True


def test_a_factor_cannot_decide_a_condition_of_another_provision() -> None:
    text = """statute 1 "Graded" {
    conditions { condition c := "c"; }
    factors { grade := "g"; }
}
statute 2 "Leans on the grade" {
    conditions { condition x := "x" refers part 1.grade; }
}
"""
    assert _errors(text) == ["REF_NAME"]
    assert "grades the penalty and decides nothing" in _messages(text)


JOINED = """statute 1 "Encoded" { conditions { condition a := "a"; } }
statute 2 "One of two, the second not encoded" {
    conditions { condition x := "x" refers 1 or 999; }
}
"""


def test_a_section_not_encoded_is_unknown_and_the_others_in_the_list_still_count() -> (
    None
):
    act = _act(JOINED)
    so = decide(act, "2", {("1", "a"): True}).result
    assert so.values["x"] is True and so.outcome == "applies"
    open_ = decide(act, "2", {("1", "a"): False})
    assert open_.result.values["x"] is None
    assert [q.name for q in open_.questions] == ["x"]  # the condition itself is asked
    assert "counts as not known" in _messages(JOINED)
    single = _act(JOINED.replace("refers 1 or 999", "refers 999"))
    assert [q.name for q in decide(single, "2", {}).questions] == ["x"]  # a plain fact


def test_a_number_or_a_name_written_twice_is_reported() -> None:
    twice = """statute 1 "First" { conditions { condition g := "g"; } }
statute 1 "Second" { conditions { condition h := "h"; } }
"""
    assert _errors(twice) == ["DUPLICATE_SECTION"]
    group = """statute 1 "A group named as its member" {
    conditions { any_of a { condition a := "a"; condition b := "b"; } }
}
"""
    assert _errors(group) == ["DUPLICATE_NAME"]


def test_the_same_section_in_two_files_of_an_act_is_reported(tmp_path: Path) -> None:
    (tmp_path / "act.toml").write_text('title = "A"\n', encoding="utf-8")
    for folder in ("s1_first", "s1_second"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "statute.yh").write_text(
            'statute 1 "Once" { conditions { condition c := "c"; } }\n',
            encoding="utf-8",
        )
    for folder, other in (("s1_first", "s1_second"), ("s1_second", "s1_first")):
        checked = check_file(tmp_path / folder / "statute.yh")
        clash = [f.message for f in checked.findings if f.code == "DUPLICATE_SECTION"]
        assert len(clash) == 1 and other in clash[0]


def test_a_general_exception_charges_nothing_itself() -> None:
    text = """general_exception 82 "A child" {
    elements { actus_reus child := "a child"; }
    penalty { death; }
}
"""
    assert _errors(text) == ["GENERAL_EXCEPTION_SHAPE"]
    assert not _errors(
        'general_exception 82 "A child" { conditions { condition child := "c"; } }'
    )


CONTRADICTS = """statute 1 "Defined" { conditions { condition a := "a"; } }
statute 2 "Built on it" {
    conditions { condition on_one := "o" refers 1; condition b := "b"; }
    test "states the conclusion against its own reference" {
        given b, on_one;
        without 1.a;
        expect applies;
    }
    test "states the conclusion, the reference not known" {
        given b, on_one;
        expect applies;
    }
}
"""


def test_a_fact_stated_against_its_own_reference_is_an_error() -> None:
    checked = _check(CONTRADICTS)
    found = [f for f in checked.findings if f.severity == "error"]
    assert [f.code for f in found] == ["TEST_CONTRADICTS"]
    assert "states on_one so, but on its other facts section 1 gives it not so" in (
        found[0].message
    )


def test_a_person_who_fills_no_role_is_reported_and_a_failure_names_what_is_unknown() -> (
    None
):
    text = """statute 1 "One person" {
    conditions { condition c := "c"; condition d := "d"; }
    test "a stranger's facts" { given c, d; given Q: c; expect applies; }
    test "a stranger's outcome" { given c, d; expect Zed: undetermined; }
    test "half told" { given c; expect applies; }
}
"""
    messages = [f.message for f in _check(text).findings if f.severity == "error"]
    assert len(messages) == 3
    assert "Nobody named Q fills a role" in messages[0]
    assert "Nobody named Zed fills a role" in messages[1]
    assert messages[2].endswith("give undetermined (still unknown: d).")


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ('condition a := "tab \\t here";', "means nothing in a quotation"),
        ('condition a := "line one\\\nline two";', "never closed"),
        ('condition a := "a"; } penalty { fine $1,2,,3.99;', "not a whole amount"),
        ('condition a := "a"; } penalty { fine up to $5.50;', "not a whole amount"),
        ('condition a := "a"; } penalty { imprisonment 3years;', "runs a number into"),
        ('condition a := "a" refers 300a;', "runs a number into"),
    ],
)
def test_the_lexer_refuses_what_it_would_have_altered(line: str, message: str) -> None:
    problems = parse(f'statute 1 "Lexing" {{ conditions {{ {line} }} }}')[1]
    assert problems and message in problems[0].message


@pytest.mark.parametrize(
    ("punishment", "message"),
    [
        ("imprisonment at least 10 years up to 2 years;", "is more than the most"),
        ("imprisonment at least 3 years up to 12 months;", "is more than the most"),
        ("caning 0 strokes;", "no punishment"),
    ],
)
def test_a_punishment_range_runs_from_less_to_more(
    punishment: str, message: str
) -> None:
    text = f'statute 1 "Ranges" {{ elements {{ actus_reus a := "a"; }} penalty {{ {punishment} }} }}'
    assert _errors(text) == ["PENALTY_RANGE"] and message in _messages(text)


def test_the_lexer_reads_what_is_well_formed() -> None:
    text = (
        '\ufeffstatute 1 "Lexing" { conditions { condition a := "he said \\"no\\" \\\\"; } '
        "penalty { imprisonment at least 6 months up to 2 years; fine up to $5,000; "
        "caning at least 1 stroke; } }"
    )
    statutes, problems = parse(text)
    assert not problems
    assert statutes[0].elements[0].text.value == 'he said "no" \\'


# ---- the tools around the language: notes, syntax errors, an Act's settings, the editor

NOTED = """/// what the provision is for
statute 9 "Vending" {
    elements {
        /// why the keeper matters
        circumstance keeper := "being the keeper of a stall";
    }
    penalty any_of {
        /// raised from one year
        imprisonment up to 2 years;
        fine up to $3,000;
    }
    /// the Act never says the keeper knew
    illustration a {
        "A, the keeper of a stall, sells stale bread."
        given keeper;
        expect made_out;
    }
}
"""


def test_the_formatter_keeps_every_note_the_file_may_hold() -> None:
    from yuho.lang.fmt import unparse_file

    statutes, problems = parse(NOTED)
    assert not problems
    written = unparse_file(statutes)
    notes = [line.strip() for line in NOTED.splitlines() if "///" in line]
    assert [line.strip() for line in written.splitlines() if "///" in line] == notes
    assert unparse_file(parse(written)[0]) == written


@pytest.mark.parametrize(
    "before",
    ["given keeper;", "expect made_out;", '"A, the keeper', "}\n}"],
)
def test_a_note_that_explains_nothing_is_an_error_and_never_dropped(
    before: str,
) -> None:
    text = NOTED.replace(before, "/// a note with nothing to explain\n" + before, 1)
    (problem,) = parse(text)[1]
    assert problem.message.startswith("A /// note explains what follows it")
    assert (
        text.splitlines()[problem.span.line - 1].strip().startswith("/// a note with")
    )


BROKEN = """statute 9 "Vending" {
    elements {
        all_of {
            circumstance keeper := "being the keeper of a stall";
            mens_rae knowingly := "knowingly";
        }
    }
    penalty { fine; }
    test "the keeper knew" { given keeper, knowingly; expect made_out; }
}
"""


def test_one_mistake_is_reported_once_and_nothing_is_built_on_it() -> None:
    checked = _check(BROKEN)
    assert [(f.code, f.span.line) for f in checked.findings] == [("SYNTAX", 5)]
    unclosed = BROKEN.replace('"being the keeper of a stall"', '"being the keeper')
    assert [f.span.line for f in _check(unclosed).findings] == [4]


def test_a_mistake_in_each_of_two_provisions_is_two_reports() -> None:
    second = BROKEN.replace("statute 9", "statute 10").replace("fine;", "fien;")
    found = _check(BROKEN + second.replace("mens_rae", "mens_rea")).findings
    assert [(f.code, f.span.line) for f in found] == [("SYNTAX", 5), ("SYNTAX", 18)]


@pytest.mark.parametrize(
    "settings, said",
    [
        ('strict = "yes\n', "this is not valid TOML"),
        ('strict = "yes"\n', "strict must be true or false"),
        ("title = 3\n", "title is the Act's name"),
        ("stirct = true\n", "Did you mean “strict”"),
        ('saved_on = "25 Dec 2026"\n', "saved_on is a date written year-month-day"),
        ('language = "99"\n', "this compiler reads version 1"),
    ],
)
def test_a_mistake_in_an_act_file_is_said_plainly(
    tmp_path: Path, settings: str, said: str
) -> None:
    from yuho.cli import main
    from yuho.lang.library import ActError, load

    (tmp_path / "s9").mkdir()
    (tmp_path / "s9" / "statute.yh").write_text(NOTED)
    (tmp_path / "act.toml").write_text(settings)
    with pytest.raises(ActError, match=said):
        load(tmp_path)
    assert main(["check", str(tmp_path / "s9" / "statute.yh")]) == 2


def test_an_act_file_keeps_its_own_information_and_reads_a_bare_date(
    tmp_path: Path,
) -> None:
    from yuho.lang.library import load

    (tmp_path / "act.toml").write_text(
        'title = "T"\nlanguage = "1"\nsaved_on = 2026-12-25\nreviewer = "a student"\n'
    )
    info = load(tmp_path).info
    assert info["saved_on"] == "2026-12-25" and info["reviewer"] == "a student"


def test_the_json_says_which_version_of_the_language_it_was_read_as() -> None:
    from yuho.lang.playground import run
    from yuho.lang.tree import LANGUAGE

    assert LANGUAGE == "1" and f'"language": "{LANGUAGE}"' in run(NOTED, "", None)


EDITED = """statute 5 "Offence" {
    elements {
        // refers 4 is not code here
        circumstance stallholder := "see also refers 4";
        actus_reus contravenes := "contravenes"
            refers breach
            4;
    }
    test "hidden" {
        given stallholder,
            4.sells_food;
        expect made_out;
    }
}
statute 4 "Display" {
    conditions { condition sells_food := "sells food"; }
    effects { obligation display := "must display"; }
}
"""


def test_the_editor_reads_the_tree_and_not_the_line() -> None:
    pytest.importorskip("pygls")
    from lsprotocol.types import Position
    from yuho.lang.lsp import _offered, _referred

    checked, lines = _check(EDITED), EDITED.splitlines()

    def at(line: int, word: str) -> Position:
        return Position(line, lines[line].index(word) + len(word) - 1)

    assert _referred(checked, EDITED, at(2, "refers 4")) is None  # a comment
    assert _referred(checked, EDITED, at(3, "refers 4")) is None  # a quotation
    assert _referred(checked, EDITED, at(6, "4")) == "4"  # two lines below `refers`
    assert _referred(checked, EDITED, at(10, "4")) == "4"  # a fact of section 4

    def offered(line: int, upto: str) -> list[str]:
        cut = "\n".join(lines[:line] + [lines[line][: lines[line].index(upto)]])
        return [item.label for item in _offered(checked, EDITED, cut)]

    assert offered(2, "is not") == [] and offered(3, "also") == []
    assert offered(10, "sells_food") == ["sells_food", "display"]  # after `4.`
    assert offered(10, "4.") == ["stallholder", "contravenes", "sells_food", "display"]
    assert offered(6, "4;") == ["5", "4"]  # the statement began two lines up
