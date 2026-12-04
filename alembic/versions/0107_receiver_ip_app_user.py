"""Store a TMF681 receiver's ip and appUserId as sent (#611)."""

from alembic import op

revision = "0107"
down_revision = "0106"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE notification_message
            ADD COLUMN receiver_ip text,
            ADD COLUMN receiver_app_user_id text;
        COMMENT ON COLUMN notification_message.receiver_ip IS
            'The receiver''s ip as a TMF681 POST sent it, returned as sent; never a delivery address (the BSS sends SMS and email only).';
        COMMENT ON COLUMN notification_message.receiver_app_user_id IS
            'The receiver''s appUserId as a TMF681 POST sent it, returned as sent; never a delivery address (the BSS sends SMS and email only).';
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE notification_message
            DROP COLUMN receiver_ip,
            DROP COLUMN receiver_app_user_id;
    """)
