"""TMF620 percentage discounts: a discount price with a percentage alters the recurring
prices it is linked to by popRelationship (#532)."""

from alembic import op

revision = "0105"
down_revision = "0104"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE product_offering_price
            ADD COLUMN alteration_percentage numeric(5,2),
            ADD CONSTRAINT product_offering_price_percentage_range
                CHECK (alteration_percentage > 0 AND alteration_percentage <= 100),
            ADD CONSTRAINT product_offering_price_percentage_is_discount
                CHECK (alteration_percentage IS NULL OR (price_type::text = 'discount'
                    AND amount IS NULL AND alteration_lines IS NULL)),
            DROP CONSTRAINT product_offering_price_attached_has_amount,
            ADD CONSTRAINT product_offering_price_attached_has_amount
                CHECK (product_offering_id IS NULL OR amount IS NOT NULL
                    OR alteration_percentage IS NOT NULL);
        COMMENT ON COLUMN product_offering_price.alteration_percentage IS
            'For a percentage discount (priceType discount, TMF620 percentage): the percent'
            ' taken off each charge of the recurring prices it is linked to (price_discount).';

        CREATE TABLE price_discount (
            discount_price_id uuid NOT NULL REFERENCES product_offering_price (id),
            price_id uuid NOT NULL REFERENCES product_offering_price (id),
            PRIMARY KEY (discount_price_id, price_id),
            CHECK (discount_price_id <> price_id)
        );
        CREATE INDEX price_discount_price_idx ON price_discount (price_id);
        COMMENT ON TABLE price_discount IS
            'Which recurring prices a percentage discount alters: TMF620 popRelationship,'
            ' relyOn from the discount or discountedBy from the recurring price, resolved'
            ' when either price is written.';

        ALTER TABLE applied_customer_billing_rate
            ADD COLUMN percent_discount_price_id uuid REFERENCES product_offering_price (id),
            ADD COLUMN percent_discount_amount numeric(12,2) NOT NULL DEFAULT 0,
            ADD CONSTRAINT abr_percent_discount_has_price
                CHECK ((percent_discount_price_id IS NULL) = (percent_discount_amount = 0)),
            ADD CONSTRAINT abr_percent_discount_amount_check
                CHECK (percent_discount_amount >= 0);
        COMMENT ON COLUMN applied_customer_billing_rate.percent_discount_price_id IS
            'The percentage discount this recurring charge was priced with, if any.';
        COMMENT ON COLUMN applied_customer_billing_rate.percent_discount_amount IS
            'What the percentage discount took off the charge; amount is already net of it'
            ' (0 without one).';

        -- before 0105 an attached price always had an amount, so only an unattached discount
        -- can already be a percentage discount; its links are made when it is attached
        UPDATE product_offering_price
            SET alteration_percentage = (details->>'percentage')::numeric
            WHERE price_type::text = 'discount' AND product_offering_id IS NULL
              AND amount IS NULL AND alteration_lines IS NULL
              AND jsonb_typeof(details->'percentage') = 'number'
              AND (details->>'percentage')::numeric > 0
              AND (details->>'percentage')::numeric <= 100
              AND (details->>'percentage')::numeric
                  = round((details->>'percentage')::numeric, 2);
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT FROM applied_customer_billing_rate
                WHERE percent_discount_price_id IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'percentage discounts have priced charges';
            END IF;
            IF EXISTS (
                SELECT FROM product_offering_price
                WHERE alteration_percentage IS NOT NULL AND product_offering_id IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'attached percentage discounts must be retained';
            END IF;
        END $$;
        ALTER TABLE applied_customer_billing_rate
            DROP COLUMN percent_discount_amount,
            DROP COLUMN percent_discount_price_id;
        DROP TABLE price_discount;
        ALTER TABLE product_offering_price
            DROP CONSTRAINT product_offering_price_attached_has_amount,
            ADD CONSTRAINT product_offering_price_attached_has_amount
                CHECK (product_offering_id IS NULL OR amount IS NOT NULL),
            DROP COLUMN alteration_percentage;
    """)
