# steady (2026-12-26T09:54:43+00:00)

Verdict: **FAIL**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 45001 | 24.66 | 25.5 | 427.3 | 1277.8 | 1.576% | no |
| list | 9001 | 4.93 | 50.7 | 549.7 | 1660.5 | 1.311% | no |
| write | 16150 | 8.85 | 56.3 | 677.0 | 2549.3 | 0.755% | no |
| auth | 40 | 0.02 | 89.0 | 179.7 | 286.0 | 0.000% | yes |
| ui | 17231 | 9.44 | 48.3 | 398.8 | 1272.0 | 0.923% | no |
| mcp | 3600 | 1.97 | 33.4 | 352.1 | 1125.3 | 0.000% | yes |
| usage-post | 9001 | 4.93 | 37.0 | 475.6 | 1417.9 | 1.167% | no |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 76.9 | 266.5 | 2549.2 | 2761.7 | 11.2% |
| lt-app | 117.7 | 401.7 | 653.0 | 666.6 | 10.5% |
| lt-worker | 1.8 | 44.8 | 90.5 | 91.4 | 0.2% |
| lt-mcp | 2.8 | 28.0 | 149.6 | 150.3 | -0.0% |

```
{
 "thresholds (k6 exit 0)": false,
 "k6 summary collected": true,
 "requests": 100027,
 "error_rate": 0.01213,
 "all endpoint groups measured": true,
 "no dropped iterations": false,
 "reconciles": true
}
```

Top statements:
```
5807|65261.8|11.24|5807|SELECT balance_ledger_check(acct)
29|56371.3|1943.84|0|SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_id = c.id) OR p.termi
8896|52258.1|5.87|8896|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
29|43239.5|1491.02|0|SELECT c.id, c.billing_account_id, s.required FROM prepaid_command c LEFT JOIN funded_interval f ON f.id = (c.request->>$4)::uuid LEFT JOIN product p ON p.id =
1784|38303.9|21.47|37464|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
16499|33709.9|2.04|68920|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
95173|30114.3|0.32|95173|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
3560|29479.1|8.28|3560|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
29|27089.2|934.11|0|SELECT DISTINCT p.billing_account_id AS id FROM product p JOIN billing_account a ON a.id = p.billing_account_id WHERE p.dunning_suspended AND p.status = $2 AND
5807|26358.9|4.54|5807|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
6128|23528.7|3.84|6128|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
23594|22014.7|0.93|23594|INSERT INTO event (id, api, event_type, resource, resource_id, occurred_at, payload, operator, request_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
11257|21694.4|1.93|11257|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
13614|18230.4|1.34|76023|SELECT * FROM "product_order_item" WHERE id = ANY($1)
33765|17596.9|0.52|93964|SELECT * FROM "billing_account" WHERE id = ANY($1)
8871|17324.4|1.95|8871|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6,
8054|16652.6|2.07|8054|EXISTS ( SELECT FROM funding_hold h WHERE h.billing_account_id = NEW.billing_account_id AND h.amount <> coalesce((SELECT sum(s.amount) FROM funding_hold_source
28|16150.0|576.78|0|SELECT e.id, e.action, e.business_date, e.product_id, e.billing_account_id, p.name FROM prepaid_lifecycle_event e JOIN product_order o ON o.id = e.product_order
29|15603.8|538.06|0|SELECT DISTINCT ON (c.id) c.id, c.billing_account_id, f.product_id, p.name, s.required - s.available AS shortfall, a.currency FROM prepaid_funding_shortfall s J
7598|15579.5|2.05|123560|SELECT p.id, p.received_at, p.amount, coalesce((SELECT sum(amount) FROM bill_allocation WHERE payment_id = p.id), $2) + coalesce((SELECT sum(amount) FROM refund

```
