"""Stripe's webhook (#923, docs/decisions/payments.md): a prompt to read a charge now, not
on the worker's next wake-up.

`POST /internal/v1/payment/stripe/webhook` has no session and no service credential: Stripe
signs the raw body with the endpoint's secret, and nothing of the body is parsed before that
signature holds. Nothing the event says is recorded either. It names a PaymentIntent, which is
read at Stripe by its id and recorded as the worker records it, under the command's lock, so
a repeated, late or reordered event changes nothing.
"""

import hashlib
import hmac
import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.api import tmfjson
from app.api.deps import ClockDep, RawBody, Tx, check_json_depth
from app.api.errors import TmfError, bad_request
from app.config import settings
from app.integrations.payment import PaymentTemporary, adapter
from app.repository import payment_commands as commands
from app.worker.payments import record_result

log = logging.getLogger("app.payment")

PATH = "/internal/v1/payment/stripe/webhook"
OPERATOR = "stripe-webhook"
# Stripe's own tolerance: an older signature may be a captured request sent again
TOLERANCE_SECONDS = 300
MAX_SIGNATURES = 10  # one per active secret: two while a secret is being replaced

router = APIRouter()


def signed(header: str, body: bytes, secret: str, now: datetime) -> bool:
    """Whether `Stripe-Signature` (`t=<unix>,v1=<hex>,...`) is of this body, secret and time."""
    stamp, signatures = "", []
    for part in header.split(","):
        name, _, value = part.strip().partition("=")
        if name == "t":
            stamp = value
        elif name == "v1":
            signatures.append(value)
    if not (stamp.isascii() and stamp.isdigit() and len(stamp) <= 12):
        return False
    if abs(now.timestamp() - int(stamp)) > TOLERANCE_SECONDS:
        return False
    expected = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return any(
        hmac.compare_digest(given.encode(), expected.encode())
        for given in signatures[:MAX_SIGNATURES]
    )


def charge_of(event: Any) -> tuple[UUID, str] | None:
    """(command, PaymentIntent) the event is about; None when it is not about a charge of ours."""
    if not isinstance(event, dict) or not str(event.get("type", "")).startswith("payment_intent."):
        return None
    data = event.get("data")
    intent = data.get("object") if isinstance(data, dict) else None
    metadata = intent.get("metadata") if isinstance(intent, dict) else None
    if not isinstance(intent, dict) or not isinstance(metadata, dict):
        return None
    try:
        return UUID(str(metadata.get("bss_command"))), str(intent.get("id"))
    except ValueError:
        return None


@router.post(PATH, status_code=204)
def stripe_webhook(request: Request, body: RawBody, tx: Tx, clock: ClockDep) -> Response:
    """204 for every event with a valid signature, also one that changes nothing: Stripe sends
    an event again until it is accepted."""
    secret = settings.stripe_webhook_secret
    if settings.payment_adapter != "stripe" or not secret:
        raise TmfError(404, "the Stripe webhook is not enabled")
    request.state.operator = OPERATOR
    if not signed(request.headers.get("stripe-signature", ""), body, secret, clock.now()):
        raise TmfError(400, "invalid signature", code="invalidSignature")
    check_json_depth(body)
    try:
        event = tmfjson.loads(body)
    except tmfjson.InvalidJSON as exc:
        raise bad_request(f"malformed JSON: {exc}") from exc
    if isinstance(event, dict) and event.get("livemode"):
        raise bad_request("an event of the live mode")
    charge = charge_of(event)
    if charge is not None:
        read_now(*charge, tx, clock)
    return Response(status_code=204)


def read_now(uid: UUID, intent: str, tx: Tx, clock: ClockDep) -> None:
    """The worker's read of one charge. No transaction is open while Stripe is asked."""
    with tx() as conn:
        sent = commands.get(conn, uid)
    # not stored: a PaymentIntent of a repeated `prepare`, or of another BSS on the account
    if sent is None or sent["gateway_ref"] != intent or sent["state"] != "sent":
        return
    try:
        result = adapter().result(intent)
    except PaymentTemporary as exc:
        log.warning("payment command %s: a webhook could not read it: %s", uid, exc)
        raise TmfError(
            503,
            "the payment gateway is unavailable; the charge is read later",
            headers={"Retry-After": "30"},
            code="gatewayUnavailable",
        ) from None
    if result is None or result.status == "unconfirmed":
        return  # undecided, or the worker's to confirm
    with tx() as conn:
        if record_result(conn, sent, result, clock.now()):
            log.info("payment command %s: %s, told by a webhook", uid, result.status)
