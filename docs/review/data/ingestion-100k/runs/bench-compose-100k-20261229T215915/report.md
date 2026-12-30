# Usage ingestion at 70.0 records/s

Run manifest: `loadtest/out/bench-compose-100k-20261229T215915/manifest.json`; 60.0 min from 2026-12-29T22:03:46+00:00.

| | |
|---|---|
| Offered | 70.0 records/s |
| Stored | 256568 records, 71.3 records/s |
| Made / dropped by the stub | 256581 / 0 |
| Queued at most / at the end | 4641 / 13 |
| Lag p50 / p95 / max / last (s) | {'p50': 34.8, 'p95': 62.9, 'max': 66.7, 'last': 0.2} |
| Backlog records / drained after (s) | 0 / None |
| Wake-ups | {'count': 56, 'median_seconds': 4.0, 'p95_seconds': 5.3, 'prepaid_commands_median_seconds': 2.3, 'prepaid_commands_share': 0.604} |
| Containers | {'lt-worker': {'cpu_avg': 1.1, 'cpu_p95': 10.9, 'mem_max_mb': 110.6}, 'lt-db': {'cpu_avg': 8.7, 'cpu_p95': 62.7, 'mem_max_mb': 2024.4}} |
| Integrity | {'records': 256581, 'distinct_ids': 256581, 'highest_sequence': 256580, 'stored_per_worker_log': 256568, 'pass': True} |
| Reconcile | pass |

## Database

```
{
  "blocks_read": 7913,
  "blocks_hit": 119150149,
  "hit_ratio": 0.9999,
  "tuples_inserted": 256630,
  "commits": 20248,
  "blocks_read_per_record": 0.03,
  "usage_index_reads": {
    "usage_record_y2026m11_network_record_id_event_date_key": 4
  },
  "usage_partitions_after": {
    "usage_record_y2026m11": {
      "heap_mb": 1232.4,
      "indexes_mb": 1150.0
    },
    "usage_record_y2026m12": {
      "heap_mb": 46.6,
      "indexes_mb": 67.0
    }
  }
}
```

## Per 5 minutes

| From minute | Stored/s | Max lag s |
|---|---|---|
| 0.0 | 87.5 | 66.7 |
| 5.0 | 70.1 | 64.1 |
| 10.0 | 68.2 | 62.9 |
| 15.0 | 70.0 | 62.8 |
| 20.0 | 70.0 | 63.0 |
| 25.0 | 70.0 | 62.8 |
| 30.0 | 70.0 | 63.5 |
| 35.0 | 70.0 | 63.1 |
| 40.0 | 67.0 | 63.2 |
| 45.0 | 73.8 | 63.0 |
| 50.0 | 70.0 | 63.5 |
| 55.0 | 71.4 | 63.2 |

## Top statements

| Calls | Total ms | Mean ms | Rows | Blocks read | Query |
|---|---|---|---|---|---|
| 57 | 48041.6 | 842.83 | 0 | 0 | `SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_i` |
| 527 | 35479.6 | 67.32 | 256581 | 0 | `INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing` |
| 57 | 18336.8 | 321.70 | 0 | 0 | `SELECT c.id, c.billing_account_id, s.required FROM prepaid_command c LEFT JOIN funded_interval f ON f.id = (c.request->>$4)::uuid LEFT JOIN ` |
| 57 | 15487.4 | 271.71 | 0 | 777 | `SELECT e.id, e.action, e.business_date, e.product_id, e.billing_account_id, p.name FROM prepaid_lifecycle_event e JOIN product_order o ON o.` |
| 57 | 10124.0 | 177.61 | 0 | 0 | `SELECT DISTINCT ON (c.id) c.id, c.billing_account_id, f.product_id, p.name, s.required - s.available AS shortfall, a.currency FROM prepaid_f` |
| 57 | 9048.6 | 158.75 | 0 | 0 | `SELECT g.id, g.product_id, g.billing_account_id, upper(g.period) AS due FROM funded_interval g JOIN product p ON p.id = g.product_id JOIN bi` |
| 527 | 7042.6 | 13.36 | 256581 | 2539 | `SELECT i.n, m.product_id, m.billing_account_id FROM unnest($1::int[], $2::text[], $3::text[], $4::date[]) AS i(n, msisdn, imsi, day) CROSS J` |
| 57 | 6728.8 | 118.05 | 0 | 0 | `SELECT DISTINCT p.billing_account_id AS id FROM product p JOIN billing_account a ON a.id = p.billing_account_id WHERE p.dunning_suspended AN` |
| 11400 | 4059.5 | 0.36 | 11400 | 1527 | `UPDATE notification_message SET state = 'completed', try_times = try_times + 1, send_time = COALESCE(send_time, $1), send_time_complete = $2` |
| 57 | 2097.4 | 36.80 | 0 | 0 | `SELECT s.*, a.currency FROM dunning_step s JOIN billing_account a ON a.id = s.billing_account_id WHERE s.taken_at >= $1 AND (s.step IN ($2, ` |
