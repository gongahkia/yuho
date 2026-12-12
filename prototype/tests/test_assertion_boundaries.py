import pytest
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.source import ingest_source


def _selection(text):
    return prepare_selection(ingest_source("selection", text.encode()))


@pytest.mark.parametrize("edited", [0, 1])
@pytest.mark.parametrize("separator", [" ", "\r\n", "\u00a0"])
def test_one_branch_cannot_lend_words_to_a_hole_in_another(edited, separator):
    left = "For any inquiry"
    change = "or appeal"
    right = "about a café's licence —"
    lead = separator.join([left, change, right])
    branches = (
        "(a) the original is evidence of entry",
        "(b) the copy is evidence of delivery.",
    )
    text = f"{lead}{separator}{branches[0]}; and{separator}{branches[1]}"
    selection = _selection(text)

    def replay(skip):
        draft = Draft()
        roots = []
        for i, branch in enumerate(branches):
            parts = (left, right, branch) if i == skip else (lead, branch)
            roots.append(draft.node("effect", branch, excerpts=parts, value="state"))
        return ground_proposal(selection, draft.proposal(selection, *roots))

    replay(None)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*or appeal"):
        replay(edited)


@pytest.mark.parametrize(
    "prefix,condition,restriction,effect",
    [
        (
            True,
            "If a claimant applies",
            "before the hearing",
            "the tribunal may grant leave",
        ),
        (
            False,
            "when the holder signs the note",
            "in the clerk's presence",
            "The record becomes final",
        ),
        (
            False,
            "by collecting a levy",
            "without authorisation",
            "A person commits an offence",
        ),
    ],
)
def test_a_complete_parent_does_not_cure_a_truncated_condition(
    prefix, condition, restriction, effect
):
    full = f"{condition} {restriction}"
    words = f"{full}, {effect}" if prefix else f"{effect} {full}"
    next_rule = "The registrar must keep a copy."
    selection = _selection(f"{words}. {next_rule}")

    def replay(guard):
        draft = Draft()
        result = draft.node("effect", effect, value="permit" if prefix else "state")
        root = guarded(draft, leaf(draft, guard), result, (effect,), excerpts=(words,))
        next_root = draft.node("effect", next_rule, value="require")
        return ground_proposal(selection, draft.proposal(selection, root, next_root))

    replay(full)
    with pytest.raises(CompilerError, match=f"EVIDENCE_SCOPE.*{restriction}"):
        replay(condition)


def test_the_start_of_a_qualified_statement_cannot_disappear_at_a_boundary():
    first = "A trader who receives a receipt is a registered trader."
    prefix = "For the purposes of subsection (1),"
    claim = "a person need produce only a copy."
    second = f"{prefix} {claim}"
    selection = _selection(f"(1) {first}\r\n(2) {second}")

    def replay(quoted):
        draft = Draft()
        roots = [draft.node("effect", s, value="state") for s in [first, quoted]]
        return ground_proposal(selection, draft.proposal(selection, *roots))

    replay(second)
    with pytest.raises(
        CompilerError, match="EVIDENCE_SCOPE.*For the purposes of subsection"
    ):
        replay(claim)


def test_a_sibling_after_a_postposed_condition_has_its_own_evidence():
    action = "The notice takes effect"
    trigger = "when the registrar signs"
    separate = "the register is conclusive"
    selection = _selection(f"{action} {trigger}; and {separate}.")
    draft = Draft()
    claim = draft.node("effect", action, value="state")
    rule = guarded(draft, leaf(draft, trigger), claim, (action,))
    next_rule = draft.node("effect", separate, value="state")
    ground_proposal(selection, draft.proposal(selection, rule, next_rule))


@pytest.mark.parametrize("connector", [", ", ", then "])
def test_the_connector_is_not_part_of_the_test(connector):
    guard = "If the register is lost"
    outcome = "the copy is evidence of entry"
    selection = _selection(f"{guard}{connector}{outcome}.")
    draft = Draft()
    claim = draft.node("effect", outcome, value="state")
    rule = guarded(draft, leaf(draft, guard), claim, (outcome,))
    ground_proposal(selection, draft.proposal(selection, rule))
