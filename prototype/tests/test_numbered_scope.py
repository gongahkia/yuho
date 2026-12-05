import pytest
from yuho.analysis import analyze
from yuho.ast import Effect, Issue, Qualified, Reference, SubjectTo
from yuho.diagnostics import CompilerError
from yuho.extract import prepare_selection, ground_proposal
from yuho.graph import project_for_rendering
from yuho.rule_draft import Draft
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
