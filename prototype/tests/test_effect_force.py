import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.source import ingest_source


def _pair(claim, expected, *, before=False, guard="", split=False):
    neighbour = "The café has a paved terrace."
    number = "(2)" if before else "(1)"
    sentence = f"{number} {guard}, {claim}" if guard else f"{number} {claim}"
    other = f"{'(1)' if before else '(2)'} {neighbour}"
    lines = [other, sentence] if before else [sentence, other]
    raw = "\r\n".join(lines).encode()
    selection = prepare_selection(ingest_source("selection", raw))

    def replay(mode):
        draft = Draft()
        phrases = tuple(claim.split(" ", 2)) if split else (claim,)
        effect = draft.node("effect", claim, value=mode, excerpts=phrases)
        own = (
            guarded(draft, leaf(draft, guard), effect, phrases, excerpts=(sentence,))
            if guard
            else effect
        )
        extra = draft.node(
            "issue", neighbour, value="unsupported", reason="Legal effect unresolved."
        )
        roots = [extra, own] if before else [own, extra]
        return ground_proposal(selection, draft.proposal(selection, *roots))

    replay(expected)
    for changed in {"permit", "prohibit", "require", "state"} - {expected}:
        with pytest.raises(
            CompilerError, match=r"EVIDENCE_(?:SCOPE|ASSERTION).*force"
        ) as error:
            replay(changed)
        diagnostic = error.value.diagnostics[0]
        if "must remain" in diagnostic.message:
            assert expected in diagnostic.message
            assert diagnostic.node_id == "p1"


@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize("guard", ["", "When the inspection ends"])
@pytest.mark.parametrize(
    "claim,expected",
    [
        ("the board shall be deemed to have received a copy.", "state"),
        ("an operator commits an offence.", "state"),
        ("the certificate is conclusive proof of receipt.", "state"),
        ("the presumption does not apply to an appeal.", "state"),
        ("it is a defence to establish that consent was given.", "state"),
        ("the chairperson may cancel the visit.", "permit"),
        ("the officer conducting the inquiry may recall a witness.", "permit"),
        ("the notice must be returned to its maker within a week.", "require"),
        ("the holder who filed the plan must supply two copies.", "require"),
        ("no extension may be granted on an oral application.", "prohibit"),
        (
            "at a hearing, no statement made in private may be received in evidence.",
            "prohibit",
        ),
        ("in the hearing, no witness shall be examined in private.", "prohibit"),
        ("no later than the first hearing, a copy may be filed.", "permit"),
        ("under the order, the officer with no deputy must be notified.", "require"),
        ("the occupier shall not alter the seal.", "prohibit"),
    ],
)
def test_neighbour_does_not_change_the_force_of_an_outcome(
    claim, expected, before, guard
):
    _pair(claim, expected, before=before, guard=guard)


@pytest.mark.parametrize(
    "claim,expected",
    [
        ("The notice must specify that a witness may leave early.", "require"),
        ("The plan must say that a delegate may sign the ledger.", "require"),
        ("The registrar reports that the board must allow an appeal.", "state"),
        ("The claimant may have been mistaken.", "state"),
        (
            "A person shall be guilty of an offence and shall be liable on conviction to a fine.",
            "state",
        ),
    ],
)
def test_embedded_modals_cannot_supply_the_enclosing_force(claim, expected):
    _pair(claim, expected)


def test_adjacent_excerpts_support_the_same_predicate():
    _pair("Each expert must acknowledge the appointment.", "require", split=True)


@pytest.mark.parametrize(
    "claim,permitted",
    [
        ("The officer receiving the return may inspect the register.", True),
        ("The officer making the inquiry may have been mistaken.", False),
        ("The machine scanning the notice may delay the process.", False),
        ("The chair may postpone the hearing.", True),
        ("The chair may collapse.", False),
        ("The report states the clerk conducting the meeting may attend.", False),
    ],
)
def test_a_qualified_role_alone_does_not_establish_permission(claim, permitted):
    analysis = analyze(claim.encode())
    assert (
        any(n["label"].startswith("PERMIT:") for n in analysis.source_map["nodes"])
        is permitted
    )


@pytest.mark.parametrize(
    "words,force",
    [
        ("A written acknowledgement may be treated as evidence of payment.", "permit"),
        ("An officer is required to record whether a claim is admissible.", "require"),
        ("An official is permitted to ask if a document is relevant.", "permit"),
    ],
)
def test_references_to_an_inner_or_possible_status_do_not_cancel_a_power(words, force):
    extra = "The office opens onto a courtyard."
    selection = prepare_selection(
        ingest_source("selection", f"{words} {extra}".encode())
    )
    draft = Draft()
    root = draft.node("effect", words, value=force)
    other = draft.node(
        "issue", extra, value="unsupported", reason="Legal effect unresolved."
    )
    ground_proposal(selection, draft.proposal(selection, root, other))


@pytest.mark.parametrize(
    "force,mode",
    [
        ("is required to", "require"),
        ("is bound to", "require"),
        ("is not permitted to", "prohibit"),
        ("is authorised to", "permit"),
    ],
)
@pytest.mark.parametrize("report", ["", "The prosecutor says "])
def test_an_instruction_to_report_can_itself_be_reported(force, mode, report):
    head = f"the examiner {force} record"
    content = "whether the café licence is admissible."
    text = f"{report}{head} {content}"
    view = analyze(text.encode())
    links = view.source_map["edges"]
    labels = [n["label"] for n in view.source_map["nodes"]]
    if report:
        assert labels == ["STATE: The prosecutor says", f"{head} {content}"]
        assert [link["kind"] for link in links] == ["reported_words"]
    else:
        assert labels == [f"{mode.upper()}: {head}", content]
        assert [link["kind"] for link in links] == ["content"]
    assert [
        text.encode()[a["start"] : a["end"]].decode() for a in links[0]["anchors"]
    ] == [labels[1]]
    (owner,) = view.validated.artifact.nodes
    assert owner.anchors[0].end == len(text.encode())
    sel = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    result = draft.node("effect", text, value=mode if report else "state")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*legal force"):
        ground_proposal(sel, draft.proposal(sel, result))


def test_each_click_on_a_presumption_fits_inside_its_owning_claim():
    raw = "The court is to presume that the café owner was notified.".encode()
    result = analyze(raw)
    (owner,) = result.validated.artifact.nodes
    (span,) = owner.anchors
    assert result.source_map["edges"]
    for group in ("nodes", "edges"):
        for item in result.source_map[group]:
            for anchor in item["anchors"]:
                assert span.start <= anchor["start"] < anchor["end"] <= span.end


@pytest.mark.parametrize("auxiliary", ["shall be", "is not", "shall not be"])
@pytest.mark.parametrize(
    "status,terms",
    [
        ("immune", "from civil liability for the decision."),
        ("exempt", "from filing a further statement."),
        ("liable", "for damage to the ledger."),
        ("subject to", "personal liability for the debt."),
    ],
)
def test_declaring_or_withdrawing_immunity_is_not_an_instruction(
    auxiliary, status, terms
):
    head = f"The auditor {auxiliary} {status}"
    text = f"{head} {terms}"
    view = analyze(text.encode())
    assert [n["label"] for n in view.source_map["nodes"]] == [f"STATE: {head}", terms]
    selection = prepare_selection(ingest_source("selection", text.encode()))
    for mode in ("require", "prohibit", "permit"):
        draft = Draft()
        root = draft.node("effect", text, value=mode)
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*force.*state"):
            ground_proposal(selection, draft.proposal(selection, root))


def test_positive_ban_on_enforcement_is_still_a_prohibition():
    _pair("A collector shall not enforce personal liability for the debt.", "prohibit")


def test_a_further_exception_to_liability_keeps_its_role():
    view = analyze(
        b"The auditor shall not be subject to liability for damage unless the auditor consents."
    )
    assert {e["kind"] for e in view.source_map["edges"]} == {
        "legal_effect",
        "exception",
    }
    assert [n["label"] for n in view.source_map["nodes"]] == [
        "STATE: The auditor shall not be subject to",
        "liability for damage",
        "unless the auditor consents.",
    ]
