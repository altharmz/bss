"""allowance_bucket_key: the account of every derived allowance bucket id (#714).

Revision ID: 0112
Revises: 0111

A derived TMF654 allowance bucket id is a uuid5 of `{base}/{owner}/{start}/{zone}/{kind}`
and cannot be read back to its owner, so `GET /bucket/{id}` for a v5 id derived the buckets
of every funded line until it found the id (~19 statements per line, for every 404). The
funding of an interval now stores the ids it can make current with their account
(app/billing/bucket_keys.py), and the GET is one primary-key lookup. This migration backfills
the keys of every funded interval that has not ended before yesterday (BILLING_TZ), the
rows the worker's housekeeping keeps. The derivation is copied here, frozen.

docs/decisions/usage.md "Allowance buckets"; docs/decisions/data-model.md "Retention".
"""

from datetime import date
from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa

from alembic import op
from app.config import settings

revision = "0112"
down_revision = "0111"
branch_labels = None
depends_on = None

BASE = "/tmf-api/prepayBalanceManagement/v4"
ZONES = ("domestic", "roaming", "international")
KINDS = ("data", "voice", "sms")


def _bucket_id(owner: str, start: date, zone: str, kind: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"{BASE}/{owner}/{start}/{zone}/{kind}"))


def _next_month(day: date) -> date:
    return day.replace(year=day.year + 1, month=1) if day.month == 12 else day.replace(
        month=day.month + 1
    )


def _previous_month(day: date) -> date:
    return day.replace(year=day.year - 1, month=12) if day.month == 1 else day.replace(
        month=day.month - 1
    )


def _keys(product_id, account_id, cycle_day: int, start: date, end: date) -> list[dict]:
    keys = [
        {
            "bucket_id": _bucket_id(f"product/{product_id}", start, zone, kind),
            "account": account_id,
            "product": product_id,
            "start": start,
            "end": end,
        }
        for zone in ZONES
        for kind in KINDS
    ]
    pool = start.replace(day=cycle_day)
    if start.day < cycle_day:
        pool = _previous_month(pool)
    while pool < end:
        keys.append(
            {
                "bucket_id": _bucket_id(f"pool/{account_id}", pool, "domestic", "data"),
                "account": account_id,
                "product": None,
                "start": pool,
                "end": _next_month(pool),
            }
        )
        pool = _next_month(pool)
    return keys


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE allowance_bucket_key (
            bucket_id uuid PRIMARY KEY,
            billing_account_id uuid NOT NULL REFERENCES billing_account(id),
            product_id uuid REFERENCES product(id),
            period_start date NOT NULL,
            period_end date NOT NULL,
            CHECK (period_start < period_end)
        );
        COMMENT ON TABLE allowance_bucket_key IS
            'The account of each derived TMF654 allowance bucket id a funded interval can make current (#714): written when the interval is funded, read by GET /bucket/{id}; housekeeping deletes keys whose period ended before yesterday.';
        COMMENT ON COLUMN allowance_bucket_key.bucket_id IS
            'uuid5 of {base}/{owner}/{start}/{zone}/{kind} (app/billing/bucket_keys.py).';
        COMMENT ON COLUMN allowance_bucket_key.product_id IS
            'The line of a line bucket; NULL for the account''s domestic data pool bucket.';
        COMMENT ON COLUMN allowance_bucket_key.period_start IS
            'Start of the funded interval or pool period the id belongs to.';
        COMMENT ON COLUMN allowance_bucket_key.period_end IS
            'End (exclusive) of that period: the id is current while period_start <= today < period_end.';
        CREATE INDEX allowance_bucket_key_account_idx ON allowance_bucket_key (billing_account_id);
        CREATE INDEX allowance_bucket_key_product_idx ON allowance_bucket_key (product_id)
            WHERE product_id IS NOT NULL;
        CREATE INDEX allowance_bucket_key_end_idx ON allowance_bucket_key (period_end);
        """
    )
    conn = op.get_bind()
    tz = settings.billing_tz
    rows = conn.execute(
        sa.text(
            "SELECT f.product_id, f.billing_account_id, a.bill_cycle_day,"
            " lower(f.period) AS start, upper(f.period) AS end"
            " FROM funded_interval f JOIN billing_account a ON a.id = f.billing_account_id"
            " WHERE upper(f.period) >= (now() AT TIME ZONE :tz)::date - 1"
        ),
        {"tz": tz},
    ).fetchall()
    keys = [
        key
        for product_id, account_id, cycle_day, start, end in rows
        for key in _keys(product_id, account_id, cycle_day, start, end)
    ]
    if keys:
        conn.execute(
            sa.text(
                "INSERT INTO allowance_bucket_key"
                " (bucket_id, billing_account_id, product_id, period_start, period_end)"
                " VALUES (:bucket_id, :account, :product, :start, :end)"
                " ON CONFLICT (bucket_id) DO UPDATE SET period_end ="
                " greatest(allowance_bucket_key.period_end, EXCLUDED.period_end)"
            ),
            keys,
        )


def downgrade() -> None:
    op.execute("DROP TABLE allowance_bucket_key")
