"""Support TMF683 interaction attachments, identifiers and relationships (#557)."""

from alembic import op

revision = "0103"
down_revision = "0102"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE party_interaction ADD COLUMN details jsonb NOT NULL DEFAULT '{}';
        COMMENT ON COLUMN party_interaction.details IS
            'TMF683 attachment, externalIdentifier and interactionRelationship.';
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM party_interaction WHERE details <> '{}') THEN
                RAISE EXCEPTION 'party interaction details must be retained';
            END IF;
        END $$;
        ALTER TABLE party_interaction DROP COLUMN details;
    """)
