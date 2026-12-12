import pytest
from yuho.analysis import analyze, render_analysis
from yuho.ast import Atom, Conditional, Effect
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source
from yuho.validate import validate_artifact


def support(result, item):
    raw = result.validated.artifact.sources[0].original_bytes()
    return [raw[a["start"] : a["end"]].decode() for a in item["anchors"]]


def reading(text):
    result = analyze(text.encode())
    artifact = result.validated.artifact
    assert artifact.status == "interpreted"
    assert artifact.sources[0].original_bytes() == text.encode()
    assert render_analysis(validate_artifact(artifact)).diagram == result.diagram
    for item in (*result.source_map["nodes"], *result.source_map["edges"]):
        assert all(s.strip() and s in text for s in support(result, item))
    return result


@pytest.mark.parametrize("separator", [" ", "\r\n"])
def test_presumption_lists_every_fact_under_the_document_condition(separator):
    condition = "Whenever a signed café receipt is produced before a tribunal"
    first = "that the seal is genuine"
    second = "that the receipt was duly issued"
    text = (
        f"64.\u00a0{condition}, the tribunal is to presume —{separator}"
        f"(a) {first}; and{separator}(b) {second}."
    )
    result = reading(text)
    artifact = result.validated.artifact
    nodes = {n.id: n for n in artifact.nodes}
    root = nodes[artifact.roots[0]]
    assert isinstance(root, Conditional)
    assert isinstance(nodes[root.condition.to], Atom)
    duty = nodes[root.then.to]
    assert isinstance(duty, Effect) and duty.mode == "require"
    assert artifact.sources[0].recover_text(root.condition.anchors[0]) == condition
    items = result.source_map["nodes"]
    assert all(
        any(term in n["label"] and other not in n["label"] for n in items)
        for term, other in [(first, second), (second, first)]
    )
    assert "presume" in result.diagram and "all" in result.diagram.lower()


def test_an_evidence_purpose_cannot_be_dropped_from_one_shared_consequence():
    guard = "When a register kept under this Act is produced in court"
    first = "the court is to presume that the entries are authentic"
    admission = "the register is admissible"
    limitation = "only for the purpose of proving delivery"
    text = f"{guard} —\n(a) {first}; and\n(b) {admission} {limitation}."
    selection = prepare_selection(ingest_source("selection", text.encode()))

    def replay(last, *, link=None, force="state"):
        draft = Draft()
        roots = []
        for words, mode in ((first, "require"), (last, force)):
            atom = draft.node("atom", guard)
            effect = draft.node("effect", words, value=mode)
            root = draft.node("conditional", text)
            draft.link(root, "when", atom, guard)
            draft.link(root, "then", effect, link if link and roots else words)
            roots.append(root)
        return draft.proposal(selection, *roots)

    whole = f"{admission} {limitation}."
    result = reading(text)
    assert len(result.validated.artifact.roots) == 2
    intact = render_analysis(ground_proposal(selection, replay(whole)))
    assert limitation in intact.diagram
    for proposal in (replay(admission), replay(whole, link=admission)):
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*purpose"):
            ground_proposal(selection, proposal)
    with pytest.raises(CompilerError, match="EVIDENCE_.*force"):
        ground_proposal(selection, replay(whole, force="permit"))


def test_a_second_test_of_jurisdiction_stays_inside_the_correct_branch():
    text = (
        "7.—(1) Where a claimant is abroad, the tribunal has jurisdiction if the respondent is in port.\n"
        "(2) Where the respondent is abroad, the tribunal has jurisdiction if —\n"
        "(a) the claimant was in port when the loss occurred; and\n"
        "(b) the respondent knew the ship was bound for that port."
    )
    result = reading(text)
    roots = result.validated.artifact.roots
    assert len(roots) == 2
    assert "jurisdiction" in result.diagram
    assert "all" in result.diagram.lower()
    assert "respondent knew" in result.diagram
    assert "only if" not in result.diagram.lower()


def test_an_exception_to_one_lettered_offence_route_stays_on_that_route():
    text = (
        "13.—(1) An inspector commits an offence if the inspector —\n"
        "(a) knowingly loses a deposit; or\n"
        "(b) intentionally alters a certificate.\n"
        "(2) Subsection (1)(b) does not apply to a correction authorised by the registrar."
    )
    result = reading(text)
    items = {n["id"]: n for n in result.source_map["nodes"]}
    edges = result.source_map["edges"]
    specific = [e for e in edges if "Subsection (1)(b)" in " ".join(support(result, e))]
    assert any(
        "alters a certificate" in items[e[end]]["label"]
        for e in specific
        for end in ("source", "target")
    )
    assert not any(
        "loses a deposit" in items[e[end]]["label"]
        for e in specific
        for end in ("source", "target")
    )


def test_postmodifier_of_document_alternatives_is_locally_flagged():
    qualification = (
        "taken in accordance with the rules and bearing the clerk's signature"
    )
    text = (
        "Whenever a paper is produced purporting to be a record of an interview "
        f"or to be a statement by a witness, {qualification}, "
        "the court must presume that the paper is genuine."
    )
    result = reading(text)
    notes = [n for n in result.source_map["nodes"] if n["kind"] == "scope_note"]
    assert len(notes) == 1
    assert support(result, notes[0]) == [qualification]
    assert "last" in notes[0]["label"]


def test_a_report_of_an_evidential_requirement_is_not_that_requirement():
    text = "The report says that the tribunal must presume that the receipt is genuine."
    assert not any(
        isinstance(n, Effect) and n.mode == "require"
        for n in analyze(text.encode()).validated.artifact.nodes
    )


def test_alternatives_in_an_order_remain_subject_to_the_application():
    guard = "If, on an application in chambers, an examiner shows good cause"
    first = (
        "authorising a clerk to inspect records for the purposes of that examination"
    )
    second = (
        "requiring the secretary or such other officer as is named to deliver a copy"
    )
    text = f"15.—(1) {guard}, an order may be made —\n(a) {first}; or\n(b) {second}.\n(2) No appeal lies against such an order."
    result = reading(text)
    assert "alternatives" in result.diagram.lower()
    assert "No appeal lies" in result.diagram
    assert "PERMIT" in result.diagram
    assert not any(
        isinstance(n, Effect) and n.mode == "require"
        for n in result.validated.artifact.nodes
    )
    notes = [n for n in result.source_map["nodes"] if n["kind"] == "scope_note"]
    assert len(notes) == 1 and "named" in support(result, notes[0])[0]


def test_list_adverb_does_not_resolve_the_scope_of_the_second_verb():
    text = (
        "19.—(1) A director commits an offence if the director has —\n"
        "(a) materially contributed to, or increased, the deficit; or\n"
        "(b) lost the reserve by speculation.\n"
        "(2) In determining whether there is a deficit, the balance at the time of the transaction is to be taken into consideration."
    )
    result = reading(text)
    notes = [n for n in result.source_map["nodes"] if n["kind"] == "scope_note"]
    assert len(notes) == 1 and "materially" in support(result, notes[0])[0]
    assert "REQUIRE" in result.diagram


def test_a_closing_proviso_is_not_attached_to_the_last_alternative_by_position():
    text = "A person commits an offence if the person —\n(a) removes the seal; or\n(b) marks the record,\nunless the board consents."
    result = analyze(text.encode())
    assert (
        result.validated.artifact.status in {"ambiguous", "unsupported"}
        or "scope unclear" in result.diagram.lower()
    )
