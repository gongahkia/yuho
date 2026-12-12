import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source
from yuho.written_provisions import written_provisions


def _relations(raw, relation):
    mapping = analyze(raw).source_map
    names = {n["id"]: n["label"] for n in mapping["nodes"]}
    return [
        (
            names[e["source"]],
            names[e["target"]],
            [raw[a["start"] : a["end"]].decode() for a in e["anchors"]],
        )
        for e in mapping["edges"]
        if e["kind"] == relation
    ]


@pytest.mark.parametrize("space", [" ", "\r\n", "\u00a0"])
def test_repeat_order_preserves_both_tests_and_discretion(space):
    first = "When a licensee is convicted of a breach of the permit"
    second = (
        "If the licensee has been convicted of that offence in the preceding six months"
    )
    third = "if satisfied that the child would otherwise be without shelter."
    raw = space.join(
        [
            f"{first}, the tribunal must order payment of costs.",
            f"{second}, the tribunal must also revoke the licence.",
            f"The tribunal may defer revocation {third}",
        ]
    ).encode()
    one = "REQUIRE: the tribunal must"
    two = "REQUIRE: the tribunal must also"
    three = "PERMIT: The tribunal may"
    assert _relations(raw, "on_conviction") == [(one, first, [first])]
    assert _relations(raw, "when") == [(two, second, [second])]
    assert _relations(raw, "additional_order") == [(one, two, ["also"])]
    assert _relations(raw, "assessment") == [(three, third, [third])]
    assert (three, "defer revocation", ["defer revocation"]) in _relations(
        raw, "action"
    )


@pytest.mark.parametrize(
    "prefix",
    ["Unless an extension would delay the hearing", "Unless the fee is waived"],
)
def test_leading_exception_qualifies_the_second_step_only(prefix):
    verdict = "on the conviction of an operator for breach of a licence."
    order = f"{prefix}, the registrar shall exclude the operator from the café"
    condition = "if the business was carried on at night."
    first = "The licence shall be cancelled"
    raw = f"(1) {first} {verdict}\n(2) {order} {condition}".encode()
    head = "(2) REQUIRE: the registrar shall"
    assert _relations(raw, "on_conviction") == [
        (f"(1) REQUIRE: {first}", verdict, [verdict])
    ]
    assert _relations(raw, "exception") == [(head, prefix, [prefix])]
    assert _relations(raw, "when") == [(head, condition, [condition])]
    ((_, question, anchors),) = _relations(raw, "scope_note")
    assert "conviction" in question
    assert anchors == [verdict, "the operator"]
    selection = prepare_selection(ingest_source("selection", raw))

    def replay(outcome, guard):
        draft = Draft()

        def clause(event, action):
            c = draft.node("atom", event)
            e = draft.node("effect", action, value="require")
            node = draft.node(
                "conditional",
                first + " " + verdict if event == verdict else order + " " + condition,
            )
            draft.link(node, "when", c, event)
            draft.link(node, "then", e, action)
            return node

        return ground_proposal(
            selection,
            draft.proposal(selection, clause(verdict, first), clause(guard, outcome)),
        )

    replay(order, condition)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*Unless"):
        replay(order.split(", ")[1], condition)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*at night"):
        replay(order, condition.removesuffix(" at night."))


def test_prior_order_in_another_case_does_not_establish_cumulative_force():
    raw = (
        b"When a seller is convicted of fraud, the court shall order repayment. "
        b"If the buyer is convicted of theft, the judge must also suspend the permit."
    )
    assert len(_relations(raw, "on_conviction")) == 2
    assert not _relations(raw, "additional_order")


def test_counterfactual_is_not_a_separate_power():
    raw = (
        b"The board must retain the register. "
        b"The board may close the office if satisfied that the archive would otherwise suffer damage."
    )
    assert _relations(raw, "assessment")[0][:2] == (
        "PERMIT: The board may",
        "if satisfied that the archive would otherwise suffer damage.",
    )
    assert not _relations(raw, "otherwise")


@pytest.mark.parametrize(
    "event",
    [
        "the officer believes that the trader is convicted of theft",
        "the officer is satisfied that a buyer is convicted of an offence",
        "no dealer is convicted of the offence",
    ],
)
def test_an_embedded_or_negated_conviction_is_not_the_trigger(event):
    raw = f"If {event}, the court shall order an inquiry. The clerk must retain the file.".encode()
    assert not _relations(raw, "on_conviction")


def test_aggregate_ceiling_belongs_to_the_complete_leading_condition():
    guard = "Where several claims made by a single filer are joined"
    raw = f"{guard}, the total charge must not exceed ten units. The board must retain the fee schedule.".encode()
    head = "PROHIBIT: the total charge must not"
    assert _relations(raw, "when") == [(head, guard, [guard])]
    assert _relations(raw, "ceiling") == [
        (head, "exceed ten units.", ["exceed ten units."])
    ]


@pytest.mark.parametrize(
    "words",
    [
        "The notice says the court may close the shop if satisfied that the roof is unsafe.",
        "The court must determine if the child is eligible.",
        "The tribunal must decide whether to extend the period if the appeal is late.",
        "The officer may cancel the pass only if the key is surrendered.",
        "The court must not make an order as if the claim were abandoned.",
        "The licence shall be cancelled if satisfied that the driver is unfit.",
        "The court may defer the penalty if satisfied that the fine would otherwise be.",
        "The court may defer the penalty if satisfied that.",
        "Unless the clerk is, the board shall suspend a member if the fee is unpaid.",
        "The court must remove the officer if the order is.",
        "The court must direct the vendor to close the stall if the keeper is absent.",
        "The court must order a report on whether a fee is due if the claim is valid.",
        "The cost shall be awarded to the council on conviction of.",
        "The board must cancel the licence if the fee is paid or if the clerk is.",
    ],
)
def test_do_not_invent_a_positive_trigger_or_promote_a_report(words):
    source = ingest_source(
        "selection", f"The registrar must retain the book. {words}".encode()
    )
    assert not any(
        r.condition or any(d.relation == "assessment" for d in r.details)
        for r in written_provisions(source)
        if r.sentence.text == words
    )
