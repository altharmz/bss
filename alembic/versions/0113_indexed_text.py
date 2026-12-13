"""Bound indexed text from clients and network adapters (#716)."""

from alembic import op

revision = "0113"
down_revision = "0112"
branch_labels = None
depends_on = None

COLUMNS = {
    "app_session": ("username",),
    "app_user": ("username",),
    "bill_presentation_media": ("name",),
    "billing_account": ("name",),
    "customer": ("name",),
    "idempotency_key": ("key",),
    "party": ("family_name", "given_name", "organization_name"),
    "party_interaction_item": ("item_id",),
    "payment_command": ("client_key",),
    "payment_method": ("gateway_token",),
    "port_request": ("carrier_reference", "number_value"),
    "prepaid_voucher": ("code",),
    "product_offering": ("code",),
    "product_order_item": ("item_id",),
    "sim_batch": ("name",),
    "subscriber_number": ("iccid", "value"),
    "usage_record": ("network_record_id",),
    "wholesale_invoice": ("invoice_number",),
    "wholesale_invoice_line": ("msisdn",),
}


def upgrade() -> None:
    for table, columns in COLUMNS.items():
        for column in columns:
            op.execute(
                f"ALTER TABLE {table} ADD CONSTRAINT {table}_{column}_length "
                f"CHECK (length({column}) <= 255) NOT VALID"
            )
    for table, columns in COLUMNS.items():
        for column in columns:
            op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {table}_{column}_length")


def downgrade() -> None:
    for table, columns in COLUMNS.items():
        for column in columns:
            op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {table}_{column}_length")
