import json
import os
from hashlib import sha256
from pathlib import Path
from textwrap import dedent, indent

import pytest
from yuho.ast import (
    All,
    Any,
    Atom,
    Conditional,
    Definition,
    Effect,
    ExceptionModifier,
    Not,
    Qualified,
    Reference,
    SubjectTo,
)
from yuho.cli import main
from yuho.diagnostics import CompilerError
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
    cue, body = effect.anchors
    assert source.recover_text(cue) == "REQUIRE"
    assert "OR\r\n      A deposit" in source.recover_text(body)
    (quantity,) = artifact.quantities
    assert quantity.owner == effect.id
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
    assert [(q.comparison, str(q.value)) for q in artifact.quantities] == [
        ("ge", "10"),
        ("le", "20"),
    ]


def test_review_compiles_counts_durations_and_time_windows():
    raw = (
        b"IF\n  The number of copies is\n    EXACTLY\n      three\n"
        b"  AND\n    The work takes\n      LESS THAN\n"
        b"        4 working days in any continuous period of 2 weeks\n"
        b"  AND\n    The meeting lasts\n      MORE THAN\n        5 hours per day\n"
        b"THEN\n  REQUIRE\n    A review in 2 months\n"
    )
    artifact = compile_review(parse_review(raw)).artifact
    copies, working, hours, months = artifact.quantities
    assert [(str(q.value), q.unit, q.comparison) for q in artifact.quantities] == [
        ("3", "number", "eq"),
        ("4", "day", "lt"),
        ("5", "hour", "gt"),
        ("2", "month", None),
    ]
    (source,) = artifact.sources
    assert working.unit_qualifier == "working"
    assert working.period is not None
    assert (working.period.value, working.period.unit, working.period.wording) == (
        2,
        "week",
        "continuous",
    )
    assert source.recover_text(working.period.anchor) == (
        "in any continuous period of 2 weeks"
    )
    assert hours.period is not None
    assert (hours.period.value, hours.period.unit, hours.period.wording) == (
        1,
        "day",
        "per",
    )
    nodes = {node.id: node for node in artifact.nodes}
    assert all(nodes[q.owner].kind == "atom" for q in (copies, working, hours))
    assert nodes[months.owner].kind == "effect"
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


def test_review_compiles_indented_number_literals():
    raw = (
        b"IF\n  The copy count is\n    twenty-one\nTHEN\n  REQUIRE\n    1,502\n"
        b"STATE\n  Section\n  20\n"
    )
    artifact = compile_review(parse_review(raw)).artifact
    assert [(str(q.value), q.unit, q.comparison) for q in artifact.quantities] == [
        ("21", "number", None),
        ("1502", "number", None),
    ]
    (source,) = artifact.sources
    assert [source.recover_text(q.anchor) for q in artifact.quantities] == [
        "twenty-one",
        "1,502",
    ]


def test_explicit_groups_keep_nested_tests_and_their_evidence():
    raw = (
        "IF\r\n  An application is filed\r\n"
        "THEN\r\n  IF\r\n    ALL\r\n      The café is open\r\n"
        "      ANY\r\n        A licence is current\r\n        BOTH\r\n"
        "          A renewal was filed\r\n          NOT\r\n            It was rejected\r\n"
        "      The fee is\r\n        BOTH\r\n          AT LEAST\r\n            $10\r\n"
        "          NO MORE THAN\r\n            $20\r\n"
        "  THEN\r\n    PERMIT\r\n      Entry\r\n"
        "  ELSE\r\n    PROHIBIT\r\n      Entry\r\n"
    ).encode()
    artifact = compile_review(parse_review(raw)).artifact
    assert _shapes(artifact) == (
        (
            "if",
            "atom",
            (
                "if",
                (
                    "all",
                    "atom",
                    ("any", "atom", ("all", "atom", ("not", "atom"))),
                    ("all", "atom", "atom"),
                ),
                "permit",
                "prohibit",
            ),
        ),
    )
    nodes = {node.id: node for node in artifact.nodes}
    outer = nodes[artifact.roots[0]]
    inner = nodes[outer.then.to]
    tests = nodes[inner.condition.to]
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    assert source.recover_text(tests.anchors[0]) == "ALL"
    alternative = nodes[tests.members[1].to]
    assert source.recover_text(alternative.anchors[0]) == "ANY"
    both = nodes[alternative.members[1].to]
    assert source.recover_text(both.anchors[0]) == "BOTH"
    assert source.recover_bytes(both.members[1].anchors[0]) == (
        b"NOT\r\n            It was rejected"
    )
    fee = nodes[tests.members[2].to]
    assert source.recover_text(fee.anchors[0]) == "BOTH"
    assert [q.owner for q in artifact.quantities] == [
        member.to for member in fee.members
    ]
    assert [q.comparison for q in artifact.quantities] == ["ge", "le"]
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


def _penalties(artifact):
    penalties = []
    for penalty in artifact.penalties:
        sanctions = []
        for sanction in penalty.sanctions:
            bounded = tuple(
                q
                for q in artifact.quantities
                if q.owner == penalty.owner
                and q.anchor.source_id == sanction.anchor.source_id
                and sanction.anchor.start
                <= q.anchor.start
                <= q.anchor.end
                <= sanction.anchor.end
            )
            if len(bounded) == 1:
                assert sanction.quantity_anchor == bounded[0].anchor
            else:
                assert sanction.quantity_anchor is None
            sanctions.append(
                (
                    sanction.kind,
                    sanction.life,
                    tuple((str(q.value), q.unit, q.comparison) for q in bounded),
                )
            )
        penalties.append((penalty.choice, tuple(sanctions)))
    return tuple(penalties)


def test_review_penalty_choice_and_effect_ownership():
    raw = (
        b"IF\n  The person is convicted\nTHEN\n"
        b"  REQUIRE\n    Jail for life\n    AND\n      A fine\n"
        b"        NO MORE THAN\n          $1,500.25\n"
        b"  AND\n    REQUIRE\n      A report within three days\n"
    )
    artifact = compile_review(parse_review(raw)).artifact
    assert _penalties(artifact) == (
        (
            "both_required",
            (
                ("imprisonment", True, ()),
                ("fine", False, (("1500.25", "dollar", "le"),)),
            ),
        ),
    )
    fine, report = artifact.quantities
    assert fine.owner == artifact.penalties[0].owner
    assert report.owner != fine.owner and report.unit == "day"
    (source,) = artifact.sources
    assert source.recover_text(artifact.penalties[0].sanctions[0].anchor) == (
        "Jail for life"
    )
    assert source.recover_text(fine.anchor) == "NO MORE THAN\n          $1,500.25"
    missing = artifact.model_copy(update={"penalties": ()})
    with pytest.raises(CompilerError, match="PENALTY_EVIDENCE"):
        load_artifact(missing.model_dump_json().encode())


@pytest.mark.parametrize(
    ("keyword", "choice"),
    [(b"ANY", "one_or_both"), (b"ALL", "both_required"), (b"BOTH", "both_required")],
)
def test_explicit_penalty_groups_bind_to_the_conviction_effect(keyword, choice):
    raw = (
        b"IF\n  An offence occurred\nTHEN\n  IF\n    The person was convicted\n"
        b"  THEN\n    STATE\n      The person is liable to\n        "
        + keyword
        + b"\n          A fine\n            NO MORE THAN\n              $200\n"
        b"          Imprisonment for two months\n"
        b"  ELSE\n    STATE\n      The charge is dismissed\n"
    )
    artifact = compile_review(parse_review(raw)).artifact
    assert _penalties(artifact) == (
        (
            choice,
            (
                ("fine", False, (("200", "dollar", "le"),)),
                ("imprisonment", False, (("2", "month", None),)),
            ),
        ),
    )
    nodes = {node.id: node for node in artifact.nodes}
    conviction = nodes[nodes[artifact.roots[0]].then.to]
    (penalty,) = artifact.penalties
    assert penalty.owner == conviction.then.to
    assert (
        artifact.sources[0].recover_bytes(nodes[penalty.owner].anchors[-1]) == keyword
    )
    with pytest.raises(CompilerError, match="PENALTY_EVIDENCE"):
        load_artifact(
            artifact.model_copy(update={"penalties": ()}).model_dump_json().encode()
        )


def test_legacy_bare_both_penalty_still_validates():
    raw = b"REQUIRE\n  A fine\n  OR\n    Imprisonment\n  OR\n    BOTH\n"
    artifact = compile_review(parse_review(raw, explicit_groups=False)).artifact
    (penalty,) = artifact.penalties
    assert penalty.choice == "one_or_both"
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


@pytest.mark.parametrize(
    "raw",
    [
        b"REQUIRE\n  A fine\n  OR\n    Imprisonment\n",
        b"STATE\n  The person shall be punished with a fine.\n  OR\n    Imprisonment\n",
        b"REQUIRE\n  A fine\n    NO MORE THAN\n      10 days\n",
        b"REQUIRE\n  Keep the fine print\n",
        b"PROHIBIT\n  Imprisonment for two months\n",
    ],
)
def test_review_penalties_require_a_complete_supported_sanction(raw):
    assert compile_review(parse_review(raw)).artifact.penalties == ()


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


def test_exception_wording_is_evidence_for_the_exception():
    raw = (
        "REQUIRE\r\n  Filing\r\nUNLESS\r\n"
        "  The café is closed\r\n  OR\r\n    The deadline is extended\r\n"
        "  Exception wording\r\n    Except during a closure\r\n"
        "    OR\r\n      where an extension has been granted\r\n"
    ).encode()
    artifact = compile_review(parse_review(raw)).artifact
    assert _shapes(artifact) == (
        ("qualified", "require", ("exception", ("any", "atom", "atom"))),
    )
    nodes = {node.id: node for node in artifact.nodes}
    scope = nodes[artifact.roots[0]]
    exception = nodes[scope.modifiers[0].to]
    assert isinstance(exception, ExceptionModifier)
    assert exception.target.to == scope.target.to
    (source,) = artifact.sources
    assert source.original_bytes() == raw
    assert [source.recover_text(a) for a in exception.anchors] == [
        "UNLESS",
        "Except during a closure\r\n    OR\r\n      where an extension has been granted",
    ]
    assert exception.target.anchors == exception.anchors
    assert source.recover_text(exception.condition.anchors[0]) == (
        "The café is closed\r\n  OR\r\n    The deadline is extended"
    )
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


def test_exception_wording_keeps_the_tests_source_reference():
    raw = (
        b"REQUIRE\n  Filing\nUNLESS\n  Section 4 applies\n"
        b"    Source reference\n      Section 4\n      Outside this selection\n"
        b"  Exception wording\n    Except in the cases specified in section 4\n"
    )
    artifact = compile_review(parse_review(raw)).artifact
    nodes = {node.id: node for node in artifact.nodes}
    (scope,) = (nodes[key] for key in artifact.roots)
    (modifier,) = scope.modifiers
    exception = nodes[modifier.to]
    condition = nodes[exception.condition.to]
    assert isinstance(condition, Atom)
    (citation,) = condition.references
    reference = nodes[citation.to]
    assert isinstance(reference, Reference)
    assert reference.resolution == "outside_selection"
    assert artifact.sources[0].recover_text(condition.anchors[0]) == "Section 4 applies"


@pytest.mark.parametrize(
    ("keyword", "bound"),
    [
        ("MORE THAN", "gt"),
        ("NO MORE THAN", "le"),
        ("LESS THAN", "lt"),
        ("AT LEAST", "ge"),
        ("EXACTLY", "eq"),
    ],
)
def test_standalone_comparison_keeps_bound_and_test_scope(keyword, bound):
    raw = (
        "IF\r\n  The café opens\r\nTHEN\r\n"
        "  IF\r\n    The person works\r\n    AND\r\n"
        f"      {keyword}\r\n        8 hours in one day\r\n"
        "  THEN\r\n    REQUIRE\r\n      Extra pay\r\n"
    ).encode()
    artifact = compile_review(parse_review(raw)).artifact
    assert _shapes(artifact) == (
        ("if", "atom", ("if", ("all", "atom", "atom"), "require")),
    )
    nodes = {node.id: node for node in artifact.nodes}
    inner = nodes[nodes[artifact.roots[0]].then.to]
    group = nodes[inner.condition.to]
    comparison = nodes[group.members[1].to]
    (quantity,) = artifact.quantities
    assert quantity.owner == comparison.id
    assert (quantity.comparison, quantity.value, quantity.unit) == (bound, 8, "hour")
    assert quantity.period is not None
    assert (quantity.period.value, quantity.period.unit) == (1, "day")
    assert artifact.sources[0].recover_text(quantity.anchor) == (
        f"{keyword}\r\n        8 hours in one day"
    )
    assert comparison.anchors == (quantity.anchor,)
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
    first_limit, second_limit = (
        nodes[rule.modifiers[0].to] for rule in (first, second)
    )
    assert first_limit.target.to == first.target.to
    assert second_limit.target.to == second.target.to
    assert first_limit.condition.to != second_limit.condition.to


@pytest.mark.parametrize("mode", ["MEANS", "INCLUDES", "EXCLUDES"])
def test_definitions_preserve_the_term_meaning_and_citation(mode):
    raw = (
        f"“Café licence”\r\n{mode}\r\n  A temporary permit\r\n"
        "  Source reference\r\n    Section 6 of the Permit Act\r\n"
        "    Outside this selection\r\n"
    ).encode()
    artifact = compile_review(parse_review(raw)).artifact
    assert artifact.sources[0].original_bytes() == raw
    source = artifact.sources[0]
    nodes = {node.id: node for node in artifact.nodes}
    (root,) = artifact.roots
    definition = nodes[root]
    assert isinstance(definition, Definition)
    assert definition.mode == mode.lower()
    assert source.recover_text(definition.anchors[0]) == mode
    assert source.recover_text(definition.term[0]) == "“Café licence”"
    assert source.recover_text(definition.meaning[0]) == "A temporary permit"
    (mention,) = definition.references
    citation = nodes[mention.to]
    assert isinstance(citation, Reference)
    assert citation.resolution == "outside_selection" and citation.target is None
    assert source.recover_text(citation.anchors[0]) == "Section 6 of the Permit Act"
    assert source.recover_text(mention.anchors[-1]) == "Outside this selection"
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


def test_reference_targets_preserve_qualifier_scope_and_allow_forward_and_back_links():
    raw = (
        b"Reference target 1\n  REQUIRE\n    Filing\n"
        b"    Source reference\n      Subsection (2)\n      See Reference target 2\n"
        b"  SUBJECT TO\n    Section 5 of the Permit Act\n    Outside this selection\n"
        b"\nReference target 2\n  Temporary permit\n  INCLUDES\n    A renewed permit\n"
        b"    Source reference\n      Subsection (1)\n      See Reference target 1\n"
        b"\nSTATE\n  Permits can be transferred\n  Source reference\n    Section 9\n"
    )
    artifact = compile_review(parse_review(raw)).artifact
    source = artifact.sources[0]
    nodes = {node.id: node for node in artifact.nodes}
    qualified, definition, statement = (nodes[key] for key in artifact.roots)
    assert isinstance(qualified, Qualified)
    assert isinstance(definition, Definition)
    effect = nodes[qualified.target.to]
    qualifier = nodes[qualified.modifiers[0].to]
    assert isinstance(qualifier, SubjectTo)
    outside = nodes[qualifier.reference.to]
    assert outside.resolution == "outside_selection" and outside.target is None
    forward, back = (nodes[owner.references[0].to] for owner in (effect, definition))
    assert forward.resolution == back.resolution == "local"
    assert forward.target.to == definition.id
    assert back.target.to == qualified.id
    assert [source.recover_text(anchor) for anchor in forward.target.anchors] == [
        "See Reference target 2",
        "Reference target 2",
    ]
    assert [source.recover_text(anchor) for anchor in back.target.anchors] == [
        "Reference target 1",
        "See Reference target 1",
    ]
    unresolved = nodes[statement.references[0].to]
    assert unresolved.resolution == "unresolved" and unresolved.target is None
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


def test_labelled_test_remains_linkable_when_its_guard_is_lowered_twice():
    raw = (
        b"IF\n  Reference target 1\n    The notice is complete\n"
        b"      Source reference\n        Section 2\n        Outside this selection\n"
        b"THEN\n  PERMIT\n    Filing\n"
        b"    Source reference\n      The notice test\n      See Reference target 1\n"
        b"  AND\n    STATE\n      Accepted\n"
    )
    artifact = compile_review(parse_review(raw)).artifact
    nodes = {node.id: node for node in artifact.nodes}
    first, second = (nodes[key] for key in artifact.roots)
    assert first.condition.to != second.condition.to
    permit = nodes[first.then.to]
    mention = nodes[permit.references[0].to]
    assert mention.resolution == "local" and mention.target.to == first.condition.to
    for rule in (first, second):
        test = nodes[rule.condition.to]
        reference = nodes[test.references[0].to]
        assert reference.resolution == "outside_selection"


def test_subject_to_can_resolve_to_a_local_definition():
    raw = (
        b"IF\n  The notice is filed\nTHEN\n  PERMIT\n    Entry\n"
        b"SUBJECT TO\n  Subsection (2)\n  See Reference target 1\n"
        b"\nReference target 1\n  Permit\n  EXCLUDES\n    A temporary pass\n"
    )
    artifact = compile_review(parse_review(raw)).artifact
    nodes = {node.id: node for node in artifact.nodes}
    scope, definition = (nodes[key] for key in artifact.roots)
    assert isinstance(scope, Qualified) and isinstance(definition, Definition)
    assert isinstance(nodes[scope.target.to], Conditional)
    qualifier = nodes[scope.modifiers[0].to]
    citation = nodes[qualifier.reference.to]
    assert citation.resolution == "local" and citation.target.to == definition.id


def test_reference_annotation_does_not_change_a_grouped_penalty():
    raw = (
        b"REQUIRE\n  ANY\n    A fine of $200\n    Imprisonment for two months\n"
        b"  Source reference\n    Section 4\n    Outside this selection\n"
    )
    artifact = compile_review(parse_review(raw)).artifact
    (penalty,) = artifact.penalties
    (root,) = artifact.roots
    assert penalty.owner == root and penalty.choice == "one_or_both"
    assert [sanction.kind for sanction in penalty.sanctions] == ["fine", "imprisonment"]
    assert artifact.sources[0].recover_text(penalty.anchor).endswith("two months")
    assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (
            b"REQUIRE\n  Filing\nUNLESS\n  Exception wording\n    Except where shut\n",
            "Write the UNLESS test before Exception wording",
        ),
        (
            b"REQUIRE\n  Filing\nUNLESS\n  The office is closed\n  Exception wording\n",
            "Indent the quoted exception wording",
        ),
        (
            b"REQUIRE\n  Filing\nONLY IF\n  Open\n  Exception wording\n    Except where shut\n",
            "Place Exception wording after the UNLESS test",
        ),
        (
            b"IF\n  MORE THAN\n    8 hours\n  Filed\nTHEN\n  REQUIRE\n    Filing\n",
            "Use a connective after the comparison test",
        ),
        (
            b"MEANS\n  A temporary permit\n",
            "definition's term on the preceding line",
        ),
        (
            b"REQUIRE\n  Filing\n  Source reference\n    Section 4\n"
            b"    See Reference target 2\n",
            "No local declaration for Reference target 2",
        ),
        (
            b"Reference target 1\n  STATE\n    Filed\n"
            b"Reference target 1\n  STATE\n    Recorded\n",
            "Duplicate Reference target 1",
        ),
        (
            b"Reference target 1\n  IF\n    Filed\n  THEN\n    STATE\n      Recorded\n"
            b"    AND\n      STATE\n        Accepted\n",
            "Label an individual statement",
        ),
        (
            b"REQUIRE\n  Filing\n  Source reference\n    Section 4\n"
            b"    Outside this selection\n    See Reference target 1\n",
            "Put one scope marker after the citation",
        ),
        (
            b"REQUIRE\n  Filing\nSUBJECT TO\n  Section 4\n    Outside this selection\n",
            "at the same indentation",
        ),
        (
            b"IF\n  ANY\n    Filed\nTHEN\n  STATE\n    Recorded\n",
            "ANY needs at least two tests",
        ),
        (
            b"IF\n  ALL\n    Filed\nTHEN\n  STATE\n    Recorded\n",
            "ALL needs at least two tests",
        ),
        (
            b"IF\n  BOTH\n    Filed\n    Signed\n    Paid\nTHEN\n  STATE\n    Recorded\n",
            "BOTH needs exactly two tests",
        ),
        (
            b"IF\n  ANY\n    Filed\n    Timely\n  Reviewed\nTHEN\n  STATE\n    Recorded\n",
            "Use a connective after the test group",
        ),
        (
            b"REQUIRE\n  BOTH\n    A fine\n    A fine of $200\n",
            "one fine and one imprisonment",
        ),
        (
            b"REQUIRE\n  ANY\n    A fine\n",
            "one fine and one imprisonment",
        ),
        (
            b"REQUIRE\n  BOTH\n    A report\n    The person shall be punished with jail.\n",
            "one fine and one imprisonment",
        ),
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


def test_compile_command_writes_structured_ast(tmp_path, capsys):
    review = tmp_path / "rule.yh"
    review.write_bytes(b"IF\n  Convicted\nTHEN\n  REQUIRE\n    A fine of $200\n")
    output = tmp_path / "ast.json"
    argv = ["compile", str(review), "--output", str(output)]
    assert main(argv) == 0
    assert not capsys.readouterr().err
    saved = output.read_bytes()
    artifact = load_artifact(saved).artifact
    assert artifact.schema_version == "yuho.semantic-ast/v3"
    assert _shapes(artifact) == (("if", "atom", "require"),)
    assert _penalties(artifact) == (
        ("single", (("fine", False, (("200", "dollar", None),)),)),
    )
    assert main(argv) == 2
    assert output.read_bytes() == saved
    assert (
        json.loads(capsys.readouterr().err)["diagnostics"][0]["code"] == "OUTPUT_EXISTS"
    )


def _penalty_group_variant(text, artifact):
    (penalty,) = artifact.penalties
    first, second = penalty.sanctions
    start = text.rfind(b"\n", 0, first.anchor.start) + 1
    margin = text[start : first.anchor.start].decode("ascii")
    members = []
    for sanction in (first, second):
        left = text.rfind(b"\n", 0, sanction.anchor.start) + 1
        members.append(
            indent(dedent(text[left : sanction.anchor.end].decode()), margin + "  ")
        )
    group = (margin + "ANY\n" + "\n".join(members)).encode()
    return text[:start] + group + text[penalty.anchor.end :]


def _nested_group_variant(text):
    (rule,) = parse_review(text).roots
    (negation,) = rule.condition.children
    (joint,) = negation.children
    *left, conjunction = joint.children
    (alternatives,) = conjunction.children
    first, disjunction = alternatives.children
    (negated_alternative,) = disjunction.children
    (test,) = negated_alternative.children
    start = text.rfind(b"\n", 0, joint.anchor.start) + 1
    margin = text[start : joint.anchor.start].decode("ascii")
    lines = (
        "BOTH",
        "  " + " ".join(part.text for part in left),
        "  ANY",
        "    " + first.text,
        "    " + negated_alternative.text,
        "      " + test.text,
    )
    group = "".join(margin + line + "\n" for line in lines).encode()
    return text[:start] + group + text[rule.then.anchor.start :]


def _outside_reference_variant(text):
    (rule,) = parse_review(text).roots
    (negation,) = rule.condition.children
    (joint,) = negation.children
    _, alternatives = joint.children
    _, negated = alternatives.children
    (test,) = negated.children
    citation, _ = test.text.rsplit(maxsplit=1)
    start = text.rfind(b"\n", 0, test.anchor.start) + 1
    margin = text[start : test.anchor.start].decode("ascii")
    annotation = (
        f"\n{margin}  Source reference\n"
        f"{margin}    {citation}\n{margin}    Outside this selection"
    ).encode()
    end = test.anchor.end
    return text[:end] + annotation + text[end:]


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
    expected_penalties = {
        "pc_s138": (
            (
                "one_or_both",
                (("imprisonment", False, (("6", "month", "le"),)), ("fine", False, ())),
            ),
        ),
        "pc_s399": (
            (
                "single",
                (("imprisonment", False, (("3", "year", "ge"), ("10", "year", "le"))),),
            ),
        ),
        "pdpa_s18": (),
        "eta_s29": (
            (
                "one_or_both",
                (
                    ("fine", False, (("20000", "dollar", "le"),)),
                    ("imprisonment", False, (("12", "month", "le"),)),
                ),
            ),
        ),
    }
    for record in fixtures:
        case = record["id"]
        text = (manifest.parent / record["fixture"]).read_bytes()
        assert sha256(text).hexdigest() == record["fixture_sha256"]
        artifact = compile_review(parse_review(text)).artifact
        assert artifact.sources[0].original_bytes() == text
        assert _shapes(artifact) == expected[case]
        assert _penalties(artifact) == expected_penalties[case]
        if case == "eta_s29":
            nodes = {node.id: node for node in artifact.nodes}
            conviction = nodes[nodes[artifact.roots[-1]].then.to]
            assert isinstance(conviction, Conditional)
            assert artifact.penalties[0].owner == conviction.then.to
        if case == "pdpa_s18":
            assert artifact.quantities == ()
        assert load_artifact(artifact.model_dump_json().encode()).artifact == artifact
        if case == "pdpa_s18":
            variant = _nested_group_variant(text)
        elif case in {"pc_s138", "eta_s29"}:
            variant = _penalty_group_variant(text, artifact)
        else:
            continue
        explicit = compile_review(parse_review(variant)).artifact
        assert _shapes(explicit) == expected[case]
        assert _penalties(explicit) == expected_penalties[case]
        assert [
            (q.owner, q.value, q.comparison, q.unit) for q in explicit.quantities
        ] == [(q.owner, q.value, q.comparison, q.unit) for q in artifact.quantities]
        assert load_artifact(explicit.model_dump_json().encode()).artifact == explicit
        if case == "pdpa_s18":
            cited = compile_review(
                parse_review(_outside_reference_variant(variant))
            ).artifact
            assert _shapes(cited) == expected[case]
            (reference,) = (node for node in cited.nodes if isinstance(node, Reference))
            assert reference.resolution == "outside_selection"
            (owner,) = (
                node
                for node in cited.nodes
                if isinstance(node, Atom)
                and any(link.to == reference.id for link in node.references)
            )
            assert any(
                isinstance(node, Not) and node.operand.to == owner.id
                for node in cited.nodes
            )
