# steady (2026-12-26T14:34:54+00:00)

Verdict: **PASS**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 45000 | 24.69 | 16.9 | 43.5 | 73.0 | 0.000% | yes |
| list | 9001 | 4.94 | 32.5 | 73.4 | 112.8 | 0.000% | yes |
| write | 16453 | 9.03 | 38.4 | 105.7 | 158.2 | 0.000% | yes |
| auth | 40 | 0.02 | 77.4 | 116.1 | 125.9 | 0.000% | yes |
| ui | 17304 | 9.49 | 30.0 | 67.9 | 97.8 | 0.000% | yes |
| mcp | 3601 | 1.98 | 20.4 | 43.4 | 64.6 | 0.000% | yes |
| usage-post | 9001 | 4.94 | 25.2 | 53.7 | 75.9 | 0.000% | yes |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 51.4 | 244.9 | 2348.6 | 2591.7 | 29.8% |
| lt-app | 74.8 | 145.2 | 693.6 | 702.7 | 11.1% |
| lt-worker | 1.7 | 29.4 | 90.5 | 91.4 | 0.0% |
| lt-mcp | 1.7 | 8.7 | 147.6 | 152.3 | -0.1% |

```
{
 "thresholds (k6 exit 0)": true,
 "k6 summary collected": true,
 "requests": 100403,
 "error_rate": 0,
 "all endpoint groups measured": true,
 "no dropped iterations": true,
 "reconciles": true
}
```

Top statements:
```
30|24785.9|826.20|0|SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_id = c.id) OR p.termi
30|14027.1|467.57|0|SELECT c.id, c.billing_account_id, s.required FROM prepaid_command c LEFT JOIN funded_interval f ON f.id = (c.request->>$4)::uuid LEFT JOIN product p ON p.id =
5818|11956.1|2.06|5818|SELECT balance_ledger_check(acct)
96761|11402.2|0.12|96761|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
30|11160.9|372.03|0|SELECT e.id, e.action, e.business_date, e.product_id, e.billing_account_id, p.name FROM prepaid_lifecycle_event e JOIN product_order o ON o.id = e.product_order
9001|10839.7|1.20|9001|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
30|8199.1|273.30|0|SELECT DISTINCT ON (c.id) c.id, c.billing_account_id, f.product_id, p.name, s.required - s.available AS shortfall, a.currency FROM prepaid_funding_shortfall s J
1771|7204.3|4.07|37191|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
16782|7064.8|0.42|69887|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
30|6353.8|211.79|0|SELECT g.id, g.product_id, g.billing_account_id, upper(g.period) AS due FROM funded_interval g JOIN product p ON p.id = g.product_id JOIN billing_account a ON a
6364|5795.4|0.91|6364|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
3593|5441.5|1.51|3593|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
30|5310.4|177.01|0|SELECT DISTINCT p.billing_account_id AS id FROM product p JOIN billing_account a ON a.id = p.billing_account_id WHERE p.dunning_suspended AND p.status = $2 AND
9001|5065.8|0.56|9001|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6,
24234|4907.4|0.20|24234|INSERT INTO event (id, api, event_type, resource, resource_id, occurred_at, payload, operator, request_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
13846|4861.1|0.35|77969|SELECT * FROM "product_order_item" WHERE id = ANY($1)
34352|4705.5|0.14|95054|SELECT * FROM "billing_account" WHERE id = ANY($1)
5818|4674.5|0.80|5818|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
1810|4449.0|2.46|38010|SELECT * FROM usage_record WHERE "product_id" = $1 ORDER BY event_at DESC, id OFFSET $2 LIMIT $3
11500|4231.8|0.37|11500|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)

```
