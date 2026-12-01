"""Inventory-only products: TMF637 POST /product without a billing account or an
offering (#547, docs/decisions/tmf-api.md#inventory-only-products-2026-12-01-issue-547)."""

from alembic import op

revision = "0099"
down_revision = "0098"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE inventory_product (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            creation_date timestamptz NOT NULL,
            billing_account_id uuid REFERENCES billing_account (id) ON DELETE SET NULL,
            product_offering_id uuid REFERENCES product_offering (id) ON DELETE SET NULL,
            status product_status_type NOT NULL DEFAULT 'created',
            start_date date,
            termination_date date,
            name text,
            details jsonb NOT NULL DEFAULT '{}',
            base_type text,
            schema_location text,
            CONSTRAINT inventory_product_incomplete
                CHECK (billing_account_id IS NULL OR product_offering_id IS NULL),
            CONSTRAINT inventory_product_created CHECK (status = 'created'),
            CONSTRAINT inventory_product_dates CHECK (termination_date > start_date),
            CONSTRAINT inventory_product_name_not_blank CHECK (name <> ''),
            CONSTRAINT inventory_product_details_object CHECK (jsonb_typeof(details) = 'object'),
            CONSTRAINT inventory_product_base_type_check CHECK (length(base_type) > 0),
            CONSTRAINT inventory_product_schema_location_check
                CHECK (length(schema_location) > 0)
        );
        CREATE TRIGGER inventory_product_set_updated_at BEFORE UPDATE ON inventory_product
            FOR EACH ROW EXECUTE FUNCTION set_updated_at();
        CREATE INDEX inventory_product_created_at_id_idx ON inventory_product (created_at, id);
        CREATE INDEX inventory_product_billing_account_idx ON inventory_product
            (billing_account_id) WHERE billing_account_id IS NOT NULL;
        COMMENT ON TABLE inventory_product IS
            'TMF637 product recorded without a billing account or an offering (or both):'
            ' inventory only. Billing, prepaid and provisioning never read it. Supplying the'
            ' missing references places an add order that creates the product (same id) and'
            ' deletes this row; ids are unique across product and inventory_product.';
        COMMENT ON COLUMN inventory_product.creation_date IS
            'TMF637 creationDate: the injected clock of the POST that recorded it.';
        COMMENT ON COLUMN inventory_product.billing_account_id IS
            'The account the product will be billed to, if known; never charged while here.';
        COMMENT ON COLUMN inventory_product.product_offering_id IS
            'The offering the product will be ordered with, if known.';
        COMMENT ON COLUMN inventory_product.status IS
            'Always created: an inventory-only product has no lifecycle until ordered.';
        COMMENT ON COLUMN inventory_product.start_date IS
            'TMF637 startDate as sent: the requested start of the add order that makes it'
            ' billable.';
        COMMENT ON COLUMN inventory_product.termination_date IS
            'TMF637 terminationDate as sent, exclusive: placed as a delete order once billable.';
        COMMENT ON COLUMN inventory_product.name IS
            'TMF637 name as sent; NULL: none yet (the offering''s name once ordered).';
        COMMENT ON COLUMN inventory_product.details IS
            'TMF637 descriptive attributes as sent, validated against the spec.';
        COMMENT ON COLUMN inventory_product.base_type IS
            'TMF @baseType as the client sent it.';
        COMMENT ON COLUMN inventory_product.schema_location IS
            'TMF @schemaLocation as the client sent it.';
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM inventory_product) THEN
                RAISE EXCEPTION 'inventory-only products must be retained at revision 0099';
            END IF;
        END $$;
        DROP TABLE inventory_product;
    """)
