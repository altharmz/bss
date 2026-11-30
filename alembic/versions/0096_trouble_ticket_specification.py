"""Trouble ticket specifications and references (TMF621, #545)."""

from alembic import op

revision = "0096"
down_revision = "0095"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE trouble_ticket_specification (
            id uuid PRIMARY KEY,
            name text NOT NULL,
            description text,
            lifecycle_status text,
            version text,
            details jsonb NOT NULL DEFAULT '{}',
            base_type text,
            schema_location text,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL
        );
        COMMENT ON TABLE trouble_ticket_specification IS
            'TMF621 templates for trouble tickets.';
        COMMENT ON COLUMN trouble_ticket_specification.details IS
            'The vendored specCharacteristic, relatedParty and validFor documents.';
        CREATE INDEX trouble_ticket_specification_created_idx
            ON trouble_ticket_specification (created_at, id);
        ALTER TABLE trouble_ticket ADD COLUMN specification_id uuid
            REFERENCES trouble_ticket_specification (id);
        COMMENT ON COLUMN trouble_ticket.specification_id IS
            'Optional specification reference. A referenced specification cannot be deleted.';
        CREATE INDEX trouble_ticket_specification_ref_idx ON trouble_ticket (specification_id)
            WHERE specification_id IS NOT NULL;
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM trouble_ticket_specification) THEN
                RAISE EXCEPTION 'trouble ticket specifications must be retained at revision 0096';
            END IF;
        END $$;
        ALTER TABLE trouble_ticket DROP COLUMN specification_id;
        DROP TABLE trouble_ticket_specification;
    """)
