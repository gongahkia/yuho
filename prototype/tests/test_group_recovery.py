import pytest
from yuho.ast import All, Artifact, Atom, Conditional, Effect, Link, Mode
from yuho.extract import ground_proposal, prepare_selection
from yuho.group_recovery import complete_group_guard, recover_group_scope
from yuho.rule_draft import Draft
from yuho.source import Anchor, ingest_source
from yuho.validate import validate_artifact


def proposed_rule(
    sentence, tests, effect, mode: Mode = "require", *, neighbor="", words=None
):
    raw = (sentence + ("\r\n" + neighbor if neighbor else "")).encode()
    source = ingest_source("selection", raw)
    selection = prepare_selection(source)

    def span(wording):
        data = wording.encode()
        start = raw.index(data)
        assert raw.count(data) == 1
        return Anchor(source_id=source.id, start=start, end=start + len(data))

    draft = Draft()
    nodes = []
    statement = draft.node("conditional", sentence)
    group = draft.node("all", sentence)
    links = []
    for text in tests:
        key = draft.node("atom", text)
        draft.link(group, "member", key, text)
        nodes.append(Atom(id=key, kind="atom", anchors=(span(text),)))
        links.append(Link(to=key, anchors=(span(text),)))
    consequence = words or effect
    target = draft.node("effect", consequence, value=mode)
    draft.link(statement, "then", target, consequence)
    draft.link(statement, "when", group, sentence)
    nodes.extend(
        [
            All(id=group, kind="all", anchors=(span(sentence),), members=tuple(links)),
            Effect(id=target, kind="effect", mode=mode, anchors=(span(consequence),)),
            Conditional(
                id=statement,
                kind="conditional",
                anchors=(span(sentence),),
                condition=Link(to=group, anchors=(span(sentence),)),
                then=Link(to=target, anchors=(span(consequence),)),
            ),
        ]
    )
    roots = [statement]
    if neighbor:
        other = draft.node("effect", neighbor, value="require")
        roots.append(other)
        nodes.append(
            Effect(id=other, kind="effect", mode="require", anchors=(span(neighbor),))
        )
    candidate = validate_artifact(
        Artifact(
            schema_version="yuho.semantic-ast/v1",
            sources=(source,),
            status="interpreted",
            nodes=tuple(nodes),
            roots=tuple(roots),
        )
    )
    return selection, draft.proposal(selection, *roots), candidate, group


GUARD = "the café is locked or the seal is broken and the registrar is absent"
ACTION = "the clerk must retain a copy"
TESTS = ("the café is locked", "the registrar is absent")


def test_replay_complete_guard_and_click_its_own_words():
    source = f"If\u00a0{GUARD}, {ACTION}."
    selection, proposal, checked, group = proposed_rule(source, TESTS, ACTION)
    fallback = recover_group_scope(selection, proposal, checked, group)
    assert fallback is not None
    ast = ground_proposal(selection, fallback).artifact
    rule, node, target = ast.nodes
    assert isinstance(rule, Conditional) and isinstance(node, Atom)
    assert node.id == group and target.anchors == rule.then.anchors
    assert selection.source.recover_text(node.anchors[0]) == GUARD
    assert (
        selection.source.recover_text(rule.condition.anchors[0]) == f"If\u00a0{GUARD}"
    )
    assert ast.status == "interpreted"


@pytest.mark.parametrize("mode,words", [("permit", None), ("require", "retain a copy")])
def test_unproven_or_truncated_consequence_is_withheld_locally(mode, words):
    neighbor = "The registrar must serve a notice."
    sentence = f"If {GUARD}, {ACTION}."
    selection, proposal, checked, group = proposed_rule(
        sentence,
        TESTS,
        ACTION,
        mode,
        neighbor=neighbor,
        words=words,
    )
    fallback = recover_group_scope(selection, proposal, checked, group)
    assert fallback is not None
    ast = ground_proposal(selection, fallback).artifact
    assert ast.status == "partial"
    issue, duty = ast.nodes
    assert issue.kind == "issue" and duty.kind == "effect"
    assert selection.source.recover_text(issue.anchors[0]) == sentence
    assert selection.source.recover_text(duty.anchors[0]) == neighbor


def test_timing_or_reporting_cannot_supply_a_permission():
    for body in (
        "the sensor may distort a signal",
        "the officer must decide whether an offence has occurred",
    ):
        sentence = f"If {GUARD}, {body}."
        selection, proposal, checked, group = proposed_rule(
            sentence, TESTS, body, "permit"
        )
        fallback = recover_group_scope(selection, proposal, checked, group)
        assert fallback is not None
        assert ground_proposal(selection, fallback).artifact.status == "ambiguous"


def test_scope_across_sentences_cannot_be_treated_as_independent():
    sentence = f"If {GUARD}, both duties mentioned above cease."
    neighbor = "The registrar must serve a notice."
    args = proposed_rule(
        sentence, TESTS, "both duties mentioned above cease", "state", neighbor=neighbor
    )
    assert recover_group_scope(*args) is None


def test_proof_statement_inside_relative_clause_is_not_an_offence_prerequisite():
    text = (
        "Any person who determines whether the register is closed or the record is open "
        "commits an offence."
    )
    selection, proposal, checked, group = proposed_rule(
        text,
        ("the register is closed", "the record is open"),
        "commits an offence",
        "state",
    )
    owner = next(n for n in checked.artifact.nodes if isinstance(n, Conditional))
    assert complete_group_guard(checked.artifact, selection.source, owner) is None
    fallback = recover_group_scope(selection, proposal, checked, group)
    assert fallback is not None
    assert ground_proposal(selection, fallback).artifact.status == "ambiguous"


def test_opaque_guard_keeps_citation_at_its_exact_source_occurrence():
    from yuho.ast import Reference
    from yuho.extract import Evidence, ProposedLink, ProposedNode

    full = GUARD + " under section 25"
    text = f"If {full}, {ACTION}."
    selection, proposal, checked, group = proposed_rule(text, TESTS, ACTION)
    source = selection.source
    db = text.encode()
    word = "section 25"
    start = db.index(word.encode())
    span = Anchor(source_id=source.id, start=start, end=start + len(word))
    evidence = (Evidence(segment="s0", excerpt=word),)
    nodes = []
    proposed_nodes = list(proposal.nodes)
    links = list(proposal.links)
    for n in checked.artifact.nodes:
        if not isinstance(n, Atom):
            nodes.append(n)
            continue
        ref_id = n.id + "ref"
        ref = Reference(
            id=ref_id, kind="reference", resolution="outside_selection", anchors=(span,)
        )
        nodes.extend(
            (
                n.model_copy(
                    update={"references": (Link(to=ref_id, anchors=(span,)),)}
                ),
                ref,
            )
        )
        proposed_nodes.append(
            ProposedNode(
                id=ref_id,
                kind="reference",
                value="outside_selection",
                evidence=evidence,
                term=(),
                meaning=(),
                reason=None,
            )
        )
        links.append(
            ProposedLink(owner=n.id, role="mentions", to=ref_id, evidence=evidence)
        )
    with_refs = validate_artifact(
        checked.artifact.model_copy(update={"nodes": tuple(nodes)})
    )
    fallback = recover_group_scope(
        selection,
        proposal.model_copy(
            update={"nodes": tuple(proposed_nodes), "links": tuple(links)}
        ),
        with_refs,
        group,
    )
    assert fallback is not None
    ast = ground_proposal(selection, fallback).artifact
    (condition,) = [node for node in ast.nodes if isinstance(node, Atom)]
    (citation,) = [node for node in ast.nodes if isinstance(node, Reference)]
    assert source.recover_text(condition.anchors[0]) == full
    assert condition.references == (Link(to=citation.id, anchors=(span,)),)
    assert citation.anchors == (span,)


def test_unrepresented_sentence_cannot_be_discarded_in_opaque_recovery():
    sentence = f"If {GUARD}, {ACTION}. This duty is suspended during the hearing."
    selection, proposal, checked, group = proposed_rule(sentence, TESTS, ACTION)
    revised = recover_group_scope(selection, proposal, checked, group)
    assert revised is not None
    ast = ground_proposal(selection, revised).artifact
    assert ast.status == "ambiguous"
    assert ast.sources[0].recover_text(ast.nodes[0].anchors[0]) == sentence


def test_proof_exception_preserves_the_burden_and_its_written_proposition():
    from yuho.ast import ExceptionModifier
    from yuho.rule_draft import except_when, leaf

    effect = "The presumption under section 7 is not rebutted"
    test = (
        "the accused establishes on a balance of probabilities that the copy is genuine"
    )
    cue = "unless " + test
    text = effect + " " + cue + "."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    d = Draft()
    target = d.node("effect", effect, value="state")
    wrapper = except_when(
        d, target, cue, leaf(d, test), target_evidence=(effect,), excerpts=(text,)
    )
    ast = ground_proposal(selection, d.proposal(selection, wrapper)).artifact
    modifier = next(n for n in ast.nodes if isinstance(n, ExceptionModifier))
    guard = complete_group_guard(ast, selection.source, modifier)
    assert guard is not None and selection.source.recover_text(guard) == test


@pytest.mark.parametrize("change", ["missing-proof", "foreign-effect", "missing-edge"])
def test_genuine_excerpt_elsewhere_cannot_replace_proof_on_the_condition(change):
    from yuho.ast import ExceptionModifier
    from yuho.diagnostics import CompilerError
    from yuho.group_recovery import check_complete_guard_atoms
    from yuho.rule_draft import except_when, leaf

    effect = "The statement is not admissible"
    inner = "the copy is complete or the original is lost"
    test = f"the inspector shows that {inner}"
    cue = f"unless {test}"
    text = f"{effect} {cue}."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    d = Draft()
    target = d.node("effect", effect, value="state")
    wrapper = except_when(
        d, target, cue, leaf(d, test), target_evidence=(effect,), excerpts=(text,)
    )
    ast = ground_proposal(selection, d.proposal(selection, wrapper)).artifact
    check_complete_guard_atoms(ast, selection.source)
    start = text.encode().index(inner.encode())
    clipped = Anchor(source_id=selection.source.id, start=start, end=start + len(inner))
    whole = Anchor(source_id=selection.source.id, start=0, end=len(text))
    updated = []
    for node in ast.nodes:
        if isinstance(node, Atom) and change != "missing-edge":
            node = node.model_copy(
                update={"anchors": (clipped if change == "missing-proof" else whole,)}
            )
        if isinstance(node, ExceptionModifier) and change == "missing-edge":
            node = node.model_copy(
                update={
                    "condition": node.condition.model_copy(
                        update={"anchors": (clipped,)}
                    )
                }
            )
        updated.append(node)
    altered = validate_artifact(
        ast.model_copy(update={"nodes": tuple(updated)})
    ).artifact
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*complete source wording"):
        check_complete_guard_atoms(altered, selection.source)


def test_visible_group_issue_repeats_the_specific_failure_within_contract_limit():
    selection, proposal, checked, group = proposed_rule(
        f"If {GUARD}, {ACTION}.", TESTS, ACTION
    )
    reason = (
        "One alternative lacks the shared prerequisite. " + "Additional detail. " * 30
    )
    result = recover_group_scope(
        selection, proposal, checked, group, quote_guard=False, reason=reason
    )
    assert result is not None
    (issue,) = ground_proposal(selection, result).artifact.nodes
    assert issue.kind == "issue"
    assert "One alternative lacks the shared prerequisite." in issue.reason
    assert len(issue.reason) <= 240


@pytest.mark.parametrize(
    "action", ["tell the judge", "inform the panel", "check with the inspector"]
)
def test_recipient_question_does_not_establish_when_a_duty_operates(action):
    from yuho.analysis import analyze

    effect = f"The clerk must {action}"
    text = f"{effect} if the café is closed or the hall is open."
    ordinary = analyze(text.encode()).validated.artifact
    assert [n.kind for n in ordinary.nodes] == ["issue"]
    other = "The registrar must return a notice."
    selection, proposal, _, _ = proposed_rule(
        text,
        ("the café is closed", "the hall is open"),
        effect,
        neighbor=other,
    )
    candidate = proposal.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(update={"kind": "any"}) if n.kind == "all" else n
                for n in proposal.nodes
            ),
        }
    )
    result = ground_proposal(selection, candidate).artifact
    assert result.status == "partial"
    issue, neighbor = result.nodes
    assert issue.kind == "issue" and "communicated" in issue.reason
    assert selection.source.recover_text(issue.anchors[0]) == text
    assert (
        neighbor.kind == "effect"
        and selection.source.recover_text(neighbor.anchors[0]) == other
    )


def test_communication_with_whether_can_keep_its_complete_question():
    text = "The clerk must notify the registrar whether the café is closed or the hall is open."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    d = Draft()
    effect = d.node("effect", text, value="require")
    assert (
        ground_proposal(selection, d.proposal(selection, effect)).artifact.status
        == "interpreted"
    )
    selection, proposal, _, _ = proposed_rule(
        text,
        ("the café is closed", "the hall is open"),
        "The clerk must notify the registrar",
    )
    withheld = ground_proposal(selection, proposal).artifact
    assert [n.kind for n in withheld.nodes] == ["issue"]


def test_explicit_object_before_trailing_if_can_establish_the_action_boundary():
    from yuho.analysis import analyze

    text = "The clerk must record the signature if the sheet is sealed or the book is closed."
    assert analyze(text.encode()).validated.artifact.status == "interpreted"
