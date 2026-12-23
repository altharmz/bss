# steady (2026-12-23T02:40:22+00:00)

Verdict: **PASS**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 45001 | 24.7 | 16.5 | 40.7 | 69.0 | 0.000% | yes |
| list | 9001 | 4.94 | 32.9 | 71.6 | 108.5 | 0.000% | yes |
| write | 16077 | 8.82 | 37.0 | 85.1 | 125.3 | 0.000% | yes |
| auth | 40 | 0.02 | 70.3 | 120.1 | 232.9 | 0.000% | yes |
| ui | 17712 | 9.72 | 31.7 | 73.6 | 107.2 | 0.000% | yes |
| mcp | 3601 | 1.98 | 21.7 | 46.1 | 68.2 | 0.000% | yes |
| usage-post | 9001 | 4.94 | 28.2 | 57.7 | 84.4 | 0.000% | yes |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 51.0 | 104.9 | 1003.0 | 1158.1 | 56.1% |
| lt-app | 76.2 | 133.8 | 592.6 | 598.2 | 5.3% |
| lt-worker | 5.5 | 43.2 | 93.5 | 94.7 | 1.4% |
| lt-mcp | 1.5 | 2.4 | 141.6 | 142.2 | 0.0% |

```
{
 "thresholds (k6 exit 0)": true,
 "k6 summary collected": true,
 "requests": 100436,
 "error_rate": 0,
 "all endpoint groups measured": true,
 "no dropped iterations": true,
 "reconciles": true
}
```

Top statements:
```
1825|13116.3|7.19|38325|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
96794|11450.7|0.12|96794|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
9001|11280.5|1.25|9001|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
5860|10375.1|1.77|5860|SELECT balance_ledger_check(acct)
48737|6697.6|0.14|48737|SELECT * FROM funded_interval WHERE product_id = $1 ORDER BY lower(period) DESC, authorized_at DESC, supersedes_interval_id IS NULL, id DESC LIMIT 1
46950|5657.7|0.12|46950|SELECT * FROM billing_account WHERE id = $1 FOR UPDATE
16938|5367.5|0.32|71373|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4) 
5896|5246.9|0.89|5896|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
7730|5131.1|0.66|7730|SELECT product_offering_on($1, $2) AS id
3653|4806.5|1.32|3653|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
36514|4521.0|0.12|42035|SELECT * FROM product WHERE billing_account_id = $1 AND parent_product_id IS NULL AND bundle_product_id IS NULL AND status NOT IN ($2, $3, $4) AND termination_d
5860|4490.3|0.77|5860|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
9001|4418.0|0.49|9001|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6, 
31866|4142.4|0.13|95103|SELECT * FROM "billing_account" WHERE id = ANY($1)
2483|4007.2|1.61|2797|SELECT p.*, o.id AS offering_id, o.name AS offering_name, o.code AS offering_code, o.details AS offering_details, s.id AS specification_id, s.name AS specificat
39803|3391.8|0.09|157475|SELECT * FROM "customer" WHERE id = ANY($1)
11447|3286.2|0.29|11447|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4) 
28351|3156.2|0.11|28351|SELECT * FROM "billing_account" WHERE id = $1
2865|2940.1|1.03|60165|SELECT * FROM "billing_account" ORDER BY created_at, id OFFSET $1 LIMIT $2
1795|2881.3|1.61|37695|WITH page AS (SELECT id, created_at, $3 AS inventory FROM product UNION ALL SELECT id, created_at, $4 FROM inventory_product ORDER BY created_at, id OFFSET $1 L

```
