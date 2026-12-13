import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source
from yuho.written_provisions import written_provisions


def _view(words):
    raw = words.encode()
    result = analyze(raw)
    names = {n["id"]: n["label"] for n in result.source_map["nodes"]}
    return [
        (
            names[e["source"]],
            e["kind"],
            names[e["target"]],
            [raw[a["start"] : a["end"]].decode() for a in e["anchors"]],
        )
        for e in result.source_map["edges"]
    ]


@pytest.mark.parametrize(
    "prefix",
    [
        "In order to contradict the evidence of a party",
        "For the purpose of corroborating the witness’s testimony",
    ],
)
@pytest.mark.parametrize("sep", [" ", "\r\n", "\u00a0"])
def test_proof_is_permitted_for_a_purpose_and_its_conditions_stay_on_the_evidence(
    prefix, sep
):
    subject = "a previous statement of that witness relating to the same incident"
    time = "at the time of the incident"
    authority = "before an authorised examiner"
    words = f"{prefix},{sep}{subject} {time}, or {authority}, may be proved."
    edges = _view(words)
    head = "PERMIT: may be proved"
    assert (head, "purpose", prefix, [prefix]) in edges
    assert (head, "subject", subject, [subject]) in edges
    assert (head, "circumstance", time, [time]) in edges
    assert (head, "alternative", authority, [authority, "or"]) in edges

    selection = prepare_selection(ingest_source("selection", words.encode()))

    def replay(mode):
        d = Draft()
        return ground_proposal(
            selection, d.proposal(selection, d.node("effect", words, value=mode))
        )

    replay("permit")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*may be proved.*permit"):
        replay("require")


def test_a_qualification_shared_by_two_documents_is_not_imposed_by_position():
    guard = "If a letter is alleged to be the work of a particular clerk"
    subject = "the signature or the part said to be in the clerk’s handwriting"
    test = "to be in that clerk’s handwriting."
    exempt = "to any transcript or original to which the register rules apply."
    words = f"(1) {guard}, {subject} must be proved {test}\n(2) This section does not apply {exempt}"
    edges = _view(words)
    head = "(1) REQUIRE: must be proved"
    assert (head, "when", guard, [guard]) in edges
    assert (head, "subject", subject, [subject]) in edges
    assert (head, "required_finding", test, [test]) in edges
    assert (
        "(2) STATE: This section does not apply",
        "excluded_cases",
        exempt,
        [exempt],
    ) in edges
    assert any(
        src == exempt
        and k == "scope_note"
        and "both" in to
        and anchors == ["to which the register rules apply."]
        for src, k, to, anchors in edges
    )


@pytest.mark.parametrize("relation", ["is on", "rests with", "lies upon", "falls on"])
def test_burden_assigned_to_an_asserting_party_does_not_prove_the_fact(relation):
    guard = "When the question is whether a notice reached an owner"
    fact = "that the notice was not delivered"
    actor = "the person who denies delivery."
    words = f"{guard}, the burden of proving {fact} {relation} {actor}"
    edges = _view(words)
    head = "STATE: the burden of proving"
    assert (head, "when", guard, [guard]) in edges
    assert (head, "fact_to_prove", fact, [fact]) in edges
    assert (head, "burden_on", actor, [actor, relation]) in edges


@pytest.mark.parametrize("role", ["collector", "conservator", "archive assistant"])
@pytest.mark.parametrize("first", [True, False])
def test_proof_can_be_required_without_naming_a_proponent(role, first):
    statement = "The date of payment must be proved by independent evidence."
    duty = f"The {role} must retain all receipts."
    words = " ".join([statement, duty] if first else [duty, statement])
    edges = _view(words)
    assert (
        "REQUIRE: must be proved",
        "subject",
        "The date of payment",
        ["The date of payment"],
    ) in edges
    assert (
        "REQUIRE: must be proved",
        "method",
        "by independent evidence.",
        ["by independent evidence."],
    ) in edges
    assert (
        f"REQUIRE: The {role} must",
        "action",
        "retain all receipts.",
        ["retain all receipts."],
    ) in edges
    assert not any(role in t for f, _, t, _ in edges if f == "REQUIRE: must be proved")


@pytest.mark.parametrize(
    "words",
    [
        "The witness says that the entry must be proved by oral evidence.",
        "The witness said the entry must be proved by oral evidence.",
        "The witness testified the entry must be proved by oral evidence.",
        "The witness believes the entry must be proved by oral evidence.",
        "The proposal that evidence may be proved by affidavit.",
        "The hypothesis may be proved by experimental evidence.",
        "In order to guide future research, the conjecture may be proved.",
        "No more than one act may be proved by oral evidence.",
        "The charge must be proved by testimony unless withdrawn.",
        "The burden of proving a loss falls on the keeper unless excused.",
        "The burden of proving a loss rests on the person who is on the list.",
        "The burden of proving a loss lies on the.",
        "In proceedings, the burden of proving the point is on the board, or the keeper.",
        "In order to disprove a report, the registrar claims the date may be proved.",
        "The question is whether a letter may be proved by oral evidence.",
        "The petition requests that the letter must be proved by the registrar.",
        "It is alleged that the record may be proved by independent evidence.",
        "The theory may be proved wrong.",
        "The guess may be proved to be true.",
        "The witness may be proved to be mistaken by the examiner.",
        "The account may be proved.",
        "The court may hear testimony that the record must be proved by oral evidence.",
        "When the question is whether a fee is payable, the burden of proving it lies on.",
        "In order to establish the date, a certificate may be proved by.",
        "If the notice is, the date must be proved by other evidence.",
    ],
)
def test_no_proof_power_from_embedded_or_incomplete_predicates(words):
    source = ingest_source("selection", words.encode())
    assert not written_provisions(source)
    assert not any(
        n["label"].startswith(("PERMIT:", "REQUIRE:", "PROHIBIT:"))
        for n in analyze(words.encode()).source_map["nodes"]
    )


@pytest.mark.parametrize("context", ["In order to establish possession", "In a trial"])
def test_negative_subject_does_not_grant_permission(context):
    words = f"{context}, no confession may be proved."
    assert any(
        f.startswith("PROHIBIT:") and t == "no confession"
        for f, k, t, _ in _view(words)
    )


def test_an_explicit_negative_applies_to_the_method_only():
    words = "In a trial for fraud, a payment must not be proved by oral testimony."
    head = "PROHIBIT: must not be proved"
    edges = _view(words)
    assert (head, "method", "by oral testimony.", ["by oral testimony."]) in edges
    assert (
        head,
        "proceedings",
        "In a trial for fraud",
        ["In a trial for fraud"],
    ) in edges


def test_assignment_and_fact_remain_distinct_in_a_replay():
    fact = "that the ink was wet"
    source = f"The onus of establishing {fact} is borne by the claimant."
    selection = prepare_selection(ingest_source("selection", source.encode()))
    draft = Draft()
    effect = draft.node(
        "effect",
        source,
        value="state",
        excerpts=("The onus of establishing", "is borne by the claimant."),
    )
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*ink was wet"):
        ground_proposal(selection, draft.proposal(selection, effect))


@pytest.mark.parametrize("verb", ["said", "testified", "believes"])
def test_reported_duty_does_not_use_the_neighbouring_proof_rule_as_authority(verb):
    report = f"The witness {verb} the collector must retain all receipts."
    result = analyze(f"{report} The amount must be proved by oral testimony.".encode())
    assert f"STATE: {report[:-1]}" in result.diagram
    assert "REQUIRE: The amount must be proved" in result.diagram
