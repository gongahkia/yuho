"""The parser, the written grammar and the printer are held to one another."""

import dataclasses
import random
import re
from pathlib import Path

import ebnf
import pytest
from yuho.cli import main
from yuho.lang.fmt import unparse_file
from yuho.lang.parse import RESERVED, parse, tokens
from yuho.lang.tree import OUTCOMES, Span

ROOT = Path(__file__).resolve().parents[1]
GRAMMAR = ROOT / "docs" / "yuho.ebnf"
RULES = ebnf.load(GRAMMAR)
LIBRARY = sorted((ROOT.parent / "library").glob("*/*/statute.yh"))
SPARE = ("{", "}", ";", ",", ".", ":=", "not", "expect", "given", "assume", "without")
SPARE += ("refers", "or", "unless", "all_of", "test", "300", "alpha", '"words"')
SPARE += ("made_out", "$5", "breach", "when", "optional", "to", "up", "life", "years")
SPARE += ("illustration", "exception", "penalty", "fine", "one_of", "9", "least")
SPARE += ("factors", "£5", "scenario", "otherwise", "and", "from", "cites", "part")
SPARE += (":", "as", "of", "roles", "offence", "includes")


def bare(node: object) -> object:
    """A tree without where things sit in the file: what the file means."""
    if isinstance(node, Span):
        return None
    if dataclasses.is_dataclass(node):
        fields = [f.name for f in dataclasses.fields(node) if f.name != "span"]
        return (type(node).__name__, *(bare(getattr(node, name)) for name in fields))
    return tuple(bare(inner) for inner in node) if isinstance(node, tuple) else node


def test_the_grammar_names_the_languages_own_words() -> None:
    comment = GRAMMAR.read_text().rsplit("(* reserved:", 1)[1].split("*)")[0]
    assert set(comment.split()) == set(RESERVED)
    kind, choices = RULES["outcome"]
    assert kind == "alt" and tuple(word for _, word in choices) == OUTCOMES
    rules = re.sub(r"\(\*.*?\*\)", "", GRAMMAR.read_text(), flags=re.S)
    literals = set(re.findall(r'"([a-z_]+)"', rules))
    soft = {
        "for",
        "life",
        "at",
        "least",
        "up",
        "to",
        "year",
        "years",
        "month",
        "months",
    }
    soft |= {"week", "weeks", "day", "days", "stroke", "strokes", "unless"}
    soft |= {
        "imprisonment",
        "fine",
        "caning",
        "death",
        "other",
        "part",
        "offence",
    }  # free for use as names
    assert literals - set(OUTCOMES) - soft == set(RESERVED)


@pytest.mark.parametrize(
    "path", LIBRARY, ids=lambda path: f"{path.parent.parent.name}/{path.parent.name}"
)
def test_every_encoded_section_is_a_sentence_and_survives_rewriting(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert ebnf.sentence(RULES, text)
    statutes, problems = parse(text)
    written = unparse_file(statutes)
    again, more = parse(written)
    assert not problems and not more
    assert bare(again) == bare(statutes)  # nothing the file means is lost
    assert unparse_file(again) == written and ebnf.sentence(RULES, written)


def test_sentences_drawn_from_the_grammar_parse_and_survive_rewriting() -> None:
    rng, longest = random.Random(7), 0
    for number in range(600):
        text = ebnf.draw(RULES, rng, "provision" if number % 2 else "file")
        statutes, problems = parse(text)
        assert not problems, (text, problems)
        written = unparse_file(statutes)
        again, more = parse(written)
        assert not more and bare(again) == bare(statutes), text
        assert ebnf.sentence(RULES, written), written
        longest = max(longest, len(text.split()))
    assert longest > 120  # the sample reaches sentences of some size


def test_on_damaged_input_the_grammar_and_the_parser_agree() -> None:
    rng = random.Random(11)
    verdicts = {True: 0, False: 0}
    for _ in range(3000):
        words = [t.value for t in tokens(ebnf.draw(RULES, rng, "provision"))[0]][:-1]
        how, at = (
            rng.choice(("drop", "swap", "add", "change")),
            rng.randrange(len(words)),
        )
        if how == "drop":
            del words[at]
        elif how == "swap" and at + 1 < len(words):
            words[at], words[at + 1] = words[at + 1], words[at]
        elif how == "add":
            words.insert(at, rng.choice(SPARE))
        else:
            words[at] = rng.choice(SPARE)
        damaged = ebnf.lay_out(words)
        accepted = not parse(damaged)[1]
        assert ebnf.sentence(RULES, damaged) == accepted, damaged
        verdicts[accepted] += 1
    assert verdicts[True] > 60 and verdicts[False] > 1000


def test_a_group_takes_its_name_from_its_own_line_only() -> None:
    named = 'statute 1 "T" { conditions { all_of limb {\ncondition a := "w"; } } }'
    statutes, problems = parse(named)
    assert not problems and statutes[0].elements[0].name == "limb"
    _, problems = parse(named.replace("all_of limb {", "all_of\nlimb {"))
    assert "Expected “{” after all_of" in problems[0].message


def test_transpile_writes_the_canonical_layout(tmp_path: Path, capsys) -> None:
    source = LIBRARY[0]
    assert main(["transpile", str(source), "--to", "yh"]) == 0
    written = capsys.readouterr().out
    assert bare(parse(written)[0]) == bare(parse(source.read_text())[0])
    copy = tmp_path / "s" / "statute.yh"
    copy.parent.mkdir()
    copy.write_text(written)
    (copy.parent / "source.txt").write_text(source.with_name("source.txt").read_text())
    assert main(["transpile", str(copy), "--to", "yh"]) == 0
    assert capsys.readouterr().out == written  # writing it again changes nothing
