"""A fake TMF641 v4.2.0 service order provider on a local thread (#661).

It keeps the orders it is sent and answers the three calls the adapter makes:
`POST /serviceOrder`, `GET /serviceOrder?externalId=` and `GET /serviceOrder/{id}`. Every
order it answers is checked against the vendored `ServiceOrder` schema (and the posted body
against `ServiceOrder_Create`); leaving the `with` block fails on any problem, so neither
the adapter nor the fake can drift from TMF641.

`states` is the life of a new order: the first is the POST answer, each later
`GET /serviceOrder/{id}` moves one on and the last stays. `error` is the `errorMessage`
given to a `failed` or `rejected` order. `answers` queues raw answers for the next requests
(a status and a body, or `DROP`: the request is handled - an order is created - but the
connection closes with no answer).
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from tests import contract

ROOT = "/tmf-api/serviceOrdering/v4"
DROP = "drop"


class FakeTmf641:
    def __init__(self) -> None:
        self.orders: dict[str, dict[str, Any]] = {}
        self.polls: dict[str, int] = {}
        self.calls: list[tuple[str, str]] = []
        self.posted: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []
        self.states: list[str] = ["acknowledged", "inProgress", "completed"]
        self.error: dict[str, Any] | None = None
        self.answers: list[Any] = []
        self.invalid: list[str] = []  # schema problems of what was sent or answered
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}{ROOT}"

    def __enter__(self) -> "FakeTmf641":
        self.thread.start()
        return self

    def __exit__(self, kind: object, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        if kind is None:
            assert self.invalid == [], self.invalid

    def posts(self) -> int:
        return sum(1 for method, _ in self.calls if method == "POST")

    def _order(self, order_id: str) -> dict[str, Any]:
        order = self.orders[order_id]
        step = min(self.polls[order_id], len(self.states) - 1)
        state = self.states[step]
        answer = order | {"state": state}
        if state in ("failed", "rejected") and self.error is not None:
            answer["errorMessage"] = [{"@type": "ServiceOrderErrorMessage", **self.error}]
        self.invalid += contract.errors("TMF641", "ServiceOrder", answer)
        return answer

    def handle(self, method: str, target: str, body: Any) -> tuple[int, Any]:
        parts = urlsplit(target)
        path = parts.path.removeprefix(ROOT)
        if method == "POST" and path == "/serviceOrder":
            self.invalid += contract.errors("TMF641", "ServiceOrder_Create", body)
            self.posted.append(body)
            order_id = f"SO-{len(self.orders) + 1}"
            self.orders[order_id] = body | {
                "id": order_id,
                "href": f"{ROOT}/serviceOrder/{order_id}",
                "@type": "ServiceOrder",
            }
            self.polls[order_id] = 0
            return 201, self._order(order_id)
        if method == "GET" and path == "/serviceOrder":
            wanted = parse_qs(parts.query).get("externalId", [None])[0]
            return 200, [
                self._order(i) for i, o in self.orders.items() if o.get("externalId") == wanted
            ]
        if method == "GET" and path.startswith("/serviceOrder/"):
            order_id = path.removeprefix("/serviceOrder/")
            if order_id not in self.orders:
                return 404, {"code": "notFound", "reason": f"no service order {order_id}"}
            self.polls[order_id] += 1
            return 200, self._order(order_id)
        return 404, {"code": "notFound", "reason": target}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                fake.calls.append((self.command, self.path))
                fake.headers.append(dict(self.headers))
                if fake.answers:
                    queued = fake.answers.pop(0)
                    if queued == DROP:
                        fake.handle(self.command, self.path, body)
                        self.close_connection = True
                        self.connection.close()
                        return
                    status, answer = queued
                else:
                    status, answer = fake.handle(self.command, self.path, body)
                raw = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = _serve
            do_POST = _serve

            def log_message(self, *args: object) -> None:
                pass

        return Handler
