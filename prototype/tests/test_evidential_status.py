import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source


def _edges(text):
    raw = text.encode()
    view = analyze(raw)
    nodes = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    return [
        (
            nodes[e["source"]],
            e["kind"],
            nodes[e["target"]],
            [raw[a["start"] : a["end"]].decode() for a in e["anchors"]],
        )
        for e in view.source_map["edges"]
    ]


@pytest.mark.parametrize("space", [" ", "\r\n", "\u00a0"])
@pytest.mark.parametrize(
    "status",
    [
        "is a relevant fact",
        "is not admissible as evidence",
        "shall not be relevant",
        "is itself inadmissible",
    ],
)
def test_one_classification_keeps_both_methods_and_their_local_limits(space, status):
    noun = "An account of a café transaction"
    first = "by the customer in person"
    second = "by an agent or delegate authorised under section 4"
    text = f"{noun}, identifying the payee and verified {first}, or {second}, {status}."
    items = _edges(text.replace(" ", space))
    assert (f"STATE: {status}", "subject", noun, [noun.replace(" ", space)]) in items
    assert any(target == "identifying the payee" for _, _, target, _ in items)
    assert ("verified", "first_route", first, [first.replace(" ", space)]) in items
    assert ("verified", "or", second, [second.replace(" ", space), "or"]) in items
    assert not any(kind == "scope_note" for _, kind, _, _ in items)


@pytest.mark.parametrize("join", ["and", "or"])
def test_ask_about_only_the_unassigned_restriction(join):
    tail = "in respect of goods already delivered"
    text = (
        f"Returns of stock filed at a depot {join} at a harbour office {tail} "
        "are themselves relevant facts."
    )
    items = _edges(text)
    assert (
        "filed",
        join,
        "at a harbour office",
        ["at a harbour office", join],
    ) in items
    assert ("filed", "possible_qualification", tail, [tail]) in items
    assert [(a, words) for a, k, _, words in items if k == "scope_note"] == [
        (tail, [tail])
    ]


def test_a_repeated_subject_matter_stays_with_each_method():
    left = "in a declaration concerning goods"
    right = "in an affidavit concerning services"
    items = _edges(f"An admission made {left} or {right} is relevant.")
    assert ("made", "first_route", left, [left]) in items
    assert ("made", "or", right, [right, "or"]) in items
    assert not any(kind == "scope_note" for _, kind, _, _ in items)


def test_express_shared_limit_is_not_left_open():
    closing = "in either case concerning income from employment"
    items = _edges(
        f"The evidence given by an officer or by a manager, {closing}, is admissible."
    )
    assert ("given", "applies_to_all", closing, [closing]) in items
    assert not any(kind == "scope_note" for _, kind, _, _ in items)


def test_passive_description_in_the_subject_is_not_a_report_of_the_status():
    noun = "A report of events recorded or stated in a log"
    second = "by the supervisor of the site at which the log is kept"
    text = f"{noun} signed by an inspector or {second} is relevant."
    items = _edges(text)
    assert ("STATE: is relevant", "subject", noun, [noun]) in items
    assert ("signed", "or", second, [second, "or"]) in items


@pytest.mark.parametrize(
    "subject",
    [
        "A notice made at a depot or by a visiting official",
        "A record attested by a clerk and signed by a witness or by the registrar",
        "An account made by a clerk or by a visitor or by the manager",
        "An instrument not signed by a clerk or by the registrar",
    ],
)
def test_unclear_governing_participle_keeps_the_whole_subject(subject):
    assert ("STATE: is relevant", "subject", subject, [subject]) in _edges(
        f"{subject} is relevant."
    )


@pytest.mark.parametrize(
    "intro",
    [
        "The authority considers",
        "The applicant has denied",
        "The court found",
        "The officer heard",
        "A claim that",
        "A witness asks whether",
        "It is disputed whether",
        "A person must decide if",
        "A former practice under which",
        "A clerk says",
        "The notice must state that",
        "A witness did not say",
        "An examiner concludes",
        "A witness stated",
        "A lawyer confirmed",
        "The prosecutor maintains",
        "The judge held",
        "The court may direct that",
    ],
)
def test_embedded_legal_words_do_not_supply_a_classification(intro):
    items = _edges(f"{intro} a message sent to a port or to an airport is relevant.")
    assert not any(source == "STATE: is relevant" for source, *_ in items)


@pytest.mark.parametrize("mode", ["require", "permit", "prohibit", "state"])
def test_changing_a_classification_or_dropping_its_restriction_fails(mode):
    start = "A register kept under an order"
    end = "is not relevant."
    text = f"{start} or under an undertaking {end}"
    selection = prepare_selection(ingest_source("selection", text.encode()))

    def replay(*spans):
        draft = Draft()
        root = draft.node("effect", text, excerpts=spans, value=mode)
        return ground_proposal(selection, draft.proposal(selection, root))

    if mode == "state":
        replay(text)
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*undertaking"):
            replay(start, end)
    else:
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*is not relevant"):
            replay(text)
