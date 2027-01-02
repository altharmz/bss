# Load-test results (#281)

How the runs are made: [loadtest.md](loadtest.md#the-k6-scenarios-281). Each scenario's
full report is `loadtest/out/<scenario>-<time>/report.md` on the workstation (not
committed); this page keeps the numbers. Run dates: 13 and 14 November 2026; the
midnight retry on 19 November; the request bound (#341) on 20 November; the midnight full
review (#404) on 24 November; the usage ingestion (#789) on 22 December; Compose against Kubernetes (#791) on 22 and
23 December, and at 100k (#862) from 26 December.

## Summary

| Scenario | Verdict | What it showed |
|---|---|---|
| `smoke` | pass | every request type once, 63 requests, no errors |
| `steady` (1x, 30 min) | pass | 100,502 requests, no errors, worst p99 115 ms, feed lag at most 81 s |
| `stress` (1x, 2x, 3x, 5x) | ceiling found | 1x and 2x meet every target; the first break is `read` at 3x; 5x collapses |
| `soak` (1x, 3 h) | targets held; 2 flags | 603,439 requests, no errors, worst p99 147 ms; flagged: the worker's memory grew 73 % (26 MiB an hour), and k6 dropped 6 of 474,951 arrivals |
| `billing-night` | pass | the daily run of 100,000 accounts in 22.4 min with 20 % of the mix; API p99 under 110 ms during it |
| midnight retry (#340, 19 November) | pass | the retry of unfunded renewals in 72 s instead of 81 min; the midnight wake-up as a whole is still 26 to 30 min (the daily full review) |
| midnight full review (#404, 24 November) | pass | the first wake-up of a business date in 6.7 to 8.7 min instead of 26 to 29; 1.50M statements down to 0.20M; the same outcome |
| worker memory (#683, 20 December) | levels off | the worker alone for 9 h with the feed at the peak, four allocator variants side by side: RSS flat at 241 to 252 MiB after the first hour in every variant, peaks 276 to 288 MiB; `malloc_trim(0)` after each wake-up kept it flattest (0.4 MiB an hour over the last 3 h, against 3.6 without) at no cost to the wake-ups; production's 256m is too small |
| feed insert (#684, 21 December) | cause found | the feed's batch `INSERT INTO usage_record` spends its time on random index-page reads, about two a record (784 ms and 1,081 reads per 500 on the idle stack): three quarters in the three line-keyed indexes, the rest in the primary key's random `uuid4` ids; time-ordered ids cut 28 % of the reads (#818); the rest grows with the month's partition (#789) |
| usage ingestion (#789, 22 December) | no broker needed at 100k | the worker alone on controlled runs: 70/s and 700/s for an hour stored as offered with the lag at most 3.1 min (one wake-up); at 2,100/s one worker stored 988/s (1,017 falling to 837 as the month's partition grew to 3.4M rows); an hour's backlog at the peak (252,000 records) drained in 110 s; every record stored once and `make reconcile` as at the start after each run |
| Compose against Kubernetes (#791, 23 December) | both pass | `steady` at 1x on `10k`, three runs each on the same four CPUs: every target met on both (slowest p99 143 ms on Compose, 171 ms on the lab); the lab adds 2 to 8 ms at p50 and needs 0.75 CPU and 6.7 GiB more for the same load, the platform's own cost ([below](#compose-against-kubernetes-791)) |
| Compose against Kubernetes at 100k (#862, from 26 December) | steady passes on both; stress finds each ceiling | one run each: at 1x both pass; at 2x Compose answers 109/s with 0.05 % errors and the lab 86/s with 15 %; the daily run of 100,000 accounts on the lab takes 30, 16 and 10 min with 1, 2 and 4 workers ([below](#compose-against-kubernetes-at-100k-862)) |
| tracing (#938, 1 January) | 10 %: CPU limit just met, p95 limit missed by 0.7 points | five runs each: 10 % sampling costs 4.9 % more API CPU and 5.7 % on `read` p95 (limits 5 %), full sampling 26 % and 49 %; `stress` with traces: from two pods on the lab's four CPUs are the limit, not the connection pool ([below](#tracing-its-overhead-and-what-limits-the-api-938)) |
| fewer statements per request (#952, 2 January) | better on every figure | three runs each at 1x: api CPU 9 % and database CPU 10 % lower, `read` p95 51.5 to 43.8 ms, `usage-post` p95 66 to 53 ms ([below](#fewer-statements-per-request-952)) |
| `prod-shaped` | fails, as expected | at today's production limits the app serves about 16 requests/s of the 47 offered and is killed for memory after 103 s |
| `prod-shaped` with the request bound (#341, 20 November) | thresholds fail; the app stays up | refuses the excess with 503 at once: memory flat at 228 MiB of 384, about 26 requests/s answered, read p95 499 ms; without the bound the same dump OOM-kills it after 85 s |

The targets hold at the 1x peak with a factor of two to spare, on the load-test budget
(4 logical CPUs of a laptop). Three things had to change first; the first steady run
failed on each of them ([what the first runs found](#what-the-first-runs-found)).

**Where the numbers come from.** A laptop CPU (AMD Ryzen 5 PRO 4650U, 6 cores / 12
threads) in WSL2 with 15 GB RAM. The system under test (lt-db, lt-app, lt-worker,
lt-mcp) shares a cpuset of 4 logical CPUs, emulating a 4-core host; k6 runs on 2 other
logical CPUs. These are not server numbers: a laptop core in WSL2 with SMT siblings is
slower and noisier than a dedicated server vCPU, and other containers ran on the same
machine. The dataset is `seed100k` (100,000 subscribers, 114,978 lines, 6.8M usage
records), aged nine days by the time of the runs.

**Targets:** per group p95 < 1 s and p99 < 1.5 s; < 0.1 % errors; the 100k daily run
< 90 min; the usage feed lag < 5 min at peak.

## Context

| | |
|---|---|
| SUT cpuset / k6 cpuset | `4-7` / `8-9`, recorded per run from `docker inspect`. `lscpu -e`: CPUs 4-5 are core 2, 6-7 core 3, 8-9 core 4, so the two sets share no core |
| Container limits | app 3.0 CPU / 1536m (4 processes, pool 15), worker 3.0 CPU / 1024m, mcp 0.5 / 256m, postgres 3g, `max_connections=80` |
| `shared_buffers` | 1GB. The programme's 2GB did not fit the 3g limit ([below](#what-the-first-runs-found)) |
| Usage feed | pinned to the peak hour: 70 records/s (4,200 a minute) in steady, stress, soak and prod-shaped; 8 records/s in billing-night |
| MCP | 2 calls/s over 3 read-only tokens (15 in stress): bss-mcp allows a principal 60 calls a minute |
| Dataset state | `seed100k` restored, then the worker's catch-up of the missed days' prepaid work, saved as a second dump; every measured run starts from that dump |
| Other containers | 21 other containers running, 12 % of one CPU in total when steady started; another agent's task stacks (their own databases and test runs) were active on the machine during some runs |
| Code | the task branch with `master` up to #339 merged, except smoke and the two first steady runs (`master` up to #337) |

## What the first runs found

The first 30-minute steady run at 1x (`steady-20261113T205316`, 13 November) failed:

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | In target |
|---|---|---|---|---|---|---|---|
| read | 44,838 | 24.58 | 21.2 | 213.2 | 5647.5 | 0.169% | no |
| list | 8,970 | 4.92 | 55.8 | 518.5 | 5512.7 | 0.279% | no |
| write | 16,040 | 8.79 | 48.3 | 335.0 | 3518.7 | 0.175% | no |
| auth | 40 | 0.02 | 99.9 | 310.6 | 349.3 | 0.000% | yes |
| ui | 17,085 | 9.36 | 41.3 | 182.1 | 1784.5 | 0.111% | no |
| mcp | 3,591 | 1.97 | 27.4 | 189.1 | 2989.7 | 0.000% | no |
| usage-post | 8,969 | 4.92 | 35.1 | 276.0 | 4806.1 | 0.201% | no |

p95 was inside the target in every group; p99 and the errors were not. The feed lag
reached 1,150 s. Three causes, each fixed
and measured again:

1. **The database was killed for memory, twice in 30 minutes.** `shared_buffers=2GB` in
   a 3g container: 2.0 GB of shared memory and 0.9 GB of backends (60 app connections,
   about 15 MB each, plus page tables) left nothing for the page cache. The kernel
   killed a backend at 18:11 and 18:32 UTC (`Memory cgroup out of memory`), PostgreSQL
   went through crash recovery each time, and for about 40 s every request waited or
   failed: 172 responses 5xx, 744 pool-timeout log
   lines, all in those two minutes. With `shared_buffers=1GB` the container peaks at
   2.8 GB including the page cache and nothing is killed.
2. **The feed took one batch of 500 per wake-up**, at most 8.3 records/s against 70/s.
   Taking batches until the feed is empty was not enough: about seven statements per
   record gave 80-125 records/s, the whole wake-up. A batch is now stored with one
   statement per step: about 770 records/s
   ([usage.md](decisions/usage.md#feed)).
3. **A wake-up took 4 to 6 minutes.** Besides the feed, the worker looked up about
   47,500 already-told notification events one by one, every wake-up. They are now
   dropped with one statement per detector
   ([notifications.md](decisions/notifications.md)). A wake-up under the 1x load takes
   about 24 s, so the feed is fetched every 85 s.

The earlier diagnostic of 12 November also had MCP failing 45 % of its calls: one
service token at 2 calls/s is twice the limit per principal. The runner now spreads
the calls over three tokens; the limit stays as in production.

## Scenarios

CPU percentages use Docker's convention (100 % = one logical CPU). RAM is Docker's
figure for the container (it includes the page cache for postgres). RPS counts HTTP
requests: a new subscriber is five write requests.

### smoke

`smoke-20261113T175028`: **pass**, 63 requests, no errors, k6 exit 0. Every request type
once, against the freshly restored dataset. The worker was still busy with its second
wake-up after the restore (48 % of a CPU), so these are not quiet-system latencies.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | In target |
|---|---|---|---|---|---|---|---|
| read | 5 | 0.27 | 57.9 | 87.5 | 88.9 | 0.000% | yes |
| list | 5 | 0.27 | 68.2 | 137.7 | 147.5 | 0.000% | yes |
| write | 9 | 0.49 | 160.0 | 614.7 | 715.1 | 0.000% | yes |
| auth | 21 | 1.15 | 86.5 | 141.0 | 179.5 | 0.000% | yes |
| ui | 14 | 0.77 | 95.3 | 207.1 | 220.7 | 0.000% | yes |
| mcp | 5 | 0.27 | 27.1 | 183.5 | 207.9 | 0.000% | yes |
| usage-post | 1 | 0.05 | 92.2 | 92.2 | 92.2 | 0.000% | yes |

| Container | CPU avg / max % | RAM avg / max MiB | RAM, last tenth vs first |
|---|---|---|---|
| postgres | 42.4 / 48.5 | 2518.7 / 2534.4 | +1.0% |
| app | 1.4 / 1.9 | 318.5 / 339.1 | +10.1% |
| worker | 48.7 / 50.2 | 104.5 / 104.7 | -0.3% |
| mcp | 0.2 / 0.2 | 111.0 / 111.1 | +0.1% |

<details><summary>Top 20 statements by total time</summary>

| Calls | Total ms | Mean ms | Statement |
|---|---|---|---|
| 9,609 | 1,163 | 0.12 | `SELECT * FROM product WHERE billing_account_id = $1 AND parent_product_id IS NULL AND status NOT IN ` |
| 11,751 | 1,094 | 0.09 | `SELECT * FROM funded_interval WHERE product_id = $1 ORDER BY lower(period) DESC, authorized_at DESC ` |
| 9,613 | 1,082 | 0.11 | `SELECT id, currency, bill_cycle_day, details, rating_type FROM billing_account WHERE id = $1 FOR UPD` |
| 701 | 928 | 1.32 | `INSERT INTO product_order_item ("product_order_id", "item_id", "position", "action", "state", "produ` |
| 10,350 | 866 | 0.08 | `SELECT * FROM billing_account WHERE id = $1` |
| 707 | 767 | 1.08 | `UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *` |
| 11,746 | 694 | 0.06 | `SELECT * FROM product_status_change WHERE product_id = $1 AND applied_at IS NULL` |
| 701 | 586 | 0.84 | `INSERT INTO prepaid_command (id, billing_account_id, kind, due_date, request, created_at) VALUES ($1` |
| 11,045 | 506 | 0.05 | `SELECT * FROM product_order_item WHERE product_id = $1 AND action = 'delete' AND state NOT IN ('comp` |
| 701 | 442 | 0.63 | `INSERT INTO product_status_change (product_id, change_date, status, changed_by_item_id, applied_at, ` |
| 704 | 363 | 0.52 | `INSERT INTO product_order (id, billing_account_id, state, order_date, requested_start_date) VALUES (` |
| 701 | 295 | 0.42 | `INSERT INTO prepaid_lifecycle_event (product_id, billing_account_id, action, business_date, outcome,` |
| 701 | 279 | 0.40 | `UPDATE prepaid_lifecycle_event SET product_order_id = $1, outcome = $2, reason = $3 WHERE id = $4` |
| 707 | 276 | 0.39 | `UPDATE product_order SET state = $1, completion_date = coalesce($2, completion_date) WHERE id = $3 R` |
| 9,612 | 177 | 0.02 | `SELECT * FROM prepaid_lifecycle_setting` |
| 1,405 | 126 | 0.09 | `SELECT * FROM product_status_change WHERE product_id = $1 ORDER BY change_date` |
| 2 | 122 | 61.27 | `SELECT status::text, count(*) FROM product GROUP BY 1` |
| 2 | 111 | 55.71 | `SELECT count(*) FILTER (WHERE state IN ($1, $2)), min(created_at) FILTER (WHERE state IN ($3, $4)), ` |
| 2 | 110 | 55.08 | `SELECT count(*) FILTER (WHERE state = $1), min(created_at) FILTER (WHERE state = $2), count(*) FILTE` |
| 705 | 102 | 0.14 | `SELECT coalesce(bool_or(valid_for @> $1::date), false) AS busy, coalesce(bool_or(effective_from > $1` |

</details>

### steady

`steady-20261114T064848`: **pass**, the 1x mix
for 30 min, 100,502 requests,
0.000% errors, k6 exit 0,
no dropped iterations, 0 pool timeouts.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | In target |
|---|---|---|---|---|---|---|---|
| read | 45,001 | 24.68 | 13.1 | 29.5 | 48.8 | 0.000% | yes |
| list | 9,001 | 4.94 | 26.5 | 54.3 | 84.6 | 0.000% | yes |
| write | 16,225 | 8.9 | 30.3 | 69.3 | 105.0 | 0.000% | yes |
| auth | 40 | 0.02 | 65.6 | 94.3 | 114.6 | 0.000% | yes |
| ui | 17,630 | 9.67 | 23.4 | 50.3 | 73.6 | 0.000% | yes |
| mcp | 3,601 | 1.97 | 18.0 | 38.9 | 55.3 | 0.000% | yes |
| usage-post | 9,001 | 4.94 | 23.4 | 49.1 | 87.0 | 0.000% | yes |

| Container | CPU avg / max % | RAM avg / max MiB | RAM, last tenth vs first |
|---|---|---|---|
| postgres | 49.0 / 210.1 | 2567.6 / 2740.2 | +2.0% |
| app | 56.5 / 90.7 | 482.9 / 487.8 | +7.7% |
| worker | 10.9 / 62.0 | 112.4 / 129.9 | +28.6% |
| mcp | 1.6 / 5.9 | 106.5 / 107.1 | -0.0% |

The usage feed made 137,646 records in the window
(70/s). The oldest unacknowledged record was at most
81 s old (target 300 s), with at most
5,678 waiting.

The first passing run (`steady-20261113T215121`, before `master`'s batched bill and payment
lists were merged) had the same shape: 100,003 requests, no errors, worst p99 185 ms
(`list`), feed lag at most 126 s.

<details><summary>Top 20 statements by total time</summary>

| Calls | Total ms | Mean ms | Statement |
|---|---|---|---|
| 270 | 102,788 | 380.70 | `INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, e` |
| 22 | 34,917 | 1587.14 | `SELECT c.* FROM prepaid_command c LEFT JOIN funded_interval f ON f.id::text = c.request->>$4 LEFT JO` |
| 407,000 | 32,104 | 0.08 | `SELECT n.value FROM number_assignment a JOIN subscriber_number n ON n.id = a.subscriber_number_id WH` |
| 12,772 | 17,443 | 1.37 | `SELECT balance_ledger_check(NEW.billing_account_id)` |
| 9,001 | 15,409 | 1.71 | `INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, e` |
| 22 | 14,011 | 636.85 | `SELECT DISTINCT ON (c.id) c.id, c.billing_account_id, f.product_id, p.name, s.required - s.available` |
| 96,860 | 10,607 | 0.11 | `SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1` |
| 17,010 | 7,748 | 0.46 | `SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND st` |
| 11,473 | 6,874 | 0.60 | `SELECT * FROM "product_order_item" WHERE id = ANY($1)` |
| 1,048 | 6,604 | 6.30 | `EXISTS ( SELECT FROM funding_conversion_bill t JOIN funding_hold_conversion c ON c.hold_id = t.hold_` |
| 3,650 | 6,279 | 1.72 | `INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, ` |
| 9,001 | 5,974 | 0.66 | `INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, loca` |
| 66 | 5,791 | 87.74 | `SELECT DISTINCT dedupe_key FROM notification_message WHERE dedupe_key = ANY($1)` |
| 9,726 | 5,462 | 0.56 | `SELECT * FROM customer_bill WHERE id = $1` |
| 270 | 4,696 | 17.39 | `SELECT i.product_id, i.day, product_offering_on(i.product_id, i.day) AS id FROM unnest($1::uuid[], $` |
| 9,369 | 4,689 | 0.50 | `SELECT b.id, b.bill_date, b.amount_due, b.state, coalesce((SELECT sum(amount) FROM bill_allocation W` |
| 5,862 | 4,416 | 0.75 | `INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, paym` |
| 6,278 | 4,368 | 0.70 | `UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *` |
| 11,370 | 4,087 | 0.36 | `SELECT ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = $1 AND status = $` |
| 22 | 3,973 | 180.58 | `SELECT g.id, g.product_id, g.billing_account_id, g.due FROM ( SELECT DISTINCT ON (product_id) id, pr` |

</details>

### stress

`stress-20261114T044633`: 1x, 2x, 3x and 5x for 10 min each (30 s ramps),
340,738 requests. **The first break is `read` at 3x**
(p95 1,664 ms); 1x and 2x meet every target. p95 / p99 in ms, **x** marks a missed
target:

| Group | 1x p95 / p99 | 2x p95 / p99 | 3x p95 / p99 | 5x p95 / p99 | 5x errors |
|---|---|---|---|---|---|
| read | 33 / 57 | 71 / 171 | 1,664 / 2,328 **x** | 27,396 / 28,754 **x** | 19.5% |
| list | 64 / 96 | 97 / 223 | 1,616 / 2,240 **x** | 27,485 / 28,920 **x** | 19.2% |
| write | 77 / 116 | 140 / 297 | 1,914 / 2,601 **x** | 28,185 / 29,506 **x** | 0.1% |
| auth | 125 / 150 | 171 / 176 | 2,499 / 2,687 **x** | 22,565 / 23,037 **x** | 0.0% |
| ui | 52 / 74 | 103 / 211 | 1,192 / 1,964 **x** | 19,395 / 25,612 **x** | 73.9% |
| mcp | 39 / 66 | 67 / 148 | 305 / 654 | 9,384 / 10,016 **x** | 15.3% |
| usage-post | 51 / 77 | 84 / 217 | 1,638 / 2,245 **x** | 27,495 / 28,874 **x** | 19.5% |

- At 2x (60 reads/s, 10 writes/s, 40 operators; the feed is not scaled and stays at
  70 records/s) the worst p99 is 297 ms (`write`).
- At 3x the app is the limit: its four processes use the whole 3.0 CPU allowance
  (285 % at the peak) while postgres averages one CPU. Requests queue in the app;
  nothing fails yet.
- At 5x requests wait about 28 s, 19 % of reads fail and most operators cannot sign in.
  The app's memory reaches 1,421 MiB of its 1,536 MiB: requests in flight are not
  bounded, so memory grows with the queue.
- The feed fell behind during the overload (lag up to
  990 s): the worker shares the four CPUs.

| Container | CPU avg / max % | RAM avg / max MiB | RAM, last tenth vs first |
|---|---|---|---|
| postgres | 97.8 / 265.7 | 2649.0 / 2814.0 | +0.3% |
| app | 175.4 / 284.9 | 821.7 / 1421.3 | +215.8% |
| worker | 8.6 / 52.9 | 119.2 / 131.5 | +22.6% |
| mcp | 4.1 / 12.5 | 107.4 / 109.6 | +1.5% |

<details><summary>Top 20 statements by total time</summary>

| Calls | Total ms | Mean ms | Statement |
|---|---|---|---|
| 30,955 | 948,504 | 30.64 | `INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, e` |
| 37,534 | 786,554 | 20.96 | `SELECT balance_ledger_check(NEW.billing_account_id)` |
| 320 | 425,183 | 1328.70 | `INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, e` |
| 51,734 | 343,558 | 6.64 | `SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND st` |
| 3,058 | 316,761 | 103.58 | `EXISTS ( SELECT FROM funding_conversion_bill t JOIN funding_hold_conversion c ON c.hold_id = t.hold_` |
| 104,125 | 226,666 | 2.18 | `SELECT * FROM "billing_account" WHERE id = ANY($1)` |
| 301,231 | 193,944 | 0.64 | `SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1` |
| 10,573 | 190,776 | 18.04 | `INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, ` |
| 18,324 | 179,609 | 9.80 | `UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *` |
| 8,467 | 171,493 | 20.25 | `SELECT * FROM "billing_account" ORDER BY created_at, id OFFSET $1 LIMIT $2` |
| 38,856 | 163,438 | 4.21 | `WITH rates AS MATERIALIZED ( SELECT customer_bill_id, amount, applied_tax FROM applied_customer_bill` |
| 38,746 | 160,920 | 4.15 | `SELECT * FROM "product_order_item" WHERE id = ANY($1)` |
| 21,685 | 155,894 | 7.19 | `SELECT product_offering_on($1, $2) AS id` |
| 26,523 | 152,578 | 5.75 | `INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, loca` |
| 6,212 | 144,932 | 23.33 | `SELECT * FROM "customer_bill" ORDER BY created_at DESC, id DESC OFFSET $1 LIMIT $2` |
| 49,147 | 142,902 | 2.91 | `SELECT * FROM "billing_account" WHERE "customer_id" = ANY($1) ORDER BY created_at, id` |
| 6,195 | 138,867 | 22.42 | `SELECT * FROM "product" ORDER BY created_at, id OFFSET $1 LIMIT $2` |
| 17,238 | 131,292 | 7.62 | `INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, paym` |
| 38,746 | 123,333 | 3.18 | `SELECT DISTINCT ON (product_id) * FROM funded_interval WHERE product_id = ANY($1) ORDER BY product_i` |
| 17 | 122,921 | 7230.64 | `SELECT c.* FROM prepaid_command c LEFT JOIN funded_interval f ON f.id::text = c.request->>$4 LEFT JO` |

</details>

### soak

`soak-20261114T080929`: the 1x mix for 3 h, 603,439
requests, 0.000% errors,
0 pool timeouts. **Every latency and error target held
for the three hours; the run is flagged on two other checks.**

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | In target |
|---|---|---|---|---|---|---|---|
| read | 270,001 | 24.94 | 14.0 | 38.5 | 92.0 | 0.000% | yes |
| list | 54,001 | 4.99 | 31.4 | 70.9 | 137.3 | 0.000% | yes |
| write | 97,275 | 8.99 | 32.8 | 83.5 | 147.0 | 0.000% | yes |
| auth | 40 | 0.0 | 68.8 | 98.1 | 116.2 | 0.000% | yes |
| ui | 106,517 | 9.84 | 24.9 | 61.2 | 123.9 | 0.000% | yes |
| mcp | 21,601 | 2.0 | 20.3 | 53.0 | 113.1 | 0.000% | yes |
| usage-post | 54,001 | 4.99 | 30.0 | 70.0 | 138.7 | 0.000% | yes |

| Container | CPU avg / max % | RAM avg / max MiB | RAM, last tenth vs first |
|---|---|---|---|
| postgres | 57.3 / 281.9 | 2642.2 / 2821.1 | -1.8% |
| app | 64.0 / 239.1 | 493.6 / 497.3 | +4.5% |
| worker | 11.6 / 70.7 | 157.9 / 198.4 | +72.6% |
| mcp | 1.5 / 9.4 | 106.3 / 111.0 | +0.1% |

- **Flag: the worker's memory grew 73 %**, from 113 MiB (first tenth) to 194 MiB (last
  tenth), in a straight line: 26 MiB an hour over the last two hours, 198 MiB at the
  end against a 1,024 MiB limit. The app (493 to 497 MiB), mcp (106 MiB) and postgres
  did not grow. A 15-minute
  run of the worker alone under Python's allocation tracer (the feed on, no API
  traffic) showed its live objects flat at 51 MiB, while every wake-up allocates and
  frees about 65 MiB for the rows of the notification detectors (peak 118 MiB). The
  only growing site was the notification stub, which keeps what it sent: about 2 MiB an
  hour. So this looks like allocator fragmentation from the per-wake-up churn, not a
  leak; it is not proven, and at this rate the limit is 30 hours away. Followed up in
  #340 (the detectors' work per wake-up) and #683: the worker alone levels off
  ([worker memory](#worker-memory-683)).
- **Flag: k6 dropped 6 of 474,951 arrivals** (no free virtual user at that instant), so
  its `dropped_iterations` threshold failed and k6 exited 99. The longest requests of
  the run took 5 to 6 s; p99 stayed under 150 ms. What stalled the system for those
  seconds is not known: the database's CPU reached 282 % a few times, and another
  agent's test runs were active on the machine.
- The usage feed made 770,446 records; the lag was at
  most 102 s.

<details><summary>Top 20 statements by total time</summary>

| Calls | Total ms | Mean ms | Statement |
|---|---|---|---|
| 1,578 | 627,652 | 397.75 | `INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, e` |
| 123 | 222,460 | 1808.62 | `SELECT c.* FROM prepaid_command c LEFT JOIN funded_interval f ON f.id::text = c.request->>$4 LEFT JO` |
| 2,275,507 | 191,848 | 0.08 | `SELECT n.value FROM number_assignment a JOIN subscriber_number n ON n.id = a.subscriber_number_id WH` |
| 76,194 | 128,831 | 1.69 | `SELECT balance_ledger_check(NEW.billing_account_id)` |
| 54,001 | 108,178 | 2.00 | `INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, e` |
| 123 | 86,700 | 704.88 | `SELECT DISTINCT ON (c.id) c.id, c.billing_account_id, f.product_id, p.name, s.required - s.available` |
| 581,797 | 72,674 | 0.12 | `SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1` |
| 101,540 | 55,006 | 0.54 | `SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND st` |
| 10,768 | 43,828 | 4.07 | `SELECT * FROM usage_record WHERE "product_id" = $1 ORDER BY event_at DESC, id OFFSET $2 LIMIT $3` |
| 53,995 | 43,481 | 0.81 | `INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, loca` |
| 21,613 | 43,320 | 2.00 | `INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, ` |
| 5,946 | 43,076 | 7.24 | `EXISTS ( SELECT FROM funding_conversion_bill t JOIN funding_hold_conversion c ON c.hold_id = t.hold_` |
| 69,198 | 40,728 | 0.59 | `SELECT * FROM "product_order_item" WHERE id = ANY($1)` |
| 57,940 | 36,681 | 0.63 | `SELECT * FROM customer_bill WHERE id = $1` |
| 376 | 36,387 | 96.77 | `SELECT DISTINCT dedupe_key FROM notification_message WHERE dedupe_key = ANY($1)` |
| 36,270 | 31,378 | 0.87 | `UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *` |
| 1,578 | 30,926 | 19.60 | `SELECT i.product_id, i.day, product_offering_on(i.product_id, i.day) AS id FROM unnest($1::uuid[], $` |
| 35,124 | 30,718 | 0.87 | `INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, paym` |
| 68,784 | 29,444 | 0.43 | `SELECT ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = $1 AND status = $` |
| 56,348 | 29,215 | 0.52 | `SELECT b.id, b.bill_date, b.amount_due, b.state, coalesce((SELECT sum(amount) FROM bill_allocation W` |

</details>

### billing-night

`billing-night-20261114T023648`: **pass**. 20 % of the mix for two hours, the feed at the night's
8 records/s, and one catch-up of the dataset's first unbilled date (5 November) asked
for through `POST /internal/v1/billingRun/catchUp` 30 s into the run. The dataset's
dates are frozen, so this is not the calendar's today; one date is one daily run.

| | |
|---|---|
| Run | 100,000 members, 100,000 ok, 0 failed |
| Duration | **1,341.6 s (22.4 min)**; target 90 min. Started 38 s after the request (the worker's next wake-up) |
| `pg_dump -Fc` of the database | started 105 min after the run's start (the 02:15 backup's slot): 80 s |
| Feed lag | up to 1,424 s while the worker billed (the feed waits for the run), 13 s at the end. Not judged here |

API latency during the run's 22 minutes:

| Group | Requests | p95 ms | p99 ms |
|---|---|---|---|
| read | 6,710 | 38.9 | 55.3 |
| list | 1,342 | 69.3 | 86.4 |
| write | 2,458 | 79.7 | 106.5 |
| ui | 2,714 | 50.4 | 65.3 |
| mcp | 537 | 37.7 | 50.9 |
| usage-post | 1,342 | 61.9 | 74.5 |

The whole two hours (80,202 requests, no errors):

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | In target |
|---|---|---|---|---|---|---|---|
| read | 36,001 | 4.99 | 14.4 | 37.4 | 54.6 | 0.000% | yes |
| list | 7,201 | 1.0 | 33.5 | 67.3 | 90.3 | 0.000% | yes |
| write | 12,589 | 1.74 | 33.9 | 76.3 | 103.1 | 0.000% | yes |
| auth | 24 | 0.0 | 72.6 | 117.4 | 134.5 | 0.000% | yes |
| ui | 14,301 | 1.98 | 22.8 | 45.8 | 64.2 | 0.000% | yes |
| mcp | 2,880 | 0.4 | 18.3 | 36.3 | 51.7 | 0.000% | yes |
| usage-post | 7,201 | 1.0 | 36.7 | 60.8 | 79.7 | 0.000% | yes |

| Container | CPU avg / max % | RAM avg / max MiB | RAM, last tenth vs first |
|---|---|---|---|
| postgres | 33.0 / 235.3 | 2571.1 / 2679.8 | -0.8% |
| app | 13.8 / 34.5 | 385.9 / 390.9 | +2.6% |
| worker | 14.4 / 65.9 | 116.0 / 124.7 | +21.7% |
| mcp | 0.3 / 5.1 | 105.9 / 107.1 | +0.1% |

<details><summary>Top 20 statements by total time</summary>

| Calls | Total ms | Mean ms | Statement |
|---|---|---|---|
| 77 | 118,825 | 1543.18 | `SELECT c.* FROM prepaid_command c LEFT JOIN funded_interval f ON f.id::text = c.request->>$4 LEFT JO` |
| 1,424,500 | 106,952 | 0.08 | `SELECT n.value FROM number_assignment a JOIN subscriber_number n ON n.id = a.subscriber_number_id WH` |
| 176 | 77,446 | 440.03 | `INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, e` |
| 100,000 | 60,012 | 0.60 | `WITH old AS ( SELECT status FROM billing_run_account WHERE run_id = $1 AND billing_account_id = $2 )` |
| 77 | 42,444 | 551.21 | `SELECT DISTINCT ON (c.id) c.id, c.billing_account_id, f.product_id, p.name, s.required - s.available` |
| 1 | 35,206 | 35205.78 | `COPY public.usage_record_y2026m11 (id, network_record_id, kind, quantity, roaming, throttled, msisdn` |
| 5,256 | 32,779 | 6.24 | `EXISTS ( SELECT FROM funding_conversion_bill t JOIN funding_hold_conversion c ON c.hold_id = t.hold_` |
| 7,201 | 26,904 | 3.74 | `INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, e` |
| 231 | 19,664 | 85.13 | `SELECT DISTINCT dedupe_key FROM notification_message WHERE dedupe_key = ANY($1)` |
| 14,788 | 16,010 | 1.08 | `SELECT balance_ledger_check(NEW.billing_account_id)` |
| 107,690 | 14,934 | 0.14 | `SELECT b.id, b.bill_date, b.amount_due, b.state, coalesce((SELECT sum(amount) FROM bill_allocation W` |
| 107,690 | 14,356 | 0.13 | `SELECT p.id, p.received_at, p.amount, coalesce((SELECT sum(amount) FROM bill_allocation WHERE paymen` |
| 100,000 | 13,972 | 0.14 | `SELECT p.id, p.product_offering_id, p.status, p.start_date, p.termination_date, p.terminated_by_item` |
| 77 | 12,738 | 165.42 | `SELECT g.id, g.product_id, g.billing_account_id, upper(g.period) AS due, p.name FROM (SELECT DISTINC` |
| 100,580 | 11,970 | 0.12 | `SELECT a.*, r.run_date FROM applied_customer_billing_rate a JOIN billing_run r ON r.id = a.billing_r` |
| 77 | 11,955 | 155.26 | `SELECT g.id, g.product_id, g.billing_account_id, g.due FROM ( SELECT DISTINCT ON (product_id) id, pr` |
| 121,228 | 11,069 | 0.09 | `SELECT id, currency, bill_cycle_day, details, rating_type FROM billing_account WHERE id = $1 FOR UPD` |
| 77 | 10,188 | 132.31 | `SELECT e.id, e.action, e.business_date, e.product_id, e.billing_account_id, p.name FROM prepaid_life` |
| 13,385 | 10,178 | 0.76 | `SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND st` |
| 263 | 9,999 | 38.02 | `SELECT status::text, count(*) FROM product GROUP BY 1` |

</details>

### midnight retry (#340)

The wake-up that crosses midnight, after #340: one worker wake-up run by hand on the
restored `seed100k-0078` (no k6 traffic) with the clock moved one and then two days
ahead, so each run is the first wake-up of a new business date. A first wake-up at the
real date (the catch-up after the restore, no budget) took 103 min and attempted all
39,576 renewals it produced; the two runs below follow it. Phases are seconds /
statements.

| Phase | Before (#281 runs) | Date +1 | Date +2 |
|---|---|---|---|
| `process_commands` | **81 min** at midnight (2 h 55 min after the restore) | **71.9 s** / 60,845 | **72.3 s** / 57,809 |
| of it, the date-only retry (`_record_date_only_shortfalls`) | one attempt per renewal, about 6 a second | 10.2 s / 4 | 10.7 s / 4 |
| `produce_renewals` | | 101.4 s / 15,644 | 93.6 s / 15,002 |
| `process_lifecycle` | | 545.6 s / 536,895 | 447.3 s / 476,875 |
| `observe_entitlements` | | 400.9 s / 304,800 | 360.8 s / 304,562 |
| `process_notifications` | | 673.5 s / 718,983 | 599.5 s / 716,207 |
| Whole wake-up | over 81 min | 1,793.7 s (29.9 min) / 1,637,182 | 1,574.0 s (26.2 min) / 1,570,470 |
| Worker peak RSS | 198 MiB at the end of the soak, growing 26 MiB an hour | 142.5 MiB | 146.0 MiB |

- **`process_commands` meets its target** (under 2 min): the renewals due again only by
  the date get the day's shortfall observation in four statements, and the per-account
  attempts stop at `COMMAND_BUDGET` (60 s), the rest taken by the next wake-ups.
- **A queued `worker_request` runs first**, before any of these phases; **the usage feed**
  runs at the start of `process_commands`, about 11 minutes into the wake-up (after
  renewals and the lifecycle pass), not after the hour-long retry.
- **The wake-up is still 26 to 30 minutes at midnight.** The rest is the once-a-date full
  review of every prepaid account (#292) by lifecycle, entitlements and notifications:
  about 1.5M statements, in the same order on both dates, so it is the daily cost and not
  catch-up. Only 200 notifications were sent in each run; the statements are the
  per-account review, not the detectors (which now leave told events out in SQL and no
  longer grow with them). Fixed by #404 ([below](#midnight-full-review-404)).
- The worker's memory peaked at 143 to 146 MiB in a wake-up of 1.6M statements. Memory
  over hours was not measured again here (no soak run).

### midnight full review (#404)

The first wake-up of a business date after #404, on `seed100k-settled-20261124` (the
`seed100k-settled-20261120` dump restored, then its catch-up wake-up at the real date,
56 min, saved as a new dump). One worker wake-up run by hand with the clock moved one day
ahead, no k6 traffic, the old code (`master` at c3c3f50) and the new one alternated on the
same restored dump. `COMMAND_BUDGET` was 0 in the A/B runs, so both attempt the same one
account's commands and their outcomes can be compared; the last run uses the default 60 s.
Phases are seconds / statements. The scripts and JSON results are in
`~/projects/bss-agents/worker2/state/issue404-plans/` on the workstation.

| Phase | Old, 25 Nov | Old again, 25 Nov | New, 25 Nov | New, 26 Nov (default budget) |
|---|---|---|---|---|
| `produce_renewals` | 130.4 / 15,208 | 104.5 / 15,208 | 137.1 / 15,208 | 223.1 / 15,912 |
| `process_lifecycle` | 532.8 / 478,710 | 459.5 / 478,710 | **126.2 / 113,005** | **105.2 / 113,024** |
| `process_commands` | 16.1 / 64 | 15.6 / 64 | 17.6 / 64 | 80.8 / 48,241 |
| `observe_entitlements` | 367.0 / 304,646 | 353.2 / 304,646 | **19.6 / 12,557** | **18.2 / 13,144** |
| `process_dunning` | 4.9 / 3,801 | 4.7 / 3,801 | 6.1 / 3,801 | 7.6 / 5,595 |
| `process_notifications` | 665.8 / 699,909 | 630.2 / 699,909 | **92.3 / 58,985** | **84.4 / 65,869** |
| Whole wake-up | 1,717.5 s (28.6 min) / 1,502,364 | 1,568.2 s (26.1 min) / 1,502,365 | **399.6 s (6.7 min) / 203,646** | **519.8 s (8.7 min) / 261,812** |
| Worker peak RSS | 153.4 MiB | | 158.4 MiB | 158.8 MiB |

- **The three passes take 3.9 min instead of 24.** Each full pass now finds, in a few
  set-based statements, the accounts where it can change something and evaluates only
  those ([worker.md](decisions/worker.md#full-review-in-set-based-statements-2026-11-24-404)).
  What remains of the lifecycle pass is real work: the date's suspension and
  deactivation orders (2,651 lines on 25 November).
- **The same outcome.** After the old and the new run of 25 November the products
  (status, suspension flags, termination date), the lifecycle attempts, the accounts'
  zero-balance dates and the notification messages (type, product, customer, channel,
  content) hash the same. The messages' dedupe keys differ between any two runs: some
  name rows the wake-up itself creates (`lifecycle:<event id>`), whose ids are new each
  time. The worker logged the same 3,079 lines (messages sent, orders placed) in both.
- The host's load moved the same code by 9 % between the two old runs; the statements
  do not move.
- **What is left of the wake-up** is the renewal producer (1.7 to 3.7 min, not this
  issue's) and `process_commands` within its 60 s budget. The usage feed now runs 4.4 to
  5.5 minutes into the first wake-up of a date instead of about 11.

### the idle dunning pass (#880)

26 December 2026, `make loadtest-restore NAME=seed100k-lab-settled-20261219`, then
`process_dunning` alone (`full=False`, the tick that is no full sweep) on the business date
2026-12-20 in `lt-tools`, the query before #880 and the new one alternated in one process on
the same database, nothing else running. 7,189 accounts have a dunning suspension, and all of
them still owe at least the 5.00 minimum.

| Pass | Before | After |
|---|---|---|
| Accounts evaluated under their lock | 7,189 | 0 |
| Idle pass, first round | 29.1 s | **0.13 s** |
| Idle pass, second round | 27.9 s | **0.17 s** |
| Pass with 144 accounts to restore (72 exempted, 72 with their bills held; rolled back) | 21.3 s | 5.8 s |

- **The time was not one slow query.** Listing the suspended accounts took 40 ms; then each was
  locked and its overdue amount read in its own transaction, about 4 ms each, to find that it
  still owes.
- **The new statement** takes 150 ms (`EXPLAIN ANALYZE`; 82,610 buffers, all cached): the
  suspended accounts through `product_dunning_suspended_idx` (38 ms), less those in dunning
  through `customer_bill_open_due_idx` and `bill_allocation_customer_bill_id_idx` (101 ms). It
  grows with the suspended accounts and the open bills past due, not with all accounts' bills.
- **The same result.** The new candidates are exactly the accounts the per-account rule finds
  out of dunning, for a `minimumOverdue` of 0, 5, 20 (none) and 50 (4,189 accounts); in the
  pass with work both took the same 144 restorations and left the same product states.
- The full pass (the first tick of a business date) is unchanged: 24.2 s here.

### worker memory (#683)

`worker-soak-20261220T141635` (`make loadtest-worker-soak NAME=seed100k-lab-settled-20261219
HOURS=9`): the worker alone, four processes side by side on the same CPUs (the load-test
cpuset, 4 logical CPUs, with `lt-db`), each on its own restore of the dump and with the
stub feed at the soak's rate (70 records/s, the peak hour, for the whole 9 hours), its
container limited to 1 GiB. RSS is each worker's own report (`worker_memory`, #683), every
84 s on average.

| Hour | default | arena2 | trim | arena2-trim |
|---|---|---|---|---|
| 0 | 210.8 | 213.6 | 207.9 | 196.5 |
| 1 | 246.6 | 248.6 | 246.3 | 242.0 |
| 2 | 246.0 | 250.6 | 245.1 | 243.4 |
| 3 | 244.0 | 250.2 | 244.3 | 241.4 |
| 4 | 243.6 | 247.0 | 244.3 | 240.2 |
| 5 | 243.2 | 248.1 | 243.1 | 241.0 |
| 6 | 244.5 | 247.5 | 242.6 | 240.3 |
| 7 | 250.9 | 255.7 | 244.9 | 243.2 |
| 8 | 251.9 | 252.7 | 243.5 | 241.0 |

(MiB, the mean of each hour's samples.) `default` is glibc as built, `arena2`
`MALLOC_ARENA_MAX=2`, `trim` `malloc_trim(0)` after each wake-up (`WORKER_MALLOC_TRIM`),
`arena2-trim` both.

| Variant | Peak RSS MiB | Last RSS MiB | MiB/h, last 3 h | Container MiB, first / last hour | Steady wake-ups | Median s | p95 s |
|---|---|---|---|---|---|---|---|
| default | 276.1 | 249.4 | 3.6 | 243 / 260 | 118 | 193.1 | 298.1 |
| arena2 | 285.0 | 252.6 | 2.2 | 217 / 232 | 118 | 190.5 | 283.5 |
| trim | 288.0 | 242.8 | 0.4 | 214 / 222 | 118 | 190.8 | 289.3 |
| arena2-trim | 282.4 | 254.5 | 0.2 | 199 / 219 | 118 | 190.8 | 298.4 |

- **The worker's memory levels off.** Every variant rose during the first hour (the
  catch-up wake-up, 516 to 542 s: the restored dump's review and renewals) and then stayed
  within a few MiB for eight hours. November's 26 MiB an hour did not come back; the
  soak then ran the API mix as well, and the worker has changed since (#340, #404, #782,
  #783). No allocation tracing was needed (the issue's step 3).
- **`trim` is the flattest at no cost.** Without it RSS crept up 7 to 8 MiB in the last two
  hours (`default`, `arena2`; `default` also had the first wake-up of the new business
  date at 00:08, its full review); with it, 0.4 MiB an hour. The container's memory
  (`docker stats`, which also counts the page cache) told the same: `default` 243 to
  260 MiB, `trim` 214 to 222. The steady wake-ups took the same time (median 190.8 s
  against 193.1 s), the trim itself runs after the wake-up. `MALLOC_ARENA_MAX=2` adds
  nothing to it: the worker has two threads (the wake-up and the log poller).
- **The steady wake-ups were long**: 190 s on the median, back to back, each reviewing
  3,500 to 3,600 accounts marked by the feed's usage, with four workers and their
  databases on 4 CPUs. Their peaks (276 to 288 MiB RSS) are above production's 256m.
- **On the lab** (`make lab-experiment NAME=worker-memory`, per pod,
  [lab-experiments.md](lab-experiments.md#worker-memory-per-pod-683)): the billing
  workers stay at about 115 MiB through the review and the run with or without the trim;
  the coordinator's steady wake-ups peaked at 302 MiB without it and 268 MiB with it, and
  ended at 246 against 202 MiB, with the same review and run times.
- Chosen: `WORKER_MALLOC_TRIM` on by default (docs/decisions/worker.md "Worker memory"),
  and a larger limit ([production sizing](#production-sizing-recommendation)).
- The container memory was sampled beside the harness this time (its own `docker stats`
  read named containers by the wrong key and recorded none; fixed in the script after
  the run).

### prod-shaped

`prod-shaped-20261114T054630`: the 1x mix at today's production limits: app 0.5 CPU / 384m / 1
process / pool 10, worker 0.25 CPU, postgres 512m with `shared_buffers` 128MB.
**It fails, as expected**; this is the current ceiling.

- For the first 103 s the app ran at its 0.5 CPU limit and answered about 16 requests/s
  (1,640 in all) of the 47/s offered. Its memory grew with the waiting requests from
  109 to 386 MiB.
- At 02:52:38 UTC the kernel killed it (`Memory cgroup out of memory: Killed process
  (uvicorn)`, 386 MB). The load-test container has no restart policy, so the app stayed
  down for the remaining 28 minutes; in production it would restart and be killed again.
- 93.3% of the run's 76,367
  requests failed. The table below is therefore mostly refused connections (0 ms).
- The worker and postgres were not the limit: the feed lag stayed under
  103 s on 0.25 CPU, postgres peaked at 459 MiB.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | In target |
|---|---|---|---|---|---|---|---|
| read | 43,476 | 23.57 | 0 | 0 | 31139.8 | 97.842% | no |
| list | 8,741 | 4.74 | 0 | 0 | 30925.4 | 97.838% | no |
| write | 8,762 | 4.75 | 0 | 0 | 32007.6 | 97.626% | no |
| auth | 67 | 0.04 | 113.6 | 42576.0 | 43269.0 | 41.791% | no |
| ui | 2,990 | 1.62 | 0 | 0 | 0 | 100.000% | no |
| mcp | 3,586 | 1.94 | 25.8 | 157.6 | 10014.7 | 0.000% | no |
| usage-post | 8,742 | 4.74 | 0 | 0 | 31142.1 | 97.849% | no |

| Container | CPU avg / max % | RAM avg / max MiB | RAM, last tenth vs first |
|---|---|---|---|
| postgres | 19.0 / 225.4 | 331.2 / 459.4 | -0.2% |
| app | 2.4 / 52.0 | 7.6 / 255.5 | -100.0% |
| worker | 7.2 / 25.7 | 114.1 / 127.1 | +23.0% |
| mcp | 1.4 / 8.0 | 107.9 / 108.9 | +0.1% |

<details><summary>Top 20 statements by total time</summary>

| Calls | Total ms | Mean ms | Statement |
|---|---|---|---|
| 276 | 269,374 | 975.99 | `INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, e` |
| 276 | 34,758 | 125.94 | `SELECT i.n, m.product_id, m.billing_account_id FROM unnest($1::int[], $2::text[], $3::text[], $4::da` |
| 17 | 33,655 | 1979.72 | `SELECT c.* FROM prepaid_command c LEFT JOIN funded_interval f ON f.id::text = c.request->>$4 LEFT JO` |
| 314,500 | 26,565 | 0.08 | `SELECT n.value FROM number_assignment a JOIN subscriber_number n ON n.id = a.subscriber_number_id WH` |
| 17 | 18,309 | 1076.98 | `SELECT DISTINCT ON (c.id) c.id, c.billing_account_id, f.product_id, p.name, s.required - s.available` |
| 276 | 14,654 | 53.09 | `SELECT i.product_id, i.day, f.period_start, f.period_end FROM unnest($1::uuid[], $2::date[]) AS i(pr` |
| 17 | 6,920 | 407.09 | `SELECT g.id, g.product_id, g.billing_account_id, upper(g.period) AS due, p.name FROM (SELECT DISTINC` |
| 17 | 6,378 | 375.19 | `SELECT g.id, g.product_id, g.billing_account_id, g.due FROM ( SELECT DISTINCT ON (product_id) id, pr` |
| 51 | 4,763 | 93.39 | `SELECT DISTINCT dedupe_key FROM notification_message WHERE dedupe_key = ANY($1)` |
| 276 | 4,684 | 16.97 | `SELECT i.product_id, i.day, product_offering_on(i.product_id, i.day) AS id FROM unnest($1::uuid[], $` |
| 17 | 2,691 | 158.30 | `SELECT e.id, e.action, e.business_date, e.product_id, e.billing_account_id, p.name FROM prepaid_life` |
| 26,632 | 1,976 | 0.07 | `SELECT * FROM funded_interval WHERE product_id = $1 ORDER BY lower(period) DESC, authorized_at DESC ` |
| 17 | 1,976 | 116.21 | `SELECT c.id, c.billing_account_id, f.product_id, p.name FROM prepaid_command c JOIN funded_interval ` |
| 17 | 1,947 | 114.55 | `SELECT a.id, a.currency, a.auto_topup_threshold, a.auto_topup_amount FROM billing_account a WHERE a.` |
| 37 | 1,520 | 41.07 | `SELECT * FROM "customer_bill" ORDER BY created_at DESC, id DESC OFFSET $1 LIMIT $2` |
| 189 | 1,494 | 7.91 | `INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, e` |
| 248 | 1,401 | 5.65 | `SELECT balance_ledger_check(NEW.billing_account_id)` |
| 731 | 1,310 | 1.79 | `SELECT * FROM "customer" WHERE id = ANY($1)` |
| 241 | 1,299 | 5.39 | `SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND st` |
| 17 | 1,270 | 74.68 | `SELECT DISTINCT ON (pc.billing_account_id) pc.id AS command_id, a.id AS account_id, a.currency, s.re` |

</details>

### prod-shaped with the request bound (#341)

20 November, all three runs on one dump (`seed100k-settled-20261120`, restored before
each, smoke first), the prod-shaped limits as above. The artifacts are in
`~/projects/bss-agents/worker1/state/issue341-loadtest/` on the workstation.

| Run | App | Requests | Errors | Refused (503) | App RAM | read p50 / p95 / p99 ms |
|---|---|---|---|---|---|---|
| `prod-shaped-20261120T004506`, before | **OOM-killed** 85 s after k6 started (exit 137) | 76,815 | 93.2 % | - | 308 MiB at the last sample, then killed | 0 / 0 / 18,583 (refused connections) |
| `prod-shaped-20261120T012638`, bound 20 (`2 x DB_POOL_SIZE`) | up for the whole run | 87,031 | 49.4 % | 44,822 | 330 MiB (86 %) from minute 6, flat | 586 / 1,038 / 1,196 |
| `prod-shaped-20261120T020853`, bound 10 (`DB_POOL_SIZE`, the default) | up for the whole run | 87,966 | 45.9 % | 42,320 | 228 MiB (59 %) from minute 3, flat | 256 / 499 / 609 |

- With either bound the app no longer queues: it runs at its 0.5 CPU limit for the whole
  run and refuses what it cannot serve, so its memory stops growing. The excess is still
  an error for k6, so the thresholds fail; at these limits the app cannot serve the 1x
  mix, it can only stay up.
- The bound of 20 still put memory at 86 % of the limit. 10 is better on every count:
  less memory, more answered requests, half the latency. Beyond the pool's 10
  connections a request only waits, holding a thread and memory. The default became
  `DB_POOL_SIZE` ([infra.md](decisions/infra.md#request-bound-2026-11-19-341)).
- Answered requests per group at bound 10 (p95 ms): read 499, list 590, write 897, ui 497,
  usage-post 496, mcp 401 (no errors: bss-mcp's own limit and retries).
- The dump took long to settle: `seed100k-settled-20261114` restored on the 19th made
  604,990 prepaid renewals and 39,207 commands in its first wake-up (65 min), then about
  1,800 commands per wake-up for another 30 min. The midnight wake-up of the 20th made
  125,808 renewals and 42,550 commands in about 25 min, and the next ones were empty
  after 15 more.

### feed insert (#684)

Why the feed's batch `INSERT INTO usage_record … FROM unnest(…) ON CONFLICT DO NOTHING
RETURNING *` (`insert_many`) is the top statement of every run: 381 ms a batch in steady,
1,329 ms in stress. 21 December, `seed100k-lab-settled-20261219` restored on the idle
load-test stack (no app, worker or k6). Each measurement is `EXPLAIN (ANALYZE, BUFFERS)`
of the exact statement on 500 records (ids as the feed makes them) for lines drawn from
about 50,000, into the November partition that holds the dataset's 6.8M records (2.4 GB,
of it 1.16 GB of indexes; lt-db has 1 GB of shared buffers), rolled back. The variants
ran interleaved, six rounds each. Scripts and output:
`~/projects/bss-agents/worker1/state/issue684-plans/` on the workstation (`run-wide.sql`,
`explain-wide.txt`).

What is on the table: six indexes (`usage_record_pkey (id, event_date)`, the unique
`(network_record_id, event_date)`, `(product_id, event_at DESC, id)`, `(product_id,
event_date)`, `(billing_account_id, event_date)`, `(created_at)`; #718 dropped two more),
two foreign keys (`product`, `billing_account`) and no other trigger: the `account_review`
trigger is on 22 tables but not this one.

| Variant (rolled back) | Median ms per batch | Median buffer reads |
|---|---|---|
| as it is | 784 | 1,081 |
| without the primary key | 628 | 931 |
| without the three line-keyed indexes | 351 | 204 |
| time-ordered ids (UUIDv7 layout) | 664 | 776 |
| time-ordered ids, without the line-keyed indexes | 145 | 0 |

- **The time is random index-page reads, about two a record.** Four of the six indexes
  take each record on a page of their own: the three keyed by the line or account (a
  batch spreads over hundreds of lines, each with its own leaf pages; about three
  quarters of the reads) and the primary key, whose `id` is a random `uuid4()` made in
  Python (the rest). The other two are sequential (`network_record_id` from the feed,
  `created_at`). Cold, right after the restore, a batch took 1.4 to 3.8 s with 1,200 to
  1,800 reads; the load tests share the cache with the app's reads, hence their 0.4 to
  1.3 s. Into the empty December partition, the same batch took 161 ms with no reads.
- **The working set is the current partition's indexes.** The line-keyed ones are 503 MB
  here; at the target of 2M records a day the month ends near 60M rows, about nine times
  the dataset's. So the feed's cost grows through each month and with the volume, unless
  the memory or the partition (weekly instead of monthly) is sized to it: an input to
  the ingestion capacity assessment, #789.
- **The rest is small.** The two FK checks take 150 to 200 ms a batch (1,000 row-by-row
  lookups); `RETURNING id` instead of `*` and the partition routing did not show above
  the noise (a first round, on few lines: 472 against 603 ms, the same reads). The batch
  size was not varied: the cost is per record.
- **The follow-up**, #818: time-ordered ids (UUIDv7) for new usage records append
  to the primary key's right edge: 28 % fewer reads, 15 % less time a batch, no
  migration. The line-keyed indexes serve the usage lists, the rating and the period
  totals, so they stay; their reads are left to #789.

### time-ordered usage ids (#818)

The change of #684's follow-up: new usage records get a UUIDv7 id from `app/ids.py`
([decisions/usage.md](decisions/usage.md#time-ordered-record-ids-2026-12-23-818)). 23
December, `seed100k-lab-settled-20261219` (the frozen `bench_100k` copy) on the idle
load-test stack. The A/B runs the feed's own `repo.insert_many` from the new image, ids
from `uuid4()` (before) or `uuid7()` (after) in one process, each batch `EXPLAIN (ANALYZE,
BUFFERS)` and rolled back: 500 records on 22 November into the 6.8M-row November
partition, for lines drawn from 49,638 (as #684's `run-wide.sql`), the variants interleaved
and alternating which goes first, eight rounds each. A first pass of eight rounds, right
after the ingestion run below, was still warming the cache (uuid4 1,125 ms and 1,468
reads, uuid7 826 ms and 998 reads, medians); the table is the second pass. Script and
output: `~/projects/bss-agents/worker2/state/issue818-plans/` on the workstation
(`ab_ids.py`, `ab-ids-2.txt`).

| Ids (rolled back) | Median ms per batch | Mean ms | Median buffer reads | Mean reads |
|---|---|---|---|---|
| `uuid4()` (before) | 831 | 864 | 1,114 | 1,106 |
| `uuid7()` (after) | 556 | 577 | 681 | 682 |

- **About 40 % fewer reads and a third less time a batch**, more than #684's SQL-built
  layout (28 % and 15 %): the uuid4 side matches #684's "as it is" (784 ms, 1,081 reads), and
  every uuid7 batch read less than every uuid4 batch of the pass. What is left are the
  three line-keyed indexes' reads, #789's.
- **End to end:** `make loadtest-ingest RATE=70 MINUTES=10` with the new image stored
  42,184 records in 10 min (the stub made 42,674: each stored once, numbered without a
  gap; 490 still queued at the end) into the December partition, the batch insert 116 ms
  on average. `make reconcile` before and after: every usage check passes, the only failure
  is `line_tax`'s 526 legacy refund lines of the dataset (#797), the same at the start.
  Report: `bench-compose-100k-20261223T061436/` in the same directory.

### usage ingestion (#789)

How much of the network's usage feed the worker stores, to decide K-10
([decisions/platform.md](decisions/platform.md#k-10-usage-intake-stays-in-the-worker-until-measured)):
`make loadtest-ingest` ([loadtest.md](loadtest.md#usage-ingestion)), 22 December, four
controlled runs (K-17) of an hour each on the `100k` dataset
(`seed100k-lab-settled-20261219`, start state `ed73e5f5`), revision `698782e`, business
date 19 December from 19:00 (after the dataset's history, so nothing is billed and the
full review is done): the worker alone with the stub feed at the rate (the app and mcp
idle), the load-test cpuset `4-7`. The k3d lab of the same workstation was running
(about 1.5 CPUs). The runs' manifests and reports:
`~/.local/share/bss/loadtest/reports-789/` on the workstation.

| Run | Offered/s | Stored/s | Stored | Lag p50 / p95 / max s | Queued at most | Wake-up median s (feed step) | Worker / lt-db CPU % avg |
|---|---|---|---|---|---|---|---|
| `bench-compose-100k-20261221T222918` | 70 | 70 (73.9 with the start) | 249,918 | 93 / 176 / 189 | 13,206 | 127 (71) | 26 / 36 |
| `bench-compose-100k-20261221T233723` | 700 | 700 (738.7) | 2,486,577 | 93 / 176 / 186 | 130,395 | 191 (133) | 25 / 46 |
| `bench-compose-100k-20261222T004537` | 2,100 | **988** | 3,418,500 | 941 / 1,183 / 1,186 | 1,000,000 (the stub's cap; 3.26M dropped) | 244 (186) | 26 / 50 |
| `bench-compose-100k-20261222T015401` | 70 after an hour's backlog | 70 after the drain | 387,994 | 141 / 1,845 / 2,114 | 252,000 | 128 (71) | 25 / 36 |

(The feed step is inside `prepaid_commands`, with the commands' retries; CPU in % of one
CPU.)

- **70/s and 700/s are stored as offered**, every 5 minutes of the hour (at 700/s
  between 425 and 1,022 a second by the wake-ups' phase, 700 on average). The lag never
  passed 3.1 minutes: the length of a wake-up, since the feed is drained once in each.
- **One worker's ceiling is about 1,000 records/s**, 14 times the 100k peak. At 2,100/s
  it stored 1,017/s in the first quarter hour and 837 to 854/s in the last, as the
  December partition grew from empty to 3.4M rows (621 MB, 840 MB of indexes): the queue
  reached the stub's 1M after about 15 minutes and the lag rose to 20 minutes. The limit is
  the loop, not the database: each wake-up feeds for its 120 s budget (`FEED_BUDGET`) and
  then does the rest of its work (about 65 s), and lt-db used half a CPU on average with
  99.6 % of its block reads from the cache. While it feeds, the worker stores about 2,300
  records/s.
- **An hour's backlog at the peak drains in 110 s**: 252,000 records in one feed step
  (about 2,300/s), then the feed at 70/s as in the first run.
- **The insert is still the top statement**: 105 ms a batch of 500 on average at 2,100/s
  and 96 to 103 ms in the others, with 0.1 to 0.2 block reads per record. The December
  partition's indexes stayed under `shared_buffers` (1 GB); #684 measured the same batch
  at 784 ms, two reads a record, into the 6.8M-row November partition, whose indexes are
  larger than the cache. At that cost a worker would store about 640 records/s while
  feeding, some 300/s over a wake-up: still four times the 100k peak, but the month's
  partition is what decides it at larger volumes.
- **No record lost or stored twice**: after every run the run's records were in
  `usage_record` once each, numbered from 0 without a gap (the generator's ids), and
  `make reconcile` gave every check as at the start (all pass but `line_tax`, the 526
  legacy lines of #797, unchanged), the usage charges of the rated records included.
- **The rest of the wake-up** is mostly the prepaid commands: on this dataset each
  wake-up selects about 92,000 pending commands (2.2 s) and attempts them for its 60 s
  budget (`COMMAND_BUDGET`). That sets the lag at the peak, not the intake.

### Thresholds proven

`steady-20261114T111440`: `make loadtest SCENARIO=steady MULT=6 DURATION=3m`. k6 exited 99
with 17 thresholds crossed: the p95/p99 of six groups, the error rate overall and per
group, the checks and the dropped iterations. The runner reported the run failed.
45,178 requests, 31.6% errors,
`read` p95 27,254 ms. The stress run shows the
same at 3x and 5x.

A first attempt at 20x proved nothing: k6 itself was killed at its 2g limit after 63 s
and wrote no summary (the runner reports such a run as failed, with its groups missing).

## Compose against Kubernetes (#791)

The first benchmark of the Architecture and Performance Review: k6's `steady` mix at 1x
for 30 minutes on the load-test stack and on the k3d lab, three controlled runs each (K-17),
22 and 23 December 2026. Both from the same start: revision `f5bd417`, one bss image
content, the `10k` dataset (`seed10k-20261221`, start state `daaca850`, every reconciliation
check passing), business date 22 December, the system under test on logical CPUs `4-7`
(the lab's node containers pinned there with `docker update`, the stack on its own cpuset)
and k6 on `8-9`, the usage feed off. The lab's api was held at its autoscaler's maximum, 5
pods. How: [loadtest.md](loadtest.md#api-benchmark-791); the decisions:
[decisions/platform.md](decisions/platform.md#k-17-controlled-measurements); the data, per
run: [review/data/api-steady-10k](review/data/api-steady-10k/summary.md).

Medians of three runs over the steady window (the first 60 s of load left out), min-max
in brackets:

| | Compose | Kubernetes (lab) |
|---|---|---|
| Requests a second (offered: 56) | 55.83 (55.77-55.97) | 56.03 (55.99-56.05) |
| Errors | 0.000 % (at most 2 of about 97,000 requests in a run) | 0.000 % (none) |
| `read` p50 / p95 / p99 ms | 18.8 / 48.3 / 79.2 | 22.4 / 59.0 / 108.9 |
| `write` p50 / p95 / p99 ms | 40.9 / 98.1 / 142.9 | 43.2 / 105.9 / 163.0 |
| `ui` p95 / p99 ms | 86.8 / 126.8 | 109.0 / 170.7 |
| Slowest group's p99 ms | 142.9 (`write`) | 170.7 (`ui`) |
| CPU under load, whole system | 1.39 CPUs (1.34-1.44) | 2.15 CPUs (2.10-2.28) |
| of which bss (app or api, database, worker, mcp, web, ingress) | 1.39 | 1.52 (api 0.83, db 0.53, ingress 0.09, worker 0.05) |
| CPU idle, whole system | 0.16 | 0.53 |
| Memory under load, whole system | 2.8 GiB | 9.6 GiB |
| Memory idle, whole system | 2.1 GiB | 8.6 GiB |
| Verdict over the window, `make reconcile` after | 3 of 3 pass, 3 of 3 reconcile | 3 of 3 pass, 3 of 3 reconcile |

- **Both meet every target with room to spare** (p95 < 1 s, p99 < 1.5 s, errors < 0.1 %
  per group): the slowest p99 is a tenth of the limit on either platform.
- **The lab is slower by a few milliseconds a request**: p50 +2 to +8 ms, p95 +8 to +25 ms
  per group, the extra hop through Traefik and the Service, and five api pods of two
  processes each (10 processes, pool 10 each) against the stack's one app of four
  (pool 15), on the same four CPUs.
- **Kubernetes costs about 0.75 CPU and 6.7 GiB more** for the same load on the same CPUs.
  The bss components themselves use about as much on both (1.39 against 1.52 CPUs, the
  ingress included); the difference is the platform: k3s itself (server, kubelets,
  containerd: about 0.5 CPU, in the node containers' totals but in no pod's `kubectl top`), Prometheus and
  Grafana (0.08 CPU, 1.2 GiB), Argo CD (0.03 CPU, 0.7 GiB), KEDA, cert-manager,
  CloudNativePG's operator and CoreDNS. Idle, the lab uses half a CPU and 8.6 GiB before
  any request; the stack 0.16 CPU and 2.1 GiB.
- **Memory per component** is not comparable one to one: the stack's database container
  counts its page cache (2.1 GiB with a cache warmed by the prepare; 1.0 GiB in the run
  whose container had just started), and the lab's api is five pods (1.4 GiB together)
  against the stack's one app container (0.6 GiB).
- **k6's whole run** (its own summary, the first minute included) passed on all three
  Compose runs; on the lab two of three crossed k6's `dropped_iterations` threshold with
  one dropped iteration each, of about 80,000 (no failed request). The per-run reports
  keep both.

**Two disturbed runs, rerun.** One run of each platform stood out and was rerun from a
fresh prepare; both are kept in
[review/data/api-steady-10k-disturbed](review/data/api-steady-10k-disturbed/summary.md):

- Compose `steady-20261223T003129`: twice the latency of the other runs throughout (read
  p95 131 ms against 40 to 54) and 60 % more CPU for the same requests (the app 137 %
  against 76 to 87 %), with 120 requests answered 503 by the in-flight bound in the first
  minute and 37 at 22:00 UTC: 0.15 % errors over the whole run, 0.04 % over the window. The
  host was slower for the whole run; the cause was not found.
- Lab `steady-20261223T044212`: a slow first minute (p99 1.9 s) and two stalls, at 02:01
  and 02:12 UTC (p99 of the minute 4.4 s and 2.0 s): 45 failed requests and 44 dropped
  iterations, the rest like the other runs. The lab's Prometheus compacts its blocks at
  odd UTC hours, not then; the source was not identified.

The lab kept running, idle, with its node containers on CPUs `0-3` while the stack was
measured. During the first lab run
`make lab-monitoring-check` found every Prometheus target up and 72 of 75 dashboard
queries with data (the three without: OOM kills, 5xx responses and MCP OAuth events,
none of which occurred); it flagged the monitoring stack at 1.28 GB against its 1.25 GB
budget, and the business date pinned in the past fired `BssBillingRunStale` and
`BssQueueStuck`, as measurement mode does.

## Compose against Kubernetes at 100k (#862)

The rest of the review's campaign, from 26 December 2026. **One run per benchmark: no figure
in this section has a measured spread**, so a small difference between two runs is not
evidence. Every run is a controlled run (K-17) from the same start: revision `6e0b10ce`
unless a benchmark names another, one bss image content, the `100k` dataset
(`seed100k-settled-20261220`, start state `b6f4efe4`) unless it says `10k`,
the system under test on CPUs `4-7`, k6 on `8-9`; every run reconciles. The validity rule and
the runs set aside by it: [review/data/README.md](review/data/README.md#862s-campaign).

**API, business date 20 December, the feed off** (data:
[steady](review/data/api-steady-100k/summary.md),
[stress](review/data/api-stress-100k/summary.md)):

| | Compose | Kubernetes (lab, 5 api pods) |
|---|---|---|
| Steady 1x: answered/s, errors over the whole run | 56.0, none | 55.8, 0.022 % |
| `read` p50 / p95 / p99 ms | 16.9 / 43.4 / 71.9 | 23.9 / 66.6 / 121.9 |
| `write` p50 / p95 / p99 ms | 38.2 / 105.0 / 156.7 | 47.0 / 148.1 / 231.0 |
| CPU under load, whole system | 1.30 CPUs | 2.20 CPUs |
| Memory under load, whole system | 3.2 GiB | 9.1 GiB |
| Verdict of steady | pass | pass |
| Stress 1x: answered/s, errors | 53.4, 0.003 % | 54.3, 0.09 % (`ui` 0.25 %, `list` 0.13 %: missed) |
| Stress 2x | 109.0, 0.05 % (`ui` 0.12 %: missed) | 85.5, 15.2 %: missed |
| Stress 3x | 139.8, 12.4 %: missed | 84.1, 40.5 %: missed |
| Stress 5x | 135.7, 44.7 %: missed | 64.0, 71.0 %: missed |

- **At the 1x peak both platforms pass the steady run.**
- **The lab reaches its ceiling before 2x, Compose between 2x and 3x**, on the same four
  CPUs: the most each answered was 86 and 140 requests a second. The platform's own share
  (k3s, Prometheus, Argo CD: about 0.75 CPU, [above](#compose-against-kubernetes-791)) comes
  out of those four CPUs, so this compares the two on one small host, not on equal bss CPU.

The lab's dashboards over its steady run (23:44 to 00:24; Prometheus read after the run, so the
captures did not disturb it): [bss](images/lab-steady-100k/bss.png),
[API](images/lab-steady-100k/api.png),
[billing pool](images/lab-steady-100k/billing-pool.png),
[ingestion lag](images/lab-steady-100k/ingestion-lag.png),
[memory per pod](images/lab-steady-100k/memory-per-pod.png),
[PostgreSQL](images/lab-steady-100k/postgresql.png). "Stale" billing and the queues' age come
from the business date pinned in the past.

**The api's pods on the lab** (`stress`, the count held or left to the autoscaler; 5 pods is
the stress run above). `100k` (data: [counts](review/data/api-scale-100k/summary.md),
[autoscaler](review/data/api-scale-hpa-100k/summary.md)):

| Pods | 1x: answered/s, errors | 2x | 3x | 5x | Slowest group's p95 at 2x | api CPU, whole run |
|---|---|---|---|---|---|---|
| 1 | 54.2, 0.29 % | 87.0, 15.0 % | 82.2, 42.3 % | 73.1, 67.2 % | 651 ms | 1.39 CPUs |
| 2 | 54.2, 0.15 % | 105.1, 0.8 % | 114.7, 23.5 % | 98.9, 56.9 % | 503 ms | 1.53 CPUs |
| 3 | 54.1, 0.12 % | 105.9, 0.4 % | 101.3, 31.1 % | 91.8, 59.6 % | 697 ms | 1.51 CPUs |
| 4 | 54.4, 0.17 % | 95.7, 7.3 % | 79.5, 43.7 % | 77.2, 65.5 % | 2,691 ms | 1.46 CPUs |
| 5 | 54.3, 0.09 % | 85.5, 15.2 % | 84.1, 40.5 % | 64.0, 71.0 % | 4,189 ms | 1.40 CPUs |
| autoscaler, 2 to 5 | 54.2, 0.13 % | 103.1, 2.4 % | 95.5, 33.8 % | 83.5, 62.9 % | 1,685 ms | 1.50 CPUs |

`10k`, business date 22 December (data: [counts](review/data/api-scale-10k/summary.md),
[autoscaler](review/data/api-scale-hpa-10k/summary.md)):

| Pods | 1x: answered/s, errors | 2x | 3x | 5x | Slowest group's p95 at 2x | api CPU, whole run |
|---|---|---|---|---|---|---|
| 1 | 54.5, 0.32 % | 88.2, 14.2 % | 86.2, 40.2 % | 81.2, 63.9 % | 680 ms | 1.45 CPUs |
| 2 | 54.4, 0.16 % | 103.7, 2.3 % | 108.9, 26.6 % | 97.0, 57.5 % | 834 ms | 1.60 CPUs |
| 3 | 54.3, 0.13 % | 104.9, 1.2 % | 105.5, 28.3 % | 93.4, 59.0 % | 1,116 ms | 1.62 CPUs |
| 4 | 54.4, 0.03 % | 105.1, 0.8 % | 102.6, 29.7 % | 87.8, 61.2 % | 1,251 ms | 1.59 CPUs |
| autoscaler, 2 to 5 | 54.3, 0.11 % | 102.2, 2.8 % | 95.9, 33.7 % | 86.0, 61.8 % | 2,073 ms | 1.51 CPUs |

- **The second pod raises the ceiling, the third and later ones do not.** The most answered
  in a step goes from 87 to 115 requests a second at `100k` and from 88 to 109 at `10k` with
  the second pod, and falls or stays level with each one after it. The nodes are then at
  their four CPUs (the api uses 1.4 to 1.6 at every count), so this is a result about one
  host, not about pods on separate machines.
- **More pods make an overload slower to refuse**: one pod keeps its slowest p95 at 0.65 s
  from 2x to 5x; with five it is 4 to 6 s. Each api process has its own in-flight bound, so
  more pods admit more requests onto the same CPUs.
- **With 3 pods and more at `100k` the overload restarted the database and the platform.**
  From the 2x step on, the lab's Prometheus shows `bss-db-1` restarted 5 times in the run with 5 pods
  (from 01:00 to 01:28) and twice in the run with 4 (05:45 and 05:51); the kubelet's reason
  for the latter two is "failed liveness probe": its `/healthz` did not answer within 5 s
  three times in a row. The operators of KEDA, CloudNativePG and cert-manager restarted 2 to
  10 times a run, and the k3s server's container once (01:23, 5 pods). With one pod nothing
  restarted. The memory samples show the same restart once with 3 pods and
  twice under the autoscaler, and once under the autoscaler at `10k`; the other `10k` runs had
  none and slow down with each pod all the same. So part of the errors of those runs is a
  database that was starting, not only the bound's 503 (fixed since: #899). Every run
  still reconciles. Docker does not
  restart an unhealthy container, and Compose's database ran through every step.
- `api_pods_min: 0` in these three reports is wrong: an overloaded node's `kubectl top`
  answered nothing in those samples (fixed since).

**Workers, on the lab, no k6** (data: [billing](review/data/billing-scale-100k/summary.md),
[KEDA](review/data/billing-keda-100k/summary.md),
[review](review/data/review-scale-100k/summary.md)). A count includes the coordinator:

| Workers | Daily run of 100,000 accounts | Efficiency | Full prepaid review | Efficiency |
|---|---|---|---|---|
| 1 | 1,814.9 s (55.1 accounts/s) | 1.00 | 135.0 s | 1.00 |
| 2 | 983.5 s (101.7) | 0.92 | 78.1 s | 0.86 |
| 4 | 610.3 s (163.9) | 0.74 | 49.0 s | 0.69 |
| KEDA from 0, at most 4 billing workers | 627.9 s (159.3) | - | - | - |

- **The daily run meets its target (under 90 min) at every count**, with one worker in 30 min.
- At `10k` (business date 22 December, its own scheduled run; data:
  [billing](review/data/billing-scale-10k/summary.md),
  [KEDA](review/data/billing-keda-10k/summary.md)) the run of 10,000 accounts takes 201.2 s,
  109.0 s and 70.7 s with 1, 2 and 4 workers (efficiency 1.00, 0.92, 0.71) and 83.6 s under
  KEDA: the same curve. The full review of its 768 accounts
  ([data](review/data/review-scale-10k/summary.md)) takes 52.8 s, 29.2 s and 17.9 s (1.00, 0.90,
  0.74).
- With four workers the nodes use 3.5 of their 4 CPUs, so this host cannot show what more
  workers would do.
- The outcome is the same at every count (`billing_digest`; for the review its products,
  attempts, zero-balance dates and events). The review handled 2,313 accounts, all in its
  lifecycle pass: the entitlement pass found none, as in #783.

**API stress at 10k with 5 pods** (business date 22 December, revision `6d3cc770` with the
campaign's image content; [data](review/data/api-stress-10k/summary.md); the pair passes
`make loadtest-bench-compare VARY=platform`):

| Step | Compose: answered/s, errors | Kubernetes (lab, 5 api pods) |
|---|---|---|
| 1x | 54.8, none | 54.2, 0.14 % (`read`, `list`, `ui`, `usage-post`: missed) |
| 2x | 108.6, 0.04 % | 103.9, 1.4 %: missed |
| 3x | 141.7, 11.3 %: missed | 87.1, 38.8 %: missed |
| 5x | 136.2, 44.2 %: missed | 77.1, 65.5 %: missed |

- **The same picture as at `100k`**: Compose holds every target at 2x and answers at most 142
  requests a second; the lab answers at most 104 and misses the error target from 1x. Ten times
  the data does not move Compose's ceiling (140 at `100k`).
- In the lab's run the database's memory fell from 2 to 3 GB to 0.2 GB twice (at 02:53 and
  03:03), which reads as two restarts. The kernel logged no kill for memory then, and this
  revision still has the 30 s liveness probe (#899).

**The database under an overload, after #899 and #914** (`100k`, 5 api pods; data:
[`01e4032e`](review/data/api-stress-100k-5pods-899/summary.md),
[`f765b8d5`](review/data/api-stress-100k-5pods-914/summary.md)). The longer liveness probe
(#899) leaves 1 restart of `bss-db-1` where the run above had 5, and the larger memory limit
(#914) leaves none:

| Step | Before (`6e0b10ce`): answered/s, errors | With #899 (`01e4032e`) | With #899 and #914 (`f765b8d5`) |
|---|---|---|---|
| 1x | 54.3, 0.09 % | 54.0, 0.07 % | 53.8, 0.08 % |
| 2x | 85.5, 15.2 % | 105.4, 0.6 % | 106.4, 0.02 % |
| 3x | 84.1, 40.5 % | 92.1, 36.0 % | 113.5, 23.6 % |
| 5x | 64.0, 71.0 % | 80.6, 64.4 % | 98.3, 56.9 % |

- **The restart #899 left had another cause:** the kernel killed PostgreSQL at the
  container's 3 GiB (`OOMKilled`, 03:56), with 103 connections of 14 to 18 MiB each beside 1.2
  GiB of shared memory. Its limit now derives from `max_connections` and is 5 GiB (#914).
- **With that limit the database does not restart.** It reached 3,937 MiB, more than the old
  limit allowed. At 2x every group is inside its targets; at 1x the `ui` group still misses
  the 0.1 % error target, and from 3x on every paced group misses its targets.
- **Lab services outside the BSS still restart during the overload** (cert-manager, the
  CloudNativePG operator, KEDA's operator, kube-state-metrics), as in the run before, and the
  idle billing worker once; the api, the `mcp` and the daily worker did not.
- The revisions differ in more than the probe and the memory limit (the database's CPU limit
  went from 2 to 4, #806), and each side is one run, so the table does not say which of them
  gave what.

**Soak, Compose, 6 hours at 1x with the feed on** ([data](review/data/soak-100k/summary.md)):
**pass**. 1,207,126 requests, 6 of them refused with 503; `read` p95 / p99 42.3 / 69.6 ms,
`write` 102.5 / 151.7 ms. The feed made 1,532,067 records, its lag at most 76.7 s. Memory, last
tenth against the first: database +12.6 %, app +3.2 %, worker +1.1 %, mcp 0; the target is 20 %.

- **The worker's growth of the November soak (73 %) is gone** ([soak](#soak), #683).
- **The top statement is `balance_ledger_check`** (70,420 calls, 6.2 ms on average): it reads an
  account's whole payment history on each payment. The k6 mix sends its 43,547 top-ups to few
  accounts, so their histories grow far beyond a real one's.

**Billing night, Compose, two hours at 20 % of the mix**
([data](review/data/billing-night-100k/summary.md)): **pass**. The daily run billed 100,000
accounts in 1,645.6 s (27.4 min; the target is 90), none failed; 80,254 requests, no errors,
`write` p99 126.6 ms while it billed; `pg_dump` 92.1 s.

- **The usage feed waited for the run: a lag of up to 1,720.7 s (28.7 min).** This scenario does
  not judge the lag at this revision; #911 lets the feed run between accounts.

**The same night with #911** (31 December, from the same start state;
[data](review/data/billing-night-100k-911/summary.md)): **pass**, the feed's lag now judged. The daily run billed
100,000 accounts in 1,605.6 s (26.8 min), none failed; 80,159 requests, no errors, `write` p99
120.5 ms while it billed; `pg_dump` 86.2 s.

- **The feed no longer waits for the run: a lag of at most 124.1 s**, against 1,720.7 s; the
  target is 300 s.
- **The pauses did not make the run measurably longer.** One run each, so the 40 s between the
  two are not a gain either. The revisions also differ by the other work merged in between.

**Usage ingestion, Compose, 70 records/s for an hour** (business date 20 December from 19:00, no
API load; [report](review/data/ingestion-100k/runs/bench-compose-100k-20261229T215915/report.md)):
256,581 records made, every one stored once, the lag p50 / p95 / max 34.8 / 62.9 / 66.7 s. The
worker wakes once a minute and works for 4.0 s of it. In the run of 22 December a wake-up took
127 s and the lag reached 189 s ([usage ingestion](#usage-ingestion-789)): that dataset had about
92,000 prepaid commands pending, this settled one has none that are due.

**`billing-autoscale` at `100k`** (31 December, revision `01e4032e`): **pass**, the first run
since #894's harness fix. 100,000 accounts billed, none twice, 655.2 s from the request with
the coordinator killed and Prometheus stopped on the way
([lab-experiments.md](lab-experiments.md#the-billing-experiments-under-measurement-mode-824)).

## Tracing: its overhead, and what limits the API (#938)

1 and 2 January 2027, the lab at `8684868b`, `100k` (`seed100k-settled-20261220`, business date
20 December 2026), the nodes on CPUs `4-7`, k6 on `8-9`, every run a controlled one
([K-17](decisions/platform.md#k-17-controlled-measurements)) from start state `b6f4efe4`. All
reconcile. Windows' own CPU use was not recorded; the workstation was locked.

### Overhead

`steady` at 1x for 10 min, the api held at 5 pods, over the steady window (the first 60 s left
out). Medians, with the minimum and maximum in brackets
([data](review/data/tracing-steady-100k/summary.md)):

| Share of requests traced | Runs | api CPU, % of one CPU | `read` p95, ms | Tempo's CPU |
|---|---|---|---|---|
| tracing off | 5 | 73.4 (70.5-75.6) | 52.5 (49.0-55.7) | - |
| 10 % | 5 | 77.0 (75.6-77.9), **+4.9 %** | 55.5 (50.8-57.8), **+5.7 %** | 1.4 % |
| 100 % | 3 | 92.6 (91.7-99.4), +26 % | 78.1 (72.6-265.3), +49 % | 4.7 % (30.5 % in the run below) |

- **At 10 % the CPU limit is just met and the p95 limit is not** (both 5 %,
  [decision](decisions/platform.md#tracing-935-to-938)). The p95 misses it by 0.7 points, 3 ms in
  all. By the mean of the runs the CPU is at +5.4 %. Untraced runs alone differ by 7 % in CPU and
  13 % in p95, so five runs of each place the cost at about 5 % and cannot say on which side of
  the limit it is. Every one of these ten runs met the product's targets in its steady window.
- **Full sampling is for a look at a quiet system, not for a load.** In one of the three runs
  Tempo was killed at its memory limit (384 MiB); `read` p95 was then 265 ms, as its restart took
  CPU from the same four CPUs. #948 has since ended these restarts
  ([decision](decisions/platform.md#tracing-935-to-938)).
- The requests refused in these runs (at most 0.13 % of a whole run) are the in-flight bound's,
  by the api's own counter. Without tracing and at 10 % there was none after the first minute:
  they meet pods that are still cold.
- The number of runs was three of each at first. With two at 10 % close to the limit it was
  raised to five, before the later runs and whatever they would show.

**Set aside** ([steady](review/data/tracing-steady-100k-disturbed/summary.md),
[stress](review/data/tracing-stress-100k-disturbed/summary.md)): a run at 10 % that began with
Tempo still loading what the crash above had left (Tempo used 21 % of a CPU on average, 158 % at
most; api CPU 77.8 %, whole-run `read` p95 80 ms); and the first stress run, at full sampling
with one pod, in which Tempo was killed six times, used about one CPU, and no trace could be
read.

### Why more pods do not raise the throughput

`stress` in steps of 4 min, 10 % of the requests traced, the api held at 1, 2 and 4 pods, one run
of each, so no figure has a measured spread ([data](review/data/tracing-stress-100k/summary.md)).
The nodes have 400 % of CPU. "Waiting", "SQL" and "the rest" are the parts of a traced request's
time (about 300 requests a step, the refused ones among them). Connections and requests in
flight are the lab's Prometheus's
([read after the runs](review/data/tracing-stress-100k/connections.json)):

| Pods, step | Answered/s | Nodes' CPU | api | db | Waiting for a connection | SQL | The rest | ms per statement | In flight, most in a pod (bound 20) | Database connections, at most |
|---|---|---|---|---|---|---|---|---|---|---|
| 1, 1x | 51.7 | 221 % | 92 % | 58 % | 3.9 ms, 8 % | 23.6 ms | 20.0 ms | 2.2 | 8 | 27 |
| 1, 2x | 86.9 | 341 % | 172 % | 84 % | 9.8 ms, 8 % | 57.1 ms | 52.8 ms | 6.9 | 19 | 27 |
| 1, 3x | 86.9 | 344 % | 175 % | 79 % | 9.5 ms, 8 % | 60.4 ms | 55.7 ms | 9.2 | 20 | 27 |
| 2, 1x | 51.8 | 207 % | 85 % | 60 % | 2.6 ms, 8 % | 16.5 ms | 15.1 ms | 1.7 | 2 | 44 |
| 2, 2x | 99.5 | 358 % | 182 % | 95 % | 11.0 ms, 11 % | 59.5 ms | 34.3 ms | 5.3 | 12 | 49 |
| 2, 3x | 98.0 | 387 % | 196 % | 95 % | 23.8 ms, 9 % | 167.9 ms | 65.8 ms | 26.0 | 20 | 49 |
| 4, 1x | 51.3 | 220 % | 84 % | 62 % | 2.2 ms, 6 % | 17.0 ms | 14.3 ms | 1.4 | 2 | 64 |
| 4, 2x | 100.6 | 385 % | 182 % | 114 % | 28.2 ms, 12 % | 141.7 ms | 57.8 ms | 13.2 | 15 | 93 |
| 4, 3x | 108.0 | 387 % | not read | not read | 47.1 ms, 11 % | 288.4 ms | 96.5 ms | 37.3 | 20 | 95 |

- **From two pods on the limit is the nodes' CPU.** At 3x all four CPUs are in use (387 %) with
  two pods and with four. The api as a whole gets no more of it from two pods (182 % at 2x) than
  from four (182 %): a pod more shares the same CPUs. So the time of every part grows, and
  nothing else is near its limit.
- **One pod is limited by itself**: 172 to 175 % of a CPU in its two processes, which may use 200 %
  together, while the nodes still have about half a CPU. Each process runs Python code on one
  CPU at a time. That the two are the limit is a reading of these figures, not a separate test.
- **Not the connection pool.** The wait for a connection stays at 6 to 12 % of a request's time,
  at every count and step, and grows only as the rest does.
- **Not waits inside the database**: at most one session waited for a lock in any step. The
  statements take longer with more pods (5 ms at 2x with two, 13 ms with four) while the database
  uses about one CPU. This time is the api's view and includes its own wait for a CPU, so how
  much of it is PostgreSQL's is not known.
- **The refusals above the ceiling are the in-flight bound doing its work**: pods stand at 20
  requests, their bound, from 3x on.
- **The overload starves the platform too**: in the runs with two and four pods the operators of
  KEDA and CloudNativePG restarted, with four also cert-manager and metrics-server, whose
  absence is the "not read" above.
- **What follows.** On this host throughput grows with less CPU per request, not with pods,
  connections or a larger bound. A traced request at 1x makes 10 to 12 statements, which are half
  of its time: fewer of them on the busiest routes is the first thing to try. Pods on
  separate machines are not measured here.
- The ceilings with 2 and 4 pods differ from [#862's](#compose-against-kubernetes-at-100k-862)
  (115 and 96 answered a second, here 99 and 108). Those are single runs too, of an earlier
  revision, in which the overload still restarted the database (#899, #914); no restart of it
  here.

## Fewer statements per request (#952)

2 January 2027, the lab, `steady` at 1x for 10 min, tracing off, the api held at 5 pods, `100k`
(`seed100k-settled-20261220`, business date 20 December 2026), the nodes on CPUs `4-7`, k6 on
`8-9`. Before is `dccf2e5f`, after is `b16dc1f0`, which takes three to six round trips to the
database out of the busiest requests ([decision](decisions/infra.md#round-trips-of-a-request-2027-01-02-952)).
Three runs of each, in the order before, after, after, before, before, after; every one from start
state `b6f4efe4`, and all reconcile. Windows' own CPU use was not recorded.

Over the steady window (the first 60 s left out): medians, with the minimum and maximum in
brackets ([before](review/data/statements-before-100k/summary.md),
[after](review/data/statements-after-100k/summary.md)):

| | Before | After | Change |
|---|---|---|---|
| api CPU, % of one CPU | 73.6 (72.8-74.1) | 67.1 (67.0-68.2) | **-9 %** |
| db CPU, % of one CPU | 55.9 (55.4-57.6) | 50.5 (49.9-51.1) | -10 % |
| `read` p95, ms | 51.5 (51.1-51.6) | 43.8 (41.8-44.2) | **-15 %** |
| `list` p95, ms | 84.0 (82.5-85.0) | 75.4 (74.7-78.1) | -10 % |
| `ui` p95, ms | 89.7 (85.4-94.0) | 77.5 (76.1-78.2) | -14 % |
| `usage-post` p95, ms | 66.1 (65.5-69.8) | 52.8 (50.0-54.2) | -20 % |
| `write` p95, ms | 122.8 (121.9-123.6) | 117.5 (115.0-119.1) | -4 % |

- **No run after is as slow, or uses as much CPU, as any run before**, in every row. The load is
  the same: 55.8 and 56.2 requests a second.
- **All six runs meet the targets in the steady window, without an error.** Over the whole run
  0.015 to 0.092 % of the requests failed, before and after alike, all outside that window.
  The change does nothing about those.
- **Not measured:** the throughput at the ceiling. The CPU per request fell, so it should rise,
  but no `stress` run was made.

## Reconciliation (#773)

`make reconcile` ([loadtest.md](loadtest.md#reconciliation)) on `seed100k` restored and
migrated to head (lt-app, lt-worker and lt-mcp stopped), 18 December 2026, `lt-db` on
CPUs `4-7`:

| Check | Result | Seconds |
|---|---|---|
| `usage_charges` | pass | 1.6 |
| `balance_ledger` (70k prepaid accounts) | pass | 95.5 |
| `bill_totals` | pass | 0.3 |
| `line_tax` | **fail: 526 lines** | 0.1 |
| `allocations` | pass | 0.6 |
| `bill_states` | pass | 0.3 |
| `billing_outcomes` | pass | 2.3 |
| `funding_holds` | pass | 0.6 |
| `billing_digest` (run of 4 November) | pass | 0.2 |
| **Whole suite** | | **101.5 s** (116 s for the make target with the container start) |

The ledger check, one `balance_ledger_check` call per prepaid account, is 94 % of the
time (about 1.4 ms an account). A second run took 89.8 s.

**Finding.** The 526 failing lines are refunds written on 9 and 10 November, one per
billing run: their `tax_amount` is right, but their `applied_tax` amounts are binary
floats stored as JSON (`-3.0199999999999998712...` for `-3.02`), the representation #515
stopped writing on 27 November. It is legacy data in the dump, not a defect of the
current code (the `make seed` data passes every check); it is #797. Every other check
passes on the dataset.

**Repaired (#797, 2026-12-24).** Migration 0121 rounds such applied taxes to cents where
the rounded parts add up to `tax_amount` (docs/decisions/data-model.md, "Legacy float
applied taxes"). `make loadtest-restore NAME=seed100k-lab-settled-20261219` logged
`0121: 526 line(s) with float applied taxes rounded to cents` and no line left alone, and
`make reconcile` then passed every check, `line_tax` with 0 violations (126 s, the ledger
check 120 s on a loaded host).

**A planted fault.** One bill's `amount_due` raised by 0.01 by hand (triggers off), then
put back: the suite failed `bill_totals`, `bill_states` and `funding_holds` (the bill was
a prepaid purchase paid by a converted hold, which all three guard), naming that bill.

## Found and left open

- **The feed's batch insert reads about two index pages per record**, the top statement
  of every run ([results](#feed-insert-684)): time-ordered ids for the primary key's
  share are #818; the line-keyed indexes' share grows with the month's partition. At 100k
  it leaves the intake a wide margin ([usage ingestion](#usage-ingestion-789)); it is an
  input to the 1M phase (weekly partitions or memory sized to the month's indexes).
- **The feed lag is the length of a wake-up**, about 3 minutes on the 100k dataset, not
  the intake's speed: the feed is drained once per wake-up, and the rest of it is mostly
  the prepaid commands' retries ([usage ingestion](#usage-ingestion-789)). Within the
  5-minute target; a feed with its own loop would bring it down if a tighter target is
  set.
- **The first wake-up of a business date took 26 to 30 minutes** after #340: the
  once-a-date full review of every prepaid account. Fixed by #404: 6.7 to 8.7 min
  ([results](#midnight-full-review-404)).
- **The app did not bound the requests it holds.** Under overload its memory grew with
  the queue until the limit: 1,421 of 1,536 MiB at 5x, and the kill at 384 MiB in
  prod-shaped. Fixed by #341 ([results](#prod-shaped-with-the-request-bound-341)); stress
  at 5x was not rerun.
- The shake-out on a 10k dataset was skipped: the scripts were proven directly on the
  100k dataset (smoke, then the diagnostics of 12 November).
- `APP_ENV=test` in the load-test stack: the inventory is in
  [loadtest.md](loadtest.md#the-k6-scenarios-281). It changes the session cookie's
  Secure flag and the callback URL rules, not billing or the measured operations.

## Production sizing recommendation

From laptop measurements, so treat the CPU figures as a floor for what a server core
gives, not as a guarantee.

- **Today's production limits do not carry the 1x peak**: the app's 0.5 CPU answers
  about a third of it, and 384 MiB does not survive the queue.
- **For 100,000 subscribers at the approved peak: a host with 4 dedicated cores and
  8 GB RAM**, with the load-test budget as the container limits:
  - app: 4 processes, pool 15, 3 CPU, 1.5 GB. At 1x it uses 0.6 CPU on average (peaks
    of 1.5 to 2.4) and 0.5 GB; the first break is between 2x and 3x, where it needs all
    3 CPU.
  - postgres: 3 GB with `shared_buffers=1GB` and `max_connections=80`. Keep
    `shared_buffers` at a third of the container's memory or less; 2GB of 3 GB was
    killed. At 1x it uses 0.5 to 0.6 CPU on average with peaks up to 2.8.
  - worker: 1 CPU, `WORKER_MEM` 512m (0.1 CPU on average at 1x; the daily run of 100k
    accounts takes 22 min). Its memory levels off (#683): 241 to 252 MiB RSS for eight
    hours of the feed at the peak, peaks of 276 to 288 MiB in the long wake-ups
    ([worker memory](#worker-memory-683)). Today's `mem_limit: 256m` is below those
    peaks: raise it to 512m, which leaves `BssWorkerMemoryHigh` (80 %, 410 MiB) for a
    real change. The human changes the VPS.
  - mcp: 0.5 CPU, 256 MB (2 calls/s uses 0.01 CPU).
- That leaves a factor of two over the peak before any target is missed, and the daily
  run uses a quarter of its 90-minute window.
- Before going to that load in production: resolve the daily retry of unfunded renewals,
  and bound the app's in-flight requests, so that an overload queues at the proxy
  instead of ending in a kill.
