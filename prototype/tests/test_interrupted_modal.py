import pytest
from yuho.analysis import analyze
from yuho.ast import Atom, Conditional, Effect


@pytest.mark.parametrize(
    ("modal", "condition", "mode", "gap"),
    [
        ("may", "if he or she thinks fit", "permit", " "),
        ("must", "when the Board consents", "require", "\r\n  "),
        ("shall", "where the seal is broken", "require", "\u00a0"),
    ],
)
def test_interrupted_modal_preserves_actor_condition_and_action(
    modal, condition, mode, gap
):
    actor = "The café keeper"
    action = "appoint a deputy"
    sentence = f"{actor} {modal},{gap}{condition},{gap}{action}."
    raw = f"9.—(3)\u00a0{sentence}".encode()
    result = analyze(raw)
    ast = result.validated.artifact
    (source,) = ast.sources
    by_id = {node.id: node for node in ast.nodes}
    assert ast.status == "interpreted"
    assert source.original_bytes() == raw
    (rule,) = (by_id[key] for key in ast.roots)
    assert isinstance(rule, Conditional)
    test, effect = by_id[rule.condition.to], by_id[rule.then.to]
    assert isinstance(test, Atom) and isinstance(effect, Effect)
    assert effect.mode == mode
    assert [source.recover_text(a) for a in rule.anchors] == [sentence]
    assert [source.recover_text(a) for a in test.anchors] == [condition]
    assert [source.recover_text(a) for a in effect.anchors] == [actor, modal, action]
    edges = {edge["kind"]: edge for edge in result.source_map["edges"]}
    for kind, words in (("when", [condition]), ("then", [modal, action])):
        assert [
            raw[a["start"] : a["end"]].decode() for a in edges[kind]["anchors"]
        ] == words


@pytest.mark.parametrize("gap", [" ", "\r\n  "])
def test_interrupted_modal_disambiguates_repeated_words_and_citations(gap):
    cite = "subsection\u00a0(2)"
    raw = (
        f"(3) The mayor may,{gap}if the Board certifies the record under {cite},"
        f"{gap}appoint a deputy under {cite}."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    condition, effect = nodes[rule.condition.to], nodes[rule.then.to]
    assert rule.then.anchors[0].start == raw.index(b"may,")
    for owner, start in (
        (condition, raw.index(cite.encode())),
        (effect, raw.rindex(cite.encode())),
    ):
        (link,) = owner.references
        ref = nodes[link.to]
        assert link.anchors == ref.anchors
        assert ref.resolution == "outside_selection"
        assert (ref.anchors[0].start, ref.anchors[0].end) == (
            start,
            start + len(cite.encode()),
        )


@pytest.mark.parametrize(
    "text",
    [
        "The registrar may, if any, appoint a deputy.",
        "The registrar may, if the seal is in, appoint a deputy.",
        "The registrar may, if the seal is broken, under the regulations.",
        "The registrar may, if the seal is broken, appoint the.",
        "The registrar may, if the seal is broken, appoint a deputy",
        "The registrar may if the seal is broken, appoint a deputy.",
        "The registrar may, if the seal is broken, appoint a deputy unless the Board objects.",
        "The registrar may, if the seal is broken, appoint a deputy and the clerk files a copy.",
        "The registrar may, if the seal is broken, appoint a deputy. The clerk must keep a copy.",
        "The registrar may, if the seal is broken or the copy is missing and the Board objects, appoint a deputy.",
        "The registrar must not, if the seal is broken, appoint a deputy.",
        "No registrar may, if the seal is broken, appoint a deputy.",
        "An offender shall, if the court is satisfied, be liable to a fine.",
        "The accused may, if the court is satisfied, be held in custody.",
        "A document shall, if the prosecutor consents, be deemed to be admissible.",
        "The court may, if the accused is present / the seal is broken, issue a summons.",
        "The court may, if the prosecutor consents, issue a summons under.",
        "The court may, if the witness is present (the prosecutor objects), issue a summons.",
        "The court may, if the forms the officer has completed, adjourn the hearing.",
        "The court may, if the current regulations the procedure, adjourn the hearing.",
    ],
)
def test_interrupted_modal_withholds_incomplete_or_unsupported_scope(text):
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status in {"ambiguous", "unsupported"}
    assert artifact.sources[0].original_bytes() == text.encode()


def test_short_trailing_condition_governs_the_single_stated_action():
    raw = b"The registrar may appoint a deputy if the seal is broken."
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    by_id = {node.id: node for node in artifact.nodes}
    rule = by_id[artifact.roots[0]]
    assert isinstance(rule, Conditional)
    source = artifact.sources[0]
    assert [source.recover_text(a) for a in rule.condition.anchors] == [
        "if the seal is broken"
    ]
    assert [source.recover_text(a) for a in rule.then.anchors] == [
        "may",
        "appoint a deputy",
    ]


def test_trailing_question_remains_part_of_the_action():
    artifact = analyze(
        b"The registrar must determine if the seal is broken."
    ).validated.artifact
    assert artifact.status == "interpreted"
    assert isinstance(artifact.nodes[0], Effect)


@pytest.mark.parametrize("phrase", ["in its discretion", "at the court’s discretion"])
def test_express_discretion_stays_with_the_permission(phrase):
    text = f"The court may, {phrase}, permit the prosecutor to put questions to him or her."
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    (effect,) = artifact.nodes
    assert isinstance(effect, Effect) and effect.mode == "permit"
    assert artifact.sources[0].recover_text(effect.anchors[0]) == text


def test_permission_subject_to_another_actors_discretion_is_withheld():
    raw = b"The officer may, in the court's discretion, keep the exhibits."
    assert analyze(raw).validated.artifact.status in {"unsupported", "ambiguous"}


def test_leading_condition_governs_a_power_that_remains_discretionary():
    raw = b"If the exhibit is lost,\r\nthe court may, in its discretion, issue a direction."
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (rule,) = (nodes[key] for key in artifact.roots)
    assert isinstance(rule, Conditional)
    assert source.recover_text(rule.condition.anchors[0]) == "If the exhibit is lost"
    effect = nodes[rule.then.to]
    assert isinstance(effect, Effect) and effect.mode == "permit"
    assert "in its discretion" in source.recover_text(effect.anchors[0])


@pytest.mark.parametrize("gap", [" ", "\r\n  "])
def test_common_hearing_context_does_not_merge_branch_modals(gap):
    raw = (
        f"(4) In hearing an application under subsection (3), the court —{gap}"
        f"(a) may call for a statement; and{gap}(b) must file the record under subsection (2)."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    first, second = (nodes[key] for key in artifact.roots)
    assert isinstance(first, Conditional) and isinstance(second, Conditional)
    for rule, mode in ((first, "permit"), (second, "require")):
        assert (
            source.recover_text(rule.condition.anchors[0])
            == "In hearing an application under subsection (3)"
        )
        guard = nodes[rule.condition.to]
        assert source.recover_text(guard.references[0].anchors[0]) == "subsection (3)"
        assert nodes[rule.then.to].mode == mode
    assert not nodes[first.then.to].references
    assert (
        source.recover_text(nodes[second.then.to].references[0].anchors[0])
        == "subsection (2)"
    )


def test_alternative_branches_with_different_modals_are_withheld():
    raw = "The court — (a) may call for a statement; or (b) must file a copy.".encode()
    assert analyze(raw).validated.artifact.status in {"ambiguous", "unsupported"}


@pytest.mark.parametrize(
    "criterion", ["the warrant expires", "the deputy delivers the notice"]
)
def test_complete_finite_verbal_test_with_or_without_an_object(criterion):
    raw = f"If {criterion}, the clerk — (a) may retain the exhibit; and (b) must notify the prosecutor.".encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    assert {node.mode for node in artifact.nodes if isinstance(node, Effect)} == {
        "permit",
        "require",
    }


@pytest.mark.parametrize(("join", "kind"), [("and", "all"), ("or", "any")])
def test_complete_interrupted_tests_explicitly_keep_their_connective(join, kind):
    clause = f"if he or she carries out the inspection {join} the notice is withdrawn"
    raw = f"The Director-General must, {clause}, return the file.".encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {n.id: n for n in artifact.nodes}
    (rule,) = (nodes[key] for key in artifact.roots)
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert guard.kind == kind
    assert source.recover_text(rule.condition.anchors[0]) == clause
    assert [source.recover_text(m.anchors[0]) for m in guard.members] == [
        "he or she carries out the inspection",
        "the notice is withdrawn",
    ]
    assert len([n for n in artifact.nodes if isinstance(n, Effect)]) == 1


@pytest.mark.parametrize("gaps", [("\r\n  ", "\r\n"), (" ", " ")])
def test_two_alternative_findings_lead_to_one_time_limited_permission(gaps):
    item, finish = gaps
    raw = (
        f"If the court finds —{item}(a) that the record is missing; or{item}"
        f"(b) that the seal is broken,{finish}"
        "the clerk may, within 7 days after the notice is served, file a replacement."
    ).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert guard.kind == "all"
    choices, deadline = (nodes[link.to] for link in guard.members)
    assert choices.kind == "any"
    (source,) = artifact.sources
    assert [source.recover_text(link.anchors[-1]) for link in choices.members] == [
        "that the record is missing",
        "that the seal is broken",
    ]
    assert (
        source.recover_text(deadline.anchors[0])
        == "within 7 days after the notice is served"
    )
    assert [node.mode for node in artifact.nodes if isinstance(node, Effect)] == [
        "permit"
    ]
    assert [source.recover_text(a) for a in rule.then.anchors] == [
        "may",
        "file a replacement",
    ]


def test_discretion_between_actor_and_modal_stays_inside_the_effect():
    text = "If the examiner notes a discrepancy, the judge, in her discretion, may order a hearing."
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    (rule,) = (nodes[key] for key in artifact.roots)
    assert isinstance(rule, Conditional)
    effect = nodes[rule.then.to]
    assert isinstance(effect, Effect) and effect.mode == "permit"
    assert (
        source.recover_text(rule.condition.anchors[0])
        == "If the examiner notes a discrepancy"
    )
    assert (
        source.recover_text(effect.anchors[0])
        == "the judge, in her discretion, may order a hearing."
    )


def test_common_context_can_leave_both_actors_in_their_own_paragraphs():
    raw = (
        "During a preliminary inquiry —\r\n"
        "(a) the examiner may inspect the exhibits; and\r\n"
        "(b) the registrar must record the objections."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    for root, actor, mode in zip(
        artifact.roots,
        ("the examiner", "the registrar"),
        ("permit", "require"),
        strict=True,
    ):
        rule = nodes[root]
        assert isinstance(rule, Conditional)
        assert (
            source.recover_text(rule.condition.anchors[0])
            == "During a preliminary inquiry"
        )
        effect = nodes[rule.then.to]
        assert isinstance(effect, Effect) and effect.mode == mode
        assert source.recover_text(effect.anchors[0]) == actor


def test_finite_decision_is_not_swallowed_as_the_common_hearing_context():
    raw = (
        "During the hearing the magistrate suspends proceedings — "
        "(a) the accused may inspect the exhibits; and (b) the registrar must record the examination."
    ).encode()
    assert analyze(raw).validated.artifact.status in {"unsupported", "ambiguous"}


@pytest.mark.parametrize("gap", [" ", "\r\n  "])
def test_cited_hearing_context_stays_with_its_two_local_actors(gap):
    text = (
        f"(4) During the hearing under subsection (2) —{gap}"
        f"(a) the accused may inspect the exhibits; and{gap}"
        "(b) the registrar must record the examination under subsection (3)."
    )
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    (source,) = artifact.sources
    nodes = {node.id: node for node in artifact.nodes}
    first, second = (nodes[root] for root in artifact.roots)
    for rule in (first, second):
        guard = nodes[rule.condition.to]
        assert source.recover_text(guard.references[0].anchors[0]) == "subsection (2)"
    assert not nodes[first.then.to].references
    assert (
        source.recover_text(nodes[second.then.to].references[0].anchors[0])
        == "subsection (3)"
    )
