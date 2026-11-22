import json
import os
from hashlib import sha256
from pathlib import Path

import pytest
from yuho.ast import All, Any, Conditional, Effect, ExceptionModifier, Not, Qualified
from yuho.cli import main
from yuho.diagnostics import CompilerError
from yuho.enrich import enrich
from yuho.review_compiler import compile_review
from yuho.review_parser import parse_review
from yuho.validate import load_artifact


def _shapes(artifact):
    nodes = {node.id: node for node in artifact.nodes}

    def shape(node_id):
        node = nodes[node_id]
        if isinstance(node, Conditional):
            branches = ("if", shape(node.condition.to), shape(node.then.to))
            return (*branches, shape(node.otherwise.to)) if node.otherwise else branches
        if isinstance(node, (All, Any)):
            return (node.kind, *(shape(member.to) for member in node.members))
        if isinstance(node, Not):
            return ("not", shape(node.operand.to))
        if isinstance(node, Qualified):
            return (
                "qualified",
                shape(node.target.to),
                *(shape(modifier.to) for modifier in node.modifiers),
            )
        if isinstance(node, ExceptionModifier):
            return ("exception", shape(node.condition.to))
        return node.mode if isinstance(node, Effect) else node.kind

    return tuple(shape(root) for root in artifact.roots)


def test_review_lowering_preserves_compound_effects_and_guard_evidence():
    text = (
        "IF\r\n  The café files its notice\r\n"
        "THEN\r\n  REQUIRE\r\n    A payment of\r\n"
        "      NO MORE THAN\r\n        $20\r\n"
        "    OR\r\n      A deposit\r\n"
        "  AND\r\n    STATE\r\n      The record is complete\r\n"
    ).encode()
    artifact = compile_review(parse_review(text)).artifact
    (source,) = artifact.sources
    assert source.original_bytes() == text
    assert _shapes(artifact) == (("if", "atom", "require"), ("if", "atom", "state"))
    nodes = {node.id: node for node in artifact.nodes}
    first, second = (nodes[key] for key in artifact.roots)
    assert isinstance(first, Conditional) and isinstance(second, Conditional)
    assert first.condition.to != second.condition.to
    assert first.condition.anchors == second.condition.anchors
    assert (
        source.recover_bytes(first.condition.anchors[1])
        == "The café files its notice".encode()
    )
    effect = nodes[first.then.to]
    assert "OR\r\n      A deposit" in source.recover_text(effect.anchors[0])
    (quantity,) = enrich(artifact).quantities
    assert (quantity.comparison, str(quantity.value), quantity.unit) == (
        "le",
        "20",
        "dollar",
    )
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


def test_review_lowering_keeps_explicit_else_and_comparison_test():
    artifact = compile_review(
        parse_review(
            b"IF\n  The fee is\n    AT LEAST\n      $10\n"
            b"    AND\n      NO MORE THAN\n        $20\n"
            b"THEN\n  PERMIT\n    Filing\n"
            b"ELSE\n  PROHIBIT\n    Filing\n"
        )
    ).artifact
    assert _shapes(artifact) == (("if", "atom", "permit", "prohibit"),)
    assert [(q.comparison, str(q.value)) for q in enrich(artifact).quantities] == [
        ("ge", "10"),
        ("le", "20"),
    ]


def test_nested_qualifiers_bind_at_their_written_indentation():
    raw = (
        "IF\r\n  The café files a notice\r\n"
        "THEN\r\n  IF\r\n    The notice is complete\r\n"
        "  THEN\r\n    PERMIT\r\n      Entry\r\n"
        "    UNLESS\r\n      The entry is suspended\r\n      OR\r\n        The licence expired\r\n"
        "    ONLY IF\r\n      The officer signs\r\n      AND\r\n        The fee is paid\r\n"
        "  ELSE\r\n    REQUIRE\r\n      A correction\r\n"
        "    SUBJECT TO\r\n      Section 5\r\n"
        "  SUBJECT TO\r\n    Rule 9 of the Café Regulations\r\n"
    ).encode()
    artifact = compile_review(parse_review(raw)).artifact
    assert _shapes(artifact) == (
        (
            "if",
            "atom",
            (
                "qualified",
                (
                    "if",
                    "atom",
                    (
                        "qualified",
                        "permit",
                        ("exception", ("any", "atom", "atom")),
                        ("exception", ("not", ("all", "atom", "atom"))),
                    ),
                    ("qualified", "require", "subject_to"),
                ),
                "subject_to",
            ),
        ),
    )
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    inner_scope = nodes[nodes[root].then.to]
    inner = nodes[inner_scope.target.to]
    then_scope = nodes[inner.then.to]
    unless, only_if = (nodes[link.to] for link in then_scope.modifiers)
    assert unless.target.to == only_if.target.to == then_scope.target.to
    assert source.recover_text(unless.target.anchors[0]) == "UNLESS"
    assert source.recover_text(only_if.target.anchors[0]) == "ONLY IF"
    (criterion,) = nodes[only_if.condition.to].operand.anchors
    assert source.recover_bytes(criterion) == (
        b"The officer signs\r\n      AND\r\n        The fee is paid"
    )
    else_scope = nodes[inner.otherwise.to]
    for scope, wording in (
        (inner_scope, "Rule 9 of the Café Regulations"),
        (else_scope, "Section 5"),
    ):
        (link,) = scope.modifiers
        qualifier = nodes[link.to]
        reference = nodes[qualifier.reference.to]
        assert reference.resolution == "unresolved"
        assert reference.target is None
        assert source.recover_text(reference.anchors[0]) == wording
        assert source.recover_text(qualifier.reference.anchors[0]) == "SUBJECT TO"
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


def test_rule_qualifier_covers_each_and_consequence():
    raw = (
        b"IF\n  A notice arrives\n"
        b"THEN\n  REQUIRE\n    A receipt\n"
        b"  AND\n    PERMIT\n      Filing\n"
        b"    UNLESS\n      The office is closed\n"
        b"ONLY IF\n  The notice is timely\n"
        b"STATE\n  Records are public\n"
    )
    artifact = compile_review(parse_review(raw)).artifact
    assert _shapes(artifact) == (
        ("qualified", ("if", "atom", "require"), ("exception", ("not", "atom"))),
        (
            "qualified",
            ("if", "atom", ("qualified", "permit", ("exception", "atom"))),
            ("exception", ("not", "atom")),
        ),
        "state",
    )
    nodes = {node.id: node for node in artifact.nodes}
    first, second, _ = (nodes[key] for key in artifact.roots)
    first_limit, second_limit = (nodes[rule.modifiers[0].to] for rule in (first, second))
    assert first_limit.target.to == first.target.to
    assert second_limit.target.to == second.target.to
    assert first_limit.condition.to != second_limit.condition.to


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (
            b"UNLESS\n  The clerk objects\nSTATE\n  Recorded\n",
            "preceding statement at this indentation",
        ),
        (
            b"IF\n  Filed\nTHEN\n  ONLY IF\n    Timely\n  REQUIRE\n    Review\n",
            "preceding statement at this indentation",
        ),
        (
            b"IF\n  Filed\nTHEN\n  STATE\n    Received\n  AND\n    STATE\n      Notified\n"
            b"  UNLESS\n    The office is closed\n",
            "inside AND",
        ),
        (
            b"REQUIRE\n  Review\nSUBJECT TO\n  Section 4\n  OR\n    Section 5\n",
            "one reference in prose",
        ),
        (
            b"IF\n  A\n  OR\n    B\n  AND\n    C\nTHEN\n  STATE\n    D\n",
            "mixed AND and OR",
        ),
        (
            (
                b"IF\n  The fee is\n    NO MORE THAN\n      $20\n    AND\n      Filed\n"
                b"THEN\n  STATE\n    Accepted\n"
            ),
            "separate test outside the comparison",
        ),
        (
            b"IF\n  A\nTHEN\n  STATE\n    B\n  OR\n    PERMIT\n      C\n",
            "Use AND",
        ),
        (
            (
                b"IF\n  A\nTHEN\n  STATE\n    B\n  AND\n    REQUIRE\n      C\n"
                b"ELSE\n  PERMIT\n    D\n"
            ),
            "one statement per branch",
        ),
    ],
)
def test_review_lowering_reports_unsupported_grouping(raw, message):
    with pytest.raises(CompilerError, match=message) as rejected:
        compile_review(parse_review(raw))
    assert rejected.value.diagnostics[0].code == "REVIEW_LOWERING"


def test_compile_command_writes_existing_ast_format(tmp_path, capsys):
    review = tmp_path / "rule.yh"
    review.write_bytes(b"IF\n  Filed\nTHEN\n  STATE\n    Received\n")
    output = tmp_path / "ast.json"
    argv = ["compile", str(review), "--output", str(output)]
    assert main(argv) == 0
    assert not capsys.readouterr().err
    saved = output.read_bytes()
    assert _shapes(load_artifact(saved).artifact) == (("if", "atom", "state"),)
    assert main(argv) == 2
    assert output.read_bytes() == saved
    assert (
        json.loads(capsys.readouterr().err)["diagnostics"][0]["code"] == "OUTPUT_EXISTS"
    )


def test_lower_frozen_review_fixtures():
    path = os.environ.get("YUHO_REVIEW_FIXTURES_MANIFEST")
    if not path:
        pytest.skip("Set YUHO_REVIEW_FIXTURES_MANIFEST to compile private fixtures.")
    manifest = Path(path)
    expected = {
        "pc_s138": (
            (
                "if",
                (
                    "all",
                    "atom",
                    ("any", "atom", "atom"),
                    ("any", "atom", "atom"),
                    "atom",
                ),
                "require",
            ),
        ),
        "pc_s399": (("if", "atom", "require"), ("if", "atom", "state")),
        "pdpa_s18": (
            (
                "if",
                ("not", ("all", "atom", ("any", "atom", ("not", "atom")))),
                "prohibit",
            ),
        ),
        "eta_s29": (
            ("if", "atom", "permit"),
            ("if", "atom", "permit"),
            ("if", ("any", "atom", "atom"), "permit"),
            ("if", ("any", "atom", "atom"), "state"),
            ("if", ("any", "atom", "atom"), ("if", "atom", "state")),
        ),
    }
    fixtures = json.loads(manifest.read_bytes())["fixtures"]
    assert {record["id"] for record in fixtures} == expected.keys()
    for record in fixtures:
        text = (manifest.parent / record["fixture"]).read_bytes()
        assert sha256(text).hexdigest() == record["fixture_sha256"]
        artifact = compile_review(parse_review(text)).artifact
        assert artifact.sources[0].original_bytes() == text
        assert _shapes(artifact) == expected[record["id"]]
        assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
