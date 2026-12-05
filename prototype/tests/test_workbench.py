import json
import os
import subprocess
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest
from yuho.ast import Artifact, Effect, Link, Reference
from yuho.review_overlay import ReviewAttribution, build_review_overlay
from yuho.source import MAX_SOURCE_BYTES, Anchor, SourceMetadata, ingest_source
from yuho.validate import MAX_ARTIFACT_BYTES, validate_artifact
from yuho.workbench import create_server


@pytest.fixture
def workbench(tmp_path):
    mermaid_bundle = tmp_path / "mermaid.min.js"
    mermaid_bundle.write_bytes(b"window.mermaid = {};")
    with create_server(mermaid_bundle, 0) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        try:
            yield connection
        finally:
            connection.close()
            server.shutdown()
            thread.join()


def test_workbench_serves_local_assets_and_exact_source_ranges(workbench):
    for route, media_type in (
        ("/", "text/html"),
        ("/workbench.css", "text/css"),
        ("/workbench.js", "text/javascript"),
        ("/mermaid.js", "text/javascript"),
    ):
        workbench.request("GET", route)
        response = workbench.getresponse()
        assert response.status == 200
        assert response.getheader("Content-Type").startswith(media_type)
        assert response.getheader("Cache-Control") == "no-store"
        assert "default-src 'none'" in response.getheader("Content-Security-Policy")
        assert response.read()

    body = "If the café permit is current,\r\n  the clerk must send the notice.\r\n".encode()
    headers = {"Content-Type": "application/octet-stream"}
    workbench.request("POST", "/api/analyze", body, headers)
    response = workbench.getresponse()
    assert response.status == 200
    payload = json.loads(response.read())
    assert payload["status"] == "interpreted"
    assert payload["issues"] == []
    assert payload["unresolved_references"] == 0
    assert payload["diagram"].startswith("flowchart TD\n")
    sources = payload["source_map"]["sources"]
    assert [source["sha256"] for source in sources] == [sha256(body).hexdigest()]
    nodes = payload["source_map"]["nodes"]
    condition = next(node for node in nodes if node["kind"] == "atom")
    (anchor,) = condition["anchors"]
    assert (
        body[anchor["start"] : anchor["end"]] == "the café permit is current".encode()
    )
    assert payload["source_map"]["edges"]

    workbench.request(
        "POST", "/api/analyze", b"The clerk may not issue a permit.", headers
    )
    response = workbench.getresponse()
    assert response.status == 200
    payload = json.loads(response.read())
    assert payload["status"] == "ambiguous"
    (issue,) = payload["issues"]
    assert issue["status"] == "ambiguous" and issue["reason"]
    assert issue["id"] == payload["source_map"]["nodes"][0]["id"]

    body = (
        b"(2) The holder must give notice.\r\n"
        b"(3) The clerk shall issue a certificate under section 8."
    )
    workbench.request("POST", "/api/analyze", body, headers)
    response = workbench.getresponse()
    assert response.status == 200
    assert json.loads(response.read())["unresolved_references"] == 1


def test_workbench_inspects_a_saved_cross_provision_artifact(workbench):
    left = ingest_source("first", b"The permit has the meaning given in section 2.")
    right = ingest_source(
        "second",
        "A café permit is a paper licence.\r\n".encode(),
        SourceMetadata(provision="2"),
    )
    mention = Anchor(source_id=left.id, start=36, end=45)
    assert left.recover_text(mention) == "section 2"
    target = Anchor(source_id=right.id, start=0, end=len(right.original_bytes()) - 2)
    artifact = Artifact(
        schema_version="yuho.semantic-ast/v1",
        status="interpreted",
        sources=(left, right),
        roots=("first_effect", "second_effect"),
        nodes=(
            Effect(
                id="first_effect",
                kind="effect",
                mode="state",
                anchors=(mention,),
                references=(Link(to="citation", anchors=(mention,)),),
            ),
            Reference(
                id="citation",
                kind="reference",
                anchors=(mention,),
                resolution="local",
                target=Link(to="second_effect", anchors=(mention, target)),
            ),
            Effect(id="second_effect", kind="effect", mode="state", anchors=(target,)),
        ),
    )
    headers = {"Content-Type": "application/octet-stream"}
    body = artifact.model_dump_json().encode()
    workbench.request("POST", "/api/inspect", body, headers)
    response = workbench.getresponse()
    assert response.status == 200
    payload = json.loads(response.read())
    assert payload["sources"] == {left.id: left.text, right.id: right.text}
    sources = payload["source_map"]["sources"]
    assert sources[1]["metadata"]["provision"] == "2"
    edge = next(
        edge for edge in payload["source_map"]["edges"] if edge["kind"] == "refers_to"
    )
    assert edge["target"] == "n_second_effect"
    assert edge["anchors"] == [mention.model_dump(), target.model_dump()]

    workbench.request(
        "POST", "/api/inspect", body.replace("café".encode(), b"Cafe"), headers
    )
    response = workbench.getresponse()
    assert response.status == 422
    assert json.loads(response.read())["diagnostics"][0]["code"] == "SOURCE_DIGEST"


def test_workbench_opens_an_attributed_review_with_both_readings(workbench):
    raw = b"No person may retain a record."
    source = ingest_source("selection", raw)
    effect = Effect(
        id="effect",
        kind="effect",
        mode="permit",
        anchors=(Anchor(source_id=source.id, start=0, end=len(raw)),),
    )
    prediction = Artifact(
        schema_version="yuho.semantic-ast/v1",
        status="interpreted",
        sources=(source,),
        roots=(effect.id,),
        nodes=(effect,),
    )
    reviewed = prediction.model_copy(
        update={"nodes": (effect.model_copy(update={"mode": "prohibit"}),)}
    )
    body = build_review_overlay(
        validate_artifact(prediction),
        validate_artifact(reviewed),
        ReviewAttribution(
            reviewer="Synthetic fixture reviewer",
            reviewer_kind="model",
            review_status="independently_reviewed",
            reviewed_on="2026-01-02",
            independent_of_predictions=True,
        ),
    )
    workbench.request(
        "POST", "/api/inspect", body, {"Content-Type": "application/octet-stream"}
    )
    response = workbench.getresponse()
    assert response.status == 200
    original = json.loads(response.read())
    review = original["review"]
    reviewed_payload = review["reading"]
    assert (
        original["sources"] == reviewed_payload["sources"] == {source.id: raw.decode()}
    )
    assert (
        original["source_map"]["sources"] == reviewed_payload["source_map"]["sources"]
    )
    assert "PERMIT" in original["diagram"]
    assert "PROHIBIT" in reviewed_payload["diagram"]
    assert review["attribution"] == {
        "reviewer": "Synthetic fixture reviewer",
        "reviewer_kind": "model",
        "review_status": "independently_reviewed",
        "reviewed_on": "2026-01-02",
        "independent_of_predictions": True,
    }


@pytest.mark.parametrize(
    ("method", "path", "body", "headers", "status"),
    [
        ("GET", "/ast.json", None, {}, 404),
        ("GET", "/", None, {"Host": "external.example"}, 403),
        ("POST", "/api/analyze", b"x", {"Origin": "https://external.example"}, 403),
        ("POST", "/api/analyze", b"x", {"Content-Type": "text/plain"}, 415),
        (
            "POST",
            "/api/analyze",
            b"x",
            {"Content-Type": "application/octet-stream", "Content-Length": "X"},
            400,
        ),
        (
            "POST",
            "/api/analyze",
            b"",
            {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(MAX_SOURCE_BYTES + 1),
            },
            413,
        ),
        (
            "POST",
            "/api/inspect",
            b"",
            {
                "Content-Type": "application/octet-stream",
                "Content-Length": str(MAX_ARTIFACT_BYTES + 1),
            },
            413,
        ),
        (
            "POST",
            "/api/analyze",
            b"\xff",
            {"Content-Type": "application/octet-stream"},
            422,
        ),
    ],
)
def test_workbench_rejects_invalid_requests(
    workbench, method, path, body, headers, status
):
    workbench.request(method, path, body, headers)
    response = workbench.getresponse()
    assert response.status == status
    assert json.loads(response.read())["diagnostics"][0]["message"]


def test_workbench_edit_ranges_and_render_failures():
    prefix = os.environ.get("YUHO_MERMAID_TEST_PREFIX")
    if prefix is None:
        pytest.skip("Set YUHO_MERMAID_TEST_PREFIX for the local jsdom installation.")
    subprocess.run(
        ["node", Path(__file__).with_name("check_workbench.mjs"), prefix],
        check=True,
        capture_output=True,
        text=True,
    )
