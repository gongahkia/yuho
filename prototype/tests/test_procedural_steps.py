import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rules import RulesExtractor
from yuho.source import ingest_source


def targets(result, kind):
    labels = {n["id"]: n["label"] for n in result.source_map["nodes"]}
    return [
        (labels[e["source"]], labels[e["target"]])
        for e in result.source_map["edges"]
        if e["kind"] == kind
    ]


_GUARD = "If the inspector has reason to believe that the return is held there and requests it"
_FOLLOW = "If a copy cannot be obtained under subsection (1)"
_NOTICE = "After stating the purpose of the request and giving notice"
_ACTOR = "the inspector who is unable to obtain a copy"
_PURPOSE = "for the purposes of subsection (2)"


def test_a_fallback_permission_depends_on_an_unsuccessful_request():
    first = f"{_GUARD}, any person who keeps the register must allow access to it and provide a copy."
    second = f"{_FOLLOW}, it is lawful for the inspector to inspect the original."
    third = f"{_NOTICE}, {_ACTOR} may, {_PURPOSE}, make a copy or use any other reasonable means to record the entries."
    raw = f"(1) {first}\n(2) {second}\n(3) {third}".encode()
    result = analyze(raw)
    assert result.validated.artifact.status == "interpreted"
    assert [b for _, b in targets(result, "when")] == [_GUARD, _FOLLOW]
    assert [b for _, b in targets(result, "after")] == [_NOTICE]
    assert [b for _, b in targets(result, "purpose")] == [_PURPOSE]
    assert len(targets(result, "scope_note")) == 1
    assert "allow access" in result.diagram and "provide a copy" in result.diagram
    assert "it is lawful" in result.diagram
    assert any(_ACTOR in n["label"] for n in result.source_map["nodes"])
    assert len(targets(result, "refers_to")) == 2


def test_lodgement_deadline_dispatch_deadline_and_receipt_are_distinct():
    raw = (
        b"(1) An applicant who disputes a fee may lodge a notice with the clerk "
        b"within ten days after service of the invoice.\n"
        b"(2) By noon on the day after lodgement the clerk must send a copy to the tribunal.\n"
        b"(3) On receiving a copy the tribunal must fix a date and give each party notice."
    )
    result = analyze(raw)
    filing, dispatch = targets(result, "deadline")
    assert "applicant" in filing[0] and "within ten days" in filing[1]
    assert "clerk" in dispatch[0] and dispatch[1].startswith("By noon")
    assert targets(result, "on_receipt") == [
        ("(3) REQUIRE: the tribunal must", "On receiving a copy")
    ]


@pytest.mark.parametrize("space", [" ", "\r\n", "\u00a0"])
def test_an_application_inserted_after_the_modal_belongs_to_the_board(space):
    context = "At the hearing of an appeal"
    power = "the board may"
    application = "on the application of a party"
    action = "adjourn the hearing for a site visit."
    next_rule = f"No visit may take{space}place until the parties have been heard."
    text = f"{context}, {power}, {application}, {action} {next_rule}"
    result = analyze(text.encode())
    assert targets(result, "on_application") == [(f"PERMIT: {power}", application)]
    assert targets(result, "until") == [
        ("PROHIBIT: No visit may", "until the parties have been heard.")
    ]
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    terms = (power, action)
    effect = draft.node("effect", power, value="permit", excerpts=terms)
    root = guarded(
        draft,
        leaf(draft, context),
        effect,
        terms,
        excerpts=(text.split(". ")[0] + ".",),
    )
    prohibition = draft.node("effect", next_rule, value="prohibit")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*application of a party"):
        ground_proposal(selection, draft.proposal(selection, root, prohibition))


@pytest.mark.parametrize(
    "scope", ["within the district", "within two miles of the office"]
)
def test_geographical_limits_are_not_deadlines(scope):
    raw = (
        f"The officer must serve a copy {scope}. "
        "On receiving a copy the clerk must file the record."
    ).encode()
    result = analyze(raw)
    assert not targets(result, "deadline")
    assert any(scope in outcome for _, outcome in targets(result, "action"))


@pytest.mark.parametrize(
    "actor",
    ["the notice says the board", "the machine", "the report states that the court"],
)
def test_a_report_or_mechanical_possibility_cannot_supply_a_permission(actor):
    text = (
        f"If the flag is shown, {actor} may open the gate. The clerk must file a copy."
    )
    assert "PERMIT:" not in analyze(text.encode()).diagram


@pytest.mark.parametrize("modal,mode", [("may", "permit"), ("must", "require")])
def test_a_report_without_that_cannot_grant_a_power_or_impose_a_duty(modal, mode):
    report = f"the notice says the board {modal} open the gate"
    raw = f"If the flag is shown, {report}. The clerk must file a copy.".encode()
    view = analyze(raw)
    assert f"STATE: {report}" in view.diagram
    assert "REQUIRE: The clerk must file a copy" in view.diagram
    selection = prepare_selection(ingest_source("selection", raw))
    proposal = RulesExtractor().propose(selection)
    changes = tuple(
        n.model_copy(update={"value": mode})
        if n.kind == "effect" and n.value == "state"
        else n
        for n in proposal.nodes
    )
    with pytest.raises(CompilerError, match="EVIDENCE_"):
        ground_proposal(selection, proposal.model_copy(update={"nodes": changes}))
