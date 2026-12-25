# Monitoring kit

Scrape configuration, alert rules and a Grafana dashboard for the bss app and the MCP
connector. Both serve `GET /metrics` in the Prometheus text format; the series are listed
by the registries in `app/metrics.py` and `bss_mcp/metrics.py`, and a test
(`tests/ops/test_monitoring_kit.py`) fails when the rules or the dashboard name a series that
no registry exports.

| File | What |
|---|---|
| `prometheus-scrape.example.yml` | two jobs, `bss-app` and `bss-mcp`, 60 s interval, bearer token from a file |
| `alerts.yml` | Prometheus rule file: app down, database down, 5xx rate, slow requests, stale or failed billing run, accounts left unbilled, worker down, stalled or near its memory limit, stuck or failed queues, MCP errors, missing scrape telemetry |
| `grafana-cloud-rules.yaml` | the live Grafana Cloud rules: the same set with Grafana's no-data and error handling; `make grafana-rules-check` / `grafana-rules-apply` |
| `grafana-dashboard.json` | importable dashboard; the data source is an import input |

Every rule carries a `description` (what to look at first) and a `runbook_url` to its
section of [docs/runbooks.md](../../docs/runbooks.md): what the alert means, the first three
checks, the safe actions and when to hand over to the human. A new rule needs its section:
the monitoring kit test fails without it (#723).

## The token

`/metrics` is off (404) until `BSS_METRICS_TOKEN` is set, on the app and on mcp with the same
value. Generate one with `openssl rand -hex 32`, put it in `.env.prod` and deploy. The
scraper sends it as `Authorization: Bearer <token>`; anything else is a 401. Put the same value
in the scraper's token file (`credentials_file` in the example).

## Scraping

The app listens on `127.0.0.1:18081` on the VPS only. Either scrape from the host itself
(`127.0.0.1:18081/metrics`), or route the paths through the shared Caddy (vps-infra config,
the human's step). In the bss site block, both excluded from basic auth (the bearer token
protects them):

```caddy
handle /metrics {
    reverse_proxy bss:8080
}
handle /mcp-metrics {
    rewrite * /metrics
    reverse_proxy bss-mcp:8080
}
```

Then merge `prometheus-scrape.example.yml` into the scraper's configuration and point the
targets at that host.

## Rules and dashboard

- Self-hosted Prometheus: add `alerts.yml` to `rule_files`. Prometheus resolves an alert whose
  series disappear, so a restart ends and restarts firing alerts; that format cannot say
  otherwise.
- Grafana Cloud: the rules are `grafana-cloud-rules.yaml`, below. Do not import `alerts.yml`
  there: Grafana's import keeps the Prometheus behaviour (no data = Normal).
- Dashboard: Grafana -> Dashboards -> Import -> upload `grafana-dashboard.json`, then pick the
  Prometheus data source.

The worker has no endpoint. The app's scrape reads its database session instead:
`bss_worker_connected` is 1 while a session holds the billing ownership lock (`BssWorkerDown`
after 10 minutes at 0), and `bss_worker_active_statement_seconds` is the age of the oldest
statement running on a `bss-worker` connection, 0 when idle (`BssWorkerStalled` above 30
minutes for 5 minutes). Both are cached 30 s with the other database series.

Each worker process writes its own memory reading to the database every `LOG_POLL_SECONDS`
(15 s) over its log level poller's connection (#683): `bss_worker_memory_rss_bytes` is its
resident set and `bss_worker_memory_limit_bytes` its container's memory limit (cgroup
`memory.max`; no series without a limit), labelled `role` (`coordinator`: the worker and its
standby; `pool`: a billing worker) and `host` (the container ID under Compose, the pod
name on Kubernetes). Only readings of sessions that still exist and are under 5 minutes old
are exported. `BssWorkerMemoryHigh` (warning) fires when a worker has used over 80 % of its
limit for 5 minutes: at production's `mem_limit: 256m` that is 205 MiB, ahead of the kill.

The queue series also cover `usage_bar` (barring at zero balance and its lifting: pending,
and refused bars that are still the line's state on a line that has not ended) and
`port_request` (port-ins submitted or with the carrier), so `BssQueueStuck` and
`BssQueueFailed` see them. `bss_usage_last_record_age_seconds` is the time since the latest
usage record arrived from the network feed (no series before the first record);
`BssUsageFeedStalled` fires above 3 hours for 5 minutes while some product is active, since
the worker only logs an unreachable feed and prepaid usage then stops being rated (#721).

Two 503s are counted apart and alert on their own, since a steady trickle stays under
`BssHigh5xxRate`'s 5%: `BssOverloadRejections` (any `bss_http_rejected_overload_total`
increase over 10 minutes, for 10 minutes: requests refused at `BSS_MAX_IN_FLIGHT`) and
`BssStatementTimeouts` (any `bss_http_statement_timeout_total` increase over 15 minutes, per
route, for 5 minutes; the route is in the summary). Both are warnings. A route's first timeout
after an app restart creates its series and is not counted by `increase`; the second fires.

## Grafana Cloud rules: missing data is not a recovery

The VPS reboots at 03:00 and the app's series are missing for about three minutes. The rules
were first imported from a Prometheus file, which gave them `noDataState: OK`, `execErrState: OK`
and filters such as `bss_queue_oldest_pending_age_seconds > 3600` in PromQL. Every night
`BssQueueStuck` went Alerting -> Normal (NoData) -> Pending -> Alerting: a false resolved
notification, a new firing one and a new repeat cycle (issue #444).

`grafana-cloud-rules.yaml` fixes the state handling, not the thresholds:

| Situation | Behaviour |
|---|---|
| series missing (reboot, failed scrape) | No data, **Keep Last State**: a firing alert stays firing, nothing is sent, a pending one keeps its timer |
| data back, still over the threshold | stays Alerting (same alert, same start, no new notification) |
| data back, under the threshold | Normal, with a resolved notification: recovery needs a real sample |
| query or data source error | **Error**: a `DatasourceError` alert, never a silent Normal |
| scrapes fail (`up` is 0) for 5 min | `BssAppDown` (the 3-minute reboot stays below it) |
| no scrape at all for 15 min | `BssAppTelemetryMissing` / `BssMcpTelemetryMissing` (absence rules: no data = OK, their healthy result) |

Each query returns the raw value and Grafana's threshold expression compares it, so an empty
result only ever means missing series. A test (`tests/ops/test_monitoring_kit.py`) refuses a filter
in PromQL, a rule without Keep Last State (absence rules: OK) and a rule set that differs from
`alerts.yml`.

### Apply (the human's step)

1. Create a service account in Grafana Cloud (Administration -> Users and access -> Service
   accounts) with the **Editor** role, or a custom role with alert rule read and write, and a
   token for it. Put the token in a file outside the repository, e.g.
   `~/.config/bss/grafana-token` (`chmod 600`).
2. `make grafana-rules-check GRAFANA_URL=https://<stack>.grafana.net GRAFANA_TOKEN_FILE=~/.config/bss/grafana-token`
   prints every difference and changes nothing.
3. `make grafana-rules-apply GRAFANA_URL=... GRAFANA_TOKEN_FILE=... CONFIRM=1` writes the group
   (the rules stay editable in the UI), reads it back and fails if anything still differs.

Expect one change in the alert history: Grafana can reset the state of a rule whose queries change,
so a firing alert (today `BssQueueStuck` for `prepaid_command`) is resolved once and fires again
after its pending period. The first 03:00 reboot afterwards is the real test: the rule's
History tab should show no Normal (NoData) transition.

The script stops if the live group has a rule the file does not name (writing would delete
it): add the rule to the file first. Rollback: `git revert` the change and apply again, or
edit a rule in the UI (Configure no data and error handling).

### `BssQueueStuck` on `prepaid_command`

The age of the oldest pending row the worker owes an attempt, from `created_at`. A renewal the
customer cannot pay stays pending by design until a top-up or the line's deactivation (up to
grace + suspension days, [prepaid.md](../../docs/decisions/prepaid.md)). Since #445 such a
command, pending with a funding shortfall observed at or after its last attempt, is left out
of `bss_queue_pending` and `bss_queue_oldest_pending_age_seconds` and counted in
`bss_prepaid_commands_awaiting_funds` instead (a wait for money, no alert). So the alert now
means a command never attempted, or retried after a technical failure and not attempted again.
Find it with `SELECT id, kind, due_date, created_at, attempted_at FROM prepaid_command c WHERE
state = 'pending' AND NOT EXISTS (SELECT FROM prepaid_funding_shortfall s WHERE s.command_id =
c.id AND s.observed_at >= coalesce(c.attempted_at, c.created_at)) ORDER BY created_at`.
