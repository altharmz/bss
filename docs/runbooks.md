# Alert runbooks

One section per alert of [`ops/monitoring/`](../ops/monitoring/README.md); the section's
heading is the alert's name, and each rule's `runbook_url` points at it (issue #723). A test
(`tests/ops/test_monitoring_kit.py`) fails when an alert in `alerts.yml` or
`grafana-cloud-rules.yaml` has no section here, or a section names no alert.

Every section has the same four parts: what the alert means, the first three checks, the
safe actions, and when to hand over to the human. A safe action changes no code, no
configuration and nothing on the VPS: it reads, or it is an operator action the API offers
(a retry, a catch-up, a resend) that cannot charge twice.

## Where to look

| What | How |
|---|---|
| App health | `GET /healthz` (open): 200, or 503 with `{"db": "down"}` or `{"schema": "behind"}` ([Schema version check](operations.md#schema-version-check)); MCP tool `healthz` |
| Billing freshness | `GET /billing-status` (open; [billing-worker.md](billing-worker.md#billing-status)); MCP tool `billing_status` |
| Billing runs | MCP `list_runs` / `get_run`, internal `GET /internal/v1/billingRun`, the UI's Billing runs screen |
| Queues | MCP `list_network_commands`, `list_payment_commands`, `list_prepaid_commands`, `list_communication_messages`; the internal API ([api/internal.md](api/internal.md)) |
| The series behind an alert | the Grafana dashboard, or `make tunnel` and `curl -H "Authorization: Bearer <token>" localhost:18081/metrics` (the human's: the token is in `.env.prod`) |
| Logs | locally `make logs`; on the VPS `docker logs` of the app or worker container through `make ssh` (the human's). One request: [Finding a request by its ID](operations.md#finding-a-request-by-its-id) |
| SQL | read-only, in the bss database: locally `make psql`; on the VPS a psql session to the shared Postgres (the human's) |

**Always the human's:** anything on the VPS or its VPN (restarting or recreating a
container, `make deploy`, `make rollback`, `make remote`, Caddy, the scraper and the Grafana
stack, `.env.prod`), a schema or data correction by hand, and any change to the rules
themselves (`make grafana-rules-apply`). An agent that reaches one of these stops, writes
down what it checked and hands over.

## BssAppDown

**Means:** the scraper got no answer from the app's `/metrics` for 5 minutes (`up` is 0).
The app is down, restarting in a loop, or the route to it (Caddy, the tunnel, the token) is
broken. The 03:00 reboot takes about 3 minutes and stays below the rule.

**Check:**
1. `GET /healthz` through Caddy. An answer means the app is up and the scrape path is the
   problem; no answer means the app (or Caddy) is down.
2. `docker ps` on the VPS (the human's): is the app container `Up`, `Restarting` or gone?
3. The app's last log lines: a start failure names its cause (a missing or short secret,
   [Deploy](operations.md#deploy); the database unreachable; the schema behind).

**Safe actions:** none beyond reading; the app restarts on its own after an exit
(`restart: unless-stopped`). If `/healthz` answers and only the scrape fails, check that
`BSS_METRICS_TOKEN` and the scraper's token file still agree ([the token](../ops/monitoring/README.md#the-token)).

**Escalate:** at once if `/healthz` does not answer: restarting the app, Caddy or a
rollback is the human's. A scrape-path fault (token, Caddy route) is the human's too.

## BssDbDown

**Means:** the app is up but its scrape could not read the database for 2 minutes
(`bss_db_up` 0). Either the database is down or unreachable, or the scrape's read-only
query ran past its 2 s statement timeout (a database under heavy load).

**Check:**
1. `GET /healthz`: 503 `{"db": "down"}` confirms the app cannot reach the database; 200
   means the database answers and only the scrape's query timed out.
2. The app log: `healthz: database unreachable` lines (the database is gone), or
   `metrics: database read failed` with the cause (the scrape's own read failed).
3. The worker: `BssWorkerDown` firing as well points at the database server itself
   (vps-infra's shared Postgres), not at the app.

**Safe actions:** none: every database series is withheld while it fires (never stale
values), so the queue and billing alerts are blind until it clears. If `/healthz` is 200,
look for a long statement holding the database (`SELECT pid, application_name,
now() - query_start AS age, left(query, 80) FROM pg_stat_activity WHERE state = 'active'
ORDER BY age DESC LIMIT 10`).

**Escalate:** at once when `/healthz` says `db: down`: the database is vps-infra's and
the human's. Also when the scrape keeps timing out with the database healthy.

## BssHigh5xxRate

**Means:** over 5% of at least 20 requests in 10 minutes answered 5xx, for 10 minutes.
Usually one route failing (a bug after a deploy) or the database failing many requests.

**Check:**
1. The dashboard's requests by route and status, or `bss_http_requests_total{status=~"5.."}`
   by `route`: one route or all of them?
2. The app log for the 500s: each carries its traceback and `request_id`
   ([Finding a request by its ID](operations.md#finding-a-request-by-its-id)). A 503 is
   one of `overloaded` ([BssOverloadRejections](#bssoverloadrejections)),
   `statementTimeout` ([BssStatementTimeouts](#bssstatementtimeouts)), `schemaBehind` or
   the database down ([BssDbDown](#bssdbdown)).
3. `make deployed` (on the workstation): did a deploy land just before it started?

**Safe actions:** collect the failing route, the error and one request ID, and open an
issue (`make add-task`, label `bug`) with them. Resend nothing that is not idempotent.

**Escalate:** a deploy just before the start (a rollback is the human's call), or all
routes failing. One route with a reproducible bug can wait for a fix through the normal
task flow.

## BssSlowRequests

**Means:** the 95th percentile of request latency stayed above 2 s over 10 minutes, with
at least 20 requests.

**Check:**
1. The dashboard's latency by route: one route (a slow query) or all of them (database or
   host saturated)?
2. `bss_http_in_flight` and `BssOverloadRejections`: is the app at its in-flight bound?
3. The database's longest statements (the query under [BssDbDown](#bssdbdown)); the billing
   run (00:30) or a long worker statement ([BssWorkerStalled](#bssworkerstalled)) competes
   for the same database.

**Safe actions:** none on the system. Record the route, the time and the statement, and
open an issue if it repeats outside the billing window.

**Escalate:** when it lasts beyond the billing window or the host is saturated (CPU,
memory, disk on the VPS are the human's to look at).

## BssBillingRunStale

**Means:** the latest billing run finished more than 26 hours ago: a daily run is missing
or still not done. Bills, charges and prepaid renewals for that date are late.

**Check:**
1. `GET /billing-status` (MCP `billing_status`): `failed`, `running` (overdue), `stale` or
   `none` ([the table](billing-worker.md#billing-status)).
2. The latest runs (MCP `list_runs`, `get_run`): a `failed` run's failure kind
   (`accounts` or `run`), its error, and how many accounts failed.
3. `BssWorkerDown` or `BssWorkerStalled`: no worker, or one stuck on a statement, bills
   nothing.

**Safe actions:**
- A run `failed` because of accounts: the worker retries the failed accounts once before
  the next date; an operator retry (MCP `retry`, `POST /internal/v1/billingRun/{id}/retry`)
  does it now. A retry never bills an account twice.
- A run failed as a whole holds back every later date; it is retried after 5 min, 15 min,
  then hourly. Once its cause is fixed, retry it.
- Missed dates (the worker was down): a catch-up (MCP `catch_up`,
  `POST /internal/v1/billingRun/catchUp {upTo}`) bills them in order. During a catch-up
  `/billing-status` stays 503 by design until the expected date is billed.

**Escalate:** a run failed as a whole for the same cause twice, a worker that is down, or
an account that keeps failing with the same error (a bug: open an issue with the run and
account IDs).

## BssBillingRunFailed

**Means:** a daily billing run has been `failed` as a whole (failure kind `run`) for 10
minutes: the database, a lock timeout or a bug stopped it, not one account's error. **No
later date is billed** until it succeeds. The worker retries it after 5 min, 15 min, then
hourly ([Failure kinds and backoff](billing-worker.md#failure-kinds-and-backoff)); the alert
clears while a retry runs and comes back if that fails too.

**Check:**
1. The failed run (MCP `list_runs`, `get_run`): its `error`, `attempt` and date.
2. The worker log around the time the run finished: the traceback behind that error.
3. `BssDbDown` and `BssWorkerStalled`: a database that is gone or a statement holding a
   lock is the usual cause.

**Safe actions:** once the cause is gone, retry the run (MCP `retry`,
`POST /internal/v1/billingRun/{id}/retry`): it does not wait for the backoff, and accounts
already billed are left alone. The later dates follow on the next wake-up; more than one
missed date may need a catch-up (MCP `catch_up`).

**Escalate:** the same error on two attempts: a bug becomes an issue with the run's ID and
error; a database or host fault is the human's.

## BssAccountsUnbilled

**Means:** for 15 minutes at least one account has had a `failed` outcome in some billing
run, not only the latest. Everyone else is billed; this account is `blocked` on every later
date, so it gets no charges or bills until its failed run is retried. The worker retries it
once before each new date.

**Check:**
1. The first failed run: MCP `list_runs`, the earliest run whose status is `failed` (later
   runs may show 0 failed accounts and only blocked ones).
2. The account and its error, on the UI's Billing runs screen, with MCP `run_accounts` or
   `GET /internal/v1/billingRun/{id}/accounts?status=failed`. In SQL, over every run:
   `SELECT r.run_date, o.billing_account_id, o.attempts, o.error FROM billing_run_account o
   JOIN billing_run r ON r.id = o.run_id WHERE o.status = 'failed' ORDER BY r.run_date`.
3. One account, or many with the same error? Many point at an offering, a price or a
   release, not at a customer.

**Safe actions:** fix the cause through the API where the error names data an operator owns
(a price, an offering), then retry that first run (MCP `retry`,
`POST /internal/v1/billingRun/{id}/retry`). The same retry bills its blocked later dates in
order, and nothing is billed twice. A retry before the cause is fixed only counts another
attempt.

**Escalate:** an error no operator action fixes (a bug): open an issue with the run and
account IDs and the error text. A correction by hand in the database is the human's.

## BssAccountsUnbilledTooLong

**Means:** some account has been unbilled since a run date more than 3 days ago: the
nightly retries failed each time. The age counts from 00:00 of the first unbilled date and
does not restart on a retry.

**Check:**
1. The checks of [BssAccountsUnbilled](#bssaccountsunbilled): the first failed run, the
   account, its error and `attempts`.
2. Is an issue open for that error, and is its fix in the running build (`bss_build_info`)?
3. No failed account, only blocked ones? A retry was interrupted between two dates; the
   blocked runs are still `failed` (`run_accounts` with `status` `blocked`).

**Safe actions:** as for `BssAccountsUnbilled`: fix the cause, then retry the first failed
run.

**Escalate:** at once when the cause is a bug or a fix that is not in the running build:
every further day adds charges the customer sees late. Give the run and account IDs, the
error and the first unbilled date. Blocked accounts with no failed one need the human too: a
retry takes failed accounts only.

## BssQueueStuck

**Means:** the queue named in the alert has had a pending row for over an hour: work the
worker owes and has not done. The queues and their pending states are in
`app/metrics.py` (`QUEUES`).

**Check:**
1. Which queue (`queue` label), and is the worker alive (`BssWorkerDown`,
   `BssWorkerStalled`)? With no worker every queue ages.
2. The oldest pending rows of that queue: MCP `list_network_commands`,
   `list_payment_commands`, `list_prepaid_commands`, `list_communication_messages`, or
   `SELECT * FROM <queue> WHERE <pending condition> ORDER BY created_at LIMIT 10`. Their
   attempts, `next_attempt_at` and last error say whether the worker tries and fails, or
   never tries.
3. The worker log for that queue's step (the wake-up line carries each step's duration).

**Queue notes:**
- `prepaid_command`: a renewal waiting for a top-up is not counted (#445). What is left was
  never attempted, or failed technically and was not attempted again; the query is under
  [`BssQueueStuck` on `prepaid_command`](../ops/monitoring/README.md#bssqueuestuck-on-prepaid_command).
- `network_command`, `usage_bar`: the network adapter is down or slow; `acknowledged`
  commands wait for the network's final answer up to `network_answer_timeout_hours`.
- `payment_command`: `sent` waits for the gateway's result, however long the gateway is down:
  the money may be taken, so it is never `exhausted`. `last_error` says why a confirmation had
  no answer.
- `notification_message`: quiet hours hold messages back by design.
- `worker_request`: an operator's catch-up or retry not yet picked; a long billing run
  delays it.
- `port_request`: a port-in waits for the carrier.

**Safe actions:** none beyond reading while the worker is retrying; the queues retry on
their own with backoff.

**Escalate:** a dead or stuck worker, a network or payment gateway that is down, or a
row the worker never attempts (a bug: open an issue with the row's ID).

## BssQueueFailed

**Means:** the queue named in the alert has rows whose automatic attempts are used up and
that wait for an operator: `exhausted` network and payment commands, `failedTechnical`
prepaid commands, `failed` messages and event deliveries, and refused usage bars that are
still the line's state. It stays firing until each row is dealt with.

**Check:**
1. Which queue (`queue` label) and which rows: the MCP list tool of that queue filtered on
   the failed state, or `SELECT` with the failed condition of `QUEUES` in `app/metrics.py`.
2. The rows' last error: one cause for all (the network or gateway was down for a while)
   or one row's own problem?
3. Is the cause gone (the network, gateway or listener answers again)?

**Safe actions, once the cause is gone:**
- `network_command`: MCP `retry_network_command` (`POST /internal/v1/network/command/{id}/retry`).
- `payment_command`: MCP `retry_payment_command` (`POST /internal/v1/payment/command/{id}/retry`).
- `prepaid_command`: MCP `retry_prepaid_command`, or the UI's Retry; it re-queues the same
  identity and hold and never posts twice ([Prepaid: recovery and rollback](operations.md#prepaid-recovery-and-rollback)).
- `notification_message`: `POST /internal/v1/notification/message/{id}/resend` queues a
  copy; the failed row itself stays `failed` until the housekeeping's retention removes it.
- `event_delivery`: no retry operation; the listener's owner fixes their endpoint, and the
  failed row stays until the housekeeping deletes deliveries 30 days after they finished.
- `usage_bar`: a refusal is final; a later bar or restore of the line supersedes it, and an
  ended line drops out of the count.

**Escalate:** rows that fail again after a retry, a refused bar on a line that keeps
using the network, or failed rows of `event_delivery` or `notification_message` that keep
the alert firing with nothing left to do (the human decides whether to wait for
housekeeping).

## BssUsageDefaultPartition

**Means:** usage records landed in the `DEFAULT` partition of `usage_record`: the monthly
partition for their `event_date` does not exist. The housekeeping makes the current and the
next two months every day, so either it has not run or the records' dates are far outside
that window (a feed sending wrong dates) ([usage.md](decisions/usage.md)).

**Check:**
1. Which months: `SELECT date_trunc('month', event_date) AS month, count(*) FROM
   usage_record_default GROUP BY 1 ORDER BY 1`.
2. The partitions that exist: `SELECT relname FROM pg_class WHERE relname LIKE
   'usage_record_y%' ORDER BY 1`.
3. The worker log for the housekeeping step: did it run today, and did it fail?

**Safe actions:** if the months are near (current, next) and the housekeeping is simply
behind, its next run makes the partition and moves the rows over. Nothing to do by hand.

**Escalate:** months far in the past or future (a feed problem: the records' dates are
wrong), or a housekeeping that fails. Calling `usage_record_partition` by hand on the
production database is the human's.

## BssUsageFeedStalled

**Means:** no usage record arrived from the network feed for 3 hours while some product is
active. The worker only logs an unreachable feed, so usage stops being rated, prepaid
balances stop going down and pay-as-you-go lines are not barred.

**Check:**
1. The worker log for `usage feed` exceptions: the feed is unreachable or answers errors.
2. Is the worker alive (`BssWorkerDown`)? The feed is read in its wake-up.
3. The time of day and the traffic: a quiet night with very few active lines can be
   genuinely empty; compare `bss_products{status="active"}` with the usual level.

**Safe actions:** none in bss: records wait in the feed and are stored once it answers
(a record already stored is not stored twice). Usage summaries (MCP `usage_summary`) show which lines are behind.

**Escalate:** the feed's side (the network adapter, its credentials, the VPN path) is the
human's. Also a worker that logs no feed error yet stores nothing (a bug).

## BssWorkerDown

**Means:** no billing worker has held the ownership lock for 10 minutes: no worker
process, or one that cannot reach the database. Nothing is billed, no queue moves.

**Check:**
1. `BssDbDown` as well? Then the database is the cause ([BssDbDown](#bssdbdown)).
2. `docker ps` on the VPS (the human's): is the worker container running, restarting or
   exited?
3. The worker log's last lines. Exit 2 with `schema ... is behind the code's ...` means the
   migration did not run ([Schema version check](operations.md#schema-version-check)).

**Safe actions:** none: the worker resumes everything (pending commands, a run left
`running`, missed dates in the automatic window) from the database on its first tick, so
nothing is lost while it is down.

**Escalate:** at once: starting the worker, running a migration or a rollback is the
human's. After it is back, check [BssBillingRunStale](#bssbillingrunstale) for missed
dates.

## BssWorkerStalled

**Means:** one statement of a billing worker has been running for over 30 minutes, for 5
minutes. The worker has `lock_timeout` but by design no `statement_timeout`, so it waits
on that statement and does nothing else.

**Check:**
1. The statement: `SELECT pid, application_name, now() - query_start AS age, wait_event_type,
   wait_event, left(query, 200) FROM pg_stat_activity WHERE application_name LIKE
   'bss-%worker' AND state = 'active' ORDER BY age DESC`.
2. Is it waiting (`wait_event_type` `Lock` or `IO`) or working? A lock wait names the
   blocker: `SELECT pg_blocking_pids(<pid>)`.
3. What the worker was doing: its log's last wake-up line and the running billing run
   (MCP `list_runs`).

**Safe actions:** none by hand. Cancelling the statement (`pg_cancel_backend`) is safe for
correctness (one transaction per account, the run is taken over) but it is a production
database action: the human's.

**Escalate:** at once, with the statement, its age and the blocking PIDs. A plan or index
problem becomes an issue.

## BssWorkerMemoryHigh

**Means:** the worker process named by `role` and `host` has used over 80% of its
container's memory limit for 5 minutes; at the limit the kernel kills it.

**Check:**
1. The trend on the dashboard (`bss_worker_memory_rss_bytes`): a steady climb (a leak) or
   a plateau under a long wake-up?
2. The worker log's wake-up lines: which steps were long, how many accounts or records it
   handled ([Memory](billing-worker.md#memory)).
3. The limit: production needs `WORKER_MEM=512m`; a smaller limit (the old 256m) fires
   under a normal peak.

**Safe actions:** none: a killed worker restarts and resumes from the database, so a kill
loses no work. Record the peak and the wake-up it belongs to.

**Escalate:** a climb that does not level off, or a limit that is too low: raising the
limit or restarting the worker is the human's.

## BssOverloadRejections

**Means:** the app refused requests at its in-flight bound (`BSS_MAX_IN_FLIGHT`, 503
`overloaded`) during the last 10 minutes, for 10 minutes. Clients are being turned away.

**Check:**
1. The dashboard's request rate by route: a burst from one client, or general load?
2. Latency and the database ([BssSlowRequests](#bssslowrequests)): slow requests hold
   their slot longer and fill the bound.
3. `bss_http_in_flight` against the bound, per process.

**Safe actions:** none on the system. If one client sends the burst, tell its owner to back
off.

**Escalate:** sustained load the host cannot carry, or a bound that is too low for normal
traffic: changing `BSS_MAX_IN_FLIGHT` or `WEB_CONCURRENCY` is the human's.

## BssStatementTimeouts

**Means:** requests to the route named in the alert ran past the database statement
timeout (`DB_STATEMENT_TIMEOUT_MS`, default 15 s) and answered 503 `statementTimeout`.

**Check:**
1. The app log: `statement timeout on <route>` lines, with their request IDs and
   parameters (a list with an unindexed filter, a very large page).
2. Is it every request to the route, or a few with unusual parameters?
3. Database load at that time ([BssSlowRequests](#bssslowrequests),
   [BssWorkerStalled](#bssworkerstalled)): the billing run competes for the same database.

**Safe actions:** none on the system. Open an issue with the route, one request ID and the
query parameters; a missing index or a heavy query is a code fix.

**Escalate:** when it blocks a client's daily work, or the database is the cause.

## BssMcpErrors

**Means:** MCP tool calls ended in server errors or timeouts during the last 15 minutes,
for 15 minutes.

**Check:**
1. The MCP log: the failing tool, its outcome and the request ID it passed to the app.
2. The app log for that request ID: most MCP errors are the app's 5xx
   ([BssHigh5xxRate](#bsshigh5xxrate)) or the app down ([BssAppDown](#bssappdown)).
3. MCP `healthz`: is the MCP's own store reachable?

**Safe actions:** none on the system. Open an issue with the tool and the request ID if
the app answered correctly and only MCP failed.

**Escalate:** MCP down or its store unreachable: restarting it is the human's.

## BssAppTelemetryMissing

**Means:** the monitoring stack has had no scrape result at all for the app for 15
minutes: not even `up`. Every app rule is blind while this fires. The fault is in the
scraper (the Grafana Metrics Endpoint integration), not necessarily in the app.

**Check:**
1. `GET /healthz` through Caddy: an answer means the app is fine and only the scraper
   stopped.
2. The Grafana Metrics Endpoint integration's status (the human's stack).
3. The token and route: `BSS_METRICS_TOKEN` unchanged, Caddy's `/metrics` route in place
   ([Scraping](../ops/monitoring/README.md#scraping)).

**Safe actions:** none in bss.

**Escalate:** always: the scraper, its credentials and Caddy are the human's.

## BssMcpTelemetryMissing

**Means:** as [BssAppTelemetryMissing](#bssapptelemetrymissing), for the MCP connector's
`/mcp-metrics` scrape: every MCP rule is blind.

**Check:**
1. MCP's `/healthz` through Caddy.
2. The Grafana Metrics Endpoint integration for the MCP job.
3. Caddy's `/mcp-metrics` route and the token.

**Safe actions:** none in bss.

**Escalate:** always: the scraper, its credentials and Caddy are the human's.
