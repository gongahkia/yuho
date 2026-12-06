import pytest
from yuho.assessment_ownership import check_assessment_ownership
from yuho.conduct_ownership import check_conduct_ownership
from yuho.extract import _resolve_candidate, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rule_draft import test_group as group
from yuho.source import ingest_source


def verified(text, draft, root, check):
    source = ingest_source("selection", text.encode())
    selection = prepare_selection(source)
    result, _ = _resolve_candidate(selection, draft.proposal(selection, root))
    return check(result.artifact, source, ())


@pytest.mark.parametrize("extra", [False, True])
def test_local_conduct_grants_only_its_written_group(extra):
    qualifier, first, second, obj = "without consent", "marks", "removes", "a record"
    effect = "commits an offence"
    text = f"A person who, {qualifier}, {first} or {second} {obj} {effect}."
    draft = Draft()
    options = []
    for act in (first, second):
        options.append((draft.node("atom", act, excerpts=(act, obj)), (act, obj)))
    choice = group(draft, "any", options)
    members = [choice, leaf(draft, qualifier)]
    if extra:
        members.append(leaf(draft, "person"))
    scope = group(draft, "all", members)
    root = guarded(draft, scope, draft.node("effect", effect, value="state"), (effect,))
    assert verified(text, draft, root, check_conduct_ownership) == (
        frozenset() if extra else {scope[0], choice[0]}
    )


@pytest.mark.parametrize("unsupported", [False, True])
def test_quoting_entire_proof_in_effect_does_not_attest_a_different_test(unsupported):
    effect = "It is a defence"
    proof = "for the custodian to prove that"
    first, second = "the seal was intact", "the sample was filed"
    text = f"{effect} {proof} — (a) {first}; and (b) {second}."
    draft = Draft()
    scope = group(
        draft,
        "any" if unsupported else "all",
        [leaf(draft, first), leaf(draft, second)],
    )
    action = draft.node("effect", text[:-1], value="state")
    root = guarded(draft, scope, action, (text[:-1],))
    assert verified(text, draft, root, check_assessment_ownership) == (
        frozenset() if unsupported else {scope[0]}
    )
