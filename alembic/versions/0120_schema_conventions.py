"""Schema conventions: the two breaks fixed (#725).

Revision ID: 0120
Revises: 0119

`prepaid_funding_shortfall.required` and `.available` were the only unscaled money columns
(0042); they become `numeric(12,2)` like the account balances they are computed from (the
values are cents already, so `round(x, 2)` changes none). `sign_in_attempt` (0069) was the
only table without a primary key; it gets an identity `id`. tests/schema/test_conventions.py
keeps both rules, and no naive timestamps or floats, from here on.

docs/decisions/data-model.md "Schema conventions".
"""

from alembic import op

revision = "0120"
down_revision = "0119"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE prepaid_funding_shortfall
            ALTER COLUMN required TYPE numeric(12,2) USING round(required, 2),
            ALTER COLUMN available TYPE numeric(12,2) USING round(available, 2);
        ALTER TABLE sign_in_attempt
            ADD COLUMN id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY;
        COMMENT ON COLUMN sign_in_attempt.id IS
            'Surrogate key: a key may make several attempts at the same instant.';
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE sign_in_attempt DROP COLUMN id;
        ALTER TABLE prepaid_funding_shortfall
            ALTER COLUMN required TYPE numeric,
            ALTER COLUMN available TYPE numeric;
        """
    )
