from yuho.analysis import analyze


def test_jurisdiction_is_necessary_while_recording_remains_independent():
    raw = (
        b"The Markets Tribunal has jurisdiction to hear a dispute only if the buyer files "
        b"a certificate and both parties agree to the referral. When the Tribunal receives "
        b"the papers, its clerk must record the date even if jurisdiction is disputed."
    )
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    labels = {n["id"]: n["label"] for n in view.source_map["nodes"]}
    (limit,) = [
        e for e in view.source_map["edges"] if e["kind"] == "necessary_conditions"
    ]
    assert "only if" in labels[limit["target"]]
    assert "jurisdiction" in labels[limit["source"]]
    assert any("even if" in label for label in labels.values())


def test_quoted_power_remains_under_the_report_next_to_an_independent_duty():
    raw = (
        "The examiner’s report states that the clock may fail. "
        "The report also says that the attendant may close the gallery. "
        "When the office receives the report, the clerk must post it at both doors within one day."
    ).encode()
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    assert "PERMIT:" not in view.diagram
    assert "REQUIRE: the clerk" in view.diagram
    assert any(
        "report" in n["label"] and "permission" in n["label"]
        for n in view.source_map["nodes"]
    )
    assert "both doors" in view.diagram


def test_sentence_reference_connects_only_the_declared_offence():
    raw = (
        b"A vendor who knowingly uses an expired permit commits an offence. "
        b"On conviction of that offence, the vendor is liable to a fine of $50 "
        b"or to suspension for one week, but not to both."
    )
    view = analyze(raw)
    assert view.validated.artifact.status == "interpreted"
    (conviction,) = [
        e for e in view.source_map["edges"] if e["kind"] == "on_conviction"
    ]
    (trigger,) = conviction["anchors"]
    assert raw[trigger["start"] : trigger["end"]] == b"On conviction of that offence"
    assert "but not to both" in view.diagram


def test_same_offence_reference_does_not_erase_a_change_of_bearer():
    raw = (
        b"A vendor who knowingly uses an expired permit commits an offence. "
        b"On conviction of that offence, the importer is liable to a fine of $50."
    )
    view = analyze(raw)
    assert not any(e["kind"] == "on_conviction" for e in view.source_map["edges"])
