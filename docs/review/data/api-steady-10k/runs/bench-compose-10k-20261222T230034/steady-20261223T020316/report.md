# steady (2026-12-22T23:12:48+00:00)

Verdict: **PASS**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 45000 | 24.75 | 18.9 | 48.6 | 81.0 | 0.000% | yes |
| list | 9001 | 4.95 | 37.9 | 84.6 | 127.8 | 0.000% | yes |
| write | 16341 | 8.99 | 41.0 | 99.5 | 149.4 | 0.000% | yes |
| auth | 40 | 0.02 | 77.9 | 150.2 | 178.8 | 0.000% | yes |
| ui | 17431 | 9.59 | 36.9 | 87.1 | 127.3 | 0.000% | yes |
| mcp | 3601 | 1.98 | 25.3 | 56.0 | 84.8 | 0.000% | yes |
| usage-post | 9000 | 4.95 | 32.9 | 66.3 | 104.4 | 0.000% | yes |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 49.1 | 116.2 | 2064.1 | 2150.4 | 20.2% |
| lt-app | 85.1 | 128.1 | 606.4 | 614.4 | 10.5% |
| lt-worker | 2.4 | 48.2 | 93.0 | 93.8 | -0.0% |
| lt-mcp | 2.0 | 12.1 | 138.7 | 139.3 | 0.0% |

```
{
 "thresholds (k6 exit 0)": true,
 "k6 summary collected": true,
 "requests": 100417,
 "error_rate": 0,
 "all endpoint groups measured": true,
 "no dropped iterations": true,
 "reconciles": true
}
```

Top statements:
```
1850|14767.5|7.98|38850|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
9000|12582.2|1.40|9000|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
96775|12401.2|0.13|96775|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
5791|12229.1|2.11|5791|SELECT balance_ledger_check(acct)
6002|6249.1|1.04|6002|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
16757|6247.2|0.37|70603|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4) 
7727|5807.3|0.75|7727|SELECT product_offering_on($1, $2) AS id
3569|5583.5|1.56|3569|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
5791|5091.2|0.88|5791|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
9001|5087.6|0.57|9001|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6, 
2452|4749.4|1.94|2785|SELECT p.*, o.id AS offering_id, o.name AS offering_name, o.code AS offering_code, o.details AS offering_details, s.id AS specification_id, s.name AS specificat
32115|4741.0|0.15|96394|SELECT * FROM "billing_account" WHERE id = ANY($1)
11359|3865.7|0.34|11359|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4) 
39871|3832.8|0.10|157996|SELECT * FROM "customer" WHERE id = ANY($1)
28108|3503.3|0.12|28108|SELECT * FROM "billing_account" WHERE id = $1
2834|3224.9|1.14|59514|SELECT * FROM "billing_account" ORDER BY created_at, id OFFSET $1 LIMIT $2
1831|3185.9|1.74|38451|WITH page AS (SELECT id, created_at, $3 AS inventory FROM product UNION ALL SELECT id, created_at, $4 FROM inventory_product ORDER BY created_at, id OFFSET $1 L
21633|2986.6|0.14|21633|SELECT * FROM billing_account WHERE id = $1 FOR UPDATE
19582|2978.9|0.15|19582|SELECT * FROM funded_interval WHERE product_id = $1 ORDER BY lower(period) DESC, authorized_at DESC, supersedes_interval_id IS NULL, id DESC LIMIT 1
96775|2935.4|0.03|1104|UPDATE app_session SET last_seen_at = $1 WHERE token_hash = $2 AND last_seen_at < $3

```
