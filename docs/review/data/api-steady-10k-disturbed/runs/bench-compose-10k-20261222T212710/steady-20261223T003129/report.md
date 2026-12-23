# steady (2026-12-22T21:43:30+00:00)

Verdict: **FAIL**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 45001 | 24.68 | 34.8 | 138.8 | 354.1 | 0.222% | no |
| list | 9001 | 4.94 | 68.8 | 203.0 | 496.9 | 0.189% | no |
| write | 16188 | 8.88 | 72.1 | 245.6 | 649.9 | 0.099% | yes |
| auth | 40 | 0.02 | 130.6 | 312.8 | 391.5 | 0.000% | yes |
| ui | 17379 | 9.53 | 70.3 | 209.5 | 394.6 | 0.017% | yes |
| mcp | 3600 | 1.97 | 44.2 | 129.0 | 302.2 | 0.000% | yes |
| usage-post | 9001 | 4.94 | 56.6 | 167.0 | 503.0 | 0.133% | no |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 86.4 | 234.8 | 2401.6 | 2563.1 | 34.0% |
| lt-app | 137.1 | 263.9 | 701.8 | 713.8 | 15.4% |
| lt-worker | 3.9 | 44.8 | 93.3 | 94.1 | 0.9% |
| lt-mcp | 3.2 | 12.3 | 138.6 | 139.2 | 0.1% |

```
{
 "thresholds (k6 exit 0)": false,
 "k6 summary collected": true,
 "requests": 100213,
 "error_rate": 0.00148,
 "all endpoint groups measured": true,
 "no dropped iterations": false,
 "reconciles": true
}
```

Top statements:
```
5890|55387.1|9.40|5890|SELECT balance_ledger_check(acct)
8989|31966.1|3.56|8989|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
1811|31530.7|17.41|38031|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
96424|20472.4|0.21|96424|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
5890|18565.3|3.15|5890|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
3673|17184.3|4.68|3673|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
16829|14600.8|0.87|70067|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4) 
5804|14286.9|2.46|5804|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
7506|12390.7|1.65|7506|SELECT product_offering_on($1, $2) AS id
2448|11806.3|4.82|2733|SELECT p.*, o.id AS offering_id, o.name AS offering_name, o.code AS offering_code, o.details AS offering_details, s.id AS specification_id, s.name AS specificat
8979|11134.4|1.24|8979|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6, 
32031|10191.0|0.32|95327|SELECT * FROM "billing_account" WHERE id = ANY($1)
11278|10056.4|0.89|11278|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4) 
1809|8322.7|4.60|37989|WITH page AS (SELECT id, created_at, $3 AS inventory FROM product UNION ALL SELECT id, created_at, $4 FROM inventory_product ORDER BY created_at, id OFFSET $1 L
39881|7670.4|0.19|156415|SELECT * FROM "customer" WHERE id = ANY($1)
2802|7238.3|2.58|58842|SELECT * FROM "billing_account" ORDER BY created_at, id OFFSET $1 LIMIT $2
11593|6090.5|0.53|93648|WITH rates AS MATERIALIZED ( SELECT customer_bill_id, amount, applied_tax FROM applied_customer_billing_rate WHERE customer_bill_id = ANY($1) ), net AS ( SELECT
5991|6013.5|1.00|5991|UPDATE product_order SET state = $1, completion_date = coalesce($2, completion_date) WHERE id = $3 RETURNING *
28014|5968.1|0.21|28014|SELECT * FROM "billing_account" WHERE id = $1
1797|5903.1|3.28|1797|INSERT INTO number_assignment (subscriber_number_id, resource_specification_id, product_id, assigned_by_item_id, effective_from, released_on, ended_by_item_id, 

```
