"""Indexes for the /metrics reads of #721: the refused usage bars and the feed's last record.

`usage_bar_refused_idx` serves the `usage_bar` queue's failed count (refused rows only; the
pending ones have `usage_bar_pending_idx`). `usage_record_created_idx` answers
`max(created_at)` of the usage feed with one backward probe per partition instead of a scan
of the month; `created_at` grows with every insert, so each new entry lands on the right
edge of the tree. Created on the partitioned parent, so every partition gets its copy.
"""

from alembic import op

revision = "0115"
down_revision = "0114"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX usage_bar_refused_idx ON usage_bar (product_id, seq)"
        " WHERE state = 'refused'"
    )
    op.execute("CREATE INDEX usage_record_created_idx ON usage_record (created_at)")


def downgrade() -> None:
    op.execute("DROP INDEX usage_record_created_idx, usage_bar_refused_idx")
