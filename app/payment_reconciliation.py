"""Compare Stripe's charges with the BSS's card payments, in both directions; changes nothing.

`python -m app.payment_reconciliation [--days 7]` (#924, docs/decisions/payments.md):

- Stripe to BSS: every PaymentIntent of the period that names a command of ours. Money taken
  must be on the charge that command stored, for its amount, and recorded as its payment.
- BSS to Stripe: every command of the period that is waiting or confirmed at Stripe. Its
  PaymentIntent is read by its id when the list did not have it.

Prints one line per difference and a summary: ids and amounts, nothing about the customer.
Exit 0 when everything matches, 1 on a difference, 2 when it could not compare. It asks Stripe
whatever `BSS_PAYMENT_ADAPTER` is, so it also works after the way back to the stub.
"""

import argparse
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from app import db
from app.clock import SystemClock
from app.config import settings
from app.integrations.payment import PaymentTemporary
from app.integrations.payment.stripe import INTENT_ID, LiveMode, StripePayment, minor_units
from app.repository import payment_commands as commands
from app.repository._sql import Row

MAX_DAYS = 366
# a charge is read on every wake-up of the worker; later than this it is a difference
RECORDED_WITHIN = timedelta(hours=1)

Intent = dict[str, Any]


def command_id(intent: Intent) -> UUID | None:
    metadata = intent.get("metadata")
    try:
        return UUID(str((metadata or {}).get("bss_command")))
    except ValueError:
        return None


def _amount(intent: Intent) -> str:
    return f"{intent.get('amount_received')} {str(intent.get('currency')).upper()} (minor units)"


def _same_amount(intent: Intent, amount: Decimal, currency: str) -> bool:
    try:
        units = minor_units(amount, currency)
    except ValueError:
        return False
    return intent.get("amount_received") == units and intent.get("currency") == currency.lower()


def difference(intent: Intent, cmd: Row | None, now: datetime) -> tuple[str, str | None]:
    """(what the pair counts as, the difference or None)."""
    taken = intent.get("status") == "succeeded"
    if cmd is None:
        if taken:
            return "different", f"Stripe took {_amount(intent)}, and the BSS has no such command"
        return "no money", None
    if cmd["gateway_ref"] != intent["id"]:  # of a `prepare` whose answer was lost
        if taken:
            return "different", (
                f"Stripe took {_amount(intent)} on a charge the command did not store"
                f" (it has {cmd['gateway_ref']})"
            )
        return "no money", None
    state = cmd["state"]
    if not taken:
        if state == "confirmed":
            return "different", f"the BSS recorded a payment; at Stripe it is {intent['status']}"
        return ("waiting" if state == "sent" else "no money"), None
    if not _same_amount(intent, cmd["amount"], cmd["currency"]):
        return "different", (
            f"Stripe took {_amount(intent)}, the command is {cmd['amount']} {cmd['currency']}"
        )
    if state == "sent":
        made = datetime.fromtimestamp(int(intent["created"]), UTC)
        if now - made <= RECORDED_WITHIN:
            return "waiting", None
        return "different", f"Stripe took {_amount(intent)}, and no payment is recorded yet"
    if state != "confirmed":
        return "different", f"Stripe took {_amount(intent)}, and the command is {state}"
    if (cmd["paid_amount"], cmd["paid_currency"]) != (cmd["amount"], cmd["currency"]):
        return "different", (
            f"the command is {cmd['amount']} {cmd['currency']}, its payment"
            f" {cmd['paid_amount']} {cmd['paid_currency']}"
        )
    return "matched", None


def reconcile(
    listed: Iterable[Intent],
    rows: Iterable[Row],
    find: Callable[[str], Intent | None],
    now: datetime,
) -> tuple[Counter[str], list[str]]:
    """The counts and the differences. `rows`: the period's commands and every one that
    `listed` names."""
    by_id = {row["id"]: row for row in rows}
    counts: Counter[str] = Counter()
    lines: list[str] = []
    seen: set[str] = set()

    def add(intent: Intent, uid: UUID) -> None:
        kind, text = difference(intent, by_id.get(uid), now)
        counts[kind] += 1
        if text is not None:
            lines.append(f"{intent['id']} command {uid}: {text}")

    for intent in listed:
        seen.add(intent["id"])
        uid = command_id(intent)
        if uid is None:
            counts["not ours"] += 1
        else:
            add(intent, uid)
    for uid, row in by_id.items():
        ref = row["gateway_ref"]
        if row["state"] not in ("sent", "confirmed") or ref is None or ref in seen:
            continue
        if not INTENT_ID.fullmatch(ref):
            counts["another gateway"] += 1
            continue
        found = find(ref)
        if found is None:
            counts["different"] += 1
            lines.append(f"{ref} command {uid}: the command is {row['state']}, unknown to Stripe")
        else:
            add(found, uid)
    return counts, lines


MEANING = {
    "matched": "money taken at Stripe and recorded once in the BSS",
    "waiting": "at Stripe, not decided or not recorded yet",
    "no money": "never confirmed, refused or cancelled: no money on either side",
    "not ours": "PaymentIntents without a BSS command",
    "another gateway": "charged by the stub, not by Stripe",
    "different": "listed above",
}


def _days(value: str) -> int:
    days = int(value) if value.isascii() and value.isdigit() and len(value) < 5 else 0
    if not 1 <= days <= MAX_DAYS:
        raise argparse.ArgumentTypeError(f"days must be a whole number from 1 to {MAX_DAYS}")
    return days


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.payment_reconciliation", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument("--days", type=_days, default=7, help="the period, ending now (7)")
    args = parser.parse_args(argv)
    now = SystemClock().now()
    since = now - timedelta(days=args.days)
    try:
        stripe = StripePayment(settings.stripe_secret_key, timeout=settings.stripe_timeout)
        listed = list(stripe.charges(since, now))
        named = [uid for uid in map(command_id, listed) if uid is not None]
        with db.connection() as conn:  # closed again before Stripe is asked for more
            rows = commands.for_reconciliation(conn, since=since, ids=named)
        counts, lines = reconcile(listed, rows, stripe.find, now)
    except (PaymentTemporary, LiveMode, ValueError) as exc:
        print(f"could not compare: {exc}", file=sys.stderr)
        return 2
    for line in lines:
        print(f"DIFFERENT {line}")
    print(f"Stripe and the BSS, {since:%Y-%m-%d %H:%M} to {now:%Y-%m-%d %H:%M} UTC:")
    for kind, meaning in MEANING.items():
        print(f"{counts[kind]:>7}  {kind}: {meaning}")
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
