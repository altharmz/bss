"""Support TMF621 ticket attachments, identifiers, characteristics and relationships (#546)."""

from alembic import op

revision = "0098"
down_revision = "0097"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE trouble_ticket ADD COLUMN details jsonb NOT NULL DEFAULT '{}';
        COMMENT ON COLUMN trouble_ticket.details IS
            'TMF621 attachment, externalIdentifier, troubleTicketCharacteristic and troubleTicketRelationship.';
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM trouble_ticket WHERE details <> '{}') THEN
                RAISE EXCEPTION 'trouble ticket details must be retained';
            END IF;
        END $$;
        ALTER TABLE trouble_ticket DROP COLUMN details;
    """)
