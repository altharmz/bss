"""billing_run_queue: the accounts still to process in a running daily run (#782).

Revision ID: 0117
Revises: 0116

The parallel billing run (docs/decisions/worker.md "Parallel billing run and prepaid
review"): `start_run` puts a run's accounts here under the run's lock, and every drainer
(the coordinator and the pool's billing workers) claims one with `DELETE ... FOR UPDATE SKIP
LOCKED` inside the account's own transaction, so the claim commits with the outcome or
rolls back with it. No foreign key to `billing_account`: a member's delete would have to
lock the queue row a drainer already holds (a lock-order deadlock); the drainer finds the
account gone and drops the row instead. The primary key is the only index and covers the
foreign key to `billing_run`. The table gains and loses every account of a run, so
autovacuum looks at it after 1 % of its rows changed.

docs/decisions/data-model.md "Work queues of the parallel worker".
"""

from alembic import op

revision = "0117"
down_revision = "0116"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE billing_run_queue (
            run_id uuid NOT NULL REFERENCES billing_run(id),
            billing_account_id uuid NOT NULL,
            enqueued_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (run_id, billing_account_id)
        ) WITH (autovacuum_vacuum_scale_factor = 0.01);
        COMMENT ON TABLE billing_run_queue IS
            'Accounts still to process in a running daily billing run (#782): start_run inserts them under the run''s lock, a drainer deletes its row in the account''s own transaction (the claim commits with the outcome or rolls back with it). Empty between runs, except the unprocessed accounts of a run that failed as a whole.';
        COMMENT ON COLUMN billing_run_queue.billing_account_id IS
            'The member account to process; no foreign key, so a delete of the account never waits for a claimed row (the drainer drops the row of a deleted account).';
        COMMENT ON COLUMN billing_run_queue.enqueued_at IS
            'When start_run queued the account (a new run, a reopen or a takeover).';
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE billing_run_queue")
