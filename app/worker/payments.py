"""Send the card charges to the payment gateway and record what it answers.

Each tick: automatic top-ups are started for prepaid accounts below their threshold, due
charges are submitted through the adapter (app/integrations/payment), and the charges the
gateway already had at the start of the tick are read: confirmed (the TMF676 payment and
TMF654 top-up are recorded in one transaction, which is the only moment the balance
rises), or declined (nothing changes, the reason is kept).

A charge is prepared at the gateway, its reference is stored with the state `sent`, and only
then is that reference confirmed, so a command can take money through one reference only. An
error while preparing is retried with backoff and the command is `exhausted` after
`payment_max_attempts`; an operator then retries it. After the reference is stored the command
is never `exhausted`: its result is read until the gateway decides. No gateway call is made in
a transaction: each step reads, commits, calls, then locks the command, checks that it is
still in the state it was read in, and records. A gateway that does not answer ends the pass
after `UNREACHABLE_LIMIT` calls in a row, so that the worker's other work does not wait for
every charge's timeout. docs/decisions/payments.md.
"""

import logging
from datetime import datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg import errors as pg_errors

from app.api.errors import TmfError
from app.api.payment import PaymentCreate, post_payment
from app.api.topup import API as TOPUP_API
from app.api.topup import RESOURCE as TOPUP_RESOURCE
from app.api.topup import TopupCreate, card_reference, check_references, topup_body, topup_href
from app.clock import Clock
from app.config import settings
from app.events import emit
from app.integrations.payment import (
    ChargeResult,
    PaymentDeclined,
    PaymentTemporary,
    PaymentUnreachable,
    adapter,
)
from app.integrations.payment.charges import charge_request, usable
from app.repository import balance_actions, funding, parties
from app.repository import payment_commands as commands
from app.repository import payment_methods as methods
from app.repository import topup_schedules as schedules
from app.repository._sql import Row, present
from app.worker.process import Checkpoint, Heartbeat
from app.worker.runs import ensure_ownership

log = logging.getLogger("app.worker")

OPERATOR = "system:payment-gateway"
UNREACHABLE_LIMIT = 3  # not one: a single charge that times out must not stop those after it
REASON = {
    "topup": "Card top-up",
    "auto_topup": "Automatic card top-up",
    "renewal": "Card charge for a plan renewal",
    "scheduled_topup": "Scheduled card top-up",
}


def process_payments(
    conn: psycopg.Connection,
    *,
    clock: Clock,
    tz: ZoneInfo,
    checkpoint: Checkpoint | None = None,
    heartbeat: Heartbeat | None = None,
) -> list[UUID]:
    """One pass; returns the ids of the commands acted on."""
    ensure_ownership(conn)
    now = clock.now()
    answered_before = [row["id"] for row in commands.awaiting(conn)]
    acted: list[UUID] = []
    start_auto_topups(conn, now=now)
    start_renewal_charges(conn, now=now)
    start_scheduled_topups(conn, clock=clock, now=now)
    steps = [(due["id"], submit) for due in commands.to_send(conn, now)]
    steps += [(uid, read_result) for uid in answered_before]
    unreachable = 0
    for uid, step in steps:
        if checkpoint is not None and checkpoint():
            return acted
        try:
            if step(conn, uid, now):
                acted.append(uid)
            unreachable = 0
        except PaymentUnreachable as failure:  # what it means for the command is recorded
            unreachable += 1
            log.warning("payment command %s: the gateway did not answer: %s", uid, failure)
        if heartbeat is not None:
            heartbeat()
        if unreachable == UNREACHABLE_LIMIT:
            log.warning("payment gateway unreachable: the other charges wait for the next wake-up")
            return acted
    return acted


def _due(cmd: Row, now: datetime) -> bool:
    return cmd["state"] == "pending" and (
        cmd["next_attempt_at"] is None or cmd["next_attempt_at"] <= now
    )


def _same_charge(cmd: Row, read: Row) -> bool:
    """The command still awaits the charge it awaited when `read` was read."""
    return cmd["state"] == "sent" and cmd["gateway_ref"] == read["gateway_ref"]


def _locked(conn: psycopg.Connection, uid: UUID) -> Row:
    return present(commands.get(conn, uid, lock=True), "payment command")


def submit(conn: psycopg.Connection, uid: UUID, now: datetime) -> bool:
    """Prepare the charge, store its reference, confirm it; False when it is no longer due.
    PaymentUnreachable, here and in the steps below, comes after the command is recorded."""
    cmd = present(commands.get(conn, uid), "payment command")
    if not _due(cmd, now):
        return False
    request = cmd["request"]
    ref, declined, error = None, None, ""
    unreachable: PaymentUnreachable | None = None
    try:
        ref = adapter().prepare(
            str(uid), request["token"], Decimal(str(request["amount"])), request["currency"]
        )
    except PaymentDeclined as refusal:
        declined = refusal.reason
    except PaymentTemporary as failure:
        error = str(failure) or "temporary gateway error"
        unreachable = failure if isinstance(failure, PaymentUnreachable) else None
    except Exception as failure:  # noqa: BLE001 - nothing is taken yet: prepare again later
        log.exception("payment command %s", uid)
        error = str(failure) or type(failure).__name__
    with conn.transaction():
        cmd = _locked(conn, uid)
        if not _due(cmd, now):
            return False  # handled meanwhile; what was prepared here is never confirmed
        if declined is not None:
            _decline(conn, cmd, declined, now)
        elif ref is None:
            commands.temporary(
                conn, uid, error=error, max_attempts=settings.payment_max_attempts, now=now
            )
        else:
            cmd = commands.mark_sent(conn, uid, gateway_ref=ref, now=now)
    if unreachable is not None:
        raise unreachable
    if ref is not None:
        confirm(conn, cmd, now)
    return True


def confirm(conn: psycopg.Connection, sent: Row, now: datetime) -> None:
    """Take the money of the stored charge. Its outcome is read later, but for a refusal."""
    declined, error = None, ""
    unreachable: PaymentUnreachable | None = None
    try:
        adapter().charge(sent["gateway_ref"])
        return
    except PaymentDeclined as refusal:
        declined = refusal.reason
    except PaymentUnreachable as failure:  # the money may be taken: read the result later
        unreachable, error = failure, str(failure)
    except Exception as failure:  # noqa: BLE001 - likewise
        log.exception("payment command %s confirmation", sent["id"])
        error = str(failure) or type(failure).__name__
    with conn.transaction():
        cmd = _locked(conn, sent["id"])
        if not _same_charge(cmd, sent):
            return
        if declined is not None:
            _decline(conn, cmd, declined, now)
        else:
            commands.unanswered(conn, cmd["id"], error=error, now=now)
    if unreachable is not None:
        raise unreachable


def _fail_schedule(conn: psycopg.Connection, action: Row, reason: str, now: datetime) -> None:
    row = schedules.finish(conn, action, now, failure=reason)
    emit.emit(conn, TOPUP_API, TOPUP_RESOURCE, "Failure", topup_body(conn, row), at=now)


def _decline(conn: psycopg.Connection, cmd: Row, reason: str, now: datetime) -> None:
    commands.decline(conn, cmd["id"], reason=reason)
    if cmd.get("topup_schedule_id"):
        parties.get_billing_account(conn, cmd["billing_account_id"], "update")
        action = present(balance_actions.get(conn, cmd["topup_schedule_id"]), "top-up schedule")
        if action["status"] == "created":
            _fail_schedule(conn, action, reason, now)


def read_result(conn: psycopg.Connection, uid: UUID, now: datetime) -> bool:
    """Record the gateway's decision; False while there is nothing to record."""
    sent = present(commands.get(conn, uid), "payment command")
    if sent["state"] != "sent":
        return False
    if sent["gateway_ref"] is None:
        with conn.transaction():
            if not _same_charge(_locked(conn, uid), sent):
                return False
            commands.prepare_again(conn, uid)
        return True
    try:
        result = adapter().result(sent["gateway_ref"])
    except PaymentUnreachable:
        raise
    except Exception:  # noqa: BLE001 - read again on the next wake-up
        log.exception("payment command %s result", uid)
        return False
    if result is None:
        return False
    if result.status == "unconfirmed":
        if sent["next_attempt_at"] is not None and sent["next_attempt_at"] > now:
            return False
        confirm(conn, sent, now)
        return True
    return record_result(conn, sent, result, now)


def record_result(conn: psycopg.Connection, sent: Row, result: ChargeResult, now: datetime) -> bool:
    """Record what the gateway decided on the charge `sent` was read with, once: False when
    the worker or a webhook (app/internal/stripe_webhook.py) has recorded it meanwhile."""
    with conn.transaction():
        cmd = _locked(conn, sent["id"])
        if not _same_charge(cmd, sent):
            return False
        if result.status == "declined":
            _decline(conn, cmd, result.reason or "declined by the gateway", now)
        else:
            record_confirmed(conn, cmd, now=now)
    return True


def record_confirmed(conn: psycopg.Connection, cmd: Row, *, now: datetime) -> Row:
    """The gateway took the money: the TMF676 payment and the TMF654 top-up, together."""
    account = parties.get_billing_account(conn, cmd["billing_account_id"], "update")
    method = methods.get(conn, cmd["payment_method_id"])
    assert account is not None and method is not None  # foreign keys
    label = f"{method['brand'] or 'Card'} card" + (
        f" ending {method['last_four']}" if method["last_four"] else ""
    )
    payment, _ = post_payment(
        conn,
        account,
        PaymentCreate.model_validate(
            {
                "account": {"id": str(account["id"])},
                "totalAmount": {"unit": cmd["currency"], "value": cmd["amount"]},
                "paymentMethod": {"name": label, "@type": "PaymentMethodRef"},
            }
        ),
        {},
        now=now,
        operator=OPERATOR,
        record_topup=False,
    )
    bucket = balance_actions.account_bucket(conn, account["id"])
    if bucket is None:
        raise ValueError(f"account {account['id']} has no prepaid bucket")
    schedule_id = cmd.get("topup_schedule_id")
    schedule = balance_actions.get(conn, schedule_id) if schedule_id else None
    request = {
        **(schedule["request"] if schedule else {}),
        "@type": "TopupBalance",
        "amount": {"amount": cmd["amount"], "units": cmd["currency"]},
        "usageType": "monetary",
        "bucket": {"id": str(bucket["id"])},
        "partyAccount": {"id": str(account["id"])},
        "isAutoTopup": cmd["purpose"] != "topup",
        "paymentMethod": card_reference(method, label),
    }
    if schedule:
        request["balanceTopup"] = {
            "id": str(schedule_id),
            "href": topup_href(schedule_id),
            "@referredType": "TopupBalance",
            "role": "parent",
        }
    topup = balance_actions.insert_topup(
        conn,
        bucket,
        request=request,
        amount=cmd["amount"],
        operator=OPERATOR,
        now=now,
        reason=REASON[cmd["purpose"]],
        description=f"Gateway charge {cmd['gateway_ref']} ({label})",
        payment_id=payment["id"],
    )
    emit.created(conn, TOPUP_API, TOPUP_RESOURCE, lambda: topup_body(conn, topup), at=now)
    if schedule:
        schedules.advance(conn, schedule, cmd["topup_installment"], now)
    return commands.confirm(
        conn,
        cmd["id"],
        payment_id=payment["id"],
        topup_id=topup["id"],
        now=now,
    )


def start_scheduled_topups(conn: psycopg.Connection, *, clock: Clock, now: datetime) -> None:
    for candidate in schedules.due(conn, now):
        with conn.transaction():
            account = present(
                parties.get_billing_account(conn, candidate["billing_account_id"], "update"),
                "billing account",
            )
            action = present(balance_actions.get(conn, candidate["id"]), "top-up schedule")
            schedule = present(schedules.get(conn, candidate["id"]), "top-up schedule")
            due = schedule["next_due_at"]
            if action["status"] != "created" or due is None or due > now:
                continue
            method = methods.get(conn, schedule["payment_method_id"])
            reason = usable(method, now)
            if account["state"] == "Closed" or reason:
                _fail_schedule(conn, action, reason or "billing account is closed", now)
                continue
            method = present(method, "payment method")  # usable() has checked it
            bucket = present(balance_actions.bucket(conn, action["bucket_id"]), "bucket")
            request = action["request"]
            data = TopupCreate.model_validate(
                {
                    "amount": {"amount": action["amount"], "units": action["currency"]},
                    "usageType": "monetary",
                    "bucket": {"id": action["bucket_id"]},
                    "partyAccount": {"id": account["id"]},
                    "product": request.get("product", []),
                    "logicalResource": request.get(
                        "logicalResource", request.get("logical_resource", [])
                    ),
                }
            )
            try:
                refusal = check_references(conn, data, bucket, clock.today())
            except TmfError as error:
                refusal = error.message
            if refusal:
                _fail_schedule(conn, action, refusal, now)
                continue
            commands.insert(
                conn,
                account_id=account["id"],
                method_id=method["id"],
                purpose="scheduled_topup",
                amount=action["amount"],
                currency=action["currency"],
                client_key=None,
                request=charge_request(
                    method, action["amount"], action["currency"], "scheduled_topup"
                ),
                now=now,
                topup_schedule_id=action["id"],
                topup_installment=schedule["installment"],
            )
            schedules.queued(conn, action["id"])


def start_auto_topups(conn: psycopg.Connection, *, now: datetime) -> list[UUID]:
    """One charge of the set amount from the default card for each prepaid account whose
    spendable balance is below its threshold, with none in flight."""
    started = []
    for candidate in commands.auto_candidates(conn):
        with conn.transaction():
            parties.get_billing_account(conn, candidate["id"], "update")
            if funding.load(conn, candidate["id"]).spendable >= candidate["auto_topup_threshold"]:
                continue
            method = methods.default_of(conn, candidate["id"])
            if usable(method, now) is not None:
                continue
            method = present(method, "payment method")  # usable() has checked it
            try:
                with conn.transaction():
                    row = commands.insert(
                        conn,
                        account_id=candidate["id"],
                        method_id=method["id"],
                        purpose="auto_topup",
                        amount=candidate["auto_topup_amount"],
                        currency=candidate["currency"],
                        client_key=None,
                        request=charge_request(
                            method,
                            candidate["auto_topup_amount"],
                            candidate["currency"],
                            "auto_topup",
                        ),
                        now=now,
                    )
            except pg_errors.UniqueViolation:
                continue  # one is already in flight
            started.append(row["id"])
    return started


def start_renewal_charges(conn: psycopg.Connection, *, now: datetime) -> list[UUID]:
    """A renewal the balance cannot pay, on an account with auto-pay and a usable default card:
    one charge for exactly the shortfall. On confirmation the payment is recorded and the
    renewal posts. No card (or one that cannot be charged): nothing, the renewal stays
    pending and entitlement ends at paid-through (the lifecycle slice takes over)."""
    started = []
    for candidate in commands.renewal_candidates(conn):
        with conn.transaction():
            parties.get_billing_account(conn, candidate["account_id"], "update")
            method = methods.default_of(conn, candidate["account_id"])
            if usable(method, now) is not None:
                continue
            method = present(method, "payment method")  # usable() has checked it
            shortfall = (
                candidate["required"] - funding.load(conn, candidate["account_id"]).spendable
            )
            if shortfall <= 0:
                continue  # funded since: the renewal posts on its own
            try:
                with conn.transaction():
                    row = commands.insert(
                        conn,
                        account_id=candidate["account_id"],
                        method_id=method["id"],
                        purpose="renewal",
                        amount=shortfall,
                        currency=candidate["currency"],
                        client_key=None,
                        request=charge_request(method, shortfall, candidate["currency"], "renewal"),
                        now=now,
                        renewal_command_id=candidate["command_id"],
                    )
            except pg_errors.UniqueViolation:
                continue  # one is already in flight
            started.append(row["id"])
    return started
