import pytest
from yuho.analysis import analyze, render_analysis
from yuho.diagnostics import CompilerError
from yuho.extract import ground_proposal, prepare_selection
from yuho.rule_draft import Draft, guarded, leaf
from yuho.source import ingest_source


@pytest.mark.parametrize("separator", [" ", "\r\n"])
def test_officer_restriction_cannot_be_borrowed_from_the_sanction(separator):
    grant = "Registry papers may be lodged by the association or by its agent"
    guard = "if default is made in complying with that section"
    group = "the association and each officer of the association"
    restriction = "who is in default"
    bearer = f"{group} {restriction}"
    offence = "shall be guilty of an offence"
    force = "shall be liable"
    conviction = "on conviction"
    sanction = "to a fine not exceeding $300 and also to a default penalty."
    sentence = f"{guard} {bearer} {offence} and {force} {conviction} {sanction}"
    event = "Where a filing is made by an agent"
    fee = "the agent is entitled to recover the amount of the filing fee."
    text = f"32.—(1)\u00a0{grant}, but {sentence}{separator}(2)  {event}, {fee}"
    selection = prepare_selection(ingest_source("selection", text.encode()))

    def replay(drop_from=""):
        draft = Draft()
        permission = draft.node("effect", grant, value="permit")

        def actor(role):
            return group if drop_from == role else bearer

        def rule(trigger, effect, link):
            result = draft.node("effect", effect[0], value="state", excerpts=effect)
            return guarded(
                draft, leaf(draft, trigger), result, link, excerpts=(sentence,)
            )

        guilt = rule(
            guard, (actor("offence"), offence), (actor("offence link"), offence)
        )
        liability = rule(
            conviction,
            (actor("penalty"), force, sanction),
            (actor("penalty link"), force, sanction),
        )
        benefit = draft.node("effect", fee, value="state")
        recovery = guarded(
            draft, leaf(draft, event), benefit, (fee,), excerpts=(f"{event}, {fee}",)
        )
        return draft.proposal(selection, permission, guilt, liability, recovery)

    view = analyze(text.encode())
    assert view.validated.artifact.status == "interpreted"
    assert "only on conviction" in view.diagram
    assert "default penalty" in view.diagram
    assert "who is in default" in view.diagram
    faithful = render_analysis(ground_proposal(selection, replay()))
    assert "only on conviction" in faithful.diagram
    for role in ("offence", "offence link", "penalty", "penalty link"):
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*who is in default"):
            ground_proposal(selection, replay(role))


def test_prohibition_or_disqualification_is_distinct_from_the_offence_and_its_penalty():
    text = (
        "14.—(1) In addition to restrictions imposed by any other law, a dealer is disqualified "
        "from managing a market, except with the permission of the court.\n"
        "(2) A disqualification under this section ceases when —\n"
        "(a) the order is revoked; or\n(b) the certificate is restored.\n"
        "(3) Any person who manages a market while disqualified under subsection (1) "
        "shall be guilty of an offence and shall be liable on conviction to a fine not exceeding $900 "
        "or to imprisonment for a term not exceeding 3 months or to both."
    )
    view = analyze(text.encode())
    assert view.validated.artifact.status == "interpreted"
    items = {n["id"]: n for n in view.source_map["nodes"]}
    assert "Alternatives" in view.diagram and "except with" in view.diagram
    (edge,) = [
        edge for edge in view.source_map["edges"] if edge["kind"] == "on_conviction"
    ]
    assert "guilty" in items[edge["source"]]["label"]
    assert "liable" in items[edge["target"]]["label"]
    raw = text.encode()
    assert any(raw[a["start"] : a["end"]] == b"on conviction" for a in edge["anchors"])
    assert any("or to both" in n["label"] for n in items.values())


def test_penalty_of_a_reported_offence_is_not_an_immediate_liability():
    text = "A letter states that a dealer who pays late shall be guilty of an offence and shall be liable on conviction to a fine not exceeding $200."
    view = analyze(text.encode())
    assert not any(e["kind"] == "on_conviction" for e in view.source_map["edges"])


@pytest.mark.parametrize("space", ["\r\n", " "])
def test_nested_classes_bind_the_local_fault_requirement_before_conviction(space):
    guard = "If the duty is breached"
    common = "each of the following"
    verdict = "shall be guilty of an offence"
    liability = "shall be liable"
    penalty = "to a fine not exceeding $80 and also to a default penalty"
    qualification = "who knowingly authorises or permits the breach"
    actors = (
        f":{space}(a) the cooperative;{space}(b) each of the following persons {qualification}:"
        f"{space}(i) a director;{space}(ii) a manager;{space}(iii) a member of the board."
    )
    text = (
        f"18.—(1) Where a cooperative is registered —{space}(a) every notice of the cooperative; and"
        f"{space}(b) every entry in the directory,{space}must show the name of the cooperative."
        f"{space}(2) An interim secretary must comply with subsection (1), except that the word "
        f"“interim” must be added before the name.{space}"
        f"(3) {guard}, {common} {verdict} and {liability} on conviction {penalty}{actors}"
    )
    view = analyze(text.encode())
    assert view.validated.artifact.status == "interpreted"
    labels = {node["id"]: node["label"] for node in view.source_map["nodes"]}
    edges = view.source_map["edges"]
    (company,) = [k for k, v in labels.items() if v == "the cooperative"]
    (people,) = [k for k, v in labels.items() if qualification in v]
    assert not any(e["source"] == company for e in edges)
    assert {labels[e["target"]] for e in edges if e["source"] == people} == {
        "a director",
        "a manager",
        "a member of the board.",
    }
    assert "only on conviction" in view.diagram
    assert penalty in " ".join(view.diagram.replace("<br/>", " ").split())
    assert "except that" in view.diagram
    assert any(e["kind"] == "incorporates" for e in edges)
    for edge in edges:
        for anchor in edge["anchors"]:
            assert text.encode()[anchor["start"] : anchor["end"]].decode().strip()


def test_express_variation_qualifies_the_ceiling_not_conviction():
    raw = (
        b"Whenever a penalty is provided for an offence, such provision implies that "
        b"the offence shall be punishable upon conviction by a penalty not exceeding "
        b"(except as otherwise expressly provided) the penalty prescribed."
    )
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    nodes = {node["id"]: node["label"] for node in view.source_map["nodes"]}
    (exception,) = [e for e in view.source_map["edges"] if e["kind"] == "exception"]
    assert "not exceeding" in nodes[exception["source"]]
    assert "otherwise expressly" in nodes[exception["target"]]
    assert "upon conviction" in view.diagram


@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize("numbered", [False, True])
@pytest.mark.parametrize("space", [" ", "\r\n"])
def test_unresolved_neighbour_cannot_change_either_part_of_an_offence(
    before, numbered, space
):
    role = "A guide"
    qualification = "who conceals a ticket"
    actor = f"{role} {qualification}"
    verdict = "commits an offence"
    liability = "is liable"
    trigger = "on conviction"
    amount = "to a fine of $900"
    combined = "or to imprisonment or to both."
    penalty = f"{amount} {combined}"
    sentence = f"{actor} {verdict} and {liability} {trigger} {penalty}"
    unknown = "A café worker serves at the counter."
    pieces = (unknown, sentence) if before else (sentence, unknown)
    text = space.join(
        f"({i}){space}{part}" if numbered else part for i, part in enumerate(pieces, 1)
    )
    selection = prepare_selection(ingest_source("selection", text.encode()))

    def replay(change="", force="state"):
        draft = Draft()
        missed = draft.node("issue", unknown, value="unsupported", reason="Unresolved.")
        status = draft.node(
            "effect", verdict, value=force if change == "declaration" else "state"
        )
        first = guarded(
            draft, leaf(draft, actor), status, (verdict,), excerpts=(sentence,)
        )

        def cited(location):
            return (
                role if change == "actor " + location else actor,
                liability,
                amount if change == "limit " + location else penalty,
            )

        cost = draft.node(
            "effect",
            actor,
            excerpts=cited("effect"),
            value=force if change == "liability" else "state",
        )
        second = guarded(
            draft, leaf(draft, trigger), cost, cited("edge"), excerpts=(sentence,)
        )
        roots = (missed, first, second) if before else (first, second, missed)
        return ground_proposal(selection, draft.proposal(selection, *roots))

    assert replay().artifact.status == "partial"
    for node in ("declaration", "liability"):
        for force in ("require", "permit", "prohibit"):
            with pytest.raises(CompilerError, match=r"EVIDENCE_SCOPE.*force.*state"):
                replay(node, force)
    for location in ("edge", "effect"):
        with pytest.raises(
            CompilerError, match="EVIDENCE_SCOPE.*who conceals a ticket"
        ):
            replay("actor " + location)
        with pytest.raises(CompilerError, match="EVIDENCE_SCOPE.*or to both"):
            replay("limit " + location)
