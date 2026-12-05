import json
from hashlib import sha256
from zipfile import ZipFile

import pytest
from yuho.analysis import analyze
from yuho.cli import main
from yuho.diagnostics import CompilerError
from yuho.sso import parse_capture
from yuho.validate import load_artifact

CAPTURE = """
<!-- saved from url=(0042)https://sso.agc.gov.sg/Act/Fictional -->
<div class="doc-status">Saved version</div>
<div class="generated-on">HTML created on: 22 Nov 2026</div>
<div id="legis">
  <div class="front"><div class="actHd">Fictional Act</div></div>
  <div class="prov1">
    <div class="prov1Hdr" id="pr9A-">Use of permits</div>
    <div class="prov1Txt">
      9A.&nbsp;<em>The holder</em> must return the permit.
      <div class="amendNote">An editorial note.</div>
      <div class="prov1Hdr" id="pr9A-ps2-">Explanatory material</div>
      <table class="tbl table"><tbody>
        <tr><td><p><em>Explanation</em> 1.—This covers paper permits.</p></td></tr>
        <tr><td><p>Illustrations</p></td></tr>
        <tr><td><p>(a) A permit marked “é”.</p></td></tr>
        <tr><td><p>(b) A permit with two labels.</p></td></tr>
        <tr><td><p>First Exception.—A permit issued before July.</p></td></tr>
      </tbody></table>
      <table class="tbl table">
        <tr><td>Group</td><td colspan="2">Label</td></tr>
        <tr><td><table class="tbl table"><tr><td>Nested</td></tr></table></td><td></td></tr>
      </table>
      <p>The registrar may issue a replacement.</p>
    </div>
  </div>
  <div class="schedule">
    <div class="sHdr" id="Sc-">THE SCHEDULE</div>
    <table><tr><td>1.</td><td>Approved permits</td></tr></table>
  </div>
</div>
""".encode()


def test_saved_html_preserves_table_roles_ranges_and_schedule(tmp_path):
    source = tmp_path / "saved.html"
    source.write_bytes(CAPTURE)
    first = tmp_path / "first.zip"
    second = tmp_path / "second.zip"
    assert main(["import-sso", str(source), "--output", str(first)]) == 0
    assert main(["import-sso", str(source), "--output", str(second)]) == 0
    assert first.read_bytes() == second.read_bytes()
    assert first.stat().st_mode & 0o077 == 0
    assert main(["import-sso", str(source), "--output", str(first)]) == 2
    with ZipFile(first) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["archive_sha256"] == sha256(CAPTURE).hexdigest()
        assert manifest["saved_url"] == "https://sso.agc.gov.sg/Act/Fictional"
        assert manifest["title"] == "Fictional Act"
        assert manifest["front"]["id"] == "front"
        (schedule,) = manifest["schedules"]
        assert schedule["anchor"] == "Sc-"
        assert b"1. Approved permits" in bundle.read(schedule["path"])
        (section,) = manifest["sections"]
        assert section["id"] == "s9A"
        assert section["anchor"] == "pr9A-"
        data = bundle.read(section["path"])
        assert sha256(data).hexdigest() == section["sha256"]
        assert "9A.\u00a0The holder" in data.decode()
        assert b"Explanatory material" in data
        assert b"An editorial note" not in data
        assert data.endswith(b"The registrar may issue a replacement.")
        examples, outer, nested = section["tables"]
        assert [row["kind"] for row in examples["rows"]] == [
            "explanation",
            "illustration_heading",
            "illustration",
            "illustration",
            "table_row",
        ]
        cell = examples["rows"][2]["cells"][0]
        assert (
            data[cell["start"] : cell["end"]].decode().strip()
            == "(a) A permit marked “é”."
        )
        assert outer["start"] <= nested["start"] < nested["end"] <= outer["end"]
        assert outer["rows"][0]["cells"][1]["colspan"] == 2
        assert len(outer["rows"]) == 2
        assert len(nested["rows"]) == 1
        assert data[nested["start"] : nested["end"]].strip() == b"Nested"
        blank = outer["rows"][1]["cells"][1]
        assert blank["start"] == blank["end"]


def test_analysis_uses_verified_capture_context_distinct_from_source_bytes(tmp_path):
    source = tmp_path / "saved.html"
    source.write_bytes(CAPTURE)
    outputs = {}
    for captured_on, in_force_on in (
        ("2026-11-25", "2026-11-22"),
        ("2026-11-25", "2026-11-23"),
    ):
        capture = tmp_path / f"capture-{in_force_on}.zip"
        report = tmp_path / f"report-{in_force_on}.zip"
        assert (
            main(
                [
                    "import-sso",
                    str(source),
                    "--captured-on",
                    captured_on,
                    "--in-force-on",
                    in_force_on,
                    "--output",
                    str(capture),
                ]
            )
            == 0
        )
        assert (
            main(
                [
                    "analyze",
                    str(capture),
                    "--sso-selection",
                    "s9A",
                    "--output",
                    str(report),
                ]
            )
            == 0
        )
        with ZipFile(report) as bundle:
            (selection,) = load_artifact(bundle.read("ast.json")).artifact.sources
            identity = selection.metadata
            assert identity.statute == "Fictional Act"
            assert identity.jurisdiction == "SG"
            assert identity.url == "https://sso.agc.gov.sg/Act/Fictional#pr9A-"
            assert identity.provision == "9A"
            assert identity.provenance.model_dump() == {
                "version_label": "Saved version",
                "generated_label": "HTML created on: 22 Nov 2026",
                "captured_on": captured_on,
                "in_force_on": in_force_on,
                "capture_sha256": sha256(CAPTURE).hexdigest(),
                "selection_id": "s9A",
            }
            assert selection.original_bytes() == bundle.read("source.txt")
            assert selection.original_bytes() == parse_capture(CAPTURE).sections[0].data
            info = json.loads(bundle.read("manifest.json"))
            outputs[in_force_on] = (
                selection.sha256,
                info["interpretation_input_sha256"],
            )
    first, second = outputs.values()
    assert first[0] == second[0]
    assert first[1] != second[1]


def test_capture_selection_rejects_changed_bytes_and_ambiguous_context(tmp_path):
    source = tmp_path / "saved.html"
    source.write_bytes(CAPTURE)
    capture = tmp_path / "capture.zip"
    assert main(["import-sso", str(source), "--output", str(capture)]) == 0
    tampered = tmp_path / "tampered.zip"
    with ZipFile(capture) as original, ZipFile(tampered, "w") as changed:
        for name in original.namelist():
            data = original.read(name)
            changed.writestr(
                name,
                data.replace(b"return", b"retain")
                if name == "selections/s9A.txt"
                else data,
            )
    output = tmp_path / "unused.zip"
    for archive, options in (
        (tampered, ["--sso-selection", "s9A"]),
        (capture, ["--sso-selection", "s9A", "--statute", "Other Act"]),
        (capture, ["--sso-selection", "s15"]),
    ):
        assert main(["analyze", str(archive), "--output", str(output), *options]) == 1
        assert not output.exists()


def test_labelled_schedule_rows_index_the_same_cell_bytes_as_the_diagram(tmp_path):
    raw = CAPTURE.replace(
        b"<td>1.</td><td>Approved permits</td>",
        (
            '<td class="sIndentNo">1.</td><td class="pIndentTxt">Café permits.</td>'
            '</tr><tr><td class="sIndentNo">2.</td><td class="pIndentTxt">Other licences.</td>'
        ).encode(),
    )
    source = tmp_path / "source.html"
    source.write_bytes(raw)
    output = tmp_path / "capture.zip"
    assert main(["import-sso", str(source), "--output", str(output)]) == 0
    with ZipFile(output) as bundle:
        (record,) = json.loads(bundle.read("manifest.json"))["schedules"]
        data = bundle.read(record["path"])
    assert data == "THE SCHEDULE\n1. Café permits.\n2. Other licences.".encode()
    result = analyze(data)
    assert result.validated.artifact.status == "unsupported"
    assert "Schedule entry 1. Café permits." in result.diagram
    assert result.validated.artifact.sources[0].original_bytes() == data
    _, first, second = result.source_map["nodes"]
    for row, node in zip(record["entries"], (first, second), strict=True):
        assert [(anchor["start"], anchor["end"]) for anchor in node["anchors"]] == [
            (row["start"], row["number_end"]),
            (row["body_start"], row["end"]),
        ]


@pytest.mark.parametrize(
    "text",
    [
        "THE SCHEDULE\n1. Café permits.\n3. Other licences.",
        "THE SCHEDULE\n1. Café permits.\n2. Other licences\n mentioned in Part 1.",
        "First permit\n1. Café permits.\n2. Other licences.",
    ],
)
def test_schedule_layout_abstains_without_complete_consecutive_rows(text):
    assert "Schedule entry" not in analyze(text.encode()).diagram


@pytest.mark.parametrize(
    "data",
    [
        b"not an SSO capture",
        CAPTURE.replace(b"9A.", b"9B."),
        CAPTURE.replace(b"Nested", b'<img alt="Diagram">'),
        CAPTURE.replace(b'colspan="2"', b'colspan="bad"'),
    ],
)
def test_import_rejects_wrong_capture_or_unrecoverable_structure(data):
    with pytest.raises(CompilerError, match="SSO_CAPTURE"):
        parse_capture(data)
