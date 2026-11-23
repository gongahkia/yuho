import json
from hashlib import sha256
from http.client import HTTPConnection
from threading import Thread

import pytest

from yuho.source import MAX_SOURCE_BYTES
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
