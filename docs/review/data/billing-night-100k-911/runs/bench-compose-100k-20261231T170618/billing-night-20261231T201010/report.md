# billing-night (2026-12-31T17:13:42+00:00)

Verdict: **PASS**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 36001 | 4.99 | 15.3 | 33.6 | 50.3 | 0.000% | yes |
| list | 7201 | 1.0 | 31.8 | 65.1 | 100.5 | 0.000% | yes |
| write | 12961 | 1.8 | 31.1 | 89.4 | 114.1 | 0.000% | yes |
| auth | 24 | 0.0 | 56.6 | 89.6 | 98.9 | 0.000% | yes |
| ui | 13885 | 1.92 | 26.4 | 55.7 | 76.3 | 0.000% | yes |
| mcp | 2881 | 0.4 | 21.5 | 48.3 | 64.3 | 0.000% | yes |
| usage-post | 7201 | 1.0 | 26.6 | 50.0 | 68.1 | 0.000% | yes |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 33.7 | 275.0 | 2347.6 | 2633.7 | 27.9% |
| lt-app | 14.4 | 43.8 | 545.8 | 548.8 | 1.3% |
| lt-worker | 9.6 | 45.9 | 105.2 | 111.2 | 5.3% |
| lt-mcp | 0.9 | 7.7 | 143.8 | 148.4 | 0.1% |

```
{
 "thresholds (k6 exit 0)": true,
 "k6 summary collected": true,
 "requests": 80159,
 "error_rate": 0,
 "all endpoint groups measured": true,
 "no dropped iterations": true,
 "feed lag < 5 min": true,
 "run < 90 min": true,
 "reconciles": true
}
```

Billing night:
```
{
 "run_date": "2026-11-05",
 "run_started": "2026-12-31T17:15:08.264917+00:00",
 "status": "completed",
 "members": "100000",
 "ok": "100000",
 "failed": "0",
 "run_seconds": 1605.6,
 "run_finished": "2026-12-31T17:41:53.912392+00:00",
 "dump_seconds": 86.2,
 "dump_started": "2026-12-31T19:01:34+00:00",
 "latency_during_run": {
  "usage-post": {
   "count": 1605,
   "p95": 54.5,
   "p99": 69.4
  },
  "write": {
   "count": 2897,
   "p95": 99.7,
   "p99": 120.5
  },
  "read": {
   "count": 8025,
   "p95": 37.0,
   "p99": 54.4
  },
  "list": {
   "count": 1605,
   "p95": 73.9,
   "p99": 116.6
  },
  "ui": {
   "count": 3092,
   "p95": 63.1,
   "p99": 82.4
  },
  "mcp": {
   "count": 642,
   "p95": 52.6,
   "p99": 64.9
  }
 }
}
```

Top statements:
```
113|167421.4|1481.61|570|SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_id = c.id) OR p.termi
100000|49207.7|0.49|100000|INSERT INTO billing_run_account (run_id, billing_account_id, status, error, waits_for_run_id, finished_at) VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (run_id,
113|39966.2|353.68|0|SELECT c.id, c.billing_account_id, s.required FROM prepaid_command c LEFT JOIN funded_interval f ON f.id = (c.request->>$4)::uuid LEFT JOIN product p ON p.id =
1|37497.3|37497.31|6781880|COPY public.usage_record_y2026m11 (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id
113|23684.7|209.60|0|SELECT e.id, e.action, e.business_date, e.product_id, e.billing_account_id, p.name FROM prepaid_lifecycle_event e JOIN product_order o ON o.id = e.product_order
113|21159.4|187.25|0|SELECT DISTINCT ON (c.id) c.id, c.billing_account_id, f.product_id, p.name, s.required - s.available AS shortfall, a.currency FROM prepaid_funding_shortfall s J
113|18746.7|165.90|0|SELECT g.id, g.product_id, g.billing_account_id, upper(g.period) AS due FROM funded_interval g JOIN product p ON p.id = g.product_id JOIN billing_account a ON a
100000|17584.5|0.18|114978|SELECT p.id, p.product_offering_id, p.status, p.start_date, p.termination_date, p.terminated_by_item_id IS NULL OR coalesce(t.completion_date < $1, $3) AS termi
113|17206.9|152.27|0|SELECT DISTINCT p.billing_account_id AS id FROM product p JOIN billing_account a ON a.id = p.billing_account_id WHERE p.dunning_suspended AND p.status = $2 AND
108223|15307.0|0.14|194225|SELECT p.id, p.received_at, p.amount, coalesce((SELECT sum(amount) FROM bill_allocation WHERE payment_id = p.id), $2) + coalesce((SELECT sum(amount) FROM refund
108223|14356.9|0.13|121393|SELECT b.id, b.bill_date, b.amount_due, b.state, coalesce((SELECT sum(amount) FROM bill_allocation WHERE customer_bill_id = b.id), $2) AS allocated, coalesce((S
100591|12141.3|0.12|133856|SELECT a.*, r.run_date FROM applied_customer_billing_rate a JOIN billing_run r ON r.id = a.billing_run_id WHERE a.billing_account_id = $1 ORDER BY lower(a.perio
1448|10953.8|7.56|30408|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
226|9619.0|42.56|59214|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
5765|9277.3|1.61|5765|SELECT balance_ledger_check(acct)
111131|9200.0|0.08|111131|SELECT id, currency, bill_cycle_day, details, rating_type FROM billing_account WHERE id = $1 FOR UPDATE
100000|9039.5|0.09|99999|DELETE FROM billing_run_queue q WHERE q.run_id = $1 AND q.billing_account_id = ( SELECT billing_account_id FROM billing_run_queue WHERE run_id = $1 AND billing_
100001|8723.4|0.09|100001|SELECT id, run_date, attempt, started_at FROM billing_run WHERE kind = $2 AND id = $1 AND status = $3 FOR KEY SHARE
7201|8294.0|1.15|7201|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
22600|8264.2|0.37|22600|UPDATE notification_message SET scheduled_send_time = $1, next_attempt_at = $2 WHERE id = $3 RETURNING *

```
