import pytest
from yuho.analysis import analyze
from yuho.ast import All, Conditional, Effect, ExceptionModifier, Qualified
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.rules import RulesExtractor
from yuho.single_rule import selection_rule
from yuho.source import ingest_source


def test_full_grant_keeps_instrument_and_embedded_criterion_with_its_bearer():
    text = (
        "\ufeff—(2)\u00a0Where a notice is served under this section, the Registrar may,\r\n"
        "by written order, require the applicant to furnish the café records that may be "
        "necessary to decide the application."
    )
    raw = text.encode()
    out = analyze(raw)
    artefact = out.validated.artifact
    assert artefact.status == "interpreted"
    source = artefact.sources[0]
    assert source.original_bytes() == raw
    nodes = {item.id: item for item in artefact.nodes}
    (root_id,) = artefact.roots
    root = nodes[root_id]
    assert isinstance(root, Conditional)
    assert (
        source.recover_text(root.condition.anchors[0])
        == "Where a notice is served under this section"
    )
    action = nodes[root.then.to]
    assert isinstance(action, Effect) and action.mode == "permit"
    assert source.recover_text(action.anchors[0]) == text.split("section, ", 1)[1][:-1]
    assert [n.mode for n in artefact.nodes if isinstance(n, Effect)] == ["permit"]
    assert analyze(raw) == out


@pytest.mark.parametrize(
    ("wording", "mode"),
    [
        (
            "A transcript signed by a member as may be authorised by the tribunal "
            "is prima facie evidence of the order.",
            "state",
        ),
        ("A copy may be published by written order of the tribunal.", "permit"),
        (
            "The Registrar may, with a view to helping applicants comply with this Part, "
            "cause to be published in the Gazette a notice describing the procedure.",
            "permit",
        ),
    ],
)
def test_legal_effects_and_manner_survive_as_exact_wording(wording, mode):
    artifact = analyze(wording.encode()).validated.artifact
    assert artifact.status == "interpreted"
    (effect,) = [node for node in artifact.nodes if isinstance(node, Effect)]
    assert effect.mode == mode
    assert (
        artifact.sources[0].recover_text(effect.anchors[0]).removesuffix(".")
        == wording[:-1]
    )


def test_passive_prohibition_keeps_the_written_exception():
    text = "No statement may be published unless the tribunal authorises publication."
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "interpreted"
    nodes = {node.id: node for node in artifact.nodes}
    (root_id,) = artifact.roots
    root = nodes[root_id]
    assert isinstance(root, Qualified)
    effect = nodes[root.target.to]
    assert isinstance(effect, Effect) and effect.mode == "prohibit"
    qualifier = nodes[root.modifiers[0].to]
    assert isinstance(qualifier, ExceptionModifier)
    assert (
        artifact.sources[0].recover_text(qualifier.condition.anchors[0])
        == "the tribunal authorises publication"
    )


@pytest.mark.parametrize(
    "text",
    [
        "The registrar may, by written notice, require a respondent to disclose a record unless the respondent objects.",
        "The registrar may, by written notice, direct the clerk to file the report and the decision is final.",
        "The registrar must issue the permit by notice and the permit expires after seven days.",
        "A certificate is admissible in evidence and the applicant is entitled to a refund.",
        "The applicant says the Registrar may, by written notice, require disclosure.",
        "The copy may be missing by the hearing.",
        "The clerk who is inexperienced may cause the register to fail by mistake.",
        "A certificate may, by order of arrival, be issued in error.",
        "The sales commission may cause a loss.",
        "The clerk must publish the legend «valid unless the seal is broken».",
        "The clerk who is on duty must publish a direction that the certificate is void unless the registrar consents.",
        "A copy, which the applicant says is equivalent to the original, is evidence.",
    ],
)
def test_fallback_needs_positive_scope_and_force(text):
    assert selection_rule(ingest_source("selection", text.encode())) is None
    art = analyze(text.encode()).validated.artifact
    assert all(n.mode != "permit" for n in art.nodes if isinstance(n, Effect))


def test_replay_cannot_drop_the_written_instrument():
    text = (
        "The Registrar may, by written order, require the applicant to furnish "
        "copies that may be necessary to decide the application."
    )
    selection = prepare_selection(ingest_source("selection", text.encode()))
    assert (
        ground_proposal(selection, RulesExtractor().propose(selection)).artifact.status
        == "interpreted"
    )
    draft = Draft()
    key = draft.node(
        "effect",
        text,
        value="permit",
        excerpts=("The Registrar may", text.split("order, ", 1)[1][:-1]),
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, draft.proposal(selection, key))


def test_existing_guard_atom_can_start_after_the_if_cue():
    artifact = analyze(
        b"If the seal is broken, the clerk must issue the warrant by notice."
    ).validated.artifact
    assert artifact.status == "interpreted"
    assert isinstance(artifact.nodes[-1], Conditional)


@pytest.mark.parametrize(
    ("text", "alter"),
    [
        (
            "Where the seal under this Act is broken, the clerk must issue the warrant by notice.",
            "consequence",
        ),
        (
            "The clerk must serve the notice by order unless the court consents.",
            "exception test",
        ),
    ],
)
def test_replay_cannot_move_evidence_between_the_rule_and_qualification(text, alter):
    selection = prepare_selection(ingest_source("selection", text.encode()))
    proposal = RulesExtractor().propose(selection)
    assert ground_proposal(selection, proposal).artifact.status == "interpreted"
    if alter == "consequence":
        link = next(link for link in proposal.links if link.role == "then")
        condition = next(link for link in proposal.links if link.role == "when")
        malformed = link.model_copy(update={"evidence": condition.evidence})
        proposal = proposal.model_copy(
            update={
                "links": tuple(
                    malformed if item == link else item for item in proposal.links
                )
            }
        )
    else:
        (test,) = [node for node in proposal.nodes if node.kind == "atom"]
        bad_evidence = test.evidence[0].model_copy(
            update={"segment": "s0", "excerpt": text}
        )
        malformed = test.model_copy(update={"evidence": (bad_evidence,)})
        proposal = proposal.model_copy(
            update={
                "nodes": tuple(
                    malformed if item == test else item for item in proposal.nodes
                )
            }
        )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, proposal)


def test_request_and_activation_remain_two_conditions_on_one_power():
    text = (
        "Where the warrant is executed under this section, the Registrar may, "
        "at the request of the witness, provide a copy."
    )
    selection = prepare_selection(ingest_source("selection", text.encode()))
    proposal = RulesExtractor().propose(selection)
    a = ground_proposal(selection, proposal).artifact
    roots = {node.id: node for node in a.nodes}
    rule = roots[a.roots[0]]
    assert isinstance(rule, Conditional)
    test = roots[rule.condition.to]
    assert isinstance(test, All)
    source = a.sources[0]
    assert [source.recover_text(link.anchors[0]) for link in test.members] == [
        "Where the warrant is executed under this section",
        "at the request of the witness",
    ]
    effect = roots[rule.then.to]
    assert isinstance(effect, Effect)
    assert tuple(map(source.recover_text, effect.anchors)) == (
        "the Registrar may",
        "provide a copy",
    )
    nodes = tuple(
        node.model_copy(update={"kind": "any"}) if node.id == test.id else node
        for node in proposal.nodes
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, proposal.model_copy(update={"nodes": nodes}))


def test_leading_exception_and_notice_stay_on_the_prohibition():
    text = (
        "Unless the consent of the keeper has been obtained, a person must not enter "
        "the room without 2 hours’ previous notice."
    )
    a = analyze(text.encode()).validated.artifact
    node = next(n for n in a.nodes if isinstance(n, Effect))
    assert node.mode == "prohibit"
    assert (
        a.sources[0].recover_text(node.anchors[0])
        == "a person must not enter the room without 2 hours’ previous notice"
    )
    assert any(isinstance(n, ExceptionModifier) for n in a.nodes)


@pytest.mark.parametrize(
    "text",
    [
        "Where a witness has been recalled, such examination is called further examination.",
        "Any rule of law or practice whereby a clerk was required to authenticate every copy is abrogated.",
        "This section does not apply to an electronic record.",
        "Section 7 applies to statements of a witness.",
    ],
)
def test_express_naming_application_and_abrogation_are_legal_effects(text):
    a = analyze(text.encode()).validated.artifact
    assert a.status == "interpreted"
    (node,) = [n for n in a.nodes if isinstance(n, Effect)]
    assert node.mode == "state"


def test_embedded_applicability_is_not_moved_to_the_ordering_power():
    text = "The Registrar may direct the officer to file the record in a case where the court requests it."
    assert selection_rule(ingest_source("selection", text.encode())) is None


@pytest.mark.parametrize(
    "text",
    [
        "The clerk must publish a notice stating that the permit expires in a case where the seal is broken.",
        "This section applies to an order stating that the licence ceases in a case where the seal is broken.",
        "Where the witness is absent, such hearing is called a review and the order is final.",
        "Unless the hatch is closed, the clerk may enter a coma.",
        "Any rule that the clerk says is revoked.",
        "The clerk must publish instructions to release the key unless the registrar objects.",
    ],
)
def test_applicability_and_naming_cannot_promote_an_embedded_scope(text):
    assert selection_rule(ingest_source("selection", text.encode())) is None


def test_express_trailing_case_can_bound_a_simple_disclosure():
    text = "The clerk must release the original record in any case where the tribunal allows release."
    a = analyze(text.encode()).validated.artifact
    conditional = next(n for n in a.nodes if isinstance(n, Conditional))
    assert (
        a.sources[0].recover_text(conditional.condition.anchors[0])
        == "in any case where the tribunal allows release"
    )


@pytest.mark.parametrize(
    "text",
    [
        "The clerk must, when the permit is valid, provide a copy.",
        "The clerk must, where the permit is valid, provide a copy.",
        "Unless the permit is valid, the clerk must, at the request of the keeper, provide a copy.",
    ],
)
def test_interrupted_requirement_cannot_become_unconditional(text):
    selection = prepare_selection(ingest_source("selection", text.encode()))
    proposal = RulesExtractor().propose(selection)
    artifact = ground_proposal(selection, proposal).artifact
    assert artifact.status == "interpreted"
    root = next(node for node in artifact.nodes if node.id == artifact.roots[0])
    assert isinstance(root, Conditional)
    by_id = {item.id: item for item in artifact.nodes}
    if text.startswith("Unless"):
        assert isinstance(by_id[root.then.to], Qualified)
    forged = Draft()
    only = forged.node(
        "effect",
        "The clerk must",
        value="require",
        excerpts=(
            ("the clerk must" if text.startswith("Unless") else "The clerk must"),
            "provide a copy",
        ),
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, forged.proposal(selection, only))


def test_an_opening_request_cannot_be_cited_as_part_of_the_effect():
    text = "At the request of the keeper, the clerk must provide a copy."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    proposal = RulesExtractor().propose(selection)
    assert ground_proposal(selection, proposal).artifact.status == "interpreted"
    updated = next(node for node in proposal.nodes if node.kind == "effect")
    words = updated.evidence[0].model_copy(
        update={"segment": "s0", "excerpt": text[:-1]}
    )
    nodes = tuple(
        node.model_copy(update={"evidence": (words,)}) if node == updated else node
        for node in proposal.nodes
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, proposal.model_copy(update={"nodes": nodes}))


def test_summons_is_sought_under_one_permission_with_both_triggers():
    guard = "If a clerk refuses or neglects to return a café register"
    grant = "the prosecutor may apply to a magistrate"
    request = "to issue a summons for the clerk to appear and produce the register"
    raw = f"(3)\u00a0{guard},\r\n{grant} {request}.".encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    (effect,) = [node for node in artifact.nodes if isinstance(node, Effect)]
    assert effect.mode == "permit"
    source = artifact.sources[0]
    assert source.original_bytes() == raw
    assert source.recover_text(effect.anchors[0]).rstrip(".") == f"{grant} {request}"
    assert "refuses or neglects" in result.diagram
    assert f'["PERMIT: {grant}"]' in result.diagram
    items = {n["id"]: n for n in result.source_map["nodes"]}
    (edge,) = [e for e in result.source_map["edges"] if e["kind"] == "request_detail"]
    assert f'{edge["id"]}@-->|"relief sought"|' in result.diagram
    for item, phrase in (
        (items[edge["source"]], grant),
        (items[edge["target"]], request),
        (edge, request),
    ):
        (anchor,) = item["anchors"]
        assert raw[anchor["start"] : anchor["end"]].decode() == phrase


@pytest.mark.parametrize(
    ("text", "label", "detail"),
    [
        (
            "Where an exhibit is lost, the keeper may apply to the court for an order under subsection (2).",
            "relief sought",
            "for an order under subsection (2)",
        ),
        (
            "If a clerk disputes the entry, the clerk may apply to the registrar, by written notice, to revise the entry.",
            "filing method",
            "by written notice",
        ),
        (
            "If the board has suspended or revoked a permit, the operator concerned may appeal to the Minister against the suspension or revocation within 15 days after notice of the suspension or revocation.",
            "appeal terms",
            "against the suspension or revocation within 15 days after notice of the suspension or revocation",
        ),
    ],
)
def test_procedural_details_have_their_own_evidence(text, label, detail):
    raw = text.encode()
    output = analyze(raw)
    edges = output.source_map["edges"]
    (link,) = [e for e in edges if f'{e["id"]}@-->|"{label}"|' in output.diagram]
    (span,) = link["anchors"]
    assert raw[span["start"] : span["end"]].decode() == detail
    if "subsection" in detail:
        (citation,) = [e for e in edges if e["kind"] == "mentions"]
        assert citation["source"] == link["target"]


@pytest.mark.parametrize(
    ("omit", "message"),
    [
        ("refuses or ", "trigger"),
        (", by written notice,", "filing method"),
        (" to a judge", "applicant and authority"),
        (" and produce the book", "relief sought"),
    ],
)
@pytest.mark.parametrize("on_link", [False, True])
def test_replay_checks_the_permission_and_both_owning_links(omit, message, on_link):
    guard = "If a keeper refuses or fails to return a book"
    grant = "the clerk may apply to a judge, by written notice, to issue a summons for the keeper to appear and produce the book"
    text = f"{guard}, {grant}."
    selection = prepare_selection(ingest_source("selection", text.encode()))

    def proposal(change):
        def parts(words, link):
            if change and link == on_link:
                return tuple(v.strip() for v in words.split(omit) if v.strip())
            return (words,)

        draft = Draft()
        root = draft.node("conditional", text)
        test = draft.node("atom", guard, excerpts=parts(guard, False))
        effect = draft.node(
            "effect", grant, value="permit", excerpts=parts(grant, False)
        )
        draft.link(root, "when", test, *parts(guard, True))
        draft.link(root, "then", effect, *parts(grant, True))
        return draft.proposal(selection, root)

    assert ground_proposal(selection, proposal(False)).artifact.status == "interpreted"
    with pytest.raises(CompilerError, match=f"EVIDENCE_SCOPE: .*{message} in bytes"):
        ground_proposal(selection, proposal(True))


@pytest.mark.parametrize(
    "action",
    [
        "the clerk says the keeper may apply to a judge for directions",
        "the keeper may apply to a judge for directions and pay the fee",
        "the keeper may apply to a judge for directions and the case is stayed",
        "the keeper may apply to a judge who may grant a stay",
        "the keeper may apply to a judge for relief unless the clerk objects",
        "no keeper may apply to a judge for relief",
        "the seal may apply to the court for registration",
    ],
)
def test_request_view_needs_a_single_affirmative_permission(action):
    source = ingest_source("selection", f"If a file is lost, {action}.".encode())
    frame = selection_rule(source)
    assert frame is None or frame.request is None
    assert "relief sought" not in analyze(source.original_bytes()).diagram


@pytest.mark.parametrize("extra", ["or appeal to the board", "and pay\nthe fee"])
def test_second_action_is_not_promoted_to_requested_relief(extra):
    effect = f"the clerk may apply to a judge for directions {extra}"
    text = f"If a notice is lost, {effect}."
    out = analyze(text.encode())
    assert "relief sought" not in out.diagram
    (node,) = [n for n in out.source_map["nodes"] if n["kind"] == "effect"]
    assert node["label"] == "PERMIT: " + effect


@pytest.mark.parametrize(
    "report", ["asks whether", "doubts", "denies", "believes that"]
)
@pytest.mark.parametrize("method", ["", ", by written notice,"])
def test_report_about_an_application_does_not_grant_permission(report, method):
    statement = (
        f"the clerk {report} counsel may apply to the court{method} for directions"
    )
    text = f"If a notice is lost, {statement}."
    out = analyze(text.encode())
    assert f"STATE: {statement}" in out.diagram
    assert "PERMIT:" not in out.diagram
    selection = prepare_selection(out.validated.artifact.sources[0])
    proposal = RulesExtractor().propose(selection)
    nodes = tuple(
        node.model_copy(update={"value": "permit"}) if node.kind == "effect" else node
        for node in proposal.nodes
    )
    with pytest.raises(CompilerError, match="EVIDENCE_(SCOPE|CLAUSE)"):
        ground_proposal(selection, proposal.model_copy(update={"nodes": nodes}))
