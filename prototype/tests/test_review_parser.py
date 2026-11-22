import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest
from yuho.cli import main
from yuho.diagnostics import CompilerError
from yuho.review_parser import ReviewConditional, ReviewLine, parse_review


def test_nested_review_branches_and_exact_source_spans():
    text = (
        "IF\r\n"
        "  The café opens\r\n"
        "  AND\r\n"
        "    NOT\r\n"
        "      The licence expired\r\n"
        "THEN\r\n"
        "  REQUIRE\r\n"
        "    The CEO submits a report\r\n"
        "  AND\r\n"
        "    IF\r\n"
        "      The fee is\r\n"
        "        NO MORE THAN\r\n"
        "          $20\r\n"
        "    THEN\r\n"
        "      STATE\r\n"
        "        A single payment suffices\r\n"
        "    ELSE\r\n"
        "      PERMIT\r\n"
        "        Instalments\r\n"
    ).encode()
    syntax = parse_review(text)
    assert syntax.source.sha256 == sha256(text).hexdigest()
    assert syntax.source.original_bytes() == text
    (rule,) = syntax.roots
    assert isinstance(rule, ReviewConditional)
    premise, conjunction = rule.condition.children
    assert isinstance(premise, ReviewLine) and premise.text == "The café opens"
    offset = text.index(b"The caf")
    assert (premise.anchor.start, premise.anchor.end) == (
        offset,
        offset + len(premise.text.encode()),
    )
    assert isinstance(conjunction, ReviewLine) and conjunction.keyword == "AND"
    (negation,) = conjunction.children
    assert isinstance(negation, ReviewLine) and negation.keyword == "NOT"
    duty, addition = rule.then.children
    assert isinstance(duty, ReviewLine) and duty.keyword == "REQUIRE"
    (prose,) = duty.children
    assert isinstance(prose, ReviewLine) and prose.keyword is None
    assert isinstance(addition, ReviewLine) and addition.keyword == "AND"
    (nested,) = addition.children
    assert isinstance(nested, ReviewConditional)
    (measurement,) = nested.condition.children
    assert isinstance(measurement, ReviewLine)
    (comparison,) = measurement.children
    assert isinstance(comparison, ReviewLine) and comparison.keyword == "NO MORE THAN"
    assert syntax.source.recover_text(comparison.anchor) == "NO MORE THAN"
    assert nested.otherwise is not None and nested.otherwise.keyword == "ELSE"
    assert rule.otherwise is None


@pytest.mark.parametrize(
    ("text", "code", "line"),
    [
        (b"\n", "REVIEW_EMPTY", 1),
        (b"IF\n\tReady\n", "REVIEW_INDENT", 2),
        (b"IF\n    Ready\n", "REVIEW_INDENT", 2),
        (b"IF\n  Ready\n", "REVIEW_BRANCH", 1),
        (b"THEN\n  Report\n", "REVIEW_BRANCH", 1),
        (b"IF\n  Ready\nTHEN\n", "REVIEW_BODY", 3),
        (b"IF\n  OR\n    Ready\nTHEN\n  Report\n", "REVIEW_OPERATOR", 2),
        (b"IF\n  Ready\nTHEN\n  Report\n  ELSE\n    Notify\n", "REVIEW_BRANCH", 5),
    ],
)
def test_review_syntax_errors_report_the_line(text, code, line):
    with pytest.raises(CompilerError) as rejected:
        parse_review(text)
    (diagnostic,) = rejected.value.diagnostics
    assert diagnostic.code == code
    assert diagnostic.path == ("lines", line)


def test_parse_command(tmp_path, capsys):
    path = tmp_path / "review.yh"
    path.write_bytes(b"IF\n  Filed\nTHEN\n  STATE\n    Received\n")
    assert main(["parse", str(path)]) == 0
    captured = capsys.readouterr()
    assert not captured.err
    parsed = json.loads(captured.out)
    (rule,) = parsed["roots"]
    assert parsed["schema_version"] == "yuho.review-syntax/v1"
    assert rule["then"]["children"][0]["keyword"] == "STATE"

    path.write_bytes(b"IF\n  Filed\n")
    assert main(["parse", str(path)]) == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert json.loads(captured.err)["diagnostics"][0]["code"] == "REVIEW_BRANCH"


def test_private_review_fixtures():
    path = os.environ.get("YUHO_REVIEW_FIXTURES_MANIFEST")
    if not path:
        pytest.skip("Set YUHO_REVIEW_FIXTURES_MANIFEST to replay private fixtures.")
    manifest = Path(path)
    ledger = json.loads(manifest.read_bytes())
    assert ledger["schema_version"] == "yuho.review-fixtures/v1"
    assert ledger["review_status"] == "maintainer_reviewed_development"
    assert ledger["fixtures"]
    for record in ledger["fixtures"]:
        raw = (manifest.parent / record["fixture"]).read_bytes()
        assert sha256(raw).hexdigest() == record["fixture_sha256"]
        syntax = parse_review(raw)
        assert len(syntax.roots) == record["expected_top_level_rules"]
        assert syntax.source.original_bytes() == raw
        keywords: Counter[str] = Counter()
        levels: Counter[str] = Counter()
        parsed_lines: list[tuple[int, str]] = []
        pending = [(node, 0) for node in syntax.roots]
        while pending:
            node, depth = pending.pop()
            if isinstance(node, ReviewConditional):
                levels[str(depth)] += 1
                pending.extend((line, depth) for line in (node.condition, node.then))
                if node.otherwise:
                    pending.append((node.otherwise, depth))
                continue
            assert syntax.source.recover_text(node.anchor) == node.text
            parsed_lines.append((node.anchor.start, node.text))
            if node.keyword:
                keywords[node.keyword] += 1
            pending.extend((child, depth + 1) for child in node.children)
        assert keywords == record["expected_keywords"], record["id"]
        assert levels == record["expected_conditional_depths"], record["id"]
        assert [text for _, text in sorted(parsed_lines)] == [
            line.lstrip(" ") for line in raw.decode().splitlines() if line.strip()
        ], record["id"]
