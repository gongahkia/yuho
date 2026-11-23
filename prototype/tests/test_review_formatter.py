import json
import os
from hashlib import sha256
from pathlib import Path

import pytest
from yuho.ast import (
    SCHEMA_VERSION,
    Artifact,
    Conditional,
    Effect,
    ExceptionModifier,
    Qualified,
    SubjectTo,
)
from yuho.diagnostics import CompilerError
from yuho.enrich import enrich
from yuho.experiment_score import meaning
from yuho.review_compiler import compile_review
from yuho.review_formatter import format_review
from yuho.review_parser import SCOPE_KEYWORD, parse_review
from yuho.source import Anchor, ingest_source
from yuho.validate import load_artifact, validate_artifact


def test_exception_wording_keeps_its_own_quantity_when_it_repeats_the_test():
    text = (
        b"REQUIRE\n  Retain the notice\n"
        b"UNLESS\n  The permit expires after one month\n"
        b"  Exception wording\n    The permit expires after one month\n"
    )
    original = compile_review(parse_review(text))
    notation = format_review(original).encode()
    assert notation == text
    lowered = compile_review(parse_review(notation)).artifact
    nodes = {node.id: node for node in lowered.nodes}
    assert [
        (nodes[q.owner].kind, str(q.value), q.unit) for q in lowered.quantities
    ] == [
        ("atom", "1", "month"),
        ("exception", "1", "month"),
    ]


@pytest.mark.parametrize(
    ("text", "excerpts", "expected", "choice", "quantity_count"),
    [
        (
            "The café shall be punished with imprisonment for one year, or with fine, or with both.",
            (
                "shall be punished",
                "imprisonment for one year",
                "or with fine",
                "or with both",
            ),
            "shall be punished with imprisonment for one year, or with fine, or with both.",
            "one_or_both",
            1,
        ),
        (
            "The café shall be punished with imprisonment for one year. This ends the clause.",
            ("shall be punished with imprisonment for one year",),
            "shall be punished with imprisonment for one year.",
            "single",
            1,
        ),
        (
            "The café shall be punished with imprisonment for one year; or a different rule applies.",
            ("shall be punished with imprisonment for one year",),
            "shall be punished with imprisonment for one year;",
            None,
            1,
        ),
        (
            "The café shall be punished with imprisonment for one year, but shall also pay a fine.",
            ("shall be punished with imprisonment for one year", "pay a fine"),
            "shall be punished with imprisonment for one year … pay a fine",
            None,
            1,
        ),
        (
            "The café must retain the logs for one year before disposing of them.",
            ("retain the logs for one year", "one year before disposing of them"),
            "retain the logs for one year before disposing of them",
            None,
            1,
        ),
    ],
)
def test_statutory_excerpts_preserve_typed_effect_wording(
    text, excerpts, expected, choice, quantity_count
):
    raw = text.encode()
    source = ingest_source("selection", raw)
    anchors = []
    for excerpt in map(str.encode, excerpts):
        start = raw.index(excerpt)
        anchors.append(
            Anchor(source_id=source.id, start=start, end=start + len(excerpt))
        )
    effect = Effect(id="rule", kind="effect", anchors=tuple(anchors), mode="require")
    nodes = (effect,)
    if choice == "single":
        nodes += (
            Effect(id="next", kind="effect", anchors=effect.anchors, mode="state"),
        )
    original = validate_artifact(
        Artifact(
            schema_version=SCHEMA_VERSION,
            sources=(source,),
            status="interpreted",
            roots=tuple(node.id for node in nodes),
            nodes=nodes,
        )
    )

    notation = format_review(original)
    assert notation.splitlines()[1] == f"  {expected}"
    lowered = compile_review(parse_review(notation.encode())).artifact
    original_values = enrich(original.artifact)
    for artifact in (original_values, lowered):
        owner = artifact.roots[0]
        assert [p.choice for p in artifact.penalties if p.owner == owner] == (
            [choice] if choice else []
        )
        assert (
            len([q for q in artifact.quantities if q.owner == owner]) == quantity_count
        )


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
    assert (
        compiled.artifact.sources[0].recover_text(outer.target.anchors[0])
        == SCOPE_KEYWORD
    )

    formatted = format_review(compiled)
    assert formatted.encode() == raw.replace(b"\r\n", b"\n")
    restored = compile_review(parse_review(formatted.encode()))
    assert meaning(compiled, include_wording=False) == meaning(
        restored, include_wording=False
    )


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
        row
        for row in json.loads(report.read_bytes())["cases"]
        if row["case"] == case_id
    )
    pinned = case["input_ast"]
    payload = (report.parent.parent / pinned["path"]).read_bytes()
    assert sha256(payload).hexdigest() == pinned["sha256"]
    original = load_artifact(payload)
    notation = format_review(original).encode()
    assert (
        sum(line.strip() == SCOPE_KEYWORD.encode() for line in notation.splitlines())
        == layers
    )
    lowered = compile_review(parse_review(notation))
    assert lowered.artifact.sources[0].original_bytes() == notation
    assert meaning(original, include_wording=False) == meaning(
        lowered, include_wording=False
    )
    assert (
        load_artifact(lowered.artifact.model_dump_json().encode()).artifact
        == lowered.artifact
    )
