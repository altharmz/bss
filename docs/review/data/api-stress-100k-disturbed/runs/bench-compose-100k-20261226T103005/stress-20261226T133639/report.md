# stress (2026-12-26T10:41:42+00:00)

Verdict: **FAIL**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171606 | 66.92 | 122.5 | 1121.3 | 2520.1 | 46.252% | no |
| list | 34331 | 13.39 | 133.3 | 1379.5 | 2963.7 | 48.510% | no |
| write | 48386 | 18.87 | 220.3 | 2442.8 | 4647.8 | 33.241% | no |
| auth | 238 | 0.09 | 87.0 | 1439.8 | 1986.9 | 51.261% | no |
| ui | 38541 | 15.03 | 103.3 | 1077.7 | 2116.9 | 31.092% | no |
| mcp | 13682 | 5.34 | 85.0 | 1215.2 | 4210.3 | 5.511% | no |
| usage-post | 34335 | 13.39 | 139.0 | 1202.5 | 2864.6 | 47.138% | no |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 109.3 | 247.3 | 2495.7 | 2678.8 | 29.0% |
| lt-app | 213.4 | 355.0 | 961.3 | 1256.4 | 93.7% |
| lt-worker | 1.9 | 42.2 | 91.4 | 92.8 | 1.7% |
| lt-mcp | 10.0 | 62.0 | 148.9 | 168.1 | 1.6% |

```
{
 "thresholds (k6 exit 0)": false,
 "k6 summary collected": true,
 "requests": 341122,
 "error_rate": 0.41379,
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
   "p50": 21.4,
   "p95": 174.1,
   "p99": 961.9,
   "max": 8544.6,
   "error_rate": 0.00825,
   "pass": false
  },
  "list": {
   "count": 3149,
   "rps": null,
   "p50": 41.6,
   "p95": 240.5,
   "p99": 1308.9,
   "max": 6701.5,
   "error_rate": 0.00794,
   "pass": false
  },
  "write": {
   "count": 5582,
   "rps": null,
   "p50": 48.9,
   "p95": 331.2,
   "p99": 1698.9,
   "max": 8448.9,
   "error_rate": 0.00627,
   "pass": false
  },
  "auth": {
   "count": 40,
   "rps": null,
   "p50": 72.6,
   "p95": 155.6,
   "p99": 187.1,
   "max": 194.9,
   "error_rate": 0,
   "pass": true
  },
  "ui": {
   "count": 5760,
   "rps": null,
   "p50": 39.6,
   "p95": 172.5,
   "p99": 721.9,
   "max": 9403.3,
   "error_rate": 0.00538,
   "pass": false
  },
  "mcp": {
   "count": 1259,
   "rps": null,
   "p50": 29.9,
   "p95": 192.2,
   "p99": 1016.7,
   "max": 2922.7,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 3149,
   "rps": null,
   "p50": 31.0,
   "p95": 203.4,
   "p99": 1155.6,
   "max": 5857.1,
   "error_rate": 0.00857,
   "pass": false
  }
 },
 "2": {
  "read": {
   "count": 31125,
   "rps": null,
   "p50": 116.7,
   "p95": 899.6,
   "p99": 1513.9,
   "max": 3513.2,
   "error_rate": 0.15717,
   "pass": false
  },
  "list": {
   "count": 6225,
   "rps": null,
   "p50": 158.7,
   "p95": 1266.0,
   "p99": 2276.9,
   "max": 5203.7,
   "error_rate": 0.14474,
   "pass": false
  },
  "write": {
   "count": 10283,
   "rps": null,
   "p50": 223.4,
   "p95": 2399.8,
   "p99": 4315.4,
   "max": 7843.8,
   "error_rate": 0.0917,
   "pass": false
  },
  "auth": {
   "count": 27,
   "rps": null,
   "p50": 674.5,
   "p95": 1704.1,
   "p99": 1887.8,
   "max": 1929.1,
   "error_rate": 0.25926,
   "pass": false
  },
  "ui": {
   "count": 10100,
   "rps": null,
   "p50": 125.7,
   "p95": 940.3,
   "p99": 1780.3,
   "max": 5297.4,
   "error_rate": 0.11634,
   "pass": false
  },
  "mcp": {
   "count": 2490,
   "rps": null,
   "p50": 100.3,
   "p95": 803.2,
   "p99": 1467.2,
   "max": 2631.0,
   "error_rate": 0.00161,
   "pass": false
  },
  "usage-post": {
   "count": 6225,
   "rps": null,
   "p50": 130.1,
   "p95": 1009.4,
   "p99": 1698.8,
   "max": 3091.4,
   "error_rate": 0.16482,
   "pass": false
  }
 },
 "3": {
  "read": {
   "count": 46874,
   "rps": null,
   "p50": 186.1,
   "p95": 824.7,
   "p99": 1492.3,
   "max": 14210.5,
   "error_rate": 0.341,
   "pass": false
  },
  "list": {
   "count": 9375,
   "rps": null,
   "p50": 212.1,
   "p95": 1085.3,
   "p99": 1954.8,
   "max": 14814.8,
   "error_rate": 0.38293,
   "pass": false
  },
  "write": {
   "count": 14305,
   "rps": null,
   "p50": 384.3,
   "p95": 2278.5,
   "p99": 3877.7,
   "max": 15706.9,
   "error_rate": 0.2237,
   "pass": false
  },
  "auth": {
   "count": 50,
   "rps": null,
   "p50": 154.5,
   "p95": 1483.7,
   "p99": 1930.3,
   "max": 2239.6,
   "error_rate": 0.6,
   "pass": false
  },
  "ui": {
   "count": 12449,
   "rps": null,
   "p50": 189.6,
   "p95": 928.2,
   "p99": 1663.0,
   "max": 4806.8,
   "error_rate": 0.28822,
   "pass": false
  },
  "mcp": {
   "count": 3750,
   "rps": null,
   "p50": 126.7,
   "p95": 686.1,
   "p99": 1336.8,
   "max": 10061.1,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 9375,
   "rps": null,
   "p50": 238.1,
   "p95": 875.5,
   "p99": 1512.5,
   "max": 5782.8,
   "error_rate": 0.35413,
   "pass": false
  }
 },
 "5": {
  "read": {
   "count": 77858,
   "rps": null,
   "p50": 158.4,
   "p95": 1526.0,
   "p99": 3776.2,
   "max": 14156.2,
   "error_rate": 0.74965,
   "pass": false
  },
  "list": {
   "count": 15582,
   "rps": null,
   "p50": 145.5,
   "p95": 1714.1,
   "p99": 4177.6,
   "max": 14421.6,
   "error_rate": 0.77898,
   "pass": false
  },
  "write": {
   "count": 18216,
   "rps": null,
   "p50": 252.3,
   "p95": 2971.4,
   "p99": 5616.3,
   "max": 13533.3,
   "error_rate": 0.6536,
   "pass": false
  },
  "auth": {
   "count": 121,
   "rps": null,
   "p50": 31.0,
   "p95": 1159.3,
   "p99": 1994.1,
   "max": 2021.2,
   "error_rate": 0.70248,
   "pass": false
  },
  "ui": {
   "count": 10232,
   "rps": null,
   "p50": 73.5,
   "p95": 1569.9,
   "p99": 3073.9,
   "max": 7858.1,
   "error_rate": 0.7026,
   "pass": false
  },
  "mcp": {
   "count": 6183,
   "rps": null,
   "p50": 92.5,
   "p95": 2055.8,
   "p99": 5505.3,
   "max": 9327.0,
   "error_rate": 0.1213,
   "pass": false
  },
  "usage-post": {
   "count": 15586,
   "rps": null,
   "p50": 162.5,
   "p95": 1620.4,
   "p99": 4329.7,
   "max": 11193.2,
   "error_rate": 0.75786,
   "pass": false
  }
 }
}
```

Top statements:
```
12321|1084880.6|88.05|12321|SELECT balance_ledger_check(acct)
18150|580020.8|31.96|18150|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
33374|437105.9|13.10|139014|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
20652|377382.7|18.27|20652|SELECT * FROM "billing_account" WHERE id = $1 FOR UPDATE
3574|369111.1|103.28|75054|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
22174|326866.9|14.74|22174|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
7654|318009.9|41.55|7654|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
16988|288529.6|16.98|16988|EXISTS ( SELECT FROM funding_hold h WHERE h.billing_account_id = NEW.billing_account_id AND h.amount <> coalesce((SELECT sum(s.amount) FROM funding_hold_source
11704|274383.2|23.44|11704|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
14164|271353.0|19.16|432704|SELECT p.id, p.received_at, p.amount, coalesce((SELECT sum(amount) FROM bill_allocation WHERE payment_id = p.id), $2) + coalesce((SELECT sum(amount) FROM refund
47093|258368.6|5.49|47093|INSERT INTO event (id, api, event_type, resource, resource_id, occurred_at, payload, operator, request_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
12321|250328.5|20.32|12321|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
69078|215627.5|3.12|189921|SELECT * FROM "billing_account" WHERE id = ANY($1)
28|195843.6|6994.41|0|SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_id = c.id) OR p.termi
18247|193701.6|10.62|18247|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6,
5560|180395.7|32.45|116760|SELECT * FROM "billing_account" ORDER BY created_at, id OFFSET $1 LIMIT $2
3516|174085.4|49.51|73836|WITH page AS (SELECT id, created_at, $3 AS inventory FROM product UNION ALL SELECT id, created_at, $4 FROM inventory_product ORDER BY created_at, id OFFSET $1 L
186923|168695.9|0.90|186923|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
28|168067.2|6002.40|0|SELECT c.id, c.billing_account_id, s.required FROM prepaid_command c LEFT JOIN funded_interval f ON f.id = (c.request->>$4)::uuid LEFT JOIN product p ON p.id =
23504|155871.6|6.63|237620|WITH rates AS MATERIALIZED ( SELECT customer_bill_id, amount, applied_tax FROM applied_customer_billing_rate WHERE customer_bill_id = ANY($1) ), net AS ( SELECT

```
