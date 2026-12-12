"""Indexes for the foreign keys whose parent can be deleted or that a list filters by (#680).

Revision ID: 0111
Revises: 0110

tests/schema/test_fk_indexes.py now locks the set of foreign keys without a covering
index against tests/schema/fk-unindexed.txt. These are the ones it found whose parent a
DELETE can remove, so the foreign key check of that DELETE scanned the whole child table
(and, for the presentation and catalog deletes, so did their "is it referenced" count),
or that a list filters by:

- a catalog price (DELETE productOfferingPrice): `applied_customer_billing_rate`,
  `usage_charge` and `product_order_item` by the price;
- an offering (DELETE productOffering): `inventory_product`;
- a bill format or presentation medium: `billing_account`, `account_presentation_media`;
- a billing account: `customer_bill_on_demand`;
- a number (DELETE resource): `number_transfer_pin`;
- the notifications list filtered by bill (`customerBillId`): `notification_message`;
- a failed transfer (balance_actions.delete_failed): `funding_source` (its unique index
  leaves the reversal sources out) and `payment_command` by top-up.

Nullable columns get a partial index on the rows that have a reference, which the test
counts as covering. Plain CREATE INDEX in the migration's transaction, as 0070 and 0077:
production data is small.
"""

from alembic import op

revision = "0111"
down_revision = "0110"
branch_labels = None
depends_on = None

INDEXES = {
    "applied_customer_billing_rate_one_time_price_id_idx": (
        "applied_customer_billing_rate (one_time_price_id) WHERE one_time_price_id IS NOT NULL"
    ),
    "applied_customer_billing_rate_percent_discount_price_id_idx": (
        "applied_customer_billing_rate (percent_discount_price_id)"
        " WHERE percent_discount_price_id IS NOT NULL"
    ),
    "usage_charge_price_id_idx": "usage_charge (price_id) WHERE price_id IS NOT NULL",
    "product_order_item_quoted_price_id_idx": (
        "product_order_item (quoted_price_id) WHERE quoted_price_id IS NOT NULL"
    ),
    "inventory_product_product_offering_id_idx": (
        "inventory_product (product_offering_id) WHERE product_offering_id IS NOT NULL"
    ),
    "billing_account_bill_format_id_idx": (
        "billing_account (bill_format_id) WHERE bill_format_id IS NOT NULL"
    ),
    "account_presentation_media_media_id_idx": "account_presentation_media (media_id)",
    "customer_bill_on_demand_billing_account_id_idx": (
        "customer_bill_on_demand (billing_account_id)"
    ),
    "number_transfer_pin_subscriber_number_id_idx": "number_transfer_pin (subscriber_number_id)",
    "funding_source_action_id_idx": "funding_source (action_id)",
    "notification_message_customer_bill_id_idx": (
        "notification_message (customer_bill_id) WHERE customer_bill_id IS NOT NULL"
    ),
    "payment_command_topup_id_idx": "payment_command (topup_id) WHERE topup_id IS NOT NULL",
}


def upgrade() -> None:
    op.execute("\n".join(f"CREATE INDEX {name} ON {target};" for name, target in INDEXES.items()))


def downgrade() -> None:
    op.execute("\n".join(f"DROP INDEX {name};" for name in reversed(INDEXES)))
