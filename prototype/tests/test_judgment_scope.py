import pytest
from yuho.analysis import analyze
from yuho.ast import All, Atom, Conditional
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rule_draft import test_group as group
from yuho.source import ingest_source


@pytest.mark.parametrize("gap", [" ", "\r\n  "])
@pytest.mark.parametrize("leading", [True, False])
def test_whole_judgment_has_one_owner_and_exact_source(gap, leading):
    guard = (
        f"if\u00a0the court is satisfied that —{gap}(a) the café is closed; or{gap}"
        "(b) the licence has expired"
    )
    action = "the officer must record the decision"
    text = f"{guard}, {action}." if leading else f"{action} {guard}."
    result = analyze(("7.—(2) " + text).encode())
    artifact = result.validated.artifact
    nodes = {n.id: n for n in artifact.nodes}
    (rule,) = (nodes[root] for root in artifact.roots)
    assert isinstance(rule, Conditional)
    test, effect = nodes[rule.condition.to], nodes[rule.then.to]
    assert isinstance(test, Atom)
    src = artifact.sources[0]
    for anchors, expected in [
        (test.anchors, guard),
        (rule.condition.anchors, guard),
        (effect.anchors, action),
        (rule.then.anchors, action),
    ]:
        assert [src.recover_text(a) for a in anchors] == [expected]
    assert effect.mode == "require"


def test_interruption_stays_outside_the_decision_makers_proposition():
    condition = "If the tribunal is satisfied that — (a) the seal is broken; or (b) the record is missing"
    deadline = "within 7 days after the notice is served"
    result = analyze(
        f"{condition}, the clerk may, {deadline}, file a replacement.".encode()
    )
    artifact = result.validated.artifact
    nodes = {n.id: n for n in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    assert isinstance(rule, Conditional)
    guard = nodes[rule.condition.to]
    assert isinstance(guard, All)
    assert [
        (nodes[m.to].kind, artifact.sources[0].recover_text(m.anchors[0]))
        for m in guard.members
    ] == [
        ("atom", condition),
        ("atom", deadline),
    ]


@pytest.mark.parametrize(
    "change",
    [
        "intact",
        "no-assessor",
        "one-branch",
        "distributed",
        "wrong-when",
        "wrong-then",
        "wrong-force",
        "clipped",
    ],
)
def test_grounding_checks_judgment_on_the_guard_and_links(change):
    effect = "The clerk must refuse the request"
    lead = "the panel has reason to believe that"
    first, last = "the café is closed", "the form is missing"
    assessment = f"{lead} {first} or {last}"
    text = f"22.—(3) {effect} if {assessment}."
    selection = prepare_selection(ingest_source("source", text.encode()))
    draft = Draft()
    if change in {"one-branch", "distributed"}:
        alternatives = [
            (draft.node("atom", first, excerpts=(lead, first)), (lead, first))
        ]
        parts = (lead, last) if change == "distributed" else (last,)
        alternatives.append((draft.node("atom", last, excerpts=parts), parts))
        test = group(draft, "any", alternatives, excerpts=(text,))
    else:
        words = {"no-assessor": f"{first} or {last}", "clipped": f"{lead} {first}"}.get(
            change, assessment
        )
        test = leaf(draft, words)
    mode = "permit" if change == "wrong-force" else "require"
    action = draft.node("effect", effect, value=mode)
    when = (test[0], (last if change == "wrong-when" else text,))
    root = guarded(
        draft,
        when,
        action,
        (first if change == "wrong-then" else effect,),
        excerpts=(text,),
    )
    proposal = draft.proposal(selection, root)
    if change == "intact":
        assert ground_proposal(selection, proposal).artifact.status == "interpreted"
    else:
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*decision-maker"):
            ground_proposal(selection, proposal)


@pytest.mark.parametrize(
    "tail",
    [
        "the records",
        "the gate is",
        "the gate is open or",
        "the file is open and the clerk must return it",
        "the file is closed before the order expires",
    ],
)
def test_unfinished_or_uncertain_judgment_is_withheld(tail):
    artifact = analyze(
        f"The board may issue the certificate if the panel believes that {tail}.".encode()
    ).validated.artifact
    assert all(n.kind == "issue" for n in artifact.nodes)


def test_application_and_local_reference_stay_in_assessed_condition():
    condition = (
        "if it is satisfied, on the application of the custodian — "
        "(a) that the notice has expired under subsection (2); or "
        "(b) that the copy is missing"
    )
    result = analyze(f"(3) The court may reopen the hearing {condition}.".encode())
    artifact = result.validated.artifact
    nodes = {n.id: n for n in artifact.nodes}
    rule = nodes[artifact.roots[0]]
    assert isinstance(rule, Conditional)
    test = nodes[rule.condition.to]
    assert isinstance(test, Atom)
    source = artifact.sources[0]
    assert source.recover_text(test.anchors[0]) == condition
    (mention,) = test.references
    assert source.recover_text(mention.anchors[0]) == "subsection (2)"
