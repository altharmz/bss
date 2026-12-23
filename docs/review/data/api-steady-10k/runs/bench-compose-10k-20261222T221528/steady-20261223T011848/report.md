# steady (2026-12-22T22:28:58+00:00)

Verdict: **PASS**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 45001 | 24.66 | 19.1 | 54.6 | 102.2 | 0.002% | yes |
| list | 9001 | 4.93 | 37.4 | 89.2 | 138.1 | 0.000% | yes |
| write | 16036 | 8.79 | 42.2 | 107.4 | 178.4 | 0.000% | yes |
| auth | 40 | 0.02 | 80.6 | 146.0 | 156.9 | 0.000% | yes |
| ui | 17460 | 9.57 | 36.1 | 88.0 | 140.4 | 0.000% | yes |
| mcp | 3601 | 1.97 | 23.6 | 53.7 | 85.5 | 0.000% | yes |
| usage-post | 9001 | 4.93 | 33.4 | 74.9 | 123.5 | 0.011% | yes |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 53.1 | 157.2 | 2168.1 | 2254.8 | 20.1% |
| lt-app | 86.5 | 173.1 | 639.3 | 647.2 | 9.6% |
| lt-worker | 2.4 | 46.8 | 92.7 | 93.5 | 0.4% |
| lt-mcp | 1.6 | 4.1 | 147.2 | 147.8 | -0.0% |

```
{
 "thresholds (k6 exit 0)": true,
 "k6 summary collected": true,
 "requests": 100143,
 "error_rate": 2e-05,
 "all endpoint groups measured": true,
 "no dropped iterations": true,
 "reconciles": true
}
```

Top statements:
```
1773|14842.4|8.37|37233|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
5898|14811.9|2.51|5898|SELECT balance_ledger_check(acct)
9000|12514.4|1.39|9000|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
96499|12297.6|0.13|96499|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
16810|6492.6|0.39|71967|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4) 
5818|6456.7|1.11|5818|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
3584|5910.0|1.65|3584|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
7779|5767.0|0.74|7779|SELECT product_offering_on($1, $2) AS id
5898|5592.8|0.95|5898|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
9000|5204.7|0.58|9000|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6, 
2455|5043.4|2.05|2790|SELECT p.*, o.id AS offering_id, o.name AS offering_name, o.code AS offering_code, o.details AS offering_details, s.id AS specification_id, s.name AS specificat
32144|4720.4|0.15|94753|SELECT * FROM "billing_account" WHERE id = ANY($1)
39954|4044.4|0.10|157720|SELECT * FROM "customer" WHERE id = ANY($1)
11359|3844.4|0.34|11359|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4) 
27980|3536.8|0.13|27980|SELECT * FROM "billing_account" WHERE id = $1
2903|3314.7|1.14|60963|SELECT * FROM "billing_account" ORDER BY created_at, id OFFSET $1 LIMIT $2
20224|3149.7|0.16|20224|SELECT * FROM funded_interval WHERE product_id = $1 ORDER BY lower(period) DESC, authorized_at DESC, supersedes_interval_id IS NULL, id DESC LIMIT 1
1809|3144.2|1.74|37989|WITH page AS (SELECT id, created_at, $3 AS inventory FROM product UNION ALL SELECT id, created_at, $4 FROM inventory_product ORDER BY created_at, id OFFSET $1 L
22173|3064.3|0.14|22173|SELECT * FROM billing_account WHERE id = $1 FOR UPDATE
96499|2846.9|0.03|1110|UPDATE app_session SET last_seen_at = $1 WHERE token_hash = $2 AND last_seen_at < $3

```
