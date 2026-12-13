"""A written offence cannot be consumed by the subject of its penalty."""

import pytest
from yuho.analysis import analyze


def _words(raw, node):
    return [raw[i["start"] : i["end"]].decode() for i in node["anchors"]]


@pytest.mark.parametrize(
    "finding",
    ["commits an offence", "is guilty of an offence", "shall be guilty of an offence"],
)
@pytest.mark.parametrize("liability", ["is liable", "shall be liable"])
@pytest.mark.parametrize("breach", ["contravenes", "fails to comply with", "breaches"])
@pytest.mark.parametrize("space", [" ", "\r\n"])
def test_distinct_declarations_refer_to_the_breached_duty(
    finding, liability, breach, space
):
    duty = "The guard must"
    referred = f"{breach} subsection (4A)"
    actor = f"A tenant who {referred}"
    trigger = "upon conviction"
    raw = (
        f"(4A) {duty} seal the café.{space}(5) {actor} {finding} and {liability} {trigger} to a fine of $600."
    ).encode()
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    nodes = {n["id"]: n for n in view.source_map["nodes"]}
    assert [actor] in [_words(raw, n) for n in nodes.values()]

    def check(kind, src, tgt, citation):
        (edge,) = [e for e in view.source_map["edges"] if e["kind"] == kind]
        assert _words(raw, edge) == [citation]
        assert _words(raw, nodes[edge["source"]]) == [src]
        assert _words(raw, nodes[edge["target"]]) == [tgt]

    check("breach_of", finding, duty, referred)
    check("on_conviction", finding, liability, trigger)


@pytest.mark.parametrize("verdict", ["", "commits an offence and "])
def test_disqualification_does_not_supply_an_unwritten_offence(verdict):
    raw = (
        f"(1) The clerk must inspect the return. (2) A filer who contravenes subsection (1) {verdict}is liable on conviction to disqualification for one month."
    ).encode()
    a = analyze(raw)
    assert a.validated.artifact.status == "interpreted"
    assert "disqualification for one month" in a.diagram
    assert any(e["kind"] == "on_conviction" for e in a.source_map["edges"]) == bool(
        verdict
    )
    assert any(e["kind"] == "breach_of" for e in a.source_map["edges"])
    assert any(
        _words(raw, n) == ["commits an offence"] for n in a.source_map["nodes"]
    ) == bool(verdict)


@pytest.mark.parametrize(
    "qualifier",
    [
        "contravenes subsection (2) of section 12",
        "contravenes subsection (7)",
        "contravenes subsection (2)(a)",
        "knows a trader who contravenes subsection (2)",
        "believes that a trader contravenes subsection (2)",
    ],
)
def test_another_rule_or_another_persons_conduct_is_not_a_local_breach(qualifier):
    raw = (
        f"(2) The clerk must open the gate. (3) A keeper who {qualifier} commits an offence and is liable on conviction to a fine of $700."
    ).encode()
    result = analyze(raw)
    assert not any(e["kind"] == "breach_of" for e in result.source_map["edges"])


def test_the_breach_points_to_dispatch_and_not_the_permission_to_ask():
    ask = "Any tenant may request the board to furnish a copy of the roll"
    send = "the board must cause any copy so requested to be sent to that tenant"
    raw = (
        f"(1) {ask} and {send} within seven days. (2) A director who fails to comply with subsection (1) commits an offence and is liable on conviction to a fine of $100."
    ).encode()
    view = analyze(raw)
    nodes = {n["id"]: n for n in view.source_map["nodes"]}
    (link,) = [e for e in view.source_map["edges"] if e["kind"] == "breach_of"]
    assert _words(raw, nodes[link["target"]]) == [send]


def test_a_permission_alone_is_not_a_requirement_to_comply_with():
    raw = (
        b"(1) The board may inspect the gate. "
        b"(2) A member who contravenes subsection (1) commits an offence "
        b"and is liable on conviction to a fine of $100."
    )
    view = analyze(raw)
    assert "contravenes subsection" in view.diagram
    assert not any(e["kind"] == "breach_of" for e in view.source_map["edges"])
