"""Allow audit records for the external self-care principal's TMF writes (#521)."""

from alembic import op

revision = "0094"
down_revision = "0093"
branch_labels = None
depends_on = None

ACTIONS = (
    "'sim_swap', 'number_change', 'number_transfer_pin', 'contact_change',"
    " 'port_out', 'pin_set', 'pin_reset', 'lock_set', 'lock_cleared',"
    " 'pin_lockout', 'interaction_logged', 'ticket_opened', 'ticket_status_changed',"
    " 'care_note_added', 'care_sign_in', 'care_locked', 'care_password_changed', 'e911_changed',"
    " 'care_top_up', 'care_card_saved', 'care_card_removed', 'care_auto_top_up', 'care_add_on',"
    " 'dunning_exemption'"
)
COMMENT = (
    "sim_swap, number_change, number_transfer_pin, contact_change, port_out, pin_set, pin_reset,"
    " lock_set, lock_cleared, pin_lockout, and the care work of issue 199: interaction_logged,"
    " ticket_opened, ticket_status_changed, care_note_added, and self-care of issue 195:"
    " care_sign_in, care_locked, care_password_changed, and the E911 address change of issue"
    " 201: e911_changed, and the self-care writes of issue 376: care_top_up, care_card_saved,"
    " care_card_removed, care_auto_top_up, care_add_on, and the dunning exemption of issue 385:"
    " dunning_exemption"
)


def upgrade() -> None:
    op.execute(f"""
        ALTER TABLE account_audit DROP CONSTRAINT account_audit_action_check;
        ALTER TABLE account_audit ADD CONSTRAINT account_audit_action_check
            CHECK (action IN ({ACTIONS}, 'selfcare_tmf_write'));
        COMMENT ON COLUMN account_audit.action IS
            '{COMMENT}, and the external self-care writes of issue 521: selfcare_tmf_write.';
        """)


def downgrade() -> None:
    # The old constraint cannot represent these append-only records.
    op.execute(f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM account_audit WHERE action = 'selfcare_tmf_write') THEN
                RAISE EXCEPTION 'cannot downgrade: self-care TMF audit records exist';
            END IF;
        END $$;
        ALTER TABLE account_audit DROP CONSTRAINT account_audit_action_check;
        ALTER TABLE account_audit ADD CONSTRAINT account_audit_action_check
            CHECK (action IN ({ACTIONS}));
        COMMENT ON COLUMN account_audit.action IS '{COMMENT}.';
        """)
