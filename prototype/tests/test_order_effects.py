from yuho.analysis import analyze


def test_application_order_and_service_have_distinct_scopes():
    raw = (
        b"19.\xe2\x80\x94(1) On the application of a party to a proceeding, the court may order that the party "
        b"be at liberty to inspect a ledger for the purposes of the proceeding.\n"
        b"(2) An order under this section may be made either on or without summoning the keeper, "
        b"and must be served on the keeper 4 clear days before compliance unless the court otherwise directs."
    )
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    labels = {node["id"]: node["label"] for node in view.source_map["nodes"]}
    assert sum("PERMIT:" in n for n in labels.values()) == 2
    assert sum("REQUIRE:" in n for n in labels.values()) == 1
    (timing,) = [e for e in view.source_map["edges"] if e["kind"] == "time_limit"]
    assert "served" in labels[timing["source"]]
    assert "4 clear days" in labels[timing["target"]]
    assert any("service" in n and "timing" in n for n in labels.values())
    assert any(n.startswith("for the purposes") for n in labels.values())


def test_separate_recovery_objects_keep_their_local_limits():
    raw = (
        b"In the event of a trader being subjected to a penalty (but not an administrative penalty) "
        b"under this Part, the penalty may, in addition to any other means of recovery, "
        b"be recovered by sale of the deposit, or of any goods belonging to the trader and stored there."
    )
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    labels = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    assert "of the deposit" in labels.values()
    assert "of any goods belonging to the trader and stored there." in labels.values()
    assert "in addition to" in view.diagram
    assert any("but not" in n for n in labels.values())
    (link,) = [
        edge for edge in view.source_map["edges"] if edge["kind"] == "alternative"
    ]
    assert "by sale" in labels[link["source"]]
