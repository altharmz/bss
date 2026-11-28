"""Commitment terms: a product's term and the early-termination penalty charge (#430).

Revision ID: 0093
Revises: 0092

docs/decisions/catalog.md#commitment-terms-2026-11-28-issue-430.

- `product_term`: the commitment an add item took from its offering's productOfferingTerm
  (TMF637 product.productTerm): a snapshot of the term's name, description and duration,
  the committed days `[start date, start date + duration)` and the offering's penalty
  price valid at ordering. One per product; immutable (an UPDATE is refused); kept
  forever with the product.
- `charge_type` gains `penalty` (TMF678 appliedBillingCharge): the early-termination
  charge the billing run writes when a product ends before its commitment does. Positive,
  one day (the termination day), with product and offering, at most one per product.

Rolling back refuses while a penalty charge exists; the enum value stays (PostgreSQL
cannot drop one).
"""

from alembic import op

revision = "0093"
down_revision = "0092"
branch_labels = None
depends_on = None

# A new enum value cannot be used in the transaction that adds it, and an index predicate
# cannot cast the enum to text (not immutable): the value is committed first.
PENALTY = "charge_type = 'penalty'"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE charge_type ADD VALUE IF NOT EXISTS 'penalty'")
    op.execute(f"""
        CREATE TABLE product_term (
            product_id uuid PRIMARY KEY REFERENCES product(id) ON DELETE CASCADE,
            created_at timestamptz NOT NULL DEFAULT now(),
            name text CHECK (name <> ''),
            description text,
            duration_amount integer NOT NULL CHECK (duration_amount >= 1),
            duration_units text NOT NULL CHECK (duration_units IN ('day', 'week', 'month', 'year')),
            commitment daterange NOT NULL CHECK (
                NOT isempty(commitment) AND NOT lower_inf(commitment)
                AND NOT upper_inf(commitment)),
            penalty_price_id uuid REFERENCES product_offering_price(id)
        );
        CREATE INDEX product_term_penalty_price_idx
            ON product_term (penalty_price_id) WHERE penalty_price_id IS NOT NULL;
        CREATE FUNCTION product_term_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'a product term is immutable' USING ERRCODE = 'check_violation';
        END $$;
        CREATE TRIGGER product_term_immutable BEFORE UPDATE ON product_term
            FOR EACH ROW EXECUTE FUNCTION product_term_immutable();
        COMMENT ON TABLE product_term IS
            'A product''s commitment (TMF637 productTerm), taken by its add item from the offering''s productOfferingTerm. Immutable; ending the product before upper(commitment) charges the penalty price prorated by the committed days left.';
        COMMENT ON COLUMN product_term.name IS 'The offering term''s name at ordering.';
        COMMENT ON COLUMN product_term.description IS 'The offering term''s description at ordering.';
        COMMENT ON COLUMN product_term.duration_amount IS 'TMF Duration.amount: how many duration_units the commitment lasts.';
        COMMENT ON COLUMN product_term.duration_units IS 'TMF Duration.units, normalised: day, week, month or year.';
        COMMENT ON COLUMN product_term.commitment IS
            'The committed days [start date, start date + duration), half-open; months end-of-month clamped.';
        COMMENT ON COLUMN product_term.penalty_price_id IS
            'The offering''s penalty price valid at ordering, in the account''s currency, that applies to this term; NULL: an early end costs nothing.';

        ALTER TABLE applied_customer_billing_rate
            ADD CONSTRAINT abr_penalty_amount CHECK (
                NOT ({PENALTY}) OR (amount > 0 AND refunds_rate_id IS NULL
                                    AND upper(period) = lower(period) + 1));
        CREATE UNIQUE INDEX abr_penalty_once ON applied_customer_billing_rate (product_id)
            WHERE {PENALTY};
        COMMENT ON COLUMN applied_customer_billing_rate.charge_type IS
            'recurring (TMF678 appliedBillingCharge, amount >= 0), refund (appliedBillingCredit, amount < 0), oneTime (appliedBillingCharge: a transfer fee, or a product fee from a oneTime price; amount > 0, one day) or penalty (appliedBillingCharge: an early end of a commitment; amount > 0, the termination day, one per product).';
    """)


def downgrade() -> None:
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM applied_customer_billing_rate WHERE {PENALTY}) THEN
                RAISE EXCEPTION 'penalty charges must be retained at revision 0093';
            END IF;
        END $$;
        DROP INDEX abr_penalty_once;
        ALTER TABLE applied_customer_billing_rate DROP CONSTRAINT abr_penalty_amount;
        COMMENT ON COLUMN applied_customer_billing_rate.charge_type IS
            'recurring (TMF678 appliedBillingCharge, amount >= 0), refund (appliedBillingCredit, amount < 0) or oneTime (appliedBillingCharge: a transfer fee, or a product fee from a oneTime price; amount > 0, one day).';
        DROP TABLE product_term;
        DROP FUNCTION product_term_immutable();
    """)
