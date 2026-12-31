# soak (2026-12-28T19:03:06+00:00)

Verdict: **PASS**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 540001 | 24.98 | 16.3 | 42.3 | 69.6 | 0.001% | yes |
| list | 108001 | 5.0 | 35.1 | 73.9 | 108.3 | 0.000% | yes |
| write | 193773 | 8.96 | 36.6 | 102.5 | 151.7 | 0.000% | yes |
| auth | 40 | 0.0 | 70.3 | 131.6 | 162.9 | 0.000% | yes |
| ui | 214106 | 9.9 | 29.6 | 66.2 | 95.9 | 0.000% | yes |
| mcp | 43201 | 2.0 | 23.5 | 50.7 | 73.5 | 0.000% | yes |
| usage-post | 108001 | 5.0 | 25.7 | 55.3 | 80.2 | 0.001% | yes |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 57.7 | 272.0 | 2632.1 | 2799.6 | 12.6% |
| lt-app | 73.8 | 153.0 | 660.7 | 669.8 | 3.2% |
| lt-worker | 3.0 | 58.8 | 103.9 | 110.7 | 1.1% |
| lt-mcp | 1.6 | 10.2 | 143.7 | 144.5 | 0.0% |

```
{
 "thresholds (k6 exit 0)": true,
 "k6 summary collected": true,
 "requests": 1207126,
 "error_rate": 0.0,
 "all endpoint groups measured": true,
 "no dropped iterations": true,
 "feed lag < 5 min": true,
 "RSS growth <= 20 %": true,
 "no pool timeouts": true,
 "reconciles": true
}
```

Top statements:
```
70420|434788.9|6.17|70420|SELECT balance_ledger_check(acct)
319|399501.3|1252.36|126|SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_id = c.id) OR p.termi
3194|374975.4|117.40|1527246|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
92418|272018.8|2.94|16597257|SELECT p.id, p.received_at, p.amount, coalesce((SELECT sum(amount) FROM bill_allocation WHERE payment_id = p.id), $2) + coalesce((SELECT sum(amount) FROM refund
319|146657.2|459.74|0|SELECT e.id, e.action, e.business_date, e.product_id, e.billing_account_id, p.name FROM prepaid_lifecycle_event e JOIN product_order o ON o.id = e.product_order
319|138621.3|434.55|0|SELECT c.id, c.billing_account_id, s.required FROM prepaid_command c LEFT JOIN funded_interval f ON f.id = (c.request->>$4)::uuid LEFT JOIN product p ON p.id =
97267|134768.9|1.39|97267|EXISTS ( SELECT FROM funding_hold h WHERE h.billing_account_id = NEW.billing_account_id AND h.amount <> coalesce((SELECT sum(s.amount) FROM funding_hold_source
108000|133811.5|1.24|108000|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
1163878|133223.6|0.11|1163878|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
138115|111889.5|0.81|138115|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
202054|94210.8|0.47|857877|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
21649|85806.8|3.96|454629|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
319|80771.7|253.20|0|SELECT DISTINCT ON (c.id) c.id, c.billing_account_id, f.product_id, p.name, s.required - s.available AS shortfall, a.currency FROM prepaid_funding_shortfall s J
108001|72805.1|0.67|108001|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6,
302657|70224.2|0.23|302657|INSERT INTO event (id, api, event_type, resource, resource_id, occurred_at, payload, operator, request_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
43547|67180.4|1.54|43547|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
319|66532.9|208.57|0|SELECT g.id, g.product_id, g.billing_account_id, upper(g.period) AS due FROM funded_interval g JOIN product p ON p.id = g.product_id JOIN billing_account a ON a
3194|66420.6|20.80|1527246|SELECT i.n, m.product_id, m.billing_account_id FROM unnest($1::int[], $2::text[], $3::text[], $4::date[]) AS i(n, msisdn, imsi, day) CROSS JOIN LATERAL (SELECT
167823|65746.3|0.39|993326|SELECT * FROM "product_order_item" WHERE id = ANY($1)
67630|60450.5|0.89|67630|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *

```
