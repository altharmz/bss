# stress (2026-12-26T15:52:33+00:00)

Verdict: **FAIL**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 67.49 | 59.9 | 478.8 | 692.5 | 28.200% | no |
| list | 34349 | 13.5 | 68.0 | 657.2 | 959.8 | 31.002% | no |
| write | 52938 | 20.8 | 134.8 | 1423.4 | 2072.6 | 19.950% | no |
| auth | 160 | 0.06 | 144.5 | 691.0 | 895.5 | 25.000% | no |
| ui | 52272 | 20.54 | 88.3 | 595.4 | 965.5 | 18.851% | no |
| mcp | 13740 | 5.4 | 45.6 | 414.2 | 634.5 | 0.000% | yes |
| usage-post | 34349 | 13.5 | 79.8 | 505.6 | 718.1 | 26.065% | no |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 104.2 | 253.7 | 2481.7 | 2815.0 | 31.2% |
| lt-app | 190.7 | 275.4 | 927.8 | 1244.2 | 99.5% |
| lt-worker | 1.5 | 32.8 | 91.3 | 93.4 | 1.6% |
| lt-mcp | 5.1 | 15.0 | 145.6 | 154.9 | 0.8% |

```
{
 "thresholds (k6 exit 0)": false,
 "k6 summary collected": true,
 "requests": 359560,
 "error_rate": 0.24611,
 "all endpoint groups measured": true,
 "no dropped iterations": true,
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
   "p50": 18.0,
   "p95": 47.5,
   "p99": 85.8,
   "max": 818.3,
   "error_rate": 0,
   "pass": true
  },
  "list": {
   "count": 3149,
   "rps": null,
   "p50": 34.7,
   "p95": 82.7,
   "p99": 141.1,
   "max": 660.3,
   "error_rate": 0,
   "pass": true
  },
  "write": {
   "count": 5405,
   "rps": null,
   "p50": 40.7,
   "p95": 120.9,
   "p99": 206.1,
   "max": 899.6,
   "error_rate": 0,
   "pass": true
  },
  "auth": {
   "count": 40,
   "rps": null,
   "p50": 83.6,
   "p95": 185.9,
   "p99": 221.6,
   "max": 232.4,
   "error_rate": 0,
   "pass": true
  },
  "ui": {
   "count": 5981,
   "rps": null,
   "p50": 33.6,
   "p95": 81.4,
   "p99": 147.0,
   "max": 759.2,
   "error_rate": 0,
   "pass": true
  },
  "mcp": {
   "count": 1259,
   "rps": null,
   "p50": 26.6,
   "p95": 59.4,
   "p99": 86.5,
   "max": 396.6,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 3149,
   "rps": null,
   "p50": 31.3,
   "p95": 59.9,
   "p99": 102.1,
   "max": 470.2,
   "error_rate": 0,
   "pass": true
  }
 },
 "2": {
  "read": {
   "count": 31125,
   "rps": null,
   "p50": 38.3,
   "p95": 219.8,
   "p99": 736.2,
   "max": 3329.5,
   "error_rate": 0.01844,
   "pass": false
  },
  "list": {
   "count": 6225,
   "rps": null,
   "p50": 57.5,
   "p95": 294.1,
   "p99": 1074.4,
   "max": 3401.5,
   "error_rate": 0.0151,
   "pass": false
  },
  "write": {
   "count": 11032,
   "rps": null,
   "p50": 67.5,
   "p95": 431.5,
   "p99": 1410.8,
   "max": 5116.6,
   "error_rate": 0.01079,
   "pass": false
  },
  "auth": {
   "count": 20,
   "rps": null,
   "p50": 151.8,
   "p95": 318.6,
   "p99": 476.5,
   "max": 516.0,
   "error_rate": 0,
   "pass": true
  },
  "ui": {
   "count": 11796,
   "rps": null,
   "p50": 62.0,
   "p95": 251.1,
   "p99": 695.7,
   "max": 2637.4,
   "error_rate": 0.01356,
   "pass": false
  },
  "mcp": {
   "count": 2490,
   "rps": null,
   "p50": 49.1,
   "p95": 207.6,
   "p99": 592.1,
   "max": 2354.4,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 6225,
   "rps": null,
   "p50": 45.4,
   "p95": 235.6,
   "p99": 846.9,
   "max": 2631.2,
   "error_rate": 0.01863,
   "pass": false
  }
 },
 "3": {
  "read": {
   "count": 46875,
   "rps": null,
   "p50": 170.1,
   "p95": 449.9,
   "p99": 616.7,
   "max": 1419.5,
   "error_rate": 0.18669,
   "pass": false
  },
  "list": {
   "count": 9375,
   "rps": null,
   "p50": 206.5,
   "p95": 619.8,
   "p99": 842.4,
   "max": 1839.5,
   "error_rate": 0.1888,
   "pass": false
  },
  "write": {
   "count": 15391,
   "rps": null,
   "p50": 286.9,
   "p95": 1236.2,
   "p99": 1688.5,
   "max": 2956.2,
   "error_rate": 0.1228,
   "pass": false
  },
  "auth": {
   "count": 25,
   "rps": null,
   "p50": 378.3,
   "p95": 677.1,
   "p99": 844.0,
   "max": 892.4,
   "error_rate": 0.2,
   "pass": false
  },
  "ui": {
   "count": 15829,
   "rps": null,
   "p50": 162.1,
   "p95": 558.9,
   "p99": 822.7,
   "max": 1889.8,
   "error_rate": 0.11207,
   "pass": false
  },
  "mcp": {
   "count": 3750,
   "rps": null,
   "p50": 135.0,
   "p95": 396.4,
   "p99": 548.7,
   "max": 890.2,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 9375,
   "rps": null,
   "p50": 199.3,
   "p95": 453.3,
   "p99": 610.9,
   "max": 1310.5,
   "error_rate": 0.15147,
   "pass": false
  }
 },
 "5": {
  "read": {
   "count": 78000,
   "rps": null,
   "p50": 71.7,
   "p95": 542.8,
   "p99": 742.1,
   "max": 1458.9,
   "error_rate": 0.5014,
   "pass": false
  },
  "list": {
   "count": 15600,
   "rps": null,
   "p50": 12.6,
   "p95": 750.7,
   "p99": 1023.6,
   "max": 1863.1,
   "error_rate": 0.56314,
   "pass": false
  },
  "write": {
   "count": 21110,
   "rps": null,
   "p50": 211.9,
   "p95": 1748.6,
   "p99": 2293.4,
   "max": 3612.8,
   "error_rate": 0.40512,
   "pass": false
  },
  "auth": {
   "count": 75,
   "rps": null,
   "p50": 311.0,
   "p95": 786.8,
   "p99": 932.3,
   "max": 1024.0,
   "error_rate": 0.46667,
   "pass": false
  },
  "ui": {
   "count": 18666,
   "rps": null,
   "p50": 137.0,
   "p95": 769.3,
   "p99": 1097.7,
   "max": 1925.1,
   "error_rate": 0.4243,
   "pass": false
  },
  "mcp": {
   "count": 6241,
   "rps": null,
   "p50": 19.1,
   "p95": 474.2,
   "p99": 686.3,
   "max": 1603.0,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 15600,
   "rps": null,
   "p50": 163.6,
   "p95": 570.2,
   "p99": 763.6,
   "max": 1284.4,
   "error_rate": 0.47545,
   "pass": false
  }
 }
}
```

Top statements:
```
15889|829384.5|52.20|15889|SELECT balance_ledger_check(acct)
25396|430893.3|16.97|25396|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
30095|327955.5|10.90|30095|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
18189|321515.0|17.68|695015|SELECT p.id, p.received_at, p.amount, coalesce((SELECT sum(amount) FROM bill_allocation WHERE payment_id = p.id), $2) + coalesce((SELECT sum(amount) FROM refund
45678|319754.1|7.00|191066|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
4713|298124.9|63.26|98973|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
21907|255792.6|11.68|21907|EXISTS ( SELECT FROM funding_hold h WHERE h.billing_account_id = NEW.billing_account_id AND h.amount <> coalesce((SELECT sum(s.amount) FROM funding_hold_source
9871|199929.8|20.25|9871|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
15548|174572.5|11.23|15548|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
26425|170820.8|6.46|26425|SELECT * FROM "billing_account" WHERE id = $1 FOR UPDATE
91660|169722.0|1.85|251644|SELECT * FROM "billing_account" WHERE id = ANY($1)
61916|152029.1|2.46|61916|INSERT INTO event (id, api, event_type, resource, resource_id, occurred_at, payload, operator, request_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
4679|141657.8|30.28|98259|WITH page AS (SELECT id, created_at, $3 AS inventory FROM product UNION ALL SELECT id, created_at, $4 FROM inventory_product ORDER BY created_at, id OFFSET $1 L
7652|138115.5|18.05|160692|SELECT * FROM "billing_account" ORDER BY created_at, id OFFSET $1 LIMIT $2
23788|134349.0|5.65|23788|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6,
33|133115.7|4033.81|0|SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_id = c.id) OR p.termi
15889|133036.8|8.37|15889|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
257208|116452.4|0.45|257208|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
41427|108732.9|2.62|126783|SELECT * FROM "billing_account" WHERE "customer_id" = ANY($1) ORDER BY created_at, id
31463|105902.3|3.37|316764|WITH rates AS MATERIALIZED ( SELECT customer_bill_id, amount, applied_tax FROM applied_customer_billing_rate WHERE customer_bill_id = ANY($1) ), net AS ( SELECT

```
