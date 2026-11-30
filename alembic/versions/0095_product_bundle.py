"""Bundles: a product's bundle (TMF620 bundled offerings, TMF637 productRelationship) (#531).

Revision ID: 0095
Revises: 0094

docs/decisions/catalog.md#bundles-2026-11-30-issue-531.

- `product.bundle_product_id`: the bundle product this product is a member of. Set by the
  add order that creates the bundle and its members together, never changed (an UPDATE
  of it is refused). A member is on its bundle's account, is never its own member and is
  never an add-on. The billing run charges the bundle's prices only and skips members;
  suspending, resuming or ending a bundle does the same to its members in the same order.

Rolling back refuses while a member exists.
"""

from alembic import op

revision = "0095"
down_revision = "0094"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE product
            ADD COLUMN bundle_product_id uuid,
            ADD CONSTRAINT product_bundle_fkey FOREIGN KEY (bundle_product_id, billing_account_id)
                REFERENCES product (id, billing_account_id),
            ADD CONSTRAINT product_bundle_not_self CHECK (bundle_product_id <> id),
            ADD CONSTRAINT product_bundle_not_add_on
                CHECK (bundle_product_id IS NULL OR parent_product_id IS NULL);
        CREATE INDEX product_bundle_idx ON product (bundle_product_id)
            WHERE bundle_product_id IS NOT NULL;
        CREATE FUNCTION product_bundle_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.bundle_product_id IS DISTINCT FROM OLD.bundle_product_id THEN
                RAISE EXCEPTION 'a product''s bundle is immutable'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER product_bundle_immutable BEFORE UPDATE OF bundle_product_id ON product
            FOR EACH ROW EXECUTE FUNCTION product_bundle_immutable();
        COMMENT ON COLUMN product.bundle_product_id IS
            'The bundle product this one is a member of (TMF620 bundledProductOffering; TMF637 productRelationship bundles / bundledBy). Set at creation, immutable. A member is never billed (the bundle''s prices are) and follows its bundle''s suspension, resumption and end.';
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM product WHERE bundle_product_id IS NOT NULL) THEN
                RAISE EXCEPTION 'bundle members must be retained at revision 0095';
            END IF;
        END $$;
        DROP TRIGGER product_bundle_immutable ON product;
        DROP FUNCTION product_bundle_immutable();
        DROP INDEX product_bundle_idx;
        ALTER TABLE product
            DROP CONSTRAINT product_bundle_not_add_on,
            DROP CONSTRAINT product_bundle_not_self,
            DROP CONSTRAINT product_bundle_fkey,
            DROP COLUMN bundle_product_id;
    """)
