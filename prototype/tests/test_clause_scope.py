import pytest
from yuho.analysis import analyze
from yuho.ast import All, Any, Conditional, Effect, Issue
from yuho.clause_scope import bounded_scope
from yuho.diagnostics import CompilerError
from yuho.extract import Evidence, ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rule_draft import test_group as group
from yuho.rule_passage import Passage
from yuho.source import ingest_source


@pytest.mark.parametrize(
    ("body", "omitted"),
    [
        ("be based on entries certified and received in time", "and received in time"),
        ("be supported by affidavits signed and sworn", "and sworn"),
        (
            "rely on documents authenticated or produced in court",
            "or produced in court",
        ),
    ],
)
def test_grounding_requires_coordinated_basis_on_its_own_effect(body, omitted):
    statement = f"The registrar must {body}"
    text = f"12A.—(3)\u00a0{statement}."
    result = analyze(text.encode()).validated.artifact
    (effect,) = result.nodes
    assert result.status == "interpreted"
    assert isinstance(effect, Effect) and effect.mode == "require"
    assert statement in result.sources[0].recover_text(effect.anchors[0])

    selection = prepare_selection(result.sources[0])
    for words, accepts in [
        (statement, True),
        (statement.removesuffix(" " + omitted), False),
    ]:
        draft = Draft()
        root = draft.node("effect", words, value="require")
        if accepts:
            assert (
                ground_proposal(
                    selection, draft.proposal(selection, root)
                ).artifact.status
                == "interpreted"
            )
        else:
            with pytest.raises(
                CompilerError, match="EVIDENCE_SCOPE.*complete coordinated basis"
            ):
                ground_proposal(selection, draft.proposal(selection, root))


@pytest.mark.parametrize("layout", [" ", "\r\n\t", "\u00a0"])
def test_rules_expose_a_shared_object_and_qualification_once(layout):
    wording = f"If the clerk screens or copies every dossier,{layout}during the inquiry, the clerk must notify the applicant."
    raw = f"7.—(2)\u00a0{wording}".encode()
    result = analyze(raw)
    artifact = result.validated.artifact
    (source,) = artifact.sources
    assert artifact.status == "interpreted"
    assert source.original_bytes() == raw
    nodes = {node.id: node for node in artifact.nodes}
    root = nodes[artifact.roots[0]]
    assert isinstance(root, Conditional)
    condition = nodes[root.condition.to]
    assert isinstance(condition, All)
    either, obj, scope = [nodes[member.to] for member in condition.members]
    assert isinstance(either, Any)
    assert [
        [source.recover_text(a) for a in nodes[branch.to].anchors]
        for branch in either.members
    ] == [["the clerk", "screens"], ["the clerk", "copies"]]
    assert source.recover_text(obj.anchors[0]) == "every dossier"
    assert source.recover_text(scope.anchors[0]) == "during the inquiry"
    assert (
        source.recover_text(nodes[root.then.to].anchors[0])
        == "the clerk must notify the applicant"
    )


@pytest.mark.parametrize(
    "mutation", ["", "qualification", "object", "other-alternative", "extra-branch"]
)
def test_shared_scope_applies_to_each_alternative_node(mutation):
    actor, obj, scope = "Any officer", "the café application", "during the hearing"
    text = f"9.—{actor} who certifies or approves {obj}, {scope} commits an offence."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    leaves = []
    for action in ("certifies", "approves"):
        terms = (actor, action, obj, scope)
        if action == "certifies":
            if mutation == "qualification":
                terms = (actor, action, obj)
            elif mutation == "object":
                terms = (actor, action, scope)
            elif mutation == "other-alternative":
                terms = (actor, "approves", obj, scope)
        leaves.append((draft.node("atom", action, excerpts=terms), (action,)))
    if mutation == "extra-branch":
        leaves.append(leaf(draft, actor))
    guard = group(draft, "any", leaves, excerpts=(text.split("9.—")[1],))
    result = draft.node(
        "effect",
        "commits an offence",
        value="state",
        excerpts=(actor, "commits an offence"),
    )
    rule = guarded(draft, guard, result, ("commits an offence",))
    proposal = draft.proposal(selection, rule)
    if mutation:
        with pytest.raises(
            CompilerError, match="EVIDENCE_SCOPE.*shared object and qualification"
        ):
            ground_proposal(selection, proposal)
    else:
        assert ground_proposal(selection, proposal).artifact.status == "interpreted"


def test_unsupported_scope_must_withhold_the_whole_clause():
    text = (
        "An appeal must rely on documents authenticated and served before the hearing."
    )
    selection = prepare_selection(ingest_source("selection", text.encode()))
    for excerpt, allowed in [
        (text, True),
        ("documents authenticated and served before the hearing", False),
    ]:
        draft = Draft()
        issue = draft.node(
            "issue",
            excerpt,
            value="unsupported",
            reason="The required basis could not be read.",
        )
        proposal = draft.proposal(selection, issue)
        if allowed:
            assert ground_proposal(selection, proposal).artifact.status == "unsupported"
        else:
            with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
                ground_proposal(selection, proposal)


def test_identical_qualification_in_a_separate_sentence_cannot_fill_the_gap():
    clause = "If the officer seals or copies the report, during the hearing, the clerk must record the result."
    other = "The auditor is present during the hearing."
    source = ingest_source("selection", f"{clause}\r\n{other}".encode())
    selection = prepare_selection(source)
    draft = Draft()
    scope = Evidence(segment="s2", excerpt="during the hearing")
    wrong = draft.node("atom", scope)
    alternatives = group(
        draft, "any", [leaf(draft, action) for action in ("seals", "copies")]
    )
    guard = group(
        draft,
        "all",
        [
            alternatives,
            leaf(draft, "the officer"),
            leaf(draft, "the report"),
            (wrong, (scope,)),
        ],
        excerpts=(clause.split(", the clerk")[0],),
    )
    consequence = "the clerk must record the result"
    effect = draft.node("effect", consequence, value="require")
    rule = guarded(draft, guard, effect, (consequence,))
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, draft.proposal(selection, rule))


@pytest.mark.parametrize(
    "text",
    [
        "Any person who sends a notice in writing or receives a copy, during the hearing, commits an offence.",
        "If the officer seals a letter or copies a report, during the hearing, the clerk must file a form.",
        "Any person who seals or copies a record while the clerk is away commits an offence.",
        "An applicant must file a report and send a copy.",
        "The registrar must rely on the record and dismiss the application.",
        "The registrar must rely on the record and the inspector is called.",
    ],
)
def test_clauses_with_independent_objects_or_unresolved_attachment_are_outside_the_bounded_rule(
    text,
):
    assert bounded_scope(Passage(0, text)) is None


def test_a_wholly_quoted_guard_remains_supported():
    guard_text = (
        "If the registrar accepts or verifies the application, during the review"
    )
    effect_text = "the applicant may request copies"
    text = f"{guard_text}, {effect_text}."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    effect = draft.node("effect", effect_text, value="permit")
    rule = guarded(draft, leaf(draft, guard_text), effect, (effect_text,))
    assert (
        ground_proposal(selection, draft.proposal(selection, rule)).artifact.status
        == "interpreted"
    )


def test_negated_shared_scope_is_not_positive_branch_evidence():
    guard_text = (
        "If the registrar accepts or verifies the application, during the review"
    )
    effect_text = "the applicant may request copies"
    text = f"{guard_text}, {effect_text}."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    qualifier = "during the review"
    test = draft.node("atom", qualifier)
    not_during_review = draft.node("not", qualifier)
    draft.link(not_during_review, "operand", test, qualifier)
    either = group(draft, "any", [leaf(draft, "accepts"), leaf(draft, "verifies")])
    all_tests = group(
        draft,
        "all",
        [
            either,
            leaf(draft, "the registrar"),
            leaf(draft, "the application"),
            (not_during_review, (qualifier,)),
        ],
        excerpts=(guard_text,),
    )
    effect = draft.node("effect", effect_text, value="permit")
    rule = guarded(draft, all_tests, effect, (effect_text,))
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        ground_proposal(selection, draft.proposal(selection, rule))


@pytest.mark.parametrize("shared", [True, False])
@pytest.mark.parametrize("mutation", [False, True])
def test_grounding_uses_layout_to_keep_lettered_qualifiers_on_their_own_actions(
    shared, mutation
):
    power = "An enforcement officer may"
    condition = "the recorder is present"
    first = "record the interview and its transcript"
    second = "retain a copy"
    if shared:
        source_text = (
            f"{power} —\r\n\t(a) {first}; or\r\n\t(b) {second},\r\nif {condition}."
        )
    else:
        source_text = (
            f"{power} —\r\n\t(a) {first} if {condition}; or\r\n\t(b) {second}."
        )
    selection = prepare_selection(ingest_source("selection", source_text.encode()))
    draft = Draft()
    roots = []
    for i, action in enumerate((first, second)):
        effect = draft.node("effect", action, value="permit", excerpts=(power, action))
        guarded_action = (shared or i == 0) if not mutation else i == 1
        if guarded_action:
            test = (draft.node("atom", condition), ("if " + condition,))
            roots.append(guarded(draft, test, effect, (power, action)))
        else:
            roots.append(effect)
    proposal = draft.proposal(selection, *roots)
    if mutation:
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*own paragraphs"):
            ground_proposal(selection, proposal)
    else:
        assert ground_proposal(selection, proposal).artifact.status == "interpreted"


def test_rule_render_keeps_disjunctive_actions_and_the_dedented_guard():
    text = "The officer may —\n  (a) retain the form; or\n  (b) submit the form,\nif the hearing is closed."
    analysis = analyze(text.encode())
    artifact = analysis.validated.artifact
    assert artifact.status == "interpreted"
    root = next(n for n in artifact.nodes if n.id == artifact.roots[0])
    effect = next(n for n in artifact.nodes if isinstance(n, Effect))
    assert isinstance(root, Conditional)
    (source,) = artifact.sources
    assert [source.recover_text(a) for a in root.condition.anchors] == [
        "if the hearing is closed"
    ]
    assert [source.recover_text(a) for a in effect.anchors] == [
        "The officer may",
        "(a) retain the form; or\n  (b) submit the form",
    ]


@pytest.mark.parametrize("layout", ["inline", "crlf"])
@pytest.mark.parametrize("scope", ["shared", "local"])
def test_alternative_tests_keep_qualifier_on_its_expected_paths(layout, scope):
    first, second = "a monitor flashes", "a cable snaps"
    criterion = "the enclosure is open"
    effect_text = "a supervisor must not unlock the café door"
    first_written = first + (f" while {criterion}" if scope == "local" else "")
    choice = (
        f"if either (a) {first_written} or (b) {second}"
        if layout == "inline"
        else f"if either—\r\n  (a) {first_written}; or\r\n  (b) {second}"
    )
    lead = f"While {criterion}, " if scope == "shared" else ""
    text = f"{lead}{effect_text} {choice}."
    result = analyze(text.encode()).validated.artifact
    assert result.status == "interpreted"
    assert next(n for n in result.nodes if isinstance(n, Effect)).mode == "prohibit"
    root = next(n for n in result.nodes if n.id == result.roots[0])
    assert isinstance(root, Conditional)
    nodes = {n.id: n for n in result.nodes}
    condition = nodes[root.condition.to]
    assert isinstance(condition, All if scope == "shared" else Any)
    selection = prepare_selection(result.sources[0])
    for style in ("complete", "omitted", "misattached"):
        draft = Draft()
        a, b = leaf(draft, first), leaf(draft, second)
        if (scope, style) in {("shared", "misattached"), ("local", "complete")}:
            a = group(draft, "all", [a, leaf(draft, criterion)])
        elif scope == "local" and style == "misattached":
            b = group(draft, "all", [b, leaf(draft, criterion)])
        guard = group(draft, "any", [a, b], excerpts=(choice,))
        if scope == "shared" and style == "complete":
            guard = group(
                draft,
                "all",
                [leaf(draft, criterion), guard],
                excerpts=(lead[:-2], choice),
            )
        effect = draft.node("effect", effect_text, value="prohibit")
        conditional = guarded(draft, guard, effect, (effect_text,))
        proposal = draft.proposal(selection, conditional)
        if style == "complete":
            assert ground_proposal(selection, proposal).artifact.status == "interpreted"
        else:
            with pytest.raises(
                CompilerError, match="EVIDENCE_SCOPE.*alternative condition"
            ):
                ground_proposal(selection, proposal)


def test_mixed_connectives_withhold_unresolved_attachments():
    effect_text = "The guard may close the gate"
    condition = "if a truck arrives or a latch breaks and the door is open"
    text = f"{effect_text} {condition}."
    artifact = analyze(text.encode()).validated.artifact
    assert artifact.status == "ambiguous"
    (issue,) = artifact.nodes
    assert isinstance(issue, Issue)
    assert "which tests form an alternative" in issue.reason
    selection = prepare_selection(artifact.sources[0])
    draft = Draft()
    guard = leaf(draft, condition)
    effect = draft.node("effect", effect_text, value="permit")
    rule = guarded(draft, guard, effect, (effect_text,))
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*unresolved combination"):
        ground_proposal(selection, draft.proposal(selection, rule))
