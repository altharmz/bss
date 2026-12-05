"""TMF669 party role specifications, and party roles resolving their reference (#639)."""

from alembic import op

revision = "0109"
down_revision = "0108"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE party_role_specification (
            id uuid PRIMARY KEY,
            name text NOT NULL CHECK (name <> ''),
            description text,
            version text,
            lifecycle_status text,
            status text,
            details jsonb NOT NULL DEFAULT '{}',
            base_type text,
            schema_location text,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL
        );
        COMMENT ON TABLE party_role_specification IS
            'TMF669 party role specifications: the type of a party role, records only.';
        COMMENT ON COLUMN party_role_specification.lifecycle_status IS
            'Free text, as sent: TMF669 defines no lifecycleStatus values.';
        COMMENT ON COLUMN party_role_specification.status IS
            'Free text, as sent: TMF669 defines no status values.';
        COMMENT ON COLUMN party_role_specification.details IS
            'The other TMF669 attributes, stored as sent (checked against the spec): validFor, isBundle, attachment, targetEntitySchema, specCharacteristic, relatedParty, constraint, entitySpecRelationship, agreementSpecification, permissionSpecificationSet (TMF672 refs, not resolved).';
        CREATE INDEX party_role_specification_created_idx
            ON party_role_specification (created_at, id);
        ALTER TABLE party_role ADD COLUMN specification_id uuid
            REFERENCES party_role_specification (id);
        COMMENT ON COLUMN party_role.specification_id IS
            'The partyRoleSpecification, resolved on write. A referenced specification cannot be deleted; a reference stored before 0109 stays in details as sent.';
        CREATE INDEX party_role_specification_ref_idx ON party_role (specification_id)
            WHERE specification_id IS NOT NULL;
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM party_role_specification) THEN
                RAISE EXCEPTION 'party role specifications must be retained at revision 0109';
            END IF;
        END $$;
        ALTER TABLE party_role DROP COLUMN specification_id;
        DROP TABLE party_role_specification;
    """)
