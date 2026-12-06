import pytest
from yuho.diagnostics import CompilerError
from yuho.extract import _resolve_candidate, prepare_selection
from yuho.group_evidence import check_group_evidence
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rule_draft import test_group as group
from yuho.source import ingest_source


def verify(text, build, effect="the clerk must enter the order", mode="require"):
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)
    draft = Draft()
    test = build(draft)
    if text.startswith("If "):
        key, _ = test
        test = (key, (text.partition(",")[0],))
    outcome = draft.node("effect", effect, value=mode)
    rule = guarded(draft, test, outcome, (effect,))
    validated, _ = _resolve_candidate(
        selection, draft.proposal(selection, rule), excluded=()
    )
    check_group_evidence(validated.artifact, source)


def pair(first, second, kind):
    def build(draft):
        return group(draft, kind, [leaf(draft, first), leaf(draft, second)])

    return build


@pytest.mark.parametrize("gap", [" ", "\r\n", "\u00a0"])
def test_explicit_finite_conditions_keep_the_source_connective(gap):
    first, second = "the café is closed", "the hall is open"
    text = f"If {first}{gap}or {second}, the clerk must enter the order."
    verify(text, pair(first, second, "any"))
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        verify(text, pair(first, second, "all"))


def test_unmentioned_material_test_is_not_covered_by_the_group_heading():
    a, b, c = "the seal is broken", "the mark is present", "the notice is expired"
    wording = f"{a} or {b} or {c}"

    def build(draft):
        return group(
            draft, "any", [leaf(draft, a), leaf(draft, b)], excerpts=(wording,)
        )

    with pytest.raises(CompilerError, match="GROUP_SCOPE_UNVERIFIED"):
        verify(f"If {wording}, the clerk must enter the order.", build)


def test_forwarded_membership_link_cannot_borrow_a_sibling():
    a, b = "the seal is broken", "the mark is present"

    def build(draft):
        member, _ = leaf(draft, a)
        return group(draft, "any", [(member, (a, b)), leaf(draft, b)])

    with pytest.raises(CompilerError, match="GROUP_SCOPE_UNVERIFIED.*membership"):
        verify(f"If {a} or {b}, the clerk must enter the order.", build)


@pytest.mark.parametrize(
    "prefix", ["the officer believes that ", "the officer suspects "]
)
def test_embedded_disjunction_does_not_become_two_independent_findings(prefix):
    a, b = "the seal is broken", "the mark is present"
    text = f"If {prefix}{a} or {b}, the clerk must enter the order."
    with pytest.raises(CompilerError, match="GROUP_SCOPE_UNVERIFIED|EVIDENCE_SCOPE"):
        verify(text, pair(prefix + a, b, "any"))


def test_wrong_effect_cannot_take_a_valid_group_from_the_previous_sentence():
    a, b = "the seal is broken", "the mark is present"
    text = f"If {a} or {b}, the clerk must enter the order. The officer must copy the notice."
    with pytest.raises(CompilerError, match="GROUP_SCOPE_UNVERIFIED|EVIDENCE_SCOPE"):
        verify(text, pair(a, b, "any"), "The officer must copy the notice")


@pytest.mark.parametrize("place", ["common", "first-only"])
def test_relative_conduct_keeps_the_adverbial_test_on_every_route(place):
    actor = "Every officer"
    standard = "knowingly and wilfully"
    obj = "the record"
    outcome = "commits an offence"
    source = f"{actor} who {standard} seals or marks {obj} {outcome}."

    def build(draft):
        checks = pair("knowingly", "wilfully", "all")(draft)
        acts = []
        for head in ("seals", "marks"):
            words = (actor, head, obj)
            acts.append((draft.node("atom", head, excerpts=words), words))
        if place == "common":
            return group(draft, "all", [checks, group(draft, "any", acts)])
        return group(draft, "any", [group(draft, "all", [checks, acts[0]]), acts[1]])

    if place == "common":
        verify(source, build, outcome, "state")
    else:
        with pytest.raises(
            CompilerError, match="GROUP_SCOPE_UNVERIFIED|EVIDENCE_SCOPE"
        ):
            verify(source, build, outcome, "state")


@pytest.mark.parametrize(
    "brackets,change", [(True, False), (True, True), (False, False)]
)
def test_nested_mixed_connectives_need_a_boundary(brackets, change):
    a, b, c = "the door is open", "the seal is broken", "the alarm is set"
    inner = f"({b} or {c})" if brackets else f"{b} or {c}"
    text = f"If {a} and {inner}, the clerk must enter the order."

    def build(draft):
        left, middle, right = [leaf(draft, s) for s in (a, b, c)]
        if change:
            return group(draft, "any", [group(draft, "all", [left, middle]), right])
        return group(draft, "all", [left, group(draft, "any", [middle, right])])

    if brackets and not change:
        verify(text, build)
    else:
        with pytest.raises(
            CompilerError, match="GROUP_SCOPE_UNVERIFIED|EVIDENCE_SCOPE"
        ):
            verify(text, build)


def test_copying_a_decision_maker_onto_both_arms_cannot_distribute_a_finding():
    prefix, a, b = "the officer suspects", "the seal is broken", "the alarm is set"
    text = f"If {prefix} {a} or {b}, the clerk must enter the order."

    def build(draft):
        members = []
        for condition in (a, b):
            words = (prefix, condition)
            members.append((draft.node("atom", condition, excerpts=words), words))
        return group(draft, "any", members)

    with pytest.raises(CompilerError, match="GROUP_SCOPE_UNVERIFIED|EVIDENCE_SCOPE"):
        verify(text, build)


@pytest.mark.parametrize("binder", ["the officer suspects", "the officer decides that"])
def test_grounding_and_rules_preserve_a_disjunction_under_an_embedded_finding(binder):
    from yuho.extract import ground_proposal
    from yuho.rules import RulesExtractor

    left = f"{binder} the seal is broken"
    right = "the alarm is set"
    whole = f"{left} or {right}"
    action = "the clerk must enter the order"
    source = ingest_source("selection", f"If {whole}, {action}.".encode())
    selection = prepare_selection(source)
    draft = Draft()
    split = pair(left, right, "any")(draft)
    result = draft.node("effect", action, value="require")
    rule = guarded(draft, (split[0], (f"If {whole}",)), result, (action,))
    for proposal in (
        RulesExtractor().propose(selection),
        draft.proposal(selection, rule),
    ):
        artifact = ground_proposal(selection, proposal).artifact
        assert not any(node.kind in {"any", "all"} for node in artifact.nodes)
        (guard,) = (node for node in artifact.nodes if node.kind == "atom")
        assert tuple(source.recover_text(a) for a in guard.anchors) in {
            (whole,),
            (f"If {whole}",),
        }
        assert any(
            node.kind == "effect" and node.mode == "require" for node in artifact.nodes
        )


@pytest.mark.parametrize(
    "actor,admit",
    [
        ("Every officer", True),
        ("Any person other than one", False),
        ("Every supervisor of a clerk", False),
    ],
)
def test_shared_relative_bearer_must_be_unambiguous(actor, admit):
    from yuho.extract import ground_proposal
    from yuho.rules import RulesExtractor

    obj, action = "the record", "commits an offence"
    guard = f"{actor} who seals or marks {obj}"
    source = ingest_source("selection", f"{guard} {action}.".encode())
    selection = prepare_selection(source)
    draft = Draft()
    arms = []
    for verb in ("seals", "marks"):
        words = (actor, verb, obj)
        arms.append((draft.node("atom", verb, excerpts=words), words))
    split, _ = group(draft, "any", arms)
    effect = draft.node("effect", action, value="state")
    root = guarded(draft, (split, (guard,)), effect, (action,))
    replay = ground_proposal(selection, draft.proposal(selection, root)).artifact
    assert any(n.kind == "any" for n in replay.nodes) == admit
    if not admit:
        normal = ground_proposal(
            selection, RulesExtractor().propose(selection)
        ).artifact
        for artifact in (normal, replay):
            assert not any(n.kind in {"any", "all"} for n in artifact.nodes)
            assert any(
                n.kind == "issue"
                or n.kind == "atom"
                and source.recover_text(n.anchors[0]) == guard
                for n in artifact.nodes
            )


@pytest.mark.parametrize(
    "clipped", ["is a", "has no", "is neither", "has never", "is not the"]
)
def test_incomplete_finite_branch_is_withheld(clipped):
    from yuho.extract import ground_proposal
    from yuho.rules import RulesExtractor

    left, right = f"the café {clipped}", "the hall is open"
    action = "the clerk must enter the order"
    cue = f"If {left} or {right}"
    source = ingest_source("selection", f"{cue}, {action}.".encode())
    selection = prepare_selection(source)
    draft = Draft()
    split, _ = pair(left, right, "any")(draft)
    effect = draft.node("effect", action, value="require")
    root = guarded(draft, (split, (cue,)), effect, (action,))
    for proposal in (
        draft.proposal(selection, root),
        RulesExtractor().propose(selection),
    ):
        artifact = ground_proposal(selection, proposal).artifact
        assert [n.kind for n in artifact.nodes] == ["issue"]


def test_uncertain_first_root_cannot_hide_an_opposite_connective():
    a, b, c, d = (
        "the seal is broken",
        "the café is open",
        "the hall is closed",
        "the alarm is set",
    )
    act1, act2 = "the clerk must enter the order", "the officer must sign the notice"
    cue1, cue2 = f"If {a} or {b}", f"If {c} and {d}"
    source = ingest_source("selection", f"{cue1}, {act1}. {cue2}, {act2}.".encode())
    selection = prepare_selection(source)
    draft = Draft()
    first = group(
        draft, "any", [leaf(draft, a), leaf(draft, b)], excerpts=(f"{a} or {b}",)
    )
    r1 = guarded(
        draft, (first[0], (cue1,)), draft.node("effect", act1, value="require"), (act1,)
    )
    second = group(
        draft, "all", [leaf(draft, c), leaf(draft, d)], excerpts=(f"{c} and {d}",)
    )
    r2 = guarded(
        draft,
        (second[0], (cue2,)),
        draft.node("effect", act2, value="require"),
        (act2,),
    )
    result, _ = _resolve_candidate(selection, draft.proposal(selection, r1, r2))
    from yuho.ast import Any

    nodes = []
    for node in result.artifact.nodes:
        if node.id == first[0]:
            node = node.model_copy(update={"anchors": node.members[0].anchors})
        elif node.id == second[0]:
            node = Any(
                kind="any", id=node.id, anchors=node.anchors, members=node.members
            )
        nodes.append(node)
    changed = result.artifact.model_copy(update={"nodes": tuple(nodes)})
    with pytest.raises(CompilerError, match="GROUP_SCOPE_UNVERIFIED"):
        check_group_evidence(changed, source, verified=frozenset({second[0]}))
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*connective"):
        check_group_evidence(changed, source)
