import pytest
from yuho.analysis import analyze
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft
from yuho.source import ingest_source


@pytest.mark.parametrize("layout", [" ", "\r\n"])
def test_access_and_dispatch_are_independent_of_permission_to_make_a_request(layout):
    closure = "A society may close the roll for periods not exceeding 12 days in the aggregate each year."
    access = "The roll must be open to the inspection of any delegate without charge and of any other person on payment of $3."
    request = (
        "Any delegate may request the society to furnish a copy of the roll, "
        "but only so far as it relates to names, on payment in advance of $2 per page"
    )
    alternative = "or within such further period as the board allows"
    start = "commencing on the day after receipt of the request."
    dispatch = "the society must cause any copy so requested to be sent to that delegate within 9 days"
    duty = f"{dispatch} {alternative} {start}"
    text = f"(1) {closure}{layout}(2) {access}{layout}(3) {request} and {duty}"
    raw = text.encode()
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    labels = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    edges = view.source_map["edges"]
    assert any("without charge" in n and "on payment" not in n for n in labels.values())
    assert any("on payment of $3" in n for n in labels.values())
    assert any("aggregate" in n for n in labels.values())
    limits = [e for e in edges if e["kind"] == "time_limit"]
    assert len(limits) == 2
    (time,) = [e for e in limits if "within" in labels[e["target"]]]
    (duration,) = [e for e in limits if "aggregate" in labels[e["target"]]]
    assert "society may close" in labels[duration["source"]]
    assert alternative in labels[time["target"]]
    assert "society must" in labels[time["source"]]
    assert any(
        e["source"] == time["target"] and labels[e["target"]] == start for e in edges
    )
    (scope,) = [e for e in edges if e["kind"] == "scope_note"]
    assert "closure" in labels[scope["target"]]
    supporting = [raw[a["start"] : a["end"]].decode() for a in scope["anchors"]]
    assert any("open to" in q for q in supporting)
    assert any("may close" in q for q in supporting)
    draft = Draft()
    roots = [
        draft.node("effect", t, value=m)
        for t, m in [(closure, "permit"), (access, "require"), (request, "permit")]
    ]
    bad = draft.node("effect", dispatch, value="require", excerpts=(dispatch, start))
    selected = prepare_selection(ingest_source("selection", raw))
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*further period"):
        ground_proposal(selected, draft.proposal(selected, *roots, bad))


def test_cross_reference_reaches_dispatch_time_not_the_permission_to_request():
    raw = (
        b"(1) Any elector may request the board to furnish a copy of the roll and "
        b"the board must cause any copy so requested to be sent to that elector within one week.\n"
        b"(2) If a copy is not sent within the time specified in subsection (1), the board "
        b"shall be guilty of an offence and shall be liable on conviction to a fine of $500."
    )
    view = analyze(raw)
    labels = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    (link,) = [e for e in view.source_map["edges"] if e["kind"] == "uses_deadline"]
    assert "guilty" in labels[link["source"]]
    assert labels[link["target"]] == "within one week."
    (anchor,) = link["anchors"]
    assert (
        raw[anchor["start"] : anchor["end"]]
        == b"within the time specified in subsection (1)"
    )


def test_an_unresolved_neighbour_does_not_merge_request_and_dispatch():
    unknown = "A courier walks along the quay."
    request = "Any tenant may request the association to furnish a copy of the lease"
    response = (
        "the association must cause the copy so requested to be supplied to that tenant"
    )
    time = "within seven days."
    duty = f"{response} {time}"
    raw = f"{unknown}\r\n{request} and {duty}".encode()
    selection = prepare_selection(ingest_source("selection", raw))

    def proposal(first="permit", second="require", excerpt=duty):
        draft = Draft()
        other = draft.node("issue", unknown, value="unsupported", reason="Unresolved.")
        ask = draft.node("effect", request, value=first)
        send = draft.node("effect", excerpt, value=second)
        return ground_proposal(selection, draft.proposal(selection, other, ask, send))

    assert proposal().artifact.status == "partial"
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*force.*permit"):
        proposal(first="require")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*force.*require"):
        proposal(second="permit")
    with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*within seven days"):
        proposal(excerpt=response)
