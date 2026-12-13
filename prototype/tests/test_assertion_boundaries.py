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


@pytest.mark.parametrize(
    "before, left, change, right, mode",
    [
        (
            True,
            "A collector who requests payment",
            "knowing it to be unlawful",
            "commits a separate offence",
            "state",
        ),
        (
            True,
            "Every agent who transfers a share",
            "without written consent",
            "is guilty of an offence",
            "state",
        ),
        (
            False,
            "The chair of the panel may renew the notice",
            "on the application of both parties",
            "if an inquiry is pending",
            "permit",
        ),
        (
            False,
            "A bond is discharged",
            "to the extent of the payment",
            "when the debtor pays",
            "state",
        ),
    ],
)
@pytest.mark.parametrize("change_edge_only", [False, True])
def test_a_parent_cannot_fill_the_space_between_its_two_branches(
    before, left, change, right, mode, change_edge_only
):
    first = "The café log is an official record."
    words = f"{left} {change} {right}."
    selection = _selection(f"(1) {first}\r\n(2) {words}")

    def replay(clip):
        draft = Draft()
        root = draft.node("effect", first, value="state")
        whole = f"{left} {change}"
        link = left if clip else whole
        quote = whole if change_edge_only else link
        effect = draft.node("effect", right if before else quote, value=mode)
        test = draft.node("atom", quote if before else right)
        rule = guarded(
            draft,
            (test, (link if before else right,)),
            effect,
            (right if before else link,),
            excerpts=(words,),
        )
        return ground_proposal(selection, draft.proposal(selection, root, rule))

    replay(False)
    where = "link" if change_edge_only else ""
    with pytest.raises(CompilerError, match=f"EVIDENCE_SCOPE.*{where}.*{change}"):
        replay(True)


@pytest.mark.parametrize(
    "test", ["", "On receipt of the report", "In proceedings before a panel"]
)
@pytest.mark.parametrize(
    "change",
    [
        "on the day specified",
        "to the extent of the allowance",
        "in relation to that sale",
    ],
)
def test_end_of_an_effect_is_checked_with_or_without_a_guard(test, change):
    claim = ("the" if test else "The") + " register proves the amount paid"
    statement = f"{claim} {change}"
    words = (f"{test}, " if test else "") + statement + "."
    other = "The entry is open for inspection."
    selection = _selection(f"12. {words} {other}")

    def replay(quoted):
        draft = Draft()
        node = draft.node("effect", quoted, value="state")
        root = (
            guarded(draft, leaf(draft, test), node, (quoted,), excerpts=(words,))
            if test
            else node
        )
        neighbour = draft.node("effect", other, value="state")
        return ground_proposal(selection, draft.proposal(selection, root, neighbour))

    replay(statement)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*" + change):
        replay(claim)


@pytest.mark.parametrize("join", [" if ", " when ", ", where ", ", then "])
def test_a_structural_cue_can_lie_between_the_leaf_excerpts(join):
    first, second = "The fee becomes payable", "the form is received"
    prefix = join == ", then "
    if prefix:
        first, second = "If the form is received", "the fee becomes payable"
    words = first + join + second + "."
    selection = _selection(words)
    draft = Draft()
    effect = second if prefix else first
    test = first if prefix else second
    node = draft.node("effect", effect, value="state")
    root = guarded(
        draft,
        (
            draft.node("atom", test),
            ((join.strip(", ") + " " + test) if not prefix else test,),
        ),
        node,
        (effect,),
        excerpts=(words,),
    )
    ground_proposal(selection, draft.proposal(selection, root))


@pytest.mark.parametrize("omit", ["at noon", "on business days"])
def test_a_different_unresolved_sentence_does_not_waive_evidence_checks(omit):
    first = "The tally establishes attendance at noon on business days."
    second = "The station might close."
    selection = _selection(f"{first} {second}")

    def replay(*phrases):
        draft = Draft()
        node = draft.node("effect", phrases[0], excerpts=phrases, value="state")
        issue = draft.node(
            "issue", second, value="ambiguous", reason="The legal force is unclear."
        )
        return ground_proposal(selection, draft.proposal(selection, node, issue))

    replay(first)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*" + omit):
        replay(
            *(word.strip() for word in first.rstrip(".").split(omit) if word.strip())
        )


def test_condition_link_may_be_just_the_connective():
    test = "If the building is closed"
    effect = "the ticket is void"
    words = f"{test}, {effect}."
    selection = _selection(words)
    draft = Draft()
    node = draft.node("effect", effect, value="state")
    root = guarded(
        draft, (draft.node("atom", test), ("If",)), node, (effect,), excerpts=(words,)
    )
    ground_proposal(selection, draft.proposal(selection, root))


@pytest.mark.parametrize(
    "connector",
    ["in cases in which", "in a case where", "which is", "that is", "who are"],
)
def test_relative_connectors_are_distinct_from_their_conditions(connector):
    relative = connector.startswith(("which", "that", "who"))
    first = (
        "The benefit is denied to applicants"
        if connector.startswith("who")
        else "No claim arises under a contract"
    )
    end = "not registered" if relative else "the office remains closed"
    sentences = f"{first} {connector} {end}."
    selection = _selection(sentences)
    draft = Draft()
    node = draft.node("effect", first, value="state")
    root = guarded(draft, leaf(draft, end), node, (first,), excerpts=(sentences,))
    ground_proposal(selection, draft.proposal(selection, root))
    altered = Draft()
    claim = altered.node("effect", first, value="state")
    short = end.split(" ", 1)[1]
    missing = guarded(
        altered, leaf(altered, short), claim, (first,), excerpts=(sentences,)
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*" + end.split()[0]):
        ground_proposal(selection, altered.proposal(selection, missing))


def test_literal_alone_cannot_prove_who_must_reproduce_it():
    words = "The assistant must copy the title “A day in June” onto the label."
    selection = _selection(words)
    draft = Draft()
    quoted = draft.node("effect", "A day in June", value="require")
    with pytest.raises(
        CompilerError, match="EVIDENCE_SCOPE.*quoted.*actor.*complete action"
    ):
        ground_proposal(selection, draft.proposal(selection, quoted))


@pytest.mark.parametrize(
    "actor,mode,closing,limit",
    [
        ("the receipt", "state", "is evidence of payment", "only for this application"),
        ("the custodian", "require", "must issue a copy", "within three working days"),
        (
            "the applicant",
            "permit",
            "may recover the deposit",
            "or the value of the goods",
        ),
    ],
)
@pytest.mark.parametrize("clip", ["node", "link", "both"])
@pytest.mark.parametrize("reverse", [True, False])
def test_a_second_outcome_needs_its_own_complete_ending(
    actor, mode, closing, limit, clip, reverse
):
    opening = "When a café closes"
    first = "the return is final"
    guard = "if certified"
    full = f"{closing}\r\n{limit}"
    words = f"{opening}, {first} and {actor}, {guard}, {full}."
    selection = _selection(words)

    def replay(cut):
        draft = Draft()
        result = draft.node("effect", first, value="state")
        one = guarded(draft, leaf(draft, opening), result, (first,), excerpts=(words,))
        node = (actor, closing if cut in ("node", "both") else full)
        link = (actor, closing if cut in ("link", "both") else full)
        outcome = draft.node("effect", actor, excerpts=node, value=mode)
        two = guarded(draft, leaf(draft, guard), outcome, link, excerpts=(words,))
        roots = (two, one) if reverse else (one, two)
        return ground_proposal(selection, draft.proposal(selection, *roots))

    replay(None)
    with pytest.raises(CompilerError, match=f"EVIDENCE_SCOPE.*{limit}") as error:
        replay(clip)
    start = words.encode().index(limit.encode())
    assert f"bytes [{start}, {start + len(limit.encode())})" in str(error.value)
    assert ("consequence link" in str(error.value)) is (clip == "link")


@pytest.mark.parametrize("clip", ["node", "link", "both"])
def test_a_postposed_limit_can_close_a_sentence_with_several_owners(clip):
    first = "The record establishes identity"
    effect = "the entry proves payment"
    condition = "when the buyer signs"
    restriction = "in the seller’s presence"
    full = f"{condition} {restriction}"
    words = f"{first} and {effect} {full}."
    selection = _selection(words)

    def replay(cut):
        draft = Draft()
        other = draft.node("effect", first, value="state")
        claim = draft.node("effect", effect, value="state")
        test = draft.node("atom", condition if cut in ("node", "both") else full)
        when = condition if cut in ("link", "both") else full
        root = guarded(draft, (test, (when,)), claim, (effect,), excerpts=(words,))
        return ground_proposal(selection, draft.proposal(selection, root, other))

    replay(None)
    with pytest.raises(
        CompilerError, match=f"EVIDENCE_SCOPE.*condition.*{restriction}"
    ):
        replay(clip)


def test_a_compact_quotation_keeps_the_end_of_the_last_sentence():
    head = "The pass admits the holder. Admission extends only to the gallery"
    restriction = "named on the pass"
    whole = f"{head} {restriction}"
    selection = _selection(whole + ".")

    def replay(text):
        draft = Draft()
        result = draft.node("effect", text, value="state")
        return ground_proposal(selection, draft.proposal(selection, result))

    replay(whole)
    with pytest.raises(CompilerError, match=f"EVIDENCE_SCOPE.*{restriction}"):
        replay(head)


def test_an_unresolved_ending_is_not_a_missing_piece_of_the_previous_claim():
    first = "The return proves receipt"
    remainder = "a copy might suffice"
    selection = _selection(f"{first}; {remainder}.")
    draft = Draft()
    result = draft.node("effect", first, value="state")
    issue = draft.node(
        "issue", remainder, value="ambiguous", reason="Unclear effect of a copy."
    )
    ground_proposal(selection, draft.proposal(selection, result, issue))


@pytest.mark.parametrize("space", [" ", "\r\n", "\u00a0"])
@pytest.mark.parametrize(
    "left,missing,right,mode",
    [
        ("the receipt is", "only", "evidence of payment", "state"),
        ("the tenant", "who holds the key", "must sign the ledger", "require"),
        ("the renter must", "take reasonable steps to", "secure the door", "require"),
        ("the board may sit for", "at most", "one week", "permit"),
    ],
)
def test_a_link_cannot_drop_words_inside_a_continuous_quotation(
    left, missing, right, mode, space
):
    test = ("When the café", "first", "opens")
    action = (left, missing, right)
    condition = space.join(test)
    result = space.join(action)
    sentence = f"{condition},{space}{result}."
    selection = _selection(sentence)

    def replay(which):
        draft = Draft()
        guard = draft.node("atom", condition)
        effect = draft.node("effect", result, value=mode)
        root = guarded(
            draft,
            (guard, test[::2] if which == "condition" else test),
            effect,
            action[::2] if which == "consequence" else action,
            excerpts=(sentence,),
        )
        ground_proposal(selection, draft.proposal(selection, root))

    replay(None)
    for role, omitted in [("condition", "first"), ("consequence", missing)]:
        with pytest.raises(CompilerError, match=f"EVIDENCE_SCOPE.*{role} link") as e:
            replay(role)
        start = sentence.encode().index(omitted.encode())
        assert (
            f"“{omitted}” at bytes [{start}, {start + len(omitted.encode())})"
            in str(e.value)
        )


@pytest.mark.parametrize("space", [" ", "\u2002", "\r\n"])
@pytest.mark.parametrize("split", [True, False])
def test_an_inserted_condition_can_interrupt_its_own_action(space, split):
    actor = "The clerk"
    test = "if the board agrees"
    result = "may amend the record"
    claim = f"{actor},{space}{test},{space}{result}"
    selection = _selection(claim + ".")
    draft = Draft()
    effect = draft.node("effect", claim, value="permit")
    evidence = ("if the board", "agrees") if split else (test,)
    atom = draft.node("atom", test, excerpts=evidence)
    root = guarded(draft, (atom, evidence), effect, (actor, result), excerpts=(claim,))
    ground_proposal(selection, draft.proposal(selection, root))


def test_an_inserted_condition_does_not_also_account_for_a_time_limit():
    actor = "The clerk may"
    test = "if the board agrees"
    result = "amend the record"
    claim = f"{actor}, {test}, within ten days {result}"
    selection = _selection(claim + ".")
    draft = Draft()
    effect = draft.node("effect", claim, value="permit")
    root = guarded(draft, leaf(draft, test), effect, (actor, result), excerpts=(claim,))
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*link.*within ten days"):
        ground_proposal(selection, draft.proposal(selection, root))
