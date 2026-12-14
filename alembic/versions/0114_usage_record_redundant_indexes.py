"""Drop the two usage_record indexes that a wider index already serves (#718).

`usage_record_product_idx (product_id, event_at)` is a prefix of
`usage_record_product_event_idx (product_id, event_at DESC, id)` (a B-tree reads either
direction), and `usage_record_network_record_idx (network_record_id)` is a prefix of the
unique `usage_record_network_record_id_event_date_key`. Every usage insert wrote both.
Dropped on the partitioned parent, so every partition's copy goes with it.
"""

from alembic import op

revision = "0114"
down_revision = "0113"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX usage_record_product_idx, usage_record_network_record_idx")


def downgrade() -> None:
    op.execute("CREATE INDEX usage_record_product_idx ON usage_record (product_id, event_at)")
    op.execute(
        "CREATE INDEX usage_record_network_record_idx ON usage_record (network_record_id)"
    )
