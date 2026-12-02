"""Allow a modify item whose changes are its nested bundle members (#579)."""

from alembic import op

revision = "0106"
down_revision = "0105"
branch_labels = None
depends_on = None

CONSTRAINT = "product_order_item_modify_has_product_and_offering"


def _replace(membership: str) -> None:
    op.execute(f"""
        ALTER TABLE product_order_item DROP CONSTRAINT {CONSTRAINT},
        ADD CONSTRAINT {CONSTRAINT} CHECK (
            action <> 'modify' OR state = 'rejected' OR (product_id IS NOT NULL AND (
                (product_status IS NOT NULL AND product_offering_id IS NULL
                    AND NOT coalesce(details->'product' ? 'realizingResource', false))
                OR (product_status IS NULL AND (product_offering_id IS NOT NULL
                    OR coalesce(details->'product' ? 'realizingResource', false)))
                OR (product_status IS NULL AND product_offering_id IS NULL
                    AND coalesce(details->'product' ? 'productCharacteristic', false))
                OR (product_status IS NULL AND product_offering_id IS NULL
                    AND coalesce(details->'product' ? 'place', false))
                {membership}
            )));
        COMMENT ON CONSTRAINT {CONSTRAINT} ON product_order_item IS
            'A modify item identifies its product and the requested change.';
    """)


def upgrade() -> None:
    _replace("""
        OR (product_status IS NULL AND product_offering_id IS NULL
            AND details @> '{"bundleMembership": true}')
    """)
    op.execute("""
        CREATE TABLE bundle_renewal_quote (
            command_id uuid PRIMARY KEY REFERENCES funding_command_hold(command_id),
            quote jsonb NOT NULL CHECK (jsonb_typeof(quote) = 'object')
        );
        CREATE TRIGGER bundle_renewal_quote_retained
            BEFORE UPDATE OR DELETE ON bundle_renewal_quote
            FOR EACH ROW EXECUTE FUNCTION funding_hold_retained();
        COMMENT ON TABLE bundle_renewal_quote IS
            'Price and tax locked by the bundle order before member provisioning at renewal.';
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM product_order_item WHERE details ? 'bundleMembership') THEN
                RAISE EXCEPTION 'Bundle membership modify items must be removed before downgrade';
            END IF;
            IF EXISTS (SELECT FROM prepaid_command WHERE request ? 'bundle_membership') THEN
                RAISE EXCEPTION 'Bundle membership commands must be removed before downgrade';
            END IF;
        END $$;
        DROP TABLE bundle_renewal_quote;
    """)
    _replace("")
