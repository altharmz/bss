"""review_queue: the accounts the full prepaid review must still evaluate, per pass (#783).

Revision ID: 0118
Revises: 0117

The parallel full prepaid review (docs/decisions/worker.md "Parallel billing run and
prepaid review"): on the full sweep of a business date the coordinator puts the accounts
each pass's finding query found here, and every drainer (the coordinator and the pool's
billing workers) claims one with `DELETE ... FOR UPDATE SKIP LOCKED` inside the account's
own transaction, so the claim commits with the pass's effects or rolls back with them.
`review_pass` is ours: the two per-account passes that run under the account lock.
`generation` comes from `review_generation`, one value per enqueued pass, so a drainer
reads the pass's settings once per generation. No foreign key to `billing_account`, for
billing_run_queue's reason (0117). The primary key is the only index. The table gains and
loses the found accounts of every full review, so autovacuum looks at it after 1 % of its
rows changed.

docs/decisions/data-model.md "Work queues of the parallel worker".
"""

from alembic import op

revision = "0118"
down_revision = "0117"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TYPE review_pass AS ENUM ('lifecycle', 'entitlements');
        CREATE SEQUENCE review_generation;
        CREATE TABLE review_queue (
            pass review_pass NOT NULL,
            billing_account_id uuid NOT NULL,
            generation bigint NOT NULL,
            PRIMARY KEY (pass, billing_account_id)
        ) WITH (autovacuum_vacuum_scale_factor = 0.01);
        COMMENT ON TABLE review_queue IS
            'Prepaid accounts the full review of a business date must still evaluate, per pass (#783): the coordinator inserts the accounts a pass''s finding query found, a drainer deletes its row in the account''s own transaction (the claim commits with the pass''s effects or rolls back with them). Empty between full reviews, except the accounts of a review that was stopped.';
        COMMENT ON COLUMN review_queue.pass IS
            'The per-account pass to run: lifecycle (process_lifecycle) or entitlements (observe_entitlements).';
        COMMENT ON COLUMN review_queue.billing_account_id IS
            'The prepaid account to evaluate; no foreign key, so a delete of the account never waits for a claimed row (the drainer drops the row of a deleted account).';
        COMMENT ON COLUMN review_queue.generation IS
            'The enqueue that put the row here (sequence review_generation, one per enqueued pass): a drainer reads the pass''s settings once per generation.';
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE review_queue;
        DROP SEQUENCE review_generation;
        DROP TYPE review_pass;
        """
    )
