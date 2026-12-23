"""Issue prepaid vouchers and count the inventory (#727).

    python -m app.vouchers issue --count 100 --amount 10.00 --currency USD > vouchers.csv
    python -m app.vouchers list [--unredeemed]

`issue` generates each code from `secrets` as 20 Crockford base32 characters (100 bits),
grouped XXXXX-XXXXX-XXXXX-XXXXX, inserts the batch in one transaction (all or none) and
writes the codes once, after the commit, to stdout as CSV: code, amount, currency,
issued_at. Codes are never logged and never printed again: `list` prints counts by amount
and currency only. Outside APP_ENV=dev/test (the VPS runs staging, unset reads as prod)
`issue` refuses to run without --confirm. Decision: docs/decisions/prepaid.md, "Issuing
vouchers (#727)"; operation: docs/operations.md, "Prepaid: issuing vouchers".
"""

import argparse
import csv
import logging
import secrets
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation

import psycopg

from app import db
from app.clock import SystemClock
from app.config import settings
from app.secret_rules import LOCAL_ENVS

log = logging.getLogger(__name__)

# Crockford base32: no I, L, O or U, so a code read aloud or typed has no look-alikes.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
GROUPS, GROUP_SIZE = 4, 5  # 20 characters x 5 bits = 100 bits
MAX_COUNT = 10_000
MAX_AMOUNT = Decimal("9999999999.99")  # numeric(12,2)
CSV_HEADER = ("code", "amount", "currency", "issued_at")


def new_code() -> str:
    """A random voucher code, XXXXX-XXXXX-XXXXX-XXXXX."""
    chars = "".join(secrets.choice(ALPHABET) for _ in range(GROUPS * GROUP_SIZE))
    return "-".join(chars[i : i + GROUP_SIZE] for i in range(0, len(chars), GROUP_SIZE))


def issue(
    conn: psycopg.Connection, count: int, amount: Decimal, currency: str, now: datetime
) -> list[str]:
    """Insert `count` new vouchers in the caller's transaction; returns their codes.

    A collision with an existing code (2^-100 per pair) fails the statement, so the caller's
    transaction issues all or none."""
    codes: set[str] = set()
    while len(codes) < count:
        codes.add(new_code())
    ordered = sorted(codes)
    conn.execute(
        "INSERT INTO prepaid_voucher (code, amount, currency, issued_at)"
        " SELECT code, %s, %s, %s FROM unnest(%s::text[]) AS code",
        (amount, currency, now, ordered),
    )
    return ordered


def counts(conn: psycopg.Connection, unredeemed: bool) -> list[tuple[Decimal, str, int]]:
    """Vouchers by amount and currency (only the unredeemed ones if asked); never codes."""
    where = "WHERE redeemed_action_id IS NULL" if unredeemed else ""
    return [
        tuple(row)
        for row in conn.execute(
            f"SELECT amount, currency, count(*) FROM prepaid_voucher {where}"  # noqa: S608 - fixed fragment
            " GROUP BY amount, currency ORDER BY currency, amount"
        ).fetchall()
    ]


def _amount(value: str) -> Decimal:
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("amount must be a decimal such as 10.00") from None
    if not amount.is_finite() or amount <= 0 or amount > MAX_AMOUNT or amount != round(amount, 2):
        raise argparse.ArgumentTypeError(f"amount must be positive exact cents up to {MAX_AMOUNT}")
    return amount.quantize(Decimal("0.01"))


def _count(value: str) -> int:
    try:
        count = int(value)
    except ValueError:
        count = 0
    if not 1 <= count <= MAX_COUNT:
        raise argparse.ArgumentTypeError(f"count must be a whole number from 1 to {MAX_COUNT}")
    return count


def _currency(value: str) -> str:
    if len(value) != 3 or not value.isascii() or not value.isalpha() or not value.isupper():
        raise argparse.ArgumentTypeError("currency must be three upper-case letters, e.g. USD")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.vouchers", description=__doc__.split("\n\n")[0]
    )
    sub = parser.add_subparsers(dest="command", required=True)
    issue_cmd = sub.add_parser("issue", help="issue new vouchers; prints their codes once as CSV")
    issue_cmd.add_argument("--count", type=_count, required=True)
    issue_cmd.add_argument("--amount", type=_amount, required=True)
    issue_cmd.add_argument("--currency", type=_currency, required=True)
    issue_cmd.add_argument(
        "--confirm", action="store_true", help="required outside APP_ENV=dev/test"
    )
    list_cmd = sub.add_parser("list", help="count vouchers by amount and currency (no codes)")
    list_cmd.add_argument("--unredeemed", action="store_true", help="only vouchers not redeemed")
    return parser


def main() -> None:
    parser = _parser()
    args = parser.parse_args()
    out = csv.writer(sys.stdout, lineterminator="\n")
    if args.command == "list":
        with db.connection() as conn:
            rows = counts(conn, args.unredeemed)
        out.writerow(("amount", "currency", "count"))
        out.writerows(rows)
        return
    if settings.app_env not in LOCAL_ENVS and not args.confirm:
        parser.error(
            f"APP_ENV={settings.app_env!r} is not local: these vouchers are spendable money;"
            " add --confirm to issue them"
        )
    now = SystemClock().now()
    with db.connection() as conn:
        with conn.transaction():
            codes = issue(conn, args.count, args.amount, args.currency, now)
    # Counts only: the codes go to stdout below and nowhere else.
    log.info("issued %d prepaid voucher(s) of %s %s", len(codes), args.amount, args.currency)
    out.writerow(CSV_HEADER)
    issued_at = now.isoformat()
    out.writerows((code, args.amount, args.currency, issued_at) for code in codes)
    sys.stdout.flush()


if __name__ == "__main__":
    main()
