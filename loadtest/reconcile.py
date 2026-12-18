"""The financial reconciliation suite (#773): proves, read-only, that a database lost,
duplicated or misallocated no money.

`make reconcile` runs it in lt-tools against the load-test database; `STACK=dev` runs it
against the task's dev database (`make seed`), and `RECONCILE_URL=<postgresql URL>` against
any other database the container reaches (docs/loadtest.md, "Reconciliation"). Without
make: `python -m loadtest.reconcile [--url URL]`, else BSS_RECONCILE_URL, else
DATABASE_URL.

Every check is one set-based query (the ledger check one DO block) over the whole
database, all in one REPEATABLE READ, READ ONLY transaction: one snapshot, nothing
written, so a worker or a load test may run beside it. A check returns its violations;
none is a pass. The terminal gets one line per check, loadtest/out/reconcile-<time>.json
the full report (with up to SAMPLES violations per check), and the exit status is 1 when
any check fails.

The billing digest (loadtest/billing-digest.sql) of one daily run (DATE, default the
latest) is part of the report. With --expect <an earlier report>, the digest check fails
when the digest differs from that report's for the same date: the proof that a changed
code path (parallel billing, a failure experiment) billed exactly what the old one did.
"""

# A load-test tool: SQL from fixed text; the only parameters are bound.
# ruff: noqa: S608

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg

SAMPLES = 10
DIGEST_SQL = Path(__file__).with_name("billing-digest.sql")


@dataclass(frozen=True)
class Check:
    name: str
    proves: str
    sql: str  # the violations: rows of (subject, detail)


CHECKS: tuple[Check, ...] = (
    Check(
        "usage_charges",
        "Every rated usage record has exactly one charge (usage_charge, keyed by the record),"
        " on the record's own account and product; every charge whose record is still kept"
        " belongs to a rated record; and a charge that names a line (ABR) names a usage"
        " line of the same account and rating pass.",
        """
        SELECT 'usage record ' || r.id, 'rated without a charge'
          FROM usage_record r
         WHERE r.status = 'rated'
           AND NOT EXISTS (SELECT FROM usage_charge c WHERE c.usage_record_id = r.id)
        UNION ALL
        SELECT 'usage record ' || r.id,
               format('%s record charged on account %s, product %s',
                      r.status, c.billing_account_id, c.product_id)
          FROM usage_record r JOIN usage_charge c ON c.usage_record_id = r.id
         WHERE r.status <> 'rated' OR c.billing_account_id IS DISTINCT FROM r.billing_account_id
            OR c.product_id IS DISTINCT FROM r.product_id
        UNION ALL
        SELECT 'usage charge ' || c.usage_record_id, 'its line is not a usage line of the account'
          FROM usage_charge c
         WHERE c.abr_id IS NOT NULL AND NOT EXISTS (
               SELECT FROM applied_customer_billing_rate a
                WHERE a.id = c.abr_id AND a.billing_account_id = c.billing_account_id
                  AND a.usage_command_id = c.command_id)
        """,
    ),
    Check(
        "balance_ledger",
        "The prepaid balance ledger of every prepaid account passes balance_ledger_check:"
        " no payment, credit note or credit source is used beyond its amount, every source"
        " matches the balance action that introduced it, and every action's consumption"
        " and reversal match its effect.",
        "",  # run by ledger_violations: a DO block over the prepaid accounts
    ),
    Check(
        "bill_totals",
        "Every bill collects at least one line (ABR), and its amount due is exactly the sum"
        " of its lines with their tax (amount + tax_amount).",
        """
        WITH lines AS (
          SELECT customer_bill_id, sum(amount + tax_amount) AS total, count(*) AS n
            FROM applied_customer_billing_rate
           WHERE customer_bill_id IS NOT NULL
           GROUP BY customer_bill_id)
        SELECT 'bill ' || b.id,
               format('amount due %s, %s lines totalling %s',
                      b.amount_due, coalesce(l.n, 0), coalesce(l.total, 0))
          FROM customer_bill b LEFT JOIN lines l ON l.customer_bill_id = b.id
         WHERE l.n IS NULL OR b.amount_due <> l.total
        """,
    ),
    Check(
        "line_tax",
        "Every line's tax amount is exactly the sum of its applied taxes (applied_tax).",
        """
        SELECT 'line ' || a.id,
               format('tax_amount %s, applied taxes %s', a.tax_amount, t.total)
          FROM applied_customer_billing_rate a
         CROSS JOIN LATERAL (
               SELECT coalesce(sum((x ->> 'taxAmount')::numeric), 0) AS total
                 FROM jsonb_array_elements(a.applied_tax) x) t
         WHERE a.tax_amount <> t.total
        """,
    ),
    Check(
        "allocations",
        "No bill is allocated more than it is due, and no payment, credit note or credit"
        " source (funding_source) is used beyond its amount by bill allocations, payouts"
        " (refund_source), outstanding funding holds and prepaid consumption together;"
        " for every account, postpaid ones included.",
        """
        WITH used AS (
          SELECT payment_id, credit_bill_id, funding_source_id, amount FROM bill_allocation
          UNION ALL
          SELECT payment_id, credit_bill_id, funding_source_id, amount FROM refund_source
          UNION ALL
          SELECT s.payment_id, s.credit_bill_id, s.funding_source_id, s.amount
            FROM funding_hold_source s JOIN funding_hold h ON h.id = s.hold_id
           WHERE h.released_at IS NULL
          UNION ALL
          SELECT payment_id, credit_bill_id, funding_source_id, amount FROM funding_consumption),
        by_payment AS (
          SELECT payment_id AS id, sum(amount) AS used FROM used
           WHERE payment_id IS NOT NULL GROUP BY payment_id),
        by_credit AS (
          SELECT credit_bill_id AS id, sum(amount) AS used FROM used
           WHERE credit_bill_id IS NOT NULL GROUP BY credit_bill_id),
        by_source AS (
          SELECT funding_source_id AS id, sum(amount) AS used FROM used
           WHERE funding_source_id IS NOT NULL GROUP BY funding_source_id),
        by_bill AS (
          SELECT customer_bill_id AS id, sum(amount) AS allocated FROM bill_allocation
           GROUP BY customer_bill_id)
        SELECT 'payment ' || p.id, format('used %s of %s', u.used, p.amount)
          FROM payment p JOIN by_payment u ON u.id = p.id WHERE u.used > p.amount
        UNION ALL
        SELECT 'credit note ' || b.id, format('used %s of %s', u.used, -b.amount_due)
          FROM customer_bill b JOIN by_credit u ON u.id = b.id WHERE u.used > -b.amount_due
        UNION ALL
        SELECT 'funding source ' || f.id, format('used %s of %s', u.used, f.amount)
          FROM funding_source f JOIN by_source u ON u.id = f.id WHERE u.used > f.amount
        UNION ALL
        SELECT 'bill ' || b.id, format('allocated %s of %s due', a.allocated, b.amount_due)
          FROM customer_bill b JOIN by_bill a ON a.id = b.id WHERE a.allocated > b.amount_due
        """,
    ),
    Check(
        "bill_states",
        "Every issued bill's state is what its allocations make it: a credit note or zero"
        " bill is settled; a positive bill is sent with nothing allocated, partiallyPaid"
        " with part, settled when paid in full (a bill on hold is the operator's).",
        """
        WITH allocated AS (
          SELECT customer_bill_id AS id, sum(amount) AS total FROM bill_allocation
           GROUP BY customer_bill_id)
        SELECT 'bill ' || b.id,
               format('%s with %s allocated of %s due', b.state, coalesce(a.total, 0), b.amount_due)
          FROM customer_bill b LEFT JOIN allocated a ON a.id = b.id
         WHERE b.state IN ('sent', 'partiallyPaid', 'settled')
           AND b.state::text <> CASE
                 WHEN b.amount_due <= 0 OR coalesce(a.total, 0) >= b.amount_due THEN 'settled'
                 WHEN coalesce(a.total, 0) > 0 THEN 'partiallyPaid'
                 ELSE 'sent' END
        """,
    ),
    Check(
        "billing_outcomes",
        "At most one billing outcome per account and date (billing_run_account over every"
        " run of the date), and at most one on-cycle bill per account and bill date.",
        """
        SELECT 'account ' || o.billing_account_id || ' on ' || r.run_date,
               format('%s billing outcomes', count(*))
          FROM billing_run_account o JOIN billing_run r ON r.id = o.run_id
         GROUP BY o.billing_account_id, r.run_date
        HAVING count(*) > 1
        UNION ALL
        SELECT 'account ' || b.billing_account_id || ' on ' || b.bill_date,
               format('%s on-cycle bills', count(*))
          FROM customer_bill b WHERE b.run_type = 'onCycle'
         GROUP BY b.billing_account_id, b.bill_date
        HAVING count(*) > 1
        """,
    ),
    Check(
        "funding_holds",
        "Every prepaid funding hold holds exactly the sum of its sources; a converted hold"
        " was released at its conversion, its converted bills are settled and due exactly"
        " the held amount, and each held source was allocated exactly once, in full, from"
        " the same payment, credit note or credit source.",
        """
        WITH sources AS (
          SELECT hold_id, sum(amount) AS total FROM funding_hold_source GROUP BY hold_id),
        converted_bills AS (
          SELECT hold_id, customer_bill_id FROM funding_hold_conversion
           WHERE customer_bill_id IS NOT NULL
          UNION ALL
          SELECT hold_id, customer_bill_id FROM funding_conversion_bill),
        converted AS (
          SELECT t.hold_id, sum(b.amount_due) AS due, bool_and(b.state = 'settled') AS settled
            FROM converted_bills t JOIN customer_bill b ON b.id = t.customer_bill_id
           GROUP BY t.hold_id),
        allocated AS (
          SELECT m.hold_source_id, sum(a.amount) AS total,
                 bool_and(a.payment_id IS NOT DISTINCT FROM s.payment_id
                          AND a.credit_bill_id IS NOT DISTINCT FROM s.credit_bill_id
                          AND a.funding_source_id IS NOT DISTINCT FROM s.funding_source_id
                          AND m.hold_id = s.hold_id) AS same_source
            FROM funding_conversion_source m
            JOIN funding_hold_source s ON s.id = m.hold_source_id
            JOIN bill_allocation a ON a.id = m.allocation_id
           GROUP BY m.hold_source_id)
        SELECT 'hold ' || h.id, format('amount %s, sources %s', h.amount, coalesce(s.total, 0))
          FROM funding_hold h LEFT JOIN sources s ON s.hold_id = h.id
         WHERE h.amount <> coalesce(s.total, 0)
        UNION ALL
        SELECT 'conversion ' || c.hold_id,
               format('converted at %s, hold released at %s', c.converted_at, h.released_at)
          FROM funding_hold_conversion c JOIN funding_hold h ON h.id = c.hold_id
         WHERE h.released_at IS DISTINCT FROM c.converted_at
        UNION ALL
        SELECT 'conversion ' || c.hold_id,
               format('held %s, converted bills due %s%s', h.amount, coalesce(v.due, 0),
                      CASE WHEN v.settled THEN '' ELSE ', not all settled' END)
          FROM funding_hold_conversion c JOIN funding_hold h ON h.id = c.hold_id
          LEFT JOIN converted v ON v.hold_id = c.hold_id
         WHERE v.due IS DISTINCT FROM h.amount OR NOT v.settled
        UNION ALL
        SELECT 'hold source ' || s.id,
               format('held %s, allocated %s%s', s.amount, coalesce(x.total, 0),
                      CASE WHEN x.same_source THEN '' ELSE ' from another source' END)
          FROM funding_hold_source s
          JOIN funding_hold_conversion c ON c.hold_id = s.hold_id
          LEFT JOIN allocated x ON x.hold_source_id = s.id
         WHERE x.total IS DISTINCT FROM s.amount OR NOT x.same_source
        """,
    ),
    Check(
        "billing_digest",
        "The billing digest (loadtest/billing-digest.sql) of one daily run: its lines,"
        " bills and account outcomes as counts and an md5 each. With --expect, it must"
        " equal the digest of that earlier report for the same date.",
        "",  # run by digest_violations
    ),
)

# One DO block: a check that raises is caught per account (a subtransaction, which a READ
# ONLY transaction allows) and the result is handed back through a transaction-local
# setting, since a DO block returns nothing.
LEDGER_SQL = """
DO $$
DECLARE
    acct uuid;
    failures int := 0;
    samples jsonb := '[]';
BEGIN
    FOR acct IN SELECT DISTINCT billing_account_id FROM prepaid_bucket ORDER BY 1 LOOP
        BEGIN
            PERFORM balance_ledger_check(acct);
        EXCEPTION WHEN check_violation THEN
            failures := failures + 1;
            IF failures <= %(samples)s THEN
                samples := samples || jsonb_build_array(
                    jsonb_build_array('account ' || acct, SQLERRM));
            END IF;
        END;
    END LOOP;
    PERFORM set_config('reconcile.ledger',
        jsonb_build_object('count', failures, 'samples', samples)::text, true);
END $$
"""


def violations(conn: psycopg.Connection, check: Check) -> tuple[int, list[list[str]]]:
    """The number of violations of `check` and up to SAMPLES of them, in subject order."""
    row = conn.execute(
        f"SELECT count(*), (array_agg(ARRAY[subject, detail] ORDER BY subject))[1:{SAMPLES}]"
        f" FROM ({check.sql}) AS v(subject, detail)"
    ).fetchone()
    return row[0], [list(sample) for sample in row[1] or []]


def ledger_violations(conn: psycopg.Connection) -> tuple[int, list[list[str]]]:
    conn.execute(LEDGER_SQL.replace("%(samples)s", str(SAMPLES)))
    result = json.loads(conn.execute("SELECT current_setting('reconcile.ledger')").fetchone()[0])
    return result["count"], result["samples"]


def digest(conn: psycopg.Connection, day: date) -> dict[str, dict[str, Any]]:
    sql = DIGEST_SQL.read_text().replace(":'day'", "%(day)s")
    rows = conn.execute(sql, {"day": day}).fetchall()
    return {name: {"count": count, "md5": md5} for name, count, md5 in rows}


def digest_violations(
    conn: psycopg.Connection, day: date | None, expect: dict[str, Any] | None
) -> tuple[int, list[list[str]], dict[str, Any] | None]:
    """The digest of the daily run of `day` (default: the latest), and its differences from
    the `expect`ed report's digest."""
    if day is None:
        day = conn.execute("SELECT max(run_date) FROM billing_run WHERE kind = 'daily'").fetchone()[
            0
        ]
    if day is None:
        found = None
        if expect and expect.get("digest"):
            return 1, [["no daily run", "the expected report has a digest"]], found
        return 0, [], found
    found = {"date": day.isoformat(), "parts": digest(conn, day)}
    if not expect:
        return 0, [], found
    wanted = expect.get("digest")
    if not wanted or wanted["date"] != found["date"]:
        when = wanted["date"] if wanted else "none"
        return 1, [["digest date", f"expected {when}, got {found['date']}"]], found
    differs = [
        [f"digest {name}", f"expected {wanted['parts'].get(name)}, got {part}"]
        for name, part in found["parts"].items()
        if wanted["parts"].get(name) != part
    ]
    return len(differs), differs, found


def database_of(url: str) -> str:
    """host:port/dbname of `url`, without the user or password."""
    if "://" not in url:
        return "(connection string)"
    parts = urlsplit(url)
    return f"{parts.hostname}:{parts.port or 5432}{parts.path}"


def run(url: str, day: date | None = None, expect: dict[str, Any] | None = None) -> dict:
    """Every check against `url`, in one read-only snapshot. Returns the report."""
    started = time.monotonic()
    results = []
    found_digest = None
    with psycopg.connect(url) as conn:
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        conn.read_only = True
        read_only = conn.execute("SHOW transaction_read_only").fetchone()[0] == "on"
        for check in CHECKS:
            began = time.monotonic()
            if check.name == "balance_ledger":
                count, samples = ledger_violations(conn)
            elif check.name == "billing_digest":
                count, samples, found_digest = digest_violations(conn, day, expect)
            else:
                count, samples = violations(conn, check)
            results.append(
                {
                    "name": check.name,
                    "proves": check.proves,
                    "status": "pass" if count == 0 else "fail",
                    "violations": count,
                    "samples": samples,
                    "seconds": round(time.monotonic() - began, 3),
                }
            )
        conn.rollback()
    return {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "database": database_of(url),
        "read_only": read_only,
        "passed": all(r["status"] == "pass" for r in results),
        "seconds": round(time.monotonic() - started, 3),
        "checks": results,
        "digest": found_digest,
    }


def table(report: dict) -> str:
    width = max(len(c["name"]) for c in report["checks"])
    lines = [f"{'check':<{width}}  result  violations  seconds"]
    for c in report["checks"]:
        lines.append(
            f"{c['name']:<{width}}  {c['status']:<6}  {c['violations']:>10}  {c['seconds']:>7.2f}"
        )
        lines += [f"{'':<{width}}    {subject}: {detail}" for subject, detail in c["samples"]]
    verdict = "PASSED" if report["passed"] else "FAILED"
    lines.append(f"{verdict} on {report['database']} in {report['seconds']:.1f} s")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", help="PostgreSQL URL (default BSS_RECONCILE_URL, DATABASE_URL)")
    parser.add_argument("--date", type=date.fromisoformat, help="daily run of the digest")
    parser.add_argument("--expect", type=Path, help="an earlier report the digest must equal")
    parser.add_argument("--out", type=Path, default=Path("loadtest/out"))
    args = parser.parse_args(argv)
    url = args.url or os.environ.get("BSS_RECONCILE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        print(
            "reconcile: no database URL (--url, BSS_RECONCILE_URL or DATABASE_URL)",
            file=sys.stderr,
        )
        return 2
    expect = json.loads(args.expect.read_text()) if args.expect else None
    report = run(url, args.date, expect)
    print(table(report))
    args.out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    path = args.out / f"reconcile-{stamp}.json"
    path.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(f"report: {path}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
