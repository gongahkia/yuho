"""Identify the bearer, standard of care, result and the period it governs."""

import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.source import ingest_source


def _relationships(text):
    raw = text.encode()
    view = analyze(raw)
    nodes = {n["id"]: n for n in view.source_map["nodes"]}

    def words(item):
        return tuple(raw[a["start"] : a["end"]].decode() for a in item["anchors"])

    return [
        (words(nodes[e["source"]]), e["kind"], words(nodes[e["target"]]), words(e))
        for e in view.source_map["edges"]
    ]


@pytest.mark.parametrize("space", [" ", "\r\n", "\u00a0"])
@pytest.mark.parametrize(
    "initial",
    ["", "If the market is closed", "Where a permit has expired and the space vacated"],
)
@pytest.mark.parametrize(
    "force,relation",
    [
        ("must ensure that", "required_result"),
        ("shall secure that", "required_result"),
        ("is required to ensure that", "required_result"),
        ("must take all reasonable steps to ensure that", "aim"),
        ("shall take practicable measures to secure that", "aim"),
    ],
)
def test_a_persons_qualification_and_a_results_period_have_different_owners(
    space, initial, force, relation
):
    actor = "A café proprietor"
    restriction = "who was the holder immediately before the permit expired"
    result = "the doors and windows are secured"
    period = "for a period of at least nine days"
    event = "after the date on which the permit expired."
    clause = f"{actor} {restriction} {force} {result} {period} {event}"
    offence = "A person who breaches subsection (2A) commits an offence and is liable on conviction to a fine of $50."
    first = f"{initial}, {clause}" if initial else clause
    raw = f"(2A) {first} (3) {offence}".replace(" ", space)
    edges = _relationships(raw)

    def link(left, name, right):
        start = (left.replace(" ", space),)
        end = (right.replace(" ", space),)
        assert (start, name, end, end) in edges

    if initial:
        link(force, "when", initial)
    link(force, "who", actor)
    link(actor, "qualification", restriction)
    link(force, relation, result)
    link(result, "duration", period)
    link(period, "reference_event", event)
    assert not any(
        r == ("aim" if relation == "required_result" else "required_result")
        for _, r, _, _ in edges
    )
    [(finding, _, target, cue)] = [e for e in edges if e[1] == "breach_of"]
    assert finding == ("commits an offence".replace(" ", space),)
    assert target == (force.replace(" ", space),)
    assert cue == ("breaches subsection (2A)".replace(" ", space),)


@pytest.mark.parametrize(
    "result",
    [
        "the emergency exit remains accessible.",
        "the recording is not destroyed.",
        "the licensee holds a receipt.",
        "all members are present.",
    ],
)
def test_the_embedded_subject_is_not_given_a_separate_duty(result):
    stem = "The steward must ensure that "
    rows = _relationships(stem + result)
    assert [(a, b) for a, k, b, _ in rows if k == "required_result"] == [
        (("must ensure that",), (result,))
    ]
    assert [b for _, k, b, _ in rows if k == "who"] == [("The steward",)]


@pytest.mark.parametrize(
    "start",
    [
        "The reply states that the manager must",
        "A deputy who believes the porter must",
        "A custodian may",
        "The keeper must not",
        "No keeper must",
        "A witness says a clerk shall",
        "Every carrier must certify that a porter must",
        "A tenant who may",
    ],
)
def test_a_nested_or_negative_obligation_is_not_a_direct_result_duty(start):
    rows = _relationships(f"{start} ensure that the goods are marked for seven days.")
    assert not any(k in {"required_result", "aim"} for _, k, _, _ in rows)


def test_a_period_after_multiple_predicates_is_left_open_at_the_result():
    actions = "the counters are watched and the doors are closed"
    limit = "for two weeks after the order."
    rows = _relationships(f"The steward must ensure that {actions} {limit}")
    whole = (f"{actions} {limit}",)
    assert (("must ensure that",), "required_result", whole, whole) in rows
    assert any(
        a == whole and k == "scope_note" and q == (limit,) for a, k, _, q in rows
    )
    assert not any(k == "duration" for _, k, _, _ in rows)


@pytest.mark.parametrize(
    "lost",
    ["immediately", "take reasonable steps to", "after the last day of the inquiry"],
)
@pytest.mark.parametrize("owner", ["effect", "then", "both"])
def test_qualification_is_preserved_on_both_the_duty_and_its_incoming_link(lost, owner):
    when = "Where the inquiry is closed"
    words = "a person who acted immediately before closure must take reasonable steps to ensure that a record is kept for one month after the last day of the inquiry."
    whole = f"{when}, {words}"
    sel = prepare_selection(ingest_source("selection", whole.encode()))

    def submit(cut):
        d = Draft()
        fragments = tuple(s.strip() for s in words.split(lost) if s.strip(". "))
        outcome = d.node(
            "effect",
            words,
            value="require",
            excerpts=fragments if cut and owner != "then" else (words,),
        )
        root = guarded(
            d,
            leaf(d, when),
            outcome,
            fragments if cut and owner != "effect" else (words,),
            excerpts=(whole,),
        )
        return ground_proposal(sel, d.proposal(sel, root))

    submit(False)
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE"):
        submit(True)


@pytest.mark.parametrize(
    "result",
    [
        "a pass which is valid for two months from the visit is presented.",
        "the holder who is away for three weeks after the meeting is notified.",
        "the tablets are covered for two days from receipt and the crate is sealed.",
        "one notice is visible for five days after filing or a copy is supplied.",
    ],
)
def test_a_period_inside_another_description_does_not_time_the_whole_goal(result):
    rows = _relationships("Each keeper shall ensure that " + result)
    assert [b for _, k, b, _ in rows if k == "required_result"] == [(result,)]
    assert not any(k in {"duration", "reference_event"} for _, k, _, _ in rows)


@pytest.mark.parametrize(
    "report",
    [
        "was informed the visitor",
        "had stated the holder",
        "suspects the operator",
        "was told an inspector",
        "claims the guard",
    ],
)
def test_a_relative_that_may_report_an_instruction_does_not_set_its_bearer(report):
    rows = _relationships(
        f"Any steward who {report} must ensure that the door is secure."
    )
    assert not any(k in {"required_result", "aim"} for _, k, _, _ in rows)


@pytest.mark.parametrize(
    "fragment",
    ["is closed.", "the door is.", "the door is locked for two days after the."],
)
def test_a_result_needs_its_own_subject_and_complete_predicate(fragment):
    rows = _relationships("The registrar must ensure that " + fragment)
    assert not any(k in {"required_result", "aim"} for _, k, _, _ in rows)


def test_a_period_in_a_restriction_is_not_the_period_of_the_result():
    relative = "who has kept the code for three days before the inspection"
    state = "the list remains readily available"
    text = f"An official {relative} must take precautions to ensure that {state} for two months after the inspection."
    rows = _relationships(text)
    assert [b for _, k, b, _ in rows if k == "qualification"] == [(relative,)]
    assert [b for _, k, b, _ in rows if k == "duration"] == [("for two months",)]
    assert [b for _, k, b, _ in rows if k == "aim"] == [(state,)]
