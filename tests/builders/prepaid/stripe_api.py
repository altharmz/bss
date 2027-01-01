"""A fake Stripe on a local thread (#922): the requests the adapter makes, with the state that
`stripe-mock` does not keep.

A card is its PaymentMethod id; `cards` says how it behaves when it is charged: `ok`,
`declined`, `expired`, `authentication` (refused, as Stripe does off session) or `action`
(the PaymentIntent waits for the customer), and `processing` (undecided until `decide`).
`taken` counts the money per PaymentIntent, and confirming follows Stripe's states, so a
second confirmation of one takes nothing. `answers` queues raw answers for the next requests:
a (status, body), or `DROP`, which handles the request and closes without an answer.
`recorded` is every request, for the check against stripe-mock (stripe_shapes.py).
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, urlsplit

KEY = "sk_test_fake"
DROP = "drop"
# what `POST /payment_intents` is sent, as stripe-mock accepts it: Stripe refuses any other name
INTENT_FORM = {
    "amount",
    "currency",
    "customer",
    "payment_method",
    "allowed_payment_method_types[0]",
    "metadata[bss_command]",
}
DECLINES = {
    "declined": ("card_declined", "Your card has insufficient funds."),
    "expired": ("expired_card", "Your card has expired."),
    "authentication": ("authentication_required", "Your card was declined."),
}


def refusal(status: int, kind: str, code: str, message: str) -> tuple[int, Any]:
    return status, {"error": {"type": kind, "code": code, "message": message}}


class FakeStripe:
    def __init__(self) -> None:
        self.cards: dict[str, str] = {}
        self.methods: dict[str, dict[str, Any]] = {}
        self.customers: list[str] = []
        self.intents: dict[str, dict[str, Any]] = {}
        self.taken: dict[str, int] = {}
        self.answers: list[Any] = []
        self.calls: list[str] = []
        self.recorded: list[tuple[str, str, dict[str, str]]] = []
        self.headers: list[dict[str, str]] = []
        self.livemode = False
        self.page_size = 100
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self) -> "FakeStripe":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()

    def add(self, token: str, behaviour: str = "ok", **over: Any) -> str:
        """A card entered in Stripe's form: its PaymentMethod, not attached to anyone."""
        self.cards[token] = behaviour
        self.methods[token] = {
            "id": token,
            "object": "payment_method",
            "type": "card",
            "customer": None,
            "livemode": False,
            "card": {"brand": "visa", "last4": "4242", "exp_month": 12, "exp_year": 2030},
        } | over
        return token

    def decide(self, intent_id: str) -> None:
        self.intents[intent_id]["status"] = "succeeded"
        self.taken[intent_id] = self.intents[intent_id]["amount"]
        self.intents[intent_id]["amount_received"] = self.intents[intent_id]["amount"]

    # -- the requests ------------------------------------------------------------------

    def handle(self, method: str, path: str, form: dict[str, str]) -> tuple[int, Any]:
        path, query = urlsplit(path).path, urlsplit(path).query
        parts = path.removeprefix("/v1/").split("/")
        if parts == ["customers"]:
            self.customers.append(f"cus_{len(self.customers) + 1}")
            return 200, self._live({"id": self.customers[-1], "object": "customer"})
        if parts[0] == "payment_methods" and parts[1] in self.methods:
            found = self.methods[parts[1]]
            if method == "POST":
                if found["customer"]:
                    return refusal(
                        400, "invalid_request_error", "", "The payment method is already attached."
                    )
                if self.cards[parts[1]] == "refused at attach":
                    return refusal(402, "card_error", "card_declined", "Your card was declined.")
                assert form["customer"] in self.customers
                found["customer"] = form["customer"]
            return 200, self._live(found)
        if parts == ["payment_intents"]:
            return self._create(form) if method == "POST" else self._list(dict(parse_qsl(query)))
        if parts[0] == "payment_intents" and parts[1] in self.intents:
            intent = self.intents[parts[1]]
            if parts[2:] == ["confirm"]:
                return self._confirm(intent, form)
            if parts[2:] == ["cancel"]:
                if intent["status"] in ("succeeded", "canceled", "processing"):
                    return self._unexpected(intent)
                intent["status"] = "canceled"
            return 200, self._live(intent)
        return refusal(404, "invalid_request_error", "resource_missing", f"No such object: {path}")

    def _live(self, answer: dict[str, Any]) -> dict[str, Any]:
        return answer | {"livemode": self.livemode}

    @staticmethod
    def _unexpected(intent: dict[str, Any]) -> tuple[int, Any]:
        return refusal(
            400,
            "invalid_request_error",
            "payment_intent_unexpected_state",
            f"This PaymentIntent has a status of {intent['status']}.",
        )

    def _create(self, form: dict[str, str]) -> tuple[int, Any]:
        assert set(form) == INTENT_FORM
        method = self.methods[form["payment_method"]]
        assert method["customer"] == form["customer"]  # Stripe refuses another's card
        if int(form["amount"]) < 50:
            return refusal(400, "invalid_request_error", "amount_too_small", "Amount too small.")
        intent_id = f"pi_{len(self.intents) + 1}"
        self.intents[intent_id] = {
            "id": intent_id,
            "object": "payment_intent",
            "amount": int(form["amount"]),
            "currency": form["currency"],
            "customer": form["customer"],
            "payment_method": form["payment_method"],
            "metadata": {"bss_command": form["metadata[bss_command]"]},
            "status": "requires_confirmation",
            "last_payment_error": None,
            "created": int(time.time()),
            "amount_received": 0,
        }
        return 200, self._live(self.intents[intent_id])

    def _list(self, query: dict[str, str]) -> tuple[int, Any]:
        """Newest first, `page_size` at a time, as Stripe lists them."""
        assert set(query) - {"starting_after"} == {"limit", "created[gte]", "created[lt]"}
        since, until = int(query["created[gte]"]), int(query["created[lt]"])
        found = [i for i in reversed(self.intents.values()) if since <= i["created"] < until]
        if "starting_after" in query:
            ids = [i["id"] for i in found]
            found = found[ids.index(query["starting_after"]) + 1 :]
        size = min(self.page_size, int(query["limit"]))
        page = [self._live(i) for i in found[:size]]
        return 200, {"object": "list", "data": page, "has_more": len(found) > size}

    def _confirm(self, intent: dict[str, Any], form: dict[str, str]) -> tuple[int, Any]:
        assert form == {"off_session": "true"}
        if intent["status"] != "requires_confirmation":
            return self._unexpected(intent)
        behaviour = self.cards[intent["payment_method"]]
        if behaviour in DECLINES:
            code, message = DECLINES[behaviour]
            error = {"type": "card_error", "code": code, "message": message}
            if behaviour == "declined":
                error["decline_code"] = "insufficient_funds"
            intent |= {"status": "requires_payment_method", "last_payment_error": error}
            return 402, {"error": error}
        if behaviour == "action":
            intent["status"] = "requires_action"
        elif behaviour == "processing":
            intent["status"] = "processing"
        else:
            self.decide(intent["id"])
        return 200, self._live(intent)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                form = dict(parse_qsl(self.rfile.read(length).decode(), strict_parsing=length > 0))
                fake.calls.append(f"{self.command} {self.path.removeprefix('/v1')}")
                fake.recorded.append((self.command, self.path, form))
                fake.headers.append(dict(self.headers))
                queued = fake.answers.pop(0) if fake.answers else None
                if queued == DROP:
                    fake.handle(self.command, self.path, form)
                    self.close_connection = True
                    self.connection.close()
                    return
                status, answer = queued or fake.handle(self.command, self.path, form)
                raw = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = _serve  # noqa: N815

            def log_message(self, *args: object) -> None:
                pass

        return Handler
