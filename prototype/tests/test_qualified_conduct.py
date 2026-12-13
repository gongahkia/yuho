"""A qualification list and an act list can have different boundaries."""

import pytest
from yuho.analysis import analyze, render_analysis
from yuho.conviction_wording import conviction_pair
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.rule_passage import Passage
from yuho.source import ingest_source

_VERDICT = "commits an offence"
_LIABILITY = "is liable"
_CONVICTION = "upon conviction"
_TERMS = "to imprisonment for 6 months or to a fine of $500 or to both."
_END = f"{_VERDICT} and {_LIABILITY} {_CONVICTION} {_TERMS}"


def _words(view, element):
    raw = view.validated.artifact.sources[0].original_bytes()
    return [raw[a["start"] : a["end"]].decode() for a in element["anchors"]]


@pytest.mark.parametrize("space", [" ", "\r\n"])
@pytest.mark.parametrize(
    "join, label", [("and", "All of the following"), ("or", "Alternatives")]
)
@pytest.mark.parametrize(
    "cue", ["for the purpose of", "in connection with", "by reason of"]
)
def test_repeated_qualifications_are_not_distributed_by_position(
    space, join, label, cue
):
    person = "Any café owner"
    role = "being entrusted with a file, report or ledger"
    first = f"{cue} a sale"
    second = f"{cue} a transfer"
    limit = "under the order"
    actions = ["alters the date", "erases the amount", "hides the file"]
    text = (
        f"19A. {person} who, {role}, or who,{space}{first} or{space}{second}, {limit} —"
        f"{space}(a) {actions[0]};{space}(b) {actions[1]}; {join}{space}(c) {actions[2]}, {_END}"
    )
    view = analyze(text.encode())
    assert view.validated.artifact.status == "interpreted"
    nodes = {n["id"]: n for n in view.source_map["nodes"]}
    edges = view.source_map["edges"]
    act = next(e for e in edges if e["kind"] == "conduct")
    assert nodes[act["target"]]["label"] == label
    assert _words(view, act) == [join]
    assert [
        _words(view, nodes[e["target"]])[0]
        for e in edges
        if e["source"] == act["target"] and e["kind"] == "list_member"
    ] == actions
    assert all(
        [s] in [_words(view, n) for n in nodes.values()]
        for s in [person, role, first, second, limit, _TERMS]
    )
    questions = [e for e in edges if e["kind"] == "scope_note"]
    assert len(questions) == 2
    assert any(_words(view, e) == [first, second, limit] for e in questions)
    assert any(e["source"] == act["target"] for e in questions)
    assert any(
        e["kind"] == "on_conviction" and _words(view, e) == [_CONVICTION] for e in edges
    )


@pytest.mark.parametrize(
    "head", ["who", "who, while on duty", "who, having received notice"]
)
def test_a_single_qualification_does_not_raise_a_pairing_question(head):
    text = f"A pilot {head} — (a) destroys the log, report or register; or (b) alters the reports, notices or slips, {_END}"
    view = analyze(text.encode())
    assert view.validated.artifact.status == "interpreted"
    assert "only on conviction" in view.diagram
    assert "scope unclear" not in view.diagram
    assert "report or register" in view.diagram


def test_a_qualification_before_the_second_phrase_stays_with_the_first():
    text = f"A pilot who, in the course of a flight under a permit or in the course of a test — (a) turns away; or (b) lands, {_END}"
    view = analyze(text.encode())
    assert any(
        _words(view, n) == ["in the course of a flight under a permit"]
        for n in view.source_map["nodes"]
    )
    assert "also govern" not in view.diagram


@pytest.mark.parametrize(
    "wording",
    [
        "states that a ranger hides the chart",
        "reports that a ranger hides the chart",
        "files a log, note or reports the loss",
        "files a form, note or report that says a ranger hides the chart",
        "shall hide the chart",
        "hides the chart except when ordered",
        "hides the chart respectively",
    ],
)
def test_nested_assertions_and_express_distribution_need_their_own_reading(wording):
    text = f"A pilot who, while on duty — (a) {wording}; or (b) leaves, {_END}"
    assert not conviction_pair(Passage(0, text))


@pytest.mark.parametrize("article", ["the", "that", "such"])
def test_a_prior_instruction_needs_evidence_of_the_same_object(article):
    text = (
        "Every guide who, being directed to return an entry pass — "
        f"(a) conceals {article} pass; or (b) surrenders {article} ticket, {_END}"
    )
    assert not conviction_pair(Passage(0, text))


def test_losing_an_opening_circumstance_on_either_copy_is_not_grounded():
    person = "Every teller who,"
    condition = "while on duty"
    conduct = "— (a) hides cash; or (b) loses a key,"
    actor = f"{person} {condition} {conduct}"
    text = f"{actor} {_END}"
    selection = prepare_selection(ingest_source("selection", text.encode()))

    def replay(drop=""):
        draft = Draft()
        short = (person, conduct)
        terms = (*(short if drop == "sanction" else (actor,)), _LIABILITY, _TERMS)
        test = short if drop == "offence" else (actor,)
        atom = draft.node("atom", person, excerpts=test)
        first = draft.node("effect", _VERDICT, value="state")
        guilt = guarded(draft, (atom, test), first, (_VERDICT,), excerpts=(text,))
        second = draft.node("effect", actor, value="state", excerpts=terms)
        liability = guarded(
            draft, leaf(draft, _CONVICTION), second, terms, excerpts=(text,)
        )
        return draft.proposal(selection, guilt, liability)

    assert (
        "while on duty" in render_analysis(ground_proposal(selection, replay())).diagram
    )
    for element in ("offence", "sanction"):
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*while on duty"):
            ground_proposal(selection, replay(element))
