import json
import os
from hashlib import sha256
from pathlib import Path

import pytest
from yuho.ast import Conditional, ExceptionModifier, Qualified, SubjectTo
from yuho.diagnostics import CompilerError
from yuho.experiment_score import meaning
from yuho.review_compiler import compile_review
from yuho.review_formatter import format_review
from yuho.review_parser import SCOPE_KEYWORD, parse_review
from yuho.validate import load_artifact


def test_scope_preserves_nested_modifiers_and_their_targets():
    raw = (
        "SCOPE\r\n  IF\r\n    An application was filed\r\n"
        "  THEN\r\n    REQUIRE\r\n      A response\r\n"
        "  UNLESS\r\n    The café has closed\r\n"
        "    Exception wording\r\n      Except during a closure\r\n"
        "  SUBJECT TO\r\n    Section 5\r\n    Outside this selection\r\n"
        "UNLESS\r\n  The regulation is suspended\r\n"
    ).encode()
    compiled = compile_review(parse_review(raw))
    nodes = {node.id: node for node in compiled.artifact.nodes}
    (root,) = compiled.artifact.roots
    outer = nodes[root]
    assert isinstance(outer, Qualified)
    inner = nodes[outer.target.to]
    assert isinstance(inner, Qualified)
    statement = nodes[inner.target.to]
    assert isinstance(statement, Conditional)
    exclusion = nodes[outer.modifiers[0].to]
    exception, subject_to = (nodes[modifier.to] for modifier in inner.modifiers)
    assert isinstance(exclusion, ExceptionModifier)
    assert isinstance(exception, ExceptionModifier)
    assert isinstance(subject_to, SubjectTo)
    assert exclusion.target.to == inner.id
    assert exception.target.to == statement.id
    assert compiled.artifact.sources[0].recover_text(outer.target.anchors[0]) == SCOPE_KEYWORD

    formatted = format_review(compiled)
    assert formatted.encode() == raw.replace(b"\r\n", b"\n")
    restored = compile_review(parse_review(formatted.encode()))
    assert meaning(compiled, include_wording=False) == meaning(restored, include_wording=False)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (
            b"SCOPE\n  STATE\n    Filed\n  STATE\n    Recorded\n",
            "SCOPE needs one indented statement",
        ),
        (
            b"SCOPE\n  IF\n    Filed\n  THEN\n    STATE\n      Recorded\n"
            b"    AND\n      STATE\n        Accepted\n",
            "SCOPE needs one AST statement",
        ),
    ],
)
def test_scope_rejects_multiple_statements(raw, message):
    with pytest.raises(CompilerError, match=message) as rejected:
        compile_review(parse_review(raw))
    assert rejected.value.diagnostics[0].code == "REVIEW_LOWERING"


@pytest.mark.parametrize(
    ("case_id", "layers"), [("ema_s38", 6), ("ema_s89", 1), ("cpfta_s2", 2)]
)
def test_nested_scopes_in_saved_statutory_drafts(case_id, layers):
    path = os.environ.get("YUHO_NOTATION_REPLAY_REPORT")
    if not path:
        pytest.skip("Set YUHO_NOTATION_REPLAY_REPORT to the private baseline report.")
    report = Path(path)
    (case,) = (
        row for row in json.loads(report.read_bytes())["cases"] if row["case"] == case_id
    )
    pinned = case["input_ast"]
    payload = (report.parent.parent / pinned["path"]).read_bytes()
    assert sha256(payload).hexdigest() == pinned["sha256"]
    original = load_artifact(payload)
    notation = format_review(original).encode()
    assert sum(line.strip() == SCOPE_KEYWORD.encode() for line in notation.splitlines()) == layers
    lowered = compile_review(parse_review(notation))
    assert lowered.artifact.sources[0].original_bytes() == notation
    assert meaning(original, include_wording=False) == meaning(lowered, include_wording=False)
    assert load_artifact(lowered.artifact.model_dump_json().encode()).artifact == lowered.artifact
