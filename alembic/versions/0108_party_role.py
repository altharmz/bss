"""TMF669 party roles other than the customer, stored as records (#638)."""

from alembic import op

revision = "0108"
down_revision = "0107"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE party_role (
            id uuid PRIMARY KEY,
            role_type text NOT NULL CHECK (role_type IN
                ('PartyRole', 'Supplier', 'Producer', 'Consumer', 'BusinessPartner')),
            name text NOT NULL CHECK (name <> ''),
            role text,
            status text,
            engaged_party_id uuid NOT NULL REFERENCES party (id),
            details jsonb NOT NULL DEFAULT '{}',
            base_type text,
            schema_location text,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL
        );
        COMMENT ON TABLE party_role IS
            'TMF669 party roles other than the customer (TMF629): records only, they gate nothing in orders, billing or access.';
        COMMENT ON COLUMN party_role.role_type IS
            'The TMF669 @type: one of the PartyRole discriminator''s five types (Customer is TMF629).';
        COMMENT ON COLUMN party_role.status IS
            'Free text, as sent: TMF669 defines no status values.';
        COMMENT ON COLUMN party_role.engaged_party_id IS
            'The TMF632 party in the role. A party engaged by a role cannot be deleted.';
        COMMENT ON COLUMN party_role.details IS
            'The other TMF669 attributes, stored as sent (checked against the spec): description, statusReason, partyRoleSpecification, characteristic, account, agreement, contactMedium, paymentMethod, creditProfile, relatedParty, validFor.';
        CREATE INDEX party_role_created_idx ON party_role (created_at, id);
        CREATE INDEX party_role_engaged_party_idx ON party_role (engaged_party_id);
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM party_role) THEN
                RAISE EXCEPTION 'party roles must be retained at revision 0108';
            END IF;
        END $$;
        DROP TABLE party_role;
    """)
