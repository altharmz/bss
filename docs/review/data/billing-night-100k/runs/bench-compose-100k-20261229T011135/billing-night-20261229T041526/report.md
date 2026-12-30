# billing-night (2026-12-29T01:18:58+00:00)

Verdict: **PASS**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 36001 | 4.98 | 16.2 | 36.0 | 52.6 | 0.000% | yes |
| list | 7201 | 1.0 | 34.1 | 70.7 | 104.6 | 0.000% | yes |
| write | 12889 | 1.78 | 34.0 | 97.1 | 122.1 | 0.000% | yes |
| auth | 24 | 0.0 | 91.9 | 127.7 | 148.3 | 0.000% | yes |
| ui | 14053 | 1.94 | 28.8 | 60.0 | 85.4 | 0.000% | yes |
| mcp | 2881 | 0.4 | 22.9 | 45.1 | 64.7 | 0.000% | yes |
| usage-post | 7200 | 1.0 | 28.5 | 50.3 | 66.7 | 0.000% | yes |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 31.8 | 288.8 | 2461.2 | 2699.3 | -2.2% |
| lt-app | 15.7 | 42.5 | 548.3 | 554.6 | 1.7% |
| lt-worker | 10.8 | 53.7 | 103.9 | 110.3 | 7.0% |
| lt-mcp | 0.3 | 6.9 | 139.7 | 140.5 | 0.1% |

```
{
 "thresholds (k6 exit 0)": true,
 "k6 summary collected": true,
 "requests": 80254,
 "error_rate": 0,
 "all endpoint groups measured": true,
 "no dropped iterations": true,
 "run < 90 min": true,
 "reconciles": true
}
```

Billing night:
```
{
 "run_date": "2026-11-05",
 "run_started": "2026-12-29T01:20:29.017924+00:00",
 "status": "completed",
 "members": "100000",
 "ok": "100000",
 "failed": "0",
 "run_seconds": 1645.6,
 "run_finished": "2026-12-29T01:47:54.597323+00:00",
 "dump_seconds": 92.1,
 "dump_started": "2026-12-29T03:07:05+00:00",
 "latency_during_run": {
  "usage-post": {
   "count": 1645,
   "p95": 51.6,
   "p99": 64.5
  },
  "list": {
   "count": 1645,
   "p95": 78.8,
   "p99": 176.4
  },
  "read": {
   "count": 8225,
   "p95": 39.4,
   "p99": 56.2
  },
  "write": {
   "count": 2897,
   "p95": 106.5,
   "p99": 126.6
  },
  "ui": {
   "count": 3082,
   "p95": 64.9,
   "p99": 90.2
  },
  "mcp": {
   "count": 658,
   "p95": 49.7,
   "p99": 70.9
  }
 }
}
```

Top statements:
```
88|148650.6|1689.21|250|SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_id = c.id) OR p.termi
100000|52170.8|0.52|100000|INSERT INTO billing_run_account (run_id, billing_account_id, status, error, waits_for_run_id, finished_at) VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (run_id,
1|38572.8|38572.83|6781880|COPY public.usage_record_y2026m11 (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id
88|33285.7|378.25|0|SELECT c.id, c.billing_account_id, s.required FROM prepaid_command c LEFT JOIN funded_interval f ON f.id = (c.request->>$4)::uuid LEFT JOIN product p ON p.id =
88|19514.3|221.75|0|SELECT e.id, e.action, e.business_date, e.product_id, e.billing_account_id, p.name FROM prepaid_lifecycle_event e JOIN product_order o ON o.id = e.product_order
100000|19466.9|0.19|114978|SELECT p.id, p.product_offering_id, p.status, p.start_date, p.termination_date, p.terminated_by_item_id IS NULL OR coalesce(t.completion_date < $1, $3) AS termi
88|18352.6|208.55|0|SELECT DISTINCT ON (c.id) c.id, c.billing_account_id, f.product_id, p.name, s.required - s.available AS shortfall, a.currency FROM prepaid_funding_shortfall s J
107166|16523.0|0.15|184519|SELECT p.id, p.received_at, p.amount, coalesce((SELECT sum(amount) FROM bill_allocation WHERE payment_id = p.id), $2) + coalesce((SELECT sum(amount) FROM refund
88|16331.3|185.58|0|SELECT g.id, g.product_id, g.billing_account_id, upper(g.period) AS due FROM funded_interval g JOIN product p ON p.id = g.product_id JOIN billing_account a ON a
107166|15614.8|0.15|117545|SELECT b.id, b.bill_date, b.amount_due, b.state, coalesce((SELECT sum(amount) FROM bill_allocation WHERE customer_bill_id = b.id), $2) AS allocated, coalesce((S
88|15078.4|171.35|0|SELECT DISTINCT p.billing_account_id AS id FROM product p JOIN billing_account a ON a.id = p.billing_account_id WHERE p.dunning_suspended AND p.status = $2 AND
1353|13004.6|9.61|28413|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
100610|12935.8|0.13|133904|SELECT a.*, r.run_date FROM applied_customer_billing_rate a JOIN billing_run r ON r.id = a.billing_run_id WHERE a.billing_account_id = $1 ORDER BY lower(a.perio
5773|11067.8|1.92|5773|SELECT balance_ledger_check(acct)
202|10346.3|51.22|59473|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
100000|9878.6|0.10|99999|DELETE FROM billing_run_queue q WHERE q.run_id = $1 AND q.billing_account_id = ( SELECT billing_account_id FROM billing_run_queue WHERE run_id = $1 AND billing_
110187|9543.4|0.09|110187|SELECT id, currency, bill_cycle_day, details, rating_type FROM billing_account WHERE id = $1 FOR UPDATE
100001|9140.0|0.09|100001|SELECT id, run_date, attempt, started_at FROM billing_run WHERE kind = $2 AND id = $1 AND status = $3 FOR KEY SHARE
7200|8969.0|1.25|7200|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
77347|8498.4|0.11|77347|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A

```
