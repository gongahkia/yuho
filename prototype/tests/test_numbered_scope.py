import pytest
from yuho.analysis import analyze
from yuho.ast import (
    Effect,
    ExceptionModifier,
    Issue,
    Not,
    Qualified,
    Reference,
    SubjectTo,
)
from yuho.diagnostics import CompilerError
from yuho.extract import prepare_selection, ground_proposal
from yuho.graph import project_for_rendering
from yuho.rule_draft import Draft
from yuho.rules import RulesExtractor
from yuho.source import ingest_source


@pytest.mark.parametrize("separator", ["\r\n", " "])
def test_numbered_qualifications_keep_their_distinct_owners_and_exact_quotes(separator):
    text = "32.—" + separator.join(
        (
            "(1) The registrar must log the café exhibit.",
            "(2) Subject to subsection (1), the clerk must store the exhibit.",
            "(3) Subject to subsection (1), the officer may inspect the exhibit.",
            "(4) Subject to subsection (7), the keeper must seal the pouch.",
        )
    )
    data = text.encode()
    artifact = analyze(data).validated.artifact
    assert artifact.status == "interpreted"
    source = artifact.sources[0]
    assert source.original_bytes() == data
    nodes = {node.id: node for node in artifact.nodes}
    statements = [nodes[key] for key in artifact.roots]
    assert isinstance(statements[0], Effect)
    positions = []
    for index, statement in enumerate(statements[1:], 2):
        assert isinstance(statement, Qualified)
        modifier = nodes[statement.modifiers[0].to]
        assert isinstance(modifier, SubjectTo)
        reference = nodes[modifier.reference.to]
        assert isinstance(reference, Reference)
        (anchor,) = reference.anchors
        expected = "subsection (7)" if index == 4 else "subsection (1)"
        assert source.recover_text(anchor) == expected
        marker = data.index(f"({index}) Subject".encode())
        assert anchor.start == data.index(expected.encode(), marker)
        if index == 4:
            assert reference.resolution == "outside_selection"
            assert reference.target is None
        else:
            assert reference.resolution == "local"
            assert (
                reference.target is not None and reference.target.to == statements[0].id
            )
        positions.append(anchor.start)
    assert len(set(positions)) == 3


def test_unsupported_subsection_keeps_warning_and_reference_on_affected_clause():
    parts = [
        "(1) The clerk must seal the exhibit.",
        "(2) Subject to subsection (5), the registrar must check the inventory and the inspector may open the pouch.",
        "(3) Subject to subsection (2), the trustee must take the exhibit.",
        "(4) The keeper must prepare a docket under subsection (2).",
    ]
    raw = ("9.—" + "\n".join(parts)).encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "partial"
    source = artifact.sources[0]
    nodes = {node.id: node for node in artifact.nodes}
    first, opaque, governed, dependent = (nodes[key] for key in artifact.roots)
    assert isinstance(first, Effect)
    assert (
        isinstance(opaque, Issue) and source.recover_text(opaque.anchors[0]) == parts[1]
    )
    assert (
        isinstance(dependent, Issue)
        and source.recover_text(dependent.anchors[0]) == parts[3]
    )
    assert isinstance(governed, Qualified)
    modifier = nodes[governed.modifiers[0].to]
    assert isinstance(modifier, SubjectTo)
    dependency = nodes[modifier.reference.to]
    assert isinstance(dependency, Reference) and dependency.resolution == "unresolved"
    graph = project_for_rendering(result.validated)
    issue_cites = [edge for edge in graph.edges if edge.kind == "withheld_quote"]
    assert {
        (edge.source, source.recover_text(edge.anchors[0])) for edge in issue_cites
    } == {
        (f"n_{opaque.id}", "Subject to subsection (5)"),
        (f"n_{dependent.id}", "subsection (2)"),
    }


def test_backward_override_withholds_only_its_affected_duties():
    parts = [
        "(1) The clerk must seal the exhibit.",
        "(2) The officer must notify the applicant.",
        "(3) Subsections (1) and (2) apply only if a form is tendered or the court directs and the time has expired.",
        "(4) The custodian must keep the café ledger.",
    ]
    text = "31.—" + "\n".join(parts)
    graph = project_for_rendering(analyze(text.encode()).validated)
    assert graph.status == "partial"
    assert [n.label for n in graph.nodes if n.kind == "effect"] == [
        "REQUIRE: The custodian must keep the café ledger",
    ]
    assert len([n for n in graph.nodes if n.kind == "issue"]) == 3
    assert {n.label for n in graph.nodes if n.kind == "withheld_quote"} == {
        "Subsections (1)",
        "(2)",
    }

    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    roots = [
        draft.node("effect", "The clerk must seal the exhibit", value="require"),
        draft.node("issue", parts[1], value="unsupported", reason="Withheld duty."),
        draft.node("issue", parts[2], value="ambiguous", reason="Unknown override."),
        draft.node(
            "effect", "The custodian must keep the café ledger", value="require"
        ),
    ]
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*override"):
        ground_proposal(selection, draft.proposal(selection, *roots))


def test_opaque_citation_cannot_leave_its_possibly_restricted_target_unqualified():
    original = "The clerk must seal the register"
    unclear = "(2) The clerk is exempt from subsection (1) on Sundays."
    local = "Subject to subsection (1), the auditor must file the notice"
    independent = "The usher must keep the café ledger"
    data = f"9.—(1) {original}.\n{unclear}\n(3) {local}.\n(4) {independent}.".encode()
    result = analyze(data)
    artifact = result.validated.artifact
    assert artifact.status == "partial"
    source = artifact.sources[0]
    nodes = {node.id: node for node in artifact.nodes}
    target, opaque, qualified, clear = (nodes[key] for key in artifact.roots)
    assert isinstance(target, Issue) and "subsection (2)" in target.reason
    assert (
        isinstance(opaque, Issue) and source.recover_text(opaque.anchors[0]) == unclear
    )
    assert isinstance(qualified, Qualified)
    modifier = nodes[qualified.modifiers[0].to]
    assert isinstance(modifier, SubjectTo)
    reference = nodes[modifier.reference.to]
    assert isinstance(reference, Reference) and reference.resolution == "unresolved"
    assert (
        isinstance(clear, Effect)
        and source.recover_text(clear.anchors[0]) == independent
    )

    selection = prepare_selection(ingest_source("selection", data))
    draft = Draft()
    roots = [
        draft.node("effect", original, value="require"),
        draft.node("issue", unclear, value="ambiguous", reason="Exemption withheld."),
        draft.node("issue", local, value="ambiguous", reason="Qualification withheld."),
        draft.node("effect", independent, value="require"),
    ]
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*withheld citation"):
        ground_proposal(selection, draft.proposal(selection, *roots))


def test_numbered_grounding_rejects_borrowed_qualifier_or_wrong_local_target():
    data = (
        "23.—(1) The clerk must seal the exhibit.\n"
        "(2) Subject to subsection (1), the keeper must store the exhibit.\n"
        "(3) The officer must file the report."
    ).encode()
    selection = prepare_selection(ingest_source("selection", data))
    cue = "Subject to subsection (1)"
    effect_texts = [
        "The clerk must seal the exhibit",
        "the keeper must store the exhibit",
        "The officer must file the report",
    ]
    for misplaced in (False, True):
        draft = Draft()
        effects = [draft.node("effect", text, value="require") for text in effect_texts]
        at = 0 if misplaced else 1
        target = effects[at]
        protected = draft.node("qualified", cue)
        modifier = draft.node("subject_to", cue)
        citation = draft.node("reference", "subsection (1)", value="local")
        draft.link(protected, "qualifies", target, effect_texts[at])
        draft.link(protected, "modifier", modifier, cue)
        draft.link(modifier, "subject_to", citation, cue)
        draft.link(citation, "refers_to", effects[2], "subsection (1)")
        effects[at] = protected
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
            ground_proposal(selection, draft.proposal(selection, *effects))


def test_unresolved_section_wide_override_does_not_leave_an_unqualified_duty():
    tail = "(2) This section applies only if a form is signed or a witness agrees and the court consents."
    raw = f"9.—(1) The keeper must store the exhibit.\n{tail}".encode()
    assert analyze(raw).validated.artifact.status in ("ambiguous", "unsupported")
    selection = prepare_selection(ingest_source("selection", raw))
    draft = Draft()
    effect = draft.node("effect", "The keeper must store the exhibit", value="require")
    issue = draft.node("issue", tail, value="ambiguous", reason="Grouping unresolved.")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*whole section"):
        ground_proposal(selection, draft.proposal(selection, effect, issue))


def test_named_external_authority_is_retained_in_the_dependency():
    raw = (
        "9.—(1) The keeper must store the exhibit.\n"
        "(2) Subject to section 9 of the Fictional Records Act, the registrar must issue a copy."
    ).encode()
    artifact = analyze(raw).validated.artifact
    assert artifact.status == "interpreted"
    (reference,) = (n for n in artifact.nodes if isinstance(n, Reference))
    assert reference.resolution == "outside_selection" and reference.target is None
    assert (
        artifact.sources[0].recover_text(reference.anchors[0])
        == "section 9 of the Fictional Records Act"
    )


def test_flattening_an_internal_list_leaves_its_numbered_scope_unresolved():
    raw = (
        "7.—(1) The clerk must preserve the index. "
        "(2) Subject to subsection (5), the officer must — (a) close the file; "
        "and (b) take a copy, when required by the Registrar."
    ).encode()
    assert analyze(raw).validated.artifact.status in {"ambiguous", "unsupported"}


@pytest.mark.parametrize("separator", ["\r\n", " "])
def test_shared_relief_links_eligible_duties_without_exercising_the_power(separator):
    clauses = (
        "(1) The clerk must log the café exhibit.",
        "(2) The registrar must stamp the copy.",
        "(3) Either duty may be suspended by an order identifying the duty.",
        "(4) The usher must keep the hearing list.",
    )
    artifact = analyze(separator.join(clauses).encode()).validated
    assert artifact.artifact.status == "interpreted"
    graph = project_for_rendering(artifact)
    labels = {node.id: node.label for node in graph.nodes}
    edges = [edge for edge in graph.edges if edge.kind == "scope"]
    assert {labels[edge.source] for edge in edges} == {
        "PERMIT: Either duty may be suspended by an order identifying the duty."
    }
    assert {labels[edge.target] for edge in edges} == {
        "REQUIRE: The clerk must log the café exhibit",
        "REQUIRE: The registrar must stamp the copy",
    }
    source = artifact.artifact.sources[0]
    assert [
        [source.recover_text(anchor) for anchor in edge.anchors] for edge in edges
    ] == [["Either duty", "may be suspended"]] * 2


def test_cited_relief_edge_starts_at_the_permission_under_its_guard():
    data = (
        "(1) The clerk must log the exhibit.\n"
        "(2) The officer must verify the seal.\n"
        "(3) The court may waive the duty under subsection (2) if the witness is absent."
    ).encode()
    result = analyze(data)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    graph = project_for_rendering(result.validated)
    (relief,) = (edge for edge in graph.edges if edge.kind == "scope")
    labels = {node.id: node.label for node in graph.nodes}
    assert labels[relief.source].startswith("PERMIT: The court may waive")
    assert labels[relief.target] == "REQUIRE: The officer must verify the seal"
    assert any(
        edge.kind == "then" and edge.target == relief.source for edge in graph.edges
    )
    assert [artifact.sources[0].recover_text(a) for a in relief.anchors] == [
        "subsection (2)",
        "may waive",
    ]


def test_named_targets_get_the_shared_exclusion_and_their_own_qualifiers():
    data = (
        "(1) The clerk must log the exhibit.\n"
        "(2) The usher must keep the list.\n"
        "(3) The registrar must stamp the copy.\n"
        "(4) Subsections (1) and (3) do not apply when the court is closed.\n"
        "(5) Subsection (3) applies only if the witness is present."
    ).encode()
    artifact = analyze(data).validated.artifact
    assert artifact.status == "interpreted"
    by_id = {node.id: node for node in artifact.nodes}
    first, independent, third = (by_id[root] for root in artifact.roots)
    assert isinstance(independent, Effect)
    assert isinstance(first, Qualified) and isinstance(third, Qualified)
    exclusion = by_id[first.modifiers[0].to]
    prerequisite = by_id[third.modifiers[0].to]
    assert isinstance(exclusion, ExceptionModifier)
    assert isinstance(prerequisite, ExceptionModifier)
    assert not isinstance(by_id[exclusion.condition.to], Not)
    assert isinstance(by_id[prerequisite.condition.to], Not)
    assert isinstance(by_id[third.target.to], Qualified)


def test_grounding_rejects_detached_shared_relief_and_plain_cites_stay_plain():
    text = (
        "(1) The clerk must log the exhibit.\n"
        "(2) The registrar must stamp the copy.\n"
        "(3) Both duties may be suspended by written order."
    )
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    roots = [
        draft.node("effect", "The clerk must log the exhibit", value="require"),
        draft.node("effect", "The registrar must stamp the copy", value="require"),
        draft.node(
            "effect", "Both duties may be suspended by written order", value="permit"
        ),
    ]
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*override"):
        ground_proposal(selection, draft.proposal(selection, *roots))

    control = text.replace(
        "Both duties may be suspended by written order.",
        "The court may check compliance with the duties under subsections (1) and (2).",
    )
    result = analyze(control.encode())
    assert result.validated.artifact.status == "interpreted"
    assert not any(
        edge.kind == "scope" for edge in project_for_rendering(result.validated).edges
    )


def test_replay_cannot_shorten_the_relief_permission_to_remove_its_instrument():
    text = (
        "(1) The clerk must log the exhibit.\n"
        "(2) The court may waive subsection (1) by written order."
    )
    selection = prepare_selection(ingest_source("selection", text.encode()))
    proposal = RulesExtractor().propose(selection)
    (permit,) = tuple(node for node in proposal.nodes if node.value == "permit")
    evidence = permit.evidence[0].model_copy(
        update={"excerpt": "The court may waive subsection (1)"}
    )
    omitted = permit.model_copy(update={"evidence": (evidence,)})
    forged = proposal.model_copy(
        update={
            "nodes": tuple(
                omitted if node == permit else node for node in proposal.nodes
            )
        }
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*override"):
        ground_proposal(selection, forged)


def test_replay_cannot_reverse_the_condition_for_disapplication():
    text = (
        "(1) The keeper must store the exhibit.\n"
        "(2) Subsection (1) does not apply if the office is open."
    )
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    effect = draft.node("effect", "The keeper must store the exhibit", value="require")
    wrapper = draft.node("qualified", "Subsection (1) does not apply")
    exception = draft.node("exception", "does not apply if")
    test = draft.node("atom", "the office is open")
    negated = draft.node("not", "the office is open")
    draft.link(wrapper, "qualifies", effect, "The keeper must store the exhibit")
    draft.link(wrapper, "modifier", exception, "does not apply if")
    draft.link(exception, "exception_when", negated, "if the office is open")
    draft.link(exception, "exception_to", effect, "Subsection (1) does not apply if")
    draft.link(negated, "operand", test, "the office is open")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*override"):
        ground_proposal(selection, draft.proposal(selection, wrapper))


def test_only_if_limits_the_relief_without_making_that_condition_sufficient():
    data = (
        "(1) The clerk must file the exhibit.\n"
        "(2) The court may waive subsection (1) only if the office is closed."
    ).encode()
    result = analyze(data)
    artifact = result.validated.artifact
    graph = project_for_rendering(result.validated)
    assert artifact.status == "interpreted"
    (relief,) = (edge for edge in graph.edges if edge.kind == "scope")
    (condition,) = (edge for edge in graph.edges if edge.kind == "exception_when")
    assert any(
        node.id == condition.target and node.kind == "not" for node in graph.nodes
    )
    assert any(
        edge.kind == "exception_to" and edge.target == relief.source
        for edge in graph.edges
    )


def test_unclear_reference_to_two_restrictions_does_not_select_two_plain_duties():
    data = (
        "(1) The clerk must file the exhibit.\n"
        "(2) The officer must enter the date.\n"
        "(3) Either restriction may be waived by the court."
    ).encode()
    result = analyze(data)
    assert result.validated.artifact.status in {"unsupported", "ambiguous"}


def test_repeated_subsection_conditions_open_their_own_source_ranges():
    guard = "Where the article has a café stamp,"
    text = (
        f"(1) {guard} the clerk must enter its number.\r\n"
        f"(2) {guard} the archivist must retain a copy.\r\n"
        f"(3) {guard} the usher must notify the applicant."
    )
    data = text.encode()
    result = analyze(data)
    assert result.validated.artifact.status == "interpreted"
    edges = [
        edge
        for edge in project_for_rendering(result.validated).edges
        if edge.kind == "when"
    ]
    assert len(edges) == 3
    assert [edge.anchors[0].start for edge in edges] == [
        data.index(guard.encode(), data.index(f"({index})".encode()))
        for index in (1, 2, 3)
    ]


@pytest.mark.parametrize("relief", [False, True])
def test_restriction_reaches_each_action_in_its_cited_subsection(relief):
    limit = (
        "The court may waive the duties in subsection (2) by written order."
        if relief
        else "Subsection (2) does not apply if the court is closed."
    )
    data = (
        "(1) The clerk must preserve the docket.\n"
        "(2) The registrar must —\n"
        "  (a) seal the exhibit; and\n"
        "  (b) stamp the form.\n"
        f"(3) {limit}"
    ).encode()
    result = analyze(data)
    assert result.validated.artifact.status == "interpreted"
    graph = project_for_rendering(result.validated)
    scope_edges = [
        edge
        for edge in graph.edges
        if edge.kind == ("scope" if relief else "exception_to")
    ]
    labels = {node.id: node.label for node in graph.nodes}
    assert {labels[edge.target] for edge in scope_edges} == {
        "REQUIRE: The registrar must … seal the exhibit",
        "REQUIRE: The registrar must … stamp the form",
    }
    assert not any(
        node.kind == "reference" and node.label.startswith("unresolved")
        for node in graph.nodes
    )


@pytest.mark.parametrize(
    ("modal", "restriction"),
    [
        (
            "must",
            "The sealing duty in subsection (2) does not apply if the court is closed.",
        ),
        ("may", "The court may waive the duties in subsection (2) by written order."),
    ],
)
def test_narrow_or_incompatible_targets_cannot_broadcast_over_a_list(
    modal, restriction
):
    data = (
        "(1) The clerk must preserve the docket.\n"
        f"(2) The registrar {modal} —\n"
        "  (a) seal the exhibit; and\n"
        "  (b) stamp the form.\n"
        f"(3) {restriction}"
    ).encode()
    result = analyze(data)
    assert result.validated.artifact.status == "partial"
    graph = project_for_rendering(result.validated)
    assert [node.label for node in graph.nodes if node.kind == "effect"] == [
        "REQUIRE: The clerk must preserve the docket"
    ]
    assert not any(edge.kind in {"scope", "exception_to"} for edge in graph.edges)


@pytest.mark.parametrize(
    "quote", ['"see subsection (1)"', "“see subsection (1)”", "‘see subsection (1)’"]
)
def test_words_reproduced_on_an_object_remain_literal(quote):
    directive = f"The attendant must print the words {quote} on the café receipt"
    text = f"(1) The keeper must seal the file.\r\n(2) {directive}."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    assert len(artifact.nodes) == 2
    assert all(isinstance(node, Effect) for node in artifact.nodes)
    assert directive in artifact.sources[0].recover_text(artifact.nodes[1].anchors[0])

    draft = Draft()
    first = draft.node("effect", "The keeper must seal the file", value="require")
    second = draft.node("effect", directive, value="require")
    reference = draft.node("reference", "subsection (1)", value="local")
    draft.link(second, "mentions", reference, "subsection (1)")
    draft.link(reference, "refers_to", first, "subsection (1)")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*inscription"):
        ground_proposal(selection, draft.proposal(selection, first, second))
