# steady (2026-12-26T08:58:36+00:00)

Verdict: **FAIL**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 45001 | 24.68 | 23.3 | 164.5 | 622.7 | 0.440% | no |
| list | 9001 | 4.94 | 49.0 | 240.4 | 750.8 | 0.511% | no |
| write | 16317 | 8.95 | 50.3 | 280.2 | 975.7 | 0.294% | no |
| auth | 40 | 0.02 | 96.8 | 230.3 | 249.6 | 0.000% | yes |
| ui | 17483 | 9.59 | 42.4 | 180.8 | 516.3 | 0.183% | no |
| mcp | 3600 | 1.97 | 35.7 | 185.9 | 558.2 | 0.000% | yes |
| usage-post | 9001 | 4.94 | 36.5 | 173.8 | 639.9 | 0.344% | no |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 69.5 | 241.6 | 2696.2 | 2763.8 | 4.2% |
| lt-app | 105.0 | 279.8 | 684.8 | 693.9 | 8.6% |
| lt-worker | 2.2 | 35.6 | 90.2 | 94.1 | 0.2% |
| lt-mcp | 2.6 | 9.9 | 141.1 | 142.0 | 0.9% |

```
{
 "thresholds (k6 exit 0)": false,
 "k6 summary collected": true,
 "requests": 100446,
 "error_rate": 0.00353,
 "all endpoint groups measured": true,
 "no dropped iterations": false,
 "reconciles": true
}
```

Top statements:
```
30|43679.6|1455.99|0|SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_id = c.id) OR p.termi
5851|27650.9|4.73|5851|SELECT balance_ledger_check(acct)
8970|24355.9|2.72|8970|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
30|23390.8|779.69|0|SELECT c.id, c.billing_account_id, s.required FROM prepaid_command c LEFT JOIN funded_interval f ON f.id = (c.request->>$4)::uuid LEFT JOIN product p ON p.id =
96450|20345.3|0.21|96450|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
16667|16910.0|1.01|69848|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
30|15618.5|520.62|0|SELECT e.id, e.action, e.business_date, e.product_id, e.billing_account_id, p.name FROM prepaid_lifecycle_event e JOIN product_order o ON o.id = e.product_order
1757|13739.3|7.82|36897|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
6196|12215.4|1.97|6196|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
5851|11709.5|2.00|5851|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
3577|11428.3|3.19|3577|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
30|11394.6|379.82|0|SELECT g.id, g.product_id, g.billing_account_id, upper(g.period) AS due FROM funded_interval g JOIN product p ON p.id = g.product_id JOIN billing_account a ON a
30|10965.0|365.50|0|SELECT DISTINCT ON (c.id) c.id, c.billing_account_id, f.product_id, p.name, s.required - s.available AS shortfall, a.currency FROM prepaid_funding_shortfall s J
8951|10833.8|1.21|8951|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6,
11465|10008.1|0.87|11465|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
23912|9541.8|0.40|23912|INSERT INTO event (id, api, event_type, resource, resource_id, occurred_at, payload, operator, request_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
13733|9536.2|0.69|78493|SELECT * FROM "product_order_item" WHERE id = ANY($1)
30|8756.2|291.87|0|SELECT DISTINCT p.billing_account_id AS id FROM product p JOIN billing_account a ON a.id = p.billing_account_id WHERE p.dunning_suspended AND p.status = $2 AND
34119|8644.1|0.25|94908|SELECT * FROM "billing_account" WHERE id = ANY($1)
11435|8038.0|0.70|117342|WITH rates AS MATERIALIZED ( SELECT customer_bill_id, amount, applied_tax FROM applied_customer_billing_rate WHERE customer_bill_id = ANY($1) ), net AS ( SELECT

```
