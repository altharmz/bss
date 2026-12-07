"""Asynchronous network answers: a command the network accepted and finishes later (#660).

Revision ID: 0110
Revises: 0109
"""

from alembic import op

revision = "0110"
down_revision = "0109"
branch_labels = None
depends_on = None

OLD_STATES = "'pending', 'confirmed', 'refused', 'exhausted', 'cancelled'"
SERVICE_ORDER_STATES = (
    "'acknowledged', 'rejected', 'pending', 'held', 'inProgress', 'cancelled', 'completed',"
    " 'failed', 'partial', 'assessingCancellation', 'pendingCancellation'"
)


def upgrade() -> None:
    op.execute(f"""
        ALTER TABLE network_command
            DROP CONSTRAINT network_command_state_check,
            ADD CONSTRAINT network_command_state_check
                CHECK (state IN ({OLD_STATES}, 'acknowledged')),
            ADD COLUMN provider_reference text CHECK (provider_reference <> ''),
            ADD COLUMN provider_state text CHECK (provider_state IN ({SERVICE_ORDER_STATES})),
            ADD COLUMN acknowledged_at timestamptz,
            ADD CONSTRAINT network_command_accepted CHECK (
                (provider_reference IS NULL) = (acknowledged_at IS NULL)
                AND (provider_reference IS NULL) = (provider_state IS NULL)
                AND (state <> 'acknowledged' OR provider_reference IS NOT NULL));
        CREATE INDEX network_command_acknowledged_idx ON network_command (acknowledged_at, id)
            WHERE state = 'acknowledged';
        CREATE INDEX network_command_open_idx ON network_command (created_at)
            WHERE state IN ('pending', 'acknowledged');
        COMMENT ON COLUMN network_command.state IS
            'pending (to send, or retried after a temporary error), acknowledged (sent and accepted by the network, which answers later: polled until completed or failed, never resent), confirmed, refused (final: the network said no), exhausted (temporary errors used up the automatic attempts, or an accepted command got no final answer in time; an operator retries: sends again, or asks again when the network accepted it), cancelled (the order was cancelled first).';
        COMMENT ON COLUMN network_command.provider_reference IS
            'The network''s reference of an accepted command (asked for its state); null when it was answered at once or never accepted.';
        COMMENT ON COLUMN network_command.provider_state IS
            'The last TMF641 ServiceOrderStateType the network reported for an accepted command (held and pending are only recorded).';
        COMMENT ON COLUMN network_command.acknowledged_at IS
            'When the network accepted the command, or an operator retry asked again: the answer timeout runs from here.';
    """)


def downgrade() -> None:
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM network_command WHERE provider_reference IS NOT NULL) THEN
                RAISE EXCEPTION
                    'network commands accepted by the network must be retained at revision 0110';
            END IF;
        END $$;
        DROP INDEX network_command_open_idx;
        DROP INDEX network_command_acknowledged_idx;
        ALTER TABLE network_command
            DROP CONSTRAINT network_command_accepted,
            DROP COLUMN acknowledged_at,
            DROP COLUMN provider_state,
            DROP COLUMN provider_reference,
            DROP CONSTRAINT network_command_state_check,
            ADD CONSTRAINT network_command_state_check CHECK (state IN ({OLD_STATES}));
        COMMENT ON COLUMN network_command.state IS
            'pending (to send, or retried after a temporary error), confirmed, refused (final: the network said no), exhausted (temporary errors used up the automatic attempts; an operator retries), cancelled (the order was cancelled first).';
    """)
