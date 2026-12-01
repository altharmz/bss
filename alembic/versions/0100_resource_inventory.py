"""Support TMF639 resources whose optional name or value has not been supplied (#549)."""

from alembic import op

revision = "0100"
down_revision = "0099"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE subscriber_number
            ALTER COLUMN name DROP NOT NULL,
            ALTER COLUMN value DROP NOT NULL,
            ADD CONSTRAINT subscriber_number_stock_value_check
                CHECK (value IS NOT NULL OR (origin = 'manual' AND sim_type IS NULL));
        COMMENT ON COLUMN subscriber_number.name IS
            'Optional TMF639 display name.';
        COMMENT ON COLUMN subscriber_number.value IS
            'Digits unique per specification: msisdn 8..15 digits, first nonzero;'
            ' imsi 14..15 digits. NULL is inventory only and cannot be allocated.';
        COMMENT ON COLUMN subscriber_number.resource_specification_id IS
            'Built-in msisdn or imsi, resolved through the read-only specification endpoint.';
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM subscriber_number WHERE name IS NULL OR value IS NULL) THEN
                RAISE EXCEPTION 'subscriber numbers with missing names or values must be retained';
            END IF;
        END $$;
        ALTER TABLE subscriber_number
            DROP CONSTRAINT subscriber_number_stock_value_check,
            ALTER COLUMN name SET NOT NULL,
            ALTER COLUMN value SET NOT NULL;
        COMMENT ON COLUMN subscriber_number.name IS 'TMF639 resource display name.';
        COMMENT ON COLUMN subscriber_number.value IS
            'Digits unique per specification: msisdn 8..15 digits, first nonzero; imsi 14..15 digits.';
        COMMENT ON COLUMN subscriber_number.resource_specification_id IS
            'Built-in msisdn or imsi reference; no resource catalog href.';
    """)
