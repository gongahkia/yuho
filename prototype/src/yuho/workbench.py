"""Serve the workbench on loopback and analyze pasted bytes in memory."""

import json
from dataclasses import asdict
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from socket import socket

from .analysis import Analysis, analyze, render_analysis
from .ast import Issue, Reference
from .diagnostics import CompilerError, Diagnostic
from .lang.compile import BUNDLE_VERSION, open_bundle
from .review_overlay import REVIEW_OVERLAY_VERSION, load_review_overlay
from .source import MAX_SOURCE_BYTES
from .validate import MAX_ARTIFACT_BYTES, decode_document_json, load_artifact


def _reading(analysis: Analysis, *, inspect: bool) -> dict[str, object]:
    artifact = analysis.validated.artifact
    return {
        "status": artifact.status,
        "diagram": analysis.diagram,
        "source_map": analysis.source_map,
        "illustrations": (
            asdict(analysis.illustrations) if analysis.illustrations else None
        ),
        "sources": (
            {source.id: source.text for source in artifact.sources} if inspect else None
        ),
        "unresolved_references": sum(
            isinstance(node, Reference) and node.resolution == "unresolved"
            for node in artifact.nodes
        ),
        "issues": [
            {"id": f"n_{node.id}", "status": node.status, "reason": node.reason}
            for node in artifact.nodes
            if isinstance(node, Issue)
        ],
    }


def _inspect_reading(data: bytes) -> dict[str, object]:
    document = decode_document_json(data)
    if isinstance(document, dict) and document.get("schema_version") == BUNDLE_VERSION:
        return open_bundle(document)
    if (
        not isinstance(document, dict)
        or document.get("schema_version") != REVIEW_OVERLAY_VERSION
    ):
        return _reading(render_analysis(load_artifact(data)), inspect=True)
    prediction, reviewed, attribution = load_review_overlay(data)
    result = _reading(render_analysis(prediction), inspect=True)
    result["review"] = {
        "reading": _reading(render_analysis(reviewed), inspect=True),
        "attribution": attribution,
    }
    return result


class _WorkbenchHandler(BaseHTTPRequestHandler):
    timeout = 10

    def __init__(
        self,
        assets: dict[str, tuple[str, bytes]],
        request: socket,
        client_address: tuple[str, int],
        server: HTTPServer,
    ) -> None:
        self.assets = assets
        self.host = f"127.0.0.1:{server.server_port}"
        super().__init__(request, client_address, server)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        # Request paths and pasted text are private.
        pass

    def _respond(self, status: int, content_type: str, data: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline';"
            " connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status: int, result: object) -> None:
        self._respond(
            status, "application/json; charset=utf-8", json.dumps(result).encode()
        )

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"diagnostics": [{"message": message}]})

    def _local(self) -> bool:
        origin = f"http://{self.host}"
        if self.headers.get_all("Host") == [self.host] and self.headers.get_all(
            "Origin", [origin]
        ) == [origin]:
            return True
        self._error(403, "Open the workbench using its printed loopback address.")
        return False

    def do_GET(self) -> None:
        if not self._local():
            return
        asset = self.assets.get(self.path)
        if asset is None:
            self._error(404, "No resource at this path.")
        else:
            self._respond(200, *asset)

    def do_POST(self) -> None:
        if not self._local():
            return
        inspect = self.path == "/api/inspect"
        if not inspect and self.path != "/api/analyze":
            self._error(404, "No resource at this path.")
            return
        if self.headers.get_all("Content-Type") != ["application/octet-stream"]:
            self._error(415, "Send the input as UTF-8 bytes.")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (
            self.headers.get("Transfer-Encoding") is not None
            or len(lengths) != 1
            or not lengths[0].isascii()
            or not lengths[0].isdecimal()
            or len(lengths[0]) > 10
        ):
            self._error(400, "Expected a single byte length for the pasted text.")
            return
        length = int(lengths[0])
        limit = MAX_ARTIFACT_BYTES if inspect else MAX_SOURCE_BYTES
        if length > limit:
            self._error(413, f"The input exceeds {limit:,} UTF-8 bytes.")
            return
        data = self.rfile.read(length)
        if len(data) != length:
            self._error(400, "The request ended before the input was received.")
            return
        try:
            reading = (
                _inspect_reading(data)
                if inspect
                else _reading(analyze(data), inspect=False)
            )
        except CompilerError as error:
            self._json(422, {"diagnostics": [asdict(d) for d in error.diagnostics]})
            return
        self._json(200, reading)


def create_server(mermaid_bundle: Path, port: int) -> ThreadingHTTPServer:
    if not 0 <= port <= 65535:
        raise CompilerError(Diagnostic("PORT", "The port must be between 0 and 65535."))
    location = files("yuho").joinpath("workbench")
    assets = {
        route: (content_type, location.joinpath(name).read_bytes())
        for route, name, content_type in (
            ("/", "index.html", "text/html; charset=utf-8"),
            ("/workbench.css", "workbench.css", "text/css; charset=utf-8"),
            ("/workbench.js", "workbench.js", "text/javascript; charset=utf-8"),
        )
    }
    with mermaid_bundle.open("rb") as bundle:
        mermaid = bundle.read(8 * 1024 * 1024 + 1)
    if not mermaid or len(mermaid) > 8 * 1024 * 1024:
        raise CompilerError(
            Diagnostic(
                "MERMAID_BUNDLE",
                "Supply a local Mermaid JavaScript bundle up to 8 MiB.",
            )
        )
    assets["/mermaid.js"] = ("text/javascript; charset=utf-8", mermaid)
    return ThreadingHTTPServer(("127.0.0.1", port), partial(_WorkbenchHandler, assets))


def serve(mermaid_bundle: Path, port: int) -> None:
    with create_server(mermaid_bundle, port) as server:
        print(f"Yuho workbench at http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
