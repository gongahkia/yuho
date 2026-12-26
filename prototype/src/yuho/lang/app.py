"""A local web page: read a provision, answer questions about the facts, and edit `.yh` files.

It listens on the loopback address only and never writes to the library.
"""

import json
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .compile import Checked, TestResult, check_file, check_text
from .english import english
from .evaluate import decide, is_offence
from .export import decision_data, facts_from, findings_data, statute_data
from .ground import Grounding
from .library import Act, acts

_STATIC = {
    "/": ("index.html", "text/html"),
    "/app.css": ("app.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
_LIMIT = 1_000_000


class Refused(Exception):
    pass


def _chars(grounding: Grounding, spans) -> list[list[int]]:
    data = grounding.source.text.encode()
    return [[len(data[: a.start].decode()), len(data[: a.end].decode())] for a in spans]


def _marks(grounding: Grounding) -> list[dict[str, object]]:
    """Where each named thing of a provision sits in the section's text, in characters."""
    statute = grounding.statute
    found: list[dict[str, object]] = []
    owners: list[tuple[str, object]] = []
    from .tree import elements_of

    owners += [(e.name, e) for e in elements_of(statute.elements)]
    owners += [(e.name, e) for e in statute.effects]
    for exception in statute.exceptions:
        owners += [(exception.label, exception)] if exception.text is not None else []
        owners += [(e.name, e) for e in elements_of(exception.trees)]
    for name, node in owners:
        if (quote := grounding.quotes.get(id(node))) is not None:
            found.append(
                {
                    "name": name,
                    "role": quote.role,
                    "spans": _chars(grounding, quote.anchors),
                }
            )
    if statute.penalties and grounding.punishment:
        found.append(
            {
                "name": "penalty",
                "role": "penalty",
                "spans": _chars(grounding, grounding.punishment),
            }
        )
    return found


def _runs(checked: Checked, grounding: Grounding) -> list[dict[str, object]]:
    """The section's illustrations and the author's tests, each with how the encoding decided it."""
    statute = grounding.statute
    done: dict[int, TestResult] = {
        t.test.span.start: t for t in checked.tests if t.statute is statute
    }

    def row(kind: str, label: str, quote: str | None, span_start: int):
        ran = done.get(span_start)
        if ran is None:  # an illustration that carries no facts
            return {"kind": kind, "label": label, "quote": quote, "run": False}

        def name(fact) -> str:
            return f"{fact.section}.{fact.name}" if fact.section else fact.name

        return {
            "kind": kind,
            "label": label,
            "quote": quote,
            "run": True,
            "given": [name(f) for f in ran.test.given],
            "without": [name(f) for f in ran.test.without],
            "expect": ran.test.expect,
            "passed": ran.passed,
            "got": ran.decision.result.wording() if ran.decision else None,
        }

    rows = [
        row("illustration", i.label or str(n), i.text.value, i.span.start)
        for n, i in enumerate(statute.illustrations, 1)
    ]
    return rows + [row("test", t.name, None, t.span.start) for t in statute.tests]


class Service:
    def __init__(self, library: Path) -> None:
        self.library = library

    def act(self, name: object) -> Act:
        found = acts(self.library)
        if name not in found:
            raise Refused(f"No Act named {name}.")
        return found[str(name)]

    def checked(self, act: Act, section: object) -> tuple[Checked, Grounding]:
        path = act.files.get(str(section))
        if path is None:
            raise Refused(f"Section {section} is not encoded.")
        checked = check_file(path)
        grounding = next(
            (g for g in checked.groundings if g.statute.section == section), None
        )
        if grounding is None:
            raise Refused(f"Section {section} has no statute text beside it.")
        return checked, grounding

    def acts(self) -> list[dict[str, object]]:
        listed = []
        for name, act in acts(self.library).items():
            sections = [
                {
                    "section": number,
                    "title": statute.title,
                    "kind": "offence" if is_offence(statute) else statute.kind,
                }
                for number, statute in act.provisions.items()
            ]
            listed.append(
                {
                    "act": name,
                    "title": act.title,
                    "version": act.info.get("version"),
                    "url": act.info.get("url"),
                    "sections": sections,
                }
            )
        return listed

    def text(
        self, act: Act, section: str, values: dict[str, object]
    ) -> dict[str, object]:
        checked, grounding = self.checked(act, section)
        shown: dict[object, str] = {True: "yes", False: "no", None: "unknown"}
        marks = [
            {**mark, "value": shown.get(values.get(str(mark["name"])), "unknown")}
            for mark in _marks(grounding)
        ]
        return {
            "section": section,
            "title": grounding.statute.title,
            "text": grounding.source.text,
            "marks": marks,
            "checked": checked.ok,
        }

    def decide(self, body: dict[str, object]) -> dict[str, object]:
        act, section = self.act(body.get("act")), str(body.get("section"))
        lists: list[list[str]] = []
        for key in ("given", "without", "skipped", "raise"):
            names = body.get(key) or []
            if not isinstance(names, list) or not all(
                isinstance(n, str) for n in names
            ):
                raise Refused("given, without, skipped and raise are lists of names.")
            lists.append(names)
        self.checked(act, section)
        try:
            facts = facts_from(act.provisions, section, lists[0], lists[1])
            skipped = facts_from(act.provisions, section, lists[2], [])
            decision = decide(
                act.provisions,
                section,
                facts,
                frozenset(skipped),
                True,
                frozenset(lists[3]),
            )
        except ValueError as error:
            raise Refused(str(error)) from error
        wanted = dict.fromkeys(
            [
                section,
                *([decision.next.section] if decision.next else []),
                *(r.section for r in decision.follow_on),
            ]
        )
        texts = {
            number: self.text(
                act,
                number,
                dict(decision.results[number].values)
                if number in decision.results
                else {},
            )
            for number in wanted
        }
        return {**decision_data(decision), "texts": texts}

    def section(self, act_name: str, section: str) -> dict[str, object]:
        act = self.act(act_name)
        checked, grounding = self.checked(act, section)
        return {
            "yh": act.files[section].read_text(encoding="utf-8"),
            "text": self.text(act, section, {}),
            "statute": statute_data(grounding),
            "english": english(
                grounding.statute,
                any(p.kind == "general_exception" for p in act.provisions.values()),
            ),
            "runs": _runs(checked, grounding),
            "findings": findings_data(checked),
        }

    def check(self, body: dict[str, object]) -> dict[str, object]:
        act, section, yh = (
            self.act(body.get("act")),
            str(body.get("section")),
            body.get("yh"),
        )
        if not isinstance(yh, str):
            raise Refused("yh is the text of a .yh file.")
        source = act.source(section)
        others = {n: s for n, s in act.provisions.items() if n != section}
        checked = check_text(
            yh, "statute.yh", source.read_bytes() if source else None, others
        )
        return {
            "ok": checked.ok,
            "findings": findings_data(checked),
            "tests": {
                "passed": sum(t.passed for t in checked.tests if not t.illustration),
                "total": sum(not t.illustration for t in checked.tests),
            },
            "illustrations": {
                "passed": sum(t.passed for t in checked.tests if t.illustration),
                "run": sum(t.illustration for t in checked.tests),
                "quoted": sum(len(s.illustrations) for s in checked.statutes),
            },
            "words": {
                "operative": checked.groundings[0].words if checked.groundings else 0,
                "quoted": checked.groundings[0].covered if checked.groundings else 0,
            },
        }


class _Handler(BaseHTTPRequestHandler):
    server_version = "Yuho"

    def __init__(self, service: Service, *args, **kwargs) -> None:
        self.service = service
        super().__init__(*args, **kwargs)

    def log_message(self, *args) -> None:  # quiet
        pass

    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'"
        )
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, value: object) -> None:
        self._send(
            status, json.dumps(value, ensure_ascii=False).encode(), "application/json"
        )

    @property
    def _port(self) -> int:
        return int(getattr(self.server, "server_port"))

    def _local(self) -> bool:
        port = self._port  # another site must not be able to drive this page
        return self.headers.get_all("Host") in (
            [f"127.0.0.1:{port}"],
            [f"localhost:{port}"],
        )

    def do_GET(self) -> None:
        url = urlparse(self.path)
        if not self._local():
            return self._json(
                403, {"error": "Open this page using its printed loopback address."}
            )
        try:
            if url.path in _STATIC:
                name, kind = _STATIC[url.path]
                return self._send(
                    200, files("yuho").joinpath("lang", "web", name).read_bytes(), kind
                )
            if url.path == "/api/acts":
                return self._json(200, self.service.acts())
            if url.path == "/api/section":
                query = parse_qs(url.query)
                return self._json(
                    200,
                    self.service.section(
                        query.get("act", [""])[0], query.get("section", [""])[0]
                    ),
                )
        except Refused as error:
            return self._json(400, {"error": str(error)})
        self._json(404, {"error": "Not found."})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        origin = self.headers.get("Origin")
        own = (
            f"http://127.0.0.1:{self._port}",
            f"http://localhost:{self._port}",
        )
        if not self._local() or (origin is not None and origin not in own):
            return self._json(
                403, {"error": "Open this page using its printed loopback address."}
            )
        if (
            self.headers.get_content_type() != "application/json"
            or not 0 < length <= _LIMIT
        ):
            return self._json(400, {"error": "Send JSON."})
        try:
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise Refused("Send a JSON object.")
            routes = {
                "/api/decide": self.service.decide,
                "/api/check": self.service.check,
            }
            if self.path not in routes:
                return self._json(404, {"error": "Not found."})
            self._json(200, routes[self.path](body))
        except (Refused, json.JSONDecodeError, UnicodeDecodeError) as error:
            self._json(400, {"error": str(error)})


def create_server(library: Path, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), partial(_Handler, Service(library)))


def main(library: Path, port: int) -> None:
    with create_server(library, port) as server:
        print(f"Yuho at http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
