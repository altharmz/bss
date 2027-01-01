"""Stripe in test mode, `BSS_PAYMENT_ADAPTER=stripe` (#922, docs/decisions/payments.md).

A charge is a PaymentIntent: `prepare` creates it unconfirmed, `charge` confirms it
`off_session`, `result` reads it by its id. No request carries an idempotency key: Stripe
replays the first answer of a key for a day, a 500 included, and forgets the key later. What
prevents a second charge is that the BSS confirms one stored PaymentIntent, which Stripe takes
the money of once. A repeated `prepare` makes another PaymentIntent that nobody confirms.

A refused PaymentIntent goes back to `requires_payment_method` and could be confirmed again,
so it is cancelled before the charge counts as declined; so is one that waits for the customer
(`requires_action`), who is not there. If Stripe took the money after all, the cancellation is
refused and the PaymentIntent read again.

Saving a card (`card`) attaches its PaymentMethod to a Stripe Customer of its own, which a
later charge needs; the Customer is read from the PaymentMethod, so the BSS keeps no id of it,
and Stripe is told nothing about the person.

Test mode only: a live key is refused here and at startup, and so is any answer that says
`livemode`. The HTTP client is the standard library's, as in the TMF641 adapter: seven
requests and a list, no retries behind our back, no dependency.
"""

import http.client
import json
import re
import ssl
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode, urlsplit

from app.integrations.payment.interface import (
    Card,
    CardRejected,
    ChargeResult,
    PaymentDeclined,
    PaymentTemporary,
    PaymentUnreachable,
)
from app.secret_rules import check_stripe_key

URL = "https://api.stripe.com"
VERSION = "2026-12-16.endive"  # the answers' shape, whatever the account's default is

# https://docs.stripe.com/currencies (31 December 2026). An amount is sent in the currency's
# minor unit; every currency not named here has two decimals.
ZERO_DECIMAL = frozenset("BIF CLP DJF GNF JPY KMF KRW MGA PYG RWF VND VUV XAF XOF XPF".split())
# sent with two decimals, which must be 00
WHOLE_ONLY = frozenset({"ISK", "UGX"})
# three decimals in ISO 4217: Stripe's list does not say how to send them, and a wrong guess
# charges ten times the amount or a tenth of it
THREE_DECIMAL = frozenset("BHD IQD JOD KWD LYD OMR TND".split())

METHOD_ID = re.compile(r"pm_\w+", re.ASCII)
INTENT_ID = re.compile(r"pi_\w+", re.ASCII)
UNEXPECTED_STATE = "payment_intent_unexpected_state"
AMOUNT_CODES = ("amount_too_small", "amount_too_large")
ANSWERED = (200, 400, 402, 404)  # the statuses that say something about the request itself


class LiveMode(Exception):
    """Stripe answered with an object of the live mode: real money, never expected here."""


def minor_units(amount: Decimal, currency: str) -> int:
    """The amount as Stripe wants it; ValueError when it is not exactly that many units."""
    if currency in THREE_DECIMAL:
        raise ValueError(f"{currency} is not supported with Stripe")
    if currency in WHOLE_ONLY and amount != amount.to_integral_value():
        raise ValueError(f"{amount} {currency} is not a whole amount")
    units = amount.scaleb(0 if currency in ZERO_DECIMAL else 2)
    if amount <= 0 or units != units.to_integral_value():
        raise ValueError(f"{amount} {currency} is not an amount Stripe can charge exactly")
    return int(units)


def _reason(error: Any) -> str:
    """Stripe's code and message. Not its `decline_code`: Stripe asks not to tell a customer
    that a card is reported lost or stolen, and the reason may be shown to one."""
    error = error if isinstance(error, dict) else {}
    code, message = error.get("code") or error.get("type"), error.get("message")
    return ": ".join(str(part) for part in (code, message) if part) or "refused by the gateway"


def _expires(card: dict[str, Any]) -> datetime | None:
    """A card is valid through the last day of its month: the first instant after it, UTC."""
    year, month = card.get("exp_year"), card.get("exp_month")
    if not isinstance(year, int) or not isinstance(month, int):
        return None
    return datetime(year + month // 12, month % 12 + 1, 1, tzinfo=UTC)


class StripePayment:
    def __init__(self, key: str, *, timeout: float = 10.0, url: str = URL) -> None:
        check_stripe_key(key)
        parts = urlsplit(url)
        self.https = parts.scheme == "https"
        self.host = parts.hostname or ""
        self.port = parts.port or (443 if self.https else 80)
        self.key = key
        self.timeout = timeout

    # -- HTTP --------------------------------------------------------------------------

    def _call(self, method: str, path: str, form: dict[str, str] | None = None) -> tuple[int, Any]:
        """(status, answer) for an answer about the request itself; everything else (no
        answer, a conflict, a refused key, an error at Stripe) is PaymentTemporary."""
        headers = {"Authorization": f"Bearer {self.key}", "Stripe-Version": VERSION}
        body = None
        if method == "POST":
            body = urlencode(form or {})
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        connection: http.client.HTTPConnection
        if self.https:
            connection = http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout, context=ssl.create_default_context()
            )
        else:
            connection = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        what = f"Stripe {method} {path}"
        try:
            connection.request(method, "/v1" + path, body=body, headers=headers)
            response = connection.getresponse()
            status, raw = response.status, response.read()
        except (OSError, http.client.HTTPException) as error:
            raise PaymentUnreachable(f"{what}: {error or type(error).__name__}") from error
        finally:
            connection.close()
        if status not in ANSWERED:
            # the message of a refused key repeats a part of it: only the status is kept
            raise PaymentTemporary(f"{what}: HTTP {status}")
        try:
            answer = json.loads(raw)
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise PaymentTemporary(f"{what}: HTTP {status}, not a JSON object")
        if answer.get("livemode"):
            raise LiveMode(f"{what}: the answer is of the live mode")
        return status, answer if status == 200 else answer.get("error")

    @staticmethod
    def _unexpected(what: str, status: int, error: Any) -> PaymentTemporary:
        return PaymentTemporary(f"Stripe {what}: HTTP {status}, {_reason(error)}")

    # -- cards -------------------------------------------------------------------------

    def _method(self, token: str) -> dict[str, Any] | None:
        """The PaymentMethod behind a token; None when Stripe does not know it."""
        if not METHOD_ID.fullmatch(token):
            return None
        status, answer = self._call("GET", f"/payment_methods/{token}")
        if status == 404:
            return None
        if status != 200:
            raise self._unexpected("payment method", status, answer)
        # a test alias (pm_card_visa) answers with another id: it names no card of its own
        return answer if answer.get("id") == token else None

    def card(self, token: str) -> Card:
        method = self._method(token)
        if method is None:
            raise CardRejected("Stripe does not know this card")
        card = method.get("card")
        if method.get("type") != "card" or not isinstance(card, dict):
            raise CardRejected("only cards are supported")
        if not method.get("customer"):
            self._keep(token)
        return Card(card.get("brand"), card.get("last4"), _expires(card))

    def _keep(self, token: str) -> None:
        """Attach the card to a new Customer: Stripe charges only an attached one again."""
        status, customer = self._call("POST", "/customers")
        if status != 200:
            raise self._unexpected("customer", status, customer)
        status, answer = self._call(
            "POST", f"/payment_methods/{token}/attach", {"customer": customer["id"]}
        )
        if status == 200:
            return
        # refused because a request at the same moment attached it: the card is kept
        method = self._method(token)
        if method is None or not method.get("customer"):
            raise CardRejected(_reason(answer))

    # -- charges -----------------------------------------------------------------------

    def prepare(self, key: str, token: str, amount: Decimal, currency: str) -> str:
        try:
            units = minor_units(amount, currency)
        except ValueError as refusal:
            raise PaymentDeclined(str(refusal)) from None
        method = self._method(token)
        if method is None or not method.get("customer"):
            raise PaymentDeclined("the card is not kept at Stripe: save it again")
        form = {
            "amount": str(units),
            "currency": currency.lower(),
            "customer": method["customer"],
            "payment_method": token,
            "allowed_payment_method_types[0]": "card",
            "metadata[bss_command]": key,
        }
        status, answer = self._call("POST", "/payment_intents", form)
        if status == 200:
            return str(answer["id"])
        code = answer.get("code") if isinstance(answer, dict) else None
        if status == 402 or code in AMOUNT_CODES:
            raise PaymentDeclined(_reason(answer))
        raise self._unexpected("payment intent", status, answer)

    def charge(self, gateway_ref: str) -> None:
        path = f"/payment_intents/{self._intent_id(gateway_ref)}/confirm"
        status, answer = self._call("POST", path, {"off_session": "true"})
        if status == 200:
            outcome = self._outcome(answer)
        elif status == 402:
            outcome = self._close(gateway_ref, _reason(answer))
        elif isinstance(answer, dict) and answer.get("code") == UNEXPECTED_STATE:
            return  # confirmed or cancelled before: `result` tells which
        else:
            raise self._unexpected("confirmation", status, answer)
        if outcome is not None and outcome.status == "declined":
            raise PaymentDeclined(outcome.reason or "declined by the gateway")

    def result(self, gateway_ref: str) -> ChargeResult | None:
        return self._outcome(self._intent(gateway_ref))

    def find(self, gateway_ref: str) -> dict[str, Any] | None:
        """The PaymentIntent as it is, never closed as `result` does; None: unknown at Stripe."""
        status, answer = self._call("GET", f"/payment_intents/{self._intent_id(gateway_ref)}")
        if status == 404:
            return None
        if status != 200:
            raise self._unexpected("payment intent", status, answer)
        return answer

    def charges(self, since: datetime, until: datetime) -> Iterator[dict[str, Any]]:
        """Every PaymentIntent created in [since, until), for the reconciliation (#924)."""
        query = {
            "limit": "100",
            "created[gte]": str(int(since.timestamp())),
            "created[lt]": str(int(until.timestamp())),
        }
        while True:
            status, page = self._call("GET", f"/payment_intents?{urlencode(query)}")
            if status != 200:
                raise self._unexpected("payment intents", status, page)
            if any(intent.get("livemode") for intent in page["data"]):  # the page has none itself
                raise LiveMode("Stripe payment intents: a charge of the live mode")
            yield from page["data"]
            if not page["has_more"]:
                return
            query["starting_after"] = page["data"][-1]["id"]

    def refund(self, key: str, gateway_ref: str, amount: Decimal) -> str:
        raise NotImplementedError("refunds to the card are not implemented (#920)")

    @staticmethod
    def _intent_id(gateway_ref: str) -> str:
        if not INTENT_ID.fullmatch(gateway_ref):
            raise PaymentTemporary(f"{gateway_ref!r} is not a charge at Stripe")
        return gateway_ref

    def _intent(self, gateway_ref: str) -> dict[str, Any]:
        status, answer = self._call("GET", f"/payment_intents/{self._intent_id(gateway_ref)}")
        if status != 200:
            raise self._unexpected("payment intent", status, answer)
        return answer

    def _outcome(self, intent: dict[str, Any]) -> ChargeResult | None:
        state = intent.get("status")
        if state == "succeeded":
            return ChargeResult("succeeded")
        if state == "requires_confirmation":
            return ChargeResult("unconfirmed")
        if state == "processing":
            return None
        refusal = intent.get("last_payment_error")
        if state == "canceled":
            return ChargeResult(
                "declined", _reason(refusal) if refusal else "the charge was cancelled at Stripe"
            )
        if state == "requires_action":
            return self._close(
                str(intent["id"]), "authentication_required: the card needs the customer present"
            )
        if state == "requires_payment_method":
            return self._close(str(intent["id"]), _reason(refusal))
        raise PaymentTemporary(f"Stripe: unknown payment intent status {state!r}")

    def _close(self, gateway_ref: str, reason: str) -> ChargeResult | None:
        """Cancel a refused PaymentIntent, so that it can never succeed: only then declined."""
        path = f"/payment_intents/{self._intent_id(gateway_ref)}/cancel"
        status, answer = self._call("POST", path)
        if status == 200:
            return ChargeResult("declined", reason)
        if not isinstance(answer, dict) or answer.get("code") != UNEXPECTED_STATE:
            raise self._unexpected("cancellation", status, answer)
        state = self._intent(gateway_ref).get("status")
        if state == "succeeded":
            return ChargeResult("succeeded")
        return ChargeResult("declined", reason) if state == "canceled" else None
