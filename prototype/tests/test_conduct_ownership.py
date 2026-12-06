import pytest

from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, except_when, guarded, leaf
from yuho.rule_draft import test_group as group
from yuho.source import ingest_source


def check(*, shared=True, mutation=None, gap=" ", distinct=False, extra="", join="or"):
    first, second = "marks", "causes to be removed"
    obj = "the café record"
    qualifier = "without the prior consent of the officer"
    consequence = "commits an offence"
    if distinct:
        first += " a seal"
    before = (
        f"who,{gap}{qualifier},{gap}{first} {join} "
        if shared
        else f"who {first} {join},{gap}{qualifier},{gap}"
    )
    text = f"(3) On a request to the clerk, any person {before}{second} {obj} {consequence}.{extra}"
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)
    draft = Draft()
    route1 = (first,) if distinct else (first, obj)
    route2 = (second, obj) if not distinct else (f"{second} {obj}",)
    if mutation == "lost-object" and not distinct:
        route2 = (second,)

    def option(parts):
        return draft.node("atom", parts[0], excerpts=parts), parts

    a, b = option(route1), option(route2)
    condition = leaf(draft, qualifier)
    if mutation == "swapped-edge":
        condition = (condition[0], (first,))
    common = shared != (mutation == "scope")
    kind = "any" if join == "or" else "all"
    if mutation == "connective":
        kind = "all" if kind == "any" else "any"
    if common:
        choice = group(draft, kind, [a, b])
        test = group(draft, "all", [choice, condition])
    else:
        test = group(draft, kind, [a, group(draft, "all", [b, condition])])
    if mutation != "prerequisite":
        test = group(draft, "all", [test, leaf(draft, "On a request to the clerk")])
    outcome = draft.node("effect", consequence, value="state")
    root = guarded(draft, test, outcome, (obj if mutation == "then" else consequence,))
    roots = [root]
    if extra:
        other = extra.strip().rstrip(".")
        effect = draft.node("effect", other, value="require")
        roots.append(
            guarded(draft, leaf(draft, qualifier), effect, (other,))
            if mutation == "borrow"
            else effect
        )
    return ground_proposal(selection, draft.proposal(selection, *roots)).artifact


@pytest.mark.parametrize("shared", [True, False])
@pytest.mark.parametrize("distinct", [True, False])
@pytest.mark.parametrize("gap", [" ", "\r\n\t", "\u00a0"])
def test_qualification_tracks_common_or_local_conduct(shared, distinct, gap):
    assert check(shared=shared, distinct=distinct, gap=gap).status == "interpreted"
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*written conduct"):
        check(shared=shared, distinct=distinct, gap=gap, mutation="scope")


@pytest.mark.parametrize(
    "change", ["connective", "lost-object", "swapped-edge", "then", "prerequisite"]
)
def test_altered_group_and_edges_fail_even_when_source_quotes_are_genuine(change):
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*written conduct"):
        check(mutation=change)


def test_neighbor_cannot_borrow_a_faithfully_represented_consent_guard():
    extra = " The examiner must inspect a copy."
    assert check(extra=extra).status == "interpreted"
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*written conduct"):
        check(extra=extra, mutation="borrow")


@pytest.mark.parametrize(
    "modal,expected", [("may", "permit"), ("must", "require"), ("must not", "prohibit")]
)
def test_local_conduct_keeps_force_on_the_correct_consequence(modal, expected):
    condition = "who, knowing that the seal is broken, marks or removes the record"
    action = f"{modal} collect a fee"
    text = f"Any clerk {condition} {action}."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    for mode in ("state", "require", "permit", "prohibit"):
        draft = Draft()
        root = guarded(
            draft,
            leaf(draft, condition),
            draft.node("effect", action, value=mode),
            (action,),
        )
        proposal = draft.proposal(selection, root)
        if mode == expected:
            assert ground_proposal(selection, proposal).artifact.status == "interpreted"
        else:
            with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*written conduct"):
                ground_proposal(selection, proposal)


def test_reporting_whether_a_condition_holds_keeps_it_inside_the_report():
    clause = "who, without the consent of the registrar, stamps or marks the record"
    effect = "commits an offence"
    text = f"The report must state whether a clerk {clause} {effect}."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    for direct in [True, False]:
        draft = Draft()
        if direct:
            root = draft.node("effect", text, value="require")
            assert (
                ground_proposal(
                    selection, draft.proposal(selection, root)
                ).artifact.status
                == "interpreted"
            )
        else:
            root = guarded(
                draft,
                leaf(draft, clause),
                draft.node("effect", effect, value="state"),
                (effect,),
            )
            with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*written conduct"):
                ground_proposal(selection, draft.proposal(selection, root))


def test_unrelated_exception_cannot_borrow_the_consent_restriction():
    qual = "without written consent"
    conduct = f"who, {qual}, stamps or marks the record"
    effect = "commits an offence"
    other = "The clerk must keep a copy"
    text = f"Any person {conduct} {effect}. {other} unless the file is closed."
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    primary = guarded(
        draft,
        leaf(draft, conduct),
        draft.node("effect", effect, value="state"),
        (effect,),
    )
    target = draft.node("effect", other, value="require")

    changed = except_when(
        draft, target, "unless", leaf(draft, qual), target_evidence=(other,)
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*written conduct"):
        ground_proposal(selection, draft.proposal(selection, primary, changed))


@pytest.mark.parametrize("shared", [True, False])
def test_conjunctive_conduct_keeps_actual_attachment_even_when_both_acts_are_required(
    shared,
):
    assert check(shared=shared, join="and").status == "interpreted"
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        check(shared=shared, join="and", mutation="scope")
