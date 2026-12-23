"""Legacy float applied taxes rounded to cents (#797).

Revision ID: 0121
Revises: 0120

Before #515 a replayed charge could store its `applied_tax[].taxAmount` as a binary float
(-3.0199999999999998712141291435 for -3.02), so its applied taxes no longer add up exactly
to its `tax_amount` (make reconcile's line_tax check; 526 refund lines in seed100k, and
production may hold such lines too). The bill tax breakdown sums those values.

A line is repaired only when its applied taxes do not add up to its `tax_amount`, at least
one of them is a JSON number with more than two decimals, and the parts rounded to cents
add up exactly to `tax_amount`: then each such part is rounded to cents, every other key
and the order kept. Any other line that fails line_tax is left as it is and counted in the
migration's log (expected: none). Running it again changes nothing: a repaired line adds
up. The update fires the line's triggers (updated_at, the account review mark) like any
other change.

The downgrade is a no-op: the float values are not worth restoring.

docs/decisions/data-model.md "Legacy float applied taxes".
"""

import logging

import sqlalchemy as sa

from alembic import op

revision = "0121"
down_revision = "0120"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

# The lines whose applied taxes do not add up to tax_amount (make reconcile's line_tax).
_FAILING = """
    SELECT a.id, a.tax_amount, a.applied_tax
      FROM applied_customer_billing_rate a
     CROSS JOIN LATERAL (
           SELECT coalesce(sum((x ->> 'taxAmount')::numeric), 0) AS total
             FROM jsonb_array_elements(a.applied_tax) x) t
     WHERE a.tax_amount <> t.total
"""

_REPAIR = f"""
    WITH failing AS ({_FAILING}),
    rounded AS (
        SELECT f.id, f.tax_amount,
               bool_or(e.x -> 'taxAmount' IS NOT NULL
                       AND jsonb_typeof(e.x -> 'taxAmount') = 'number'
                       AND (e.x ->> 'taxAmount')::numeric
                           <> round((e.x ->> 'taxAmount')::numeric, 2)) AS has_float,
               coalesce(sum(round((e.x ->> 'taxAmount')::numeric, 2)), 0) AS total,
               jsonb_agg(
                   CASE WHEN jsonb_typeof(e.x -> 'taxAmount') = 'number'
                        THEN jsonb_set(e.x, '{{taxAmount}}',
                                       to_jsonb(round((e.x ->> 'taxAmount')::numeric, 2)))
                        ELSE e.x END
                   ORDER BY e.n) AS applied_tax
          FROM failing f
         CROSS JOIN LATERAL jsonb_array_elements(f.applied_tax) WITH ORDINALITY AS e(x, n)
         GROUP BY f.id, f.tax_amount)
    UPDATE applied_customer_billing_rate a
       SET applied_tax = r.applied_tax
      FROM rounded r
     WHERE a.id = r.id AND r.has_float AND r.total = r.tax_amount
"""


def upgrade() -> None:
    bind = op.get_bind()
    repaired = bind.execute(sa.text(_REPAIR)).rowcount
    left = bind.execute(sa.text(f"SELECT count(*) FROM ({_FAILING}) AS failing")).scalar_one()
    log.info("0121: %d line(s) with float applied taxes rounded to cents", repaired)
    if left:
        log.warning(
            "0121: %d line(s) whose applied taxes do not add up to tax_amount left as they"
            " are (rounding to cents would not make them add up)",
            left,
        )


def downgrade() -> None:
    """Nothing: the float values are not worth restoring."""
