import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source


def _edges(view, relation):
    labels = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    return [
        (labels[e["source"]], labels[e["target"]])
        for e in view.source_map["edges"]
        if e["kind"] == relation
    ]


@pytest.mark.parametrize("separator", [" ", "\r\n", "\u00a0"])
def test_independent_rules_of_proof_keep_their_common_scope(separator):
    scope = "For the purposes of an inquiry or appeal about a café licence"
    first = "a notice that is admissible under section 3 is not proof of delivery to its maker"
    second = "a receipt given under section 7 is evidence of payment by the applicant."
    text = f"{scope} —{separator}(a) {first}; and{separator}(b) {second}"
    view = analyze(text.encode())
    assert view.validated.artifact.status == "interpreted"
    assert _edges(view, "scope") == [
        ("STATE: is not proof of", scope),
        ("STATE: is evidence of", scope),
    ]
    assert _edges(view, "subject") == [
        ("STATE: is not proof of", "a notice that is admissible under section 3"),
        ("STATE: is evidence of", "a receipt given under section 7"),
    ]
    assert _edges(view, "fact") == [
        ("STATE: is not proof of", "delivery to its maker"),
        ("STATE: is evidence of", "payment by the applicant."),
    ]
    selection = prepare_selection(ingest_source("selection", text.encode()))
    draft = Draft()
    roots = [
        draft.node("effect", row, excerpts=(scope + " —", row), value="state")
        for row in ["(a) " + first, "(b) " + second]
    ]
    ground_proposal(selection, draft.proposal(selection, *roots))
    altered = Draft()
    left = altered.node(
        "effect", first, excerpts=(scope + " —", "(a) " + first), value="state"
    )
    right = altered.node("effect", "(b) " + second, value="state")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*inquiry or appeal"):
        ground_proposal(selection, altered.proposal(selection, left, right))


def test_a_fact_not_established_by_one_record_is_not_a_general_exclusion():
    text = (
        "In any proceedings for a false return, the mark on a receipt is evidence of the date of issue. "
        "The receipt alone is insufficient to establish the identity of the author. "
        "The tribunal must not infer from the receipt alone that the author was aware of the return."
    )
    view = analyze(text.encode())
    assert _edges(view, "scope") == [
        ("STATE: is evidence of", "In any proceedings for a false return")
    ]
    assert ("STATE: is insufficient to establish", "The receipt alone") in _edges(
        view, "subject"
    )
    assert _edges(view, "basis") == [
        ("PROHIBIT: The tribunal must not infer", "from the receipt alone")
    ]
    assert (
        "PROHIBIT: The tribunal must not infer",
        "that the author was aware of the return.",
    ) in _edges(view, "fact")


@pytest.mark.parametrize(
    "head", ["The judge shall presume", "A tribunal is to presume"]
)
def test_a_final_custody_condition_after_two_classes_does_not_silently_govern_both(
    head,
):
    left = "of every record made by a court"
    right = "of every transcript made by an officer"
    condition = "if it bears an official seal and comes from lawful custody."
    text = f"{head} the authenticity {left} and {right}, {condition}"
    view = analyze(text.encode())
    assert _edges(view, "fact_presumed") == [(f"REQUIRE: {head}", "the authenticity")]
    assert _edges(view, "condition") == [(right, condition)]
    assert _edges(view, "scope_note")[0][0] == condition
    (note,) = [e for e in view.source_map["edges"] if e["kind"] == "scope_note"]
    assert [text.encode()[a["start"] : a["end"]].decode() for a in note["anchors"]] == [
        left,
        right,
        condition,
    ]


def test_a_single_presumed_object_has_no_disputed_sibling():
    view = analyze(
        b"The court must presume the accuracy of each entry in the return, if the supervisor signed it."
    )
    assert _edges(view, "condition") == [
        ("of each entry in the return", "if the supervisor signed it.")
    ]
    assert not _edges(view, "scope_note")


def test_quantity_is_for_the_decision_maker_and_not_an_unstated_witness():
    text = (
        "Where an account is incomplete, evidence is to be given of so much and no more of the original "
        "account as the judge considers necessary to explain the disputed entry."
    )
    view = analyze(text.encode())
    head = "REQUIRE: evidence is to be given"
    assert _edges(view, "when") == [(head, "Where an account is incomplete")]
    assert _edges(view, "extent") == [
        (head, "of so much and no more of the original account")
    ]
    assert _edges(view, "assessment") == [
        (head, "as the judge considers necessary to explain the disputed entry.")
    ]
    assert "witness" not in view.diagram.lower()


@pytest.mark.parametrize(
    "intro",
    [
        "A clerk reports that",
        "A witness denies that",
        "The notice asks whether",
        "The report suggests",
    ],
)
def test_a_report_about_proof_is_not_a_rule_of_proof(intro):
    view = analyze(f"{intro} the ticket is proof of admission.".encode())
    assert not _edges(view, "fact")
    assert not _edges(view, "subject")


@pytest.mark.parametrize(
    "text",
    [
        "Any practice whereby a record is proof of entry is abolished.",
        "The former rule under which a seal is evidence of payment ceases to apply.",
        "The report which is evidence of delivery is to be returned.",
        "The court concluded the register is proof of ownership.",
        "In a hearing, a witness asks whether — (a) a receipt is proof of delivery; and (b) a record is proof of payment.",
        "A notice must display the words “a receipt is proof of purchase”.",
    ],
)
def test_a_mentioned_relationship_cannot_be_promoted(text):
    view = analyze(text.encode())
    assert not _edges(view, "fact")


def test_the_fact_depends_on_an_intervening_absence_of_contrary_proof():
    restriction = "in the absence of contrary testimony"
    words = f"In a trial for forgery, the receipt is, {restriction}, proof that the payment was made."
    view = analyze(words.encode())
    head = "STATE: proof"
    assert _edges(view, "scope") == [(head, "In a trial for forgery")]
    assert _edges(view, "condition") == [(head, restriction)]
    assert _edges(view, "fact") == [(head, "that the payment was made.")]
    assert _edges(view, "subject") == [(head, "the receipt")]


@pytest.mark.parametrize("relation", ["on leave", "in uniform", "with a licence"])
def test_qualifications_inside_the_proved_fact_stay_with_the_alternatives(relation):
    alternatives = f"an officer or an inspector {relation}"
    text = f"A seal is evidence of service on {alternatives}."
    view = analyze(text.encode())
    (note,) = [n for n in view.source_map["nodes"] if n["kind"] == "scope_note"]
    (anchor,) = note["anchors"]
    assert text[anchor["start"] : anchor["end"]] == alternatives
    assert _edges(view, "scope_note")[0][0] == f"service on {alternatives}."


def test_separately_qualified_recipients_need_no_attachment_warning():
    view = analyze(
        b"A seal is evidence of service on an officer on leave or on an inspector in uniform."
    )
    assert _edges(view, "fact")
    assert not _edges(view, "scope_note")


@pytest.mark.parametrize("word,index", [("former", 0), ("latter", 1)])
def test_an_express_target_decides_which_document_needs_the_seal(word, index):
    items = ["of every record", "of every certificate"]
    condition = f"if the {word} is sealed."
    text = (
        "The court must presume the accuracy " + " and ".join(items) + ", " + condition
    )
    view = analyze(text.encode())
    assert _edges(view, "condition") == [(items[index], condition)]
    assert not _edges(view, "scope_note")


@pytest.mark.parametrize(
    "intro",
    [
        "A certificate is evidence of entry",
        "The tribunal must presume the authenticity of every certificate",
        "The applicant must show that the entry was made",
        "Where the account is incomplete, evidence shall be given of such part as the judge considers necessary",
    ],
)
def test_an_independent_duty_is_not_part_of_the_evidentiary_fact(intro):
    addition = "the officer must keep a record"
    view = analyze(f"{intro} and {addition}.".encode())
    for relation in ("fact", "about", "assessment"):
        assert all(addition not in item for _, item in _edges(view, relation))
