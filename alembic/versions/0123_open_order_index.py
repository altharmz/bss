"""an index on the orders in progress (#733).

Revision ID: 0123
Revises: 0122

Postpaid orders on network lines now wait for the network. Every wake-up looks for those
the network has answered (app/repository/network_commands.py `answered_postpaid_orders`);
without the index that reads every order ever placed.

docs/decisions/network.md "Postpaid lines".
"""

from alembic import op

revision = "0123"
down_revision = "0122"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX product_order_in_progress_idx ON product_order (id)"
        " WHERE state = 'inProgress'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX product_order_in_progress_idx")
