"""Support TMF683 interaction item dates, channels, parties, notes, attachments and
relationships (#558)."""

from alembic import op

revision = "0104"
down_revision = "0103"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE party_interaction_item
            ADD COLUMN item_start timestamptz,
            ADD COLUMN item_end timestamptz,
            ADD COLUMN created_at timestamptz,
            ADD COLUMN updated_at timestamptz,
            ADD COLUMN details jsonb NOT NULL DEFAULT '{}',
            ADD CONSTRAINT party_interaction_item_end_needs_start
                CHECK (item_end IS NULL OR item_start IS NOT NULL),
            ADD CONSTRAINT party_interaction_item_end_after_start
                CHECK (item_end IS NULL OR item_end > item_start);
        UPDATE party_interaction_item i
            SET created_at = p.created_at, updated_at = p.created_at
            FROM party_interaction p
            WHERE p.id = i.interaction_id;
        ALTER TABLE party_interaction_item
            ALTER COLUMN created_at SET NOT NULL,
            ALTER COLUMN updated_at SET NOT NULL,
            ADD CONSTRAINT party_interaction_item_updated_after_created
                CHECK (updated_at >= created_at);
        COMMENT ON COLUMN party_interaction_item.item_start IS
            'itemDate.startDateTime, as sent.';
        COMMENT ON COLUMN party_interaction_item.item_end IS
            'itemDate.endDateTime, as sent (exclusive).';
        COMMENT ON COLUMN party_interaction_item.created_at IS
            'creationDate: when the item was first recorded (kept while its id stays).';
        COMMENT ON COLUMN party_interaction_item.updated_at IS
            'lastUpdate: when the item last changed.';
        COMMENT ON COLUMN party_interaction_item.details IS
            'TMF683 item relatedChannel (role, channel id), relatedParty (roles of the'
            ' customer), note (append-only), attachment and interactionItemRelationship.';
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT FROM party_interaction_item
                WHERE details <> '{}' OR item_start IS NOT NULL OR updated_at <> created_at
            ) THEN
                RAISE EXCEPTION 'party interaction item details must be retained';
            END IF;
        END $$;
        ALTER TABLE party_interaction_item
            DROP COLUMN details,
            DROP COLUMN updated_at,
            DROP COLUMN created_at,
            DROP COLUMN item_end,
            DROP COLUMN item_start;
    """)
