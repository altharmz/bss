# stress (2026-12-26T18:29:30+00:00)

Verdict: **FAIL**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171750 | 67.5 | 42.0 | 592.1 | 1363.0 | 34.394% | no |
| list | 34349 | 13.5 | 60.1 | 767.6 | 1690.1 | 34.697% | no |
| write | 52015 | 20.44 | 97.4 | 1467.0 | 2940.4 | 22.592% | no |
| auth | 148 | 0.06 | 145.5 | 698.1 | 1030.2 | 18.919% | no |
| ui | 49459 | 19.44 | 68.8 | 642.7 | 1406.0 | 19.149% | no |
| mcp | 13738 | 5.4 | 50.8 | 542.4 | 1356.7 | 0.000% | yes |
| usage-post | 34349 | 13.5 | 49.7 | 637.8 | 1456.7 | 32.441% | no |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 102.5 | 292.3 | 2443.3 | 2814.0 | 34.0% |
| lt-app | 191.5 | 321.8 | 922.7 | 1285.1 | 105.4% |
| lt-worker | 1.6 | 40.4 | 90.8 | 93.9 | 3.9% |
| lt-mcp | 6.4 | 50.9 | 140.3 | 149.9 | 1.4% |

```
{
 "thresholds (k6 exit 0)": false,
 "k6 summary collected": true,
 "requests": 355811,
 "error_rate": 0.29056,
 "all endpoint groups measured": true,
 "no dropped iterations": false,
 "reconciles": true
}
```

Steps:
```
{
 "1": {
  "read": {
   "count": 15749,
   "rps": null,
   "p50": 17.8,
   "p95": 44.8,
   "p99": 73.0,
   "max": 323.4,
   "error_rate": 0,
   "pass": true
  },
  "list": {
   "count": 3149,
   "rps": null,
   "p50": 33.5,
   "p95": 78.9,
   "p99": 121.7,
   "max": 447.1,
   "error_rate": 0,
   "pass": true
  },
  "write": {
   "count": 5773,
   "rps": null,
   "p50": 36.2,
   "p95": 114.1,
   "p99": 180.7,
   "max": 593.6,
   "error_rate": 0,
   "pass": true
  },
  "auth": {
   "count": 40,
   "rps": null,
   "p50": 79.0,
   "p95": 171.2,
   "p99": 220.9,
   "max": 223.9,
   "error_rate": 0,
   "pass": true
  },
  "ui": {
   "count": 5863,
   "rps": null,
   "p50": 32.6,
   "p95": 76.5,
   "p99": 119.5,
   "max": 297.9,
   "error_rate": 0,
   "pass": true
  },
  "mcp": {
   "count": 1259,
   "rps": null,
   "p50": 21.3,
   "p95": 47.2,
   "p99": 73.1,
   "max": 208.0,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 3149,
   "rps": null,
   "p50": 25.9,
   "p95": 55.2,
   "p99": 91.8,
   "max": 208.4,
   "error_rate": 0,
   "pass": true
  }
 },
 "2": {
  "read": {
   "count": 31125,
   "rps": null,
   "p50": 29.7,
   "p95": 103.7,
   "p99": 179.0,
   "max": 832.0,
   "error_rate": 6e-05,
   "pass": true
  },
  "list": {
   "count": 6225,
   "rps": null,
   "p50": 46.5,
   "p95": 134.1,
   "p99": 233.6,
   "max": 754.3,
   "error_rate": 0.00016,
   "pass": true
  },
  "write": {
   "count": 11137,
   "rps": null,
   "p50": 51.2,
   "p95": 219.3,
   "p99": 379.6,
   "max": 1580.5,
   "error_rate": 0,
   "pass": true
  },
  "auth": {
   "count": 20,
   "rps": null,
   "p50": 140.1,
   "p95": 266.7,
   "p99": 279.5,
   "max": 282.7,
   "error_rate": 0,
   "pass": true
  },
  "ui": {
   "count": 11958,
   "rps": null,
   "p50": 50.4,
   "p95": 131.8,
   "p99": 206.5,
   "max": 781.3,
   "error_rate": 0,
   "pass": true
  },
  "mcp": {
   "count": 2490,
   "rps": null,
   "p50": 29.4,
   "p95": 81.8,
   "p99": 141.0,
   "max": 491.7,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 6225,
   "rps": null,
   "p50": 34.1,
   "p95": 103.7,
   "p99": 184.1,
   "max": 716.8,
   "error_rate": 0.00048,
   "pass": true
  }
 },
 "3": {
  "read": {
   "count": 46875,
   "rps": null,
   "p50": 154.8,
   "p95": 409.9,
   "p99": 556.8,
   "max": 1552.2,
   "error_rate": 0.16271,
   "pass": false
  },
  "list": {
   "count": 9375,
   "rps": null,
   "p50": 196.2,
   "p95": 570.4,
   "p99": 766.1,
   "max": 1637.7,
   "error_rate": 0.14325,
   "pass": false
  },
  "write": {
   "count": 15750,
   "rps": null,
   "p50": 263.1,
   "p95": 1126.9,
   "p99": 1556.1,
   "max": 3095.8,
   "error_rate": 0.08152,
   "pass": false
  },
  "auth": {
   "count": 20,
   "rps": null,
   "p50": 354.7,
   "p95": 515.7,
   "p99": 541.2,
   "max": 547.6,
   "error_rate": 0,
   "pass": true
  },
  "ui": {
   "count": 16337,
   "rps": null,
   "p50": 145.0,
   "p95": 496.5,
   "p99": 744.8,
   "max": 1839.2,
   "error_rate": 0.08496,
   "pass": false
  },
  "mcp": {
   "count": 3750,
   "rps": null,
   "p50": 107.9,
   "p95": 319.1,
   "p99": 481.8,
   "max": 2300.6,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 9375,
   "rps": null,
   "p50": 169.5,
   "p95": 412.8,
   "p99": 555.4,
   "max": 1466.5,
   "error_rate": 0.13963,
   "pass": false
  }
 },
 "5": {
  "read": {
   "count": 78001,
   "rps": null,
   "p50": 30.9,
   "p95": 905.8,
   "p99": 1865.3,
   "max": 10944.3,
   "error_rate": 0.65952,
   "pass": false
  },
  "list": {
   "count": 15600,
   "rps": null,
   "p50": 25.0,
   "p95": 1127.1,
   "p99": 2348.4,
   "max": 11263.8,
   "error_rate": 0.67782,
   "pass": false
  },
  "write": {
   "count": 19355,
   "rps": null,
   "p50": 138.7,
   "p95": 2260.7,
   "p99": 4368.2,
   "max": 12291.9,
   "error_rate": 0.54079,
   "pass": false
  },
  "auth": {
   "count": 68,
   "rps": null,
   "p50": 437.7,
   "p95": 929.3,
   "p99": 1249.5,
   "max": 1651.0,
   "error_rate": 0.41176,
   "pass": false
  },
  "ui": {
   "count": 15301,
   "rps": null,
   "p50": 77.9,
   "p95": 1157.9,
   "p99": 2136.4,
   "max": 7254.0,
   "error_rate": 0.52827,
   "pass": false
  },
  "mcp": {
   "count": 6239,
   "rps": null,
   "p50": 71.9,
   "p95": 891.1,
   "p99": 1984.4,
   "max": 10054.3,
   "error_rate": 0,
   "pass": false
  },
  "usage-post": {
   "count": 15600,
   "rps": null,
   "p50": 37.4,
   "p95": 967.1,
   "p99": 2019.2,
   "max": 8957.8,
   "error_rate": 0.63019,
   "pass": false
  }
 }
}
```

Top statements:
```
15121|802004.6|53.04|15121|SELECT balance_ledger_check(acct)
23206|421541.7|18.17|23206|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
17446|307176.4|17.61|624893|SELECT p.id, p.received_at, p.amount, coalesce((SELECT sum(amount) FROM bill_allocation WHERE payment_id = p.id), $2) + coalesce((SELECT sum(amount) FROM refund
42391|292134.9|6.89|179438|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
28239|281591.1|9.97|28239|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
4546|268558.6|59.08|95466|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
20981|232257.7|11.07|20981|EXISTS ( SELECT FROM funding_hold h WHERE h.billing_account_id = NEW.billing_account_id AND h.amount <> coalesce((SELECT sum(s.amount) FROM funding_hold_source
9261|200879.6|21.69|9261|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
25483|192621.9|7.56|25483|SELECT * FROM "billing_account" WHERE id = $1 FOR UPDATE
14714|160938.3|10.94|14714|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
86073|147073.8|1.71|239966|SELECT * FROM "billing_account" WHERE id = ANY($1)
32|142817.8|4463.06|0|SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_id = c.id) OR p.termi
15121|134488.0|8.89|15121|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
58829|134398.1|2.28|58829|INSERT INTO event (id, api, event_type, resource, resource_id, occurred_at, payload, operator, request_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
7213|129054.5|17.89|151473|SELECT * FROM "billing_account" ORDER BY created_at, id OFFSET $1 LIMIT $2
22598|127158.4|5.63|22598|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6,
238569|119518.7|0.50|238569|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
4480|118428.3|26.43|94080|WITH page AS (SELECT id, created_at, $3 AS inventory FROM product UNION ALL SELECT id, created_at, $4 FROM inventory_product ORDER BY created_at, id OFFSET $1 L
29164|104378.5|3.58|301984|WITH rates AS MATERIALIZED ( SELECT customer_bill_id, amount, applied_tax FROM applied_customer_billing_rate WHERE customer_bill_id = ANY($1) ), net AS ( SELECT
32|103556.9|3236.15|0|SELECT e.id, e.action, e.business_date, e.product_id, e.billing_account_id, p.name FROM prepaid_lifecycle_event e JOIN product_order o ON o.id = e.product_order

```
