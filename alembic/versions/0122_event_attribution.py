"""event attribution: who made each change, and in which request (#731).

Revision ID: 0122
Revises: 0121

`event` gains `operator` and `request_id`, both nullable (older rows have neither; an event
stored outside a request and outside the worker has none). app/events/emit.py fills them:
in a request the signed-in operator (or service principal) and the X-Request-Id; in the
worker `worker` and the wake-up's id. From now on every change a request makes is stored
as an event even when no hub wants it (with no deliveries), and events are kept 13 months
by `occurred_at` (app/repository/housekeeping.py). `event_resource_idx` serves
GET /internal/v1/changes (one resource's changes, newest first).

docs/decisions/events.md "Attribution".
"""

from alembic import op

revision = "0122"
down_revision = "0121"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE event ADD COLUMN operator text, ADD COLUMN request_id text;
        CREATE INDEX event_resource_idx ON event (resource, resource_id, occurred_at DESC, seq);
        COMMENT ON TABLE event IS
            'TMF events: every change a request makes, and the worker''s changes some hub wanted; stored in the transaction of the change, kept 13 months.';
        COMMENT ON COLUMN event.operator IS
            'Who made the change: the operator or service principal of the request, worker for the worker; NULL for older rows and changes made elsewhere.';
        COMMENT ON COLUMN event.request_id IS
            'The X-Request-Id of the request (the request log''s request_id), or the worker''s wake-up id; NULL for older rows.';
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP INDEX event_resource_idx;
        ALTER TABLE event DROP COLUMN operator, DROP COLUMN request_id;
        COMMENT ON TABLE event IS
            'TMF events some hub wanted, as sent; stored in the transaction of the change.';
        """
    )
