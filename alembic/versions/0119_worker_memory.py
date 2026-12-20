"""worker_memory: each live worker process's memory reading (#683).

Revision ID: 0119
Revises: 0118

The worker has no endpoint (#692), so the app's scrape reads it from the database they
share. Every worker process (the coordinator, its standby and the pool's billing workers)
upserts one row keyed by the backend pid of the connection it writes on (its log level
poller's, every LOG_POLL_SECONDS): its resident set from /proc/self/statm and its
container's memory limit from the cgroup. The scrape joins `pg_stat_activity`, so the row
of an ended session is never exported, and the next report of any worker deletes it. A
handful of rows, each rewritten every 15 s: no index besides the primary key, and the
updates stay heap-only.

docs/decisions/worker.md "Worker memory".
"""

from alembic import op

revision = "0119"
down_revision = "0118"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE worker_memory (
            backend_pid integer PRIMARY KEY,
            role text NOT NULL CHECK (role IN ('coordinator', 'pool')),
            instance text NOT NULL,
            rss_bytes bigint NOT NULL CHECK (rss_bytes >= 0),
            limit_bytes bigint CHECK (limit_bytes > 0),
            reported_at timestamptz NOT NULL DEFAULT now()
        ) WITH (fillfactor = 50);
        COMMENT ON TABLE worker_memory IS
            'The latest memory reading of each worker process (#683), written by the process every LOG_POLL_SECONDS over its log level poller''s connection and exported by the app''s /metrics as bss_worker_memory_rss_bytes and bss_worker_memory_limit_bytes while that session is alive.';
        COMMENT ON COLUMN worker_memory.backend_pid IS
            'pg_backend_pid() of the connection that writes the row: the scrape exports the row only while that session exists in pg_stat_activity.';
        COMMENT ON COLUMN worker_memory.role IS
            'coordinator (python -m app.worker, the lock holder or its standby) or pool (--role pool, a billing worker).';
        COMMENT ON COLUMN worker_memory.instance IS
            'The host name of the process: the container ID under Compose, the pod name on Kubernetes.';
        COMMENT ON COLUMN worker_memory.rss_bytes IS
            'Resident set of the worker process (/proc/self/statm, resident pages times the page size).';
        COMMENT ON COLUMN worker_memory.limit_bytes IS
            'The container''s memory limit (cgroup memory.max); NULL when the process has none.';
        COMMENT ON COLUMN worker_memory.reported_at IS
            'When the reading was written; the scrape ignores a reading older than 5 minutes.';
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE worker_memory;")
