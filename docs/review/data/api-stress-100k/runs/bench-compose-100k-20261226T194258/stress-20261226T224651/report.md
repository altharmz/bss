# stress (2026-12-26T19:51:24+00:00)

Verdict: **FAIL**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171748 | 67.48 | 48.1 | 431.9 | 624.0 | 27.100% | no |
| list | 34349 | 13.5 | 78.2 | 612.9 | 899.4 | 23.704% | no |
| write | 53525 | 21.03 | 116.4 | 1311.2 | 1907.4 | 18.051% | no |
| auth | 143 | 0.06 | 126.7 | 679.6 | 879.7 | 16.084% | no |
| ui | 53156 | 20.89 | 77.8 | 529.0 | 900.0 | 16.448% | no |
| mcp | 13740 | 5.4 | 59.6 | 398.2 | 590.1 | 0.000% | yes |
| usage-post | 34349 | 13.5 | 53.6 | 449.2 | 637.0 | 27.320% | no |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 100.1 | 242.3 | 2559.2 | 2816.0 | 17.7% |
| lt-app | 184.6 | 268.5 | 923.3 | 1257.5 | 103.1% |
| lt-worker | 1.8 | 40.1 | 90.7 | 94.1 | 0.6% |
| lt-mcp | 5.0 | 23.7 | 152.1 | 156.5 | 0.3% |

```
{
 "thresholds (k6 exit 0)": false,
 "k6 summary collected": true,
 "requests": 361013,
 "error_rate": 0.22852,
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
   "p50": 16.8,
   "p95": 44.4,
   "p99": 115.3,
   "max": 2314.2,
   "error_rate": 0,
   "pass": true
  },
  "list": {
   "count": 3149,
   "rps": null,
   "p50": 33.7,
   "p95": 80.7,
   "p99": 154.8,
   "max": 1945.4,
   "error_rate": 0.00032,
   "pass": true
  },
  "write": {
   "count": 5549,
   "rps": null,
   "p50": 39.0,
   "p95": 112.4,
   "p99": 219.6,
   "max": 3139.2,
   "error_rate": 0,
   "pass": true
  },
  "auth": {
   "count": 40,
   "rps": null,
   "p50": 71.0,
   "p95": 118.3,
   "p99": 123.2,
   "max": 126.1,
   "error_rate": 0,
   "pass": true
  },
  "ui": {
   "count": 5074,
   "rps": null,
   "p50": 31.1,
   "p95": 68.1,
   "p99": 102.9,
   "max": 196.7,
   "error_rate": 0,
   "pass": true
  },
  "mcp": {
   "count": 1259,
   "rps": null,
   "p50": 21.3,
   "p95": 49.3,
   "p99": 115.7,
   "max": 1843.4,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 3149,
   "rps": null,
   "p50": 29.9,
   "p95": 58.7,
   "p99": 158.3,
   "max": 1776.5,
   "error_rate": 0,
   "pass": true
  }
 },
 "2": {
  "read": {
   "count": 31125,
   "rps": null,
   "p50": 31.0,
   "p95": 110.9,
   "p99": 197.3,
   "max": 825.4,
   "error_rate": 0.00029,
   "pass": true
  },
  "list": {
   "count": 6225,
   "rps": null,
   "p50": 46.3,
   "p95": 143.8,
   "p99": 247.7,
   "max": 917.3,
   "error_rate": 0.00016,
   "pass": true
  },
  "write": {
   "count": 11129,
   "rps": null,
   "p50": 56.5,
   "p95": 239.4,
   "p99": 437.2,
   "max": 1273.6,
   "error_rate": 0.00072,
   "pass": true
  },
  "auth": {
   "count": 20,
   "rps": null,
   "p50": 129.7,
   "p95": 259.8,
   "p99": 348.3,
   "max": 370.5,
   "error_rate": 0,
   "pass": true
  },
  "ui": {
   "count": 12144,
   "rps": null,
   "p50": 49.7,
   "p95": 143.7,
   "p99": 252.8,
   "max": 802.4,
   "error_rate": 0.00115,
   "pass": false
  },
  "mcp": {
   "count": 2490,
   "rps": null,
   "p50": 32.8,
   "p95": 95.4,
   "p99": 171.0,
   "max": 353.6,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 6225,
   "rps": null,
   "p50": 39.0,
   "p95": 105.7,
   "p99": 205.8,
   "max": 509.8,
   "error_rate": 0.00064,
   "pass": true
  }
 },
 "3": {
  "read": {
   "count": 46875,
   "rps": null,
   "p50": 146.0,
   "p95": 389.4,
   "p99": 527.0,
   "max": 1304.5,
   "error_rate": 0.14965,
   "pass": false
  },
  "list": {
   "count": 9375,
   "rps": null,
   "p50": 162.6,
   "p95": 496.2,
   "p99": 702.4,
   "max": 1381.7,
   "error_rate": 0.13579,
   "pass": false
  },
  "write": {
   "count": 15446,
   "rps": null,
   "p50": 232.4,
   "p95": 1011.9,
   "p99": 1394.5,
   "max": 3222.4,
   "error_rate": 0.11058,
   "pass": false
  },
  "auth": {
   "count": 21,
   "rps": null,
   "p50": 263.3,
   "p95": 456.7,
   "p99": 552.4,
   "max": 576.3,
   "error_rate": 0.04762,
   "pass": false
  },
  "ui": {
   "count": 16716,
   "rps": null,
   "p50": 129.7,
   "p95": 452.1,
   "p99": 678.4,
   "max": 1482.3,
   "error_rate": 0.06742,
   "pass": false
  },
  "mcp": {
   "count": 3750,
   "rps": null,
   "p50": 109.5,
   "p95": 336.7,
   "p99": 472.4,
   "max": 1325.4,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 9375,
   "rps": null,
   "p50": 158.8,
   "p95": 391.5,
   "p99": 537.8,
   "max": 1534.2,
   "error_rate": 0.16203,
   "pass": false
  }
 },
 "5": {
  "read": {
   "count": 77999,
   "rps": null,
   "p50": 54.0,
   "p95": 509.7,
   "p99": 706.6,
   "max": 1721.0,
   "error_rate": 0.50666,
   "pass": false
  },
  "list": {
   "count": 15600,
   "rps": null,
   "p50": 149.9,
   "p95": 747.6,
   "p99": 1002.9,
   "max": 1640.1,
   "error_rate": 0.44019,
   "pass": false
  },
  "write": {
   "count": 21401,
   "rps": null,
   "p50": 225.6,
   "p95": 1672.9,
   "p99": 2177.5,
   "max": 3361.6,
   "error_rate": 0.37129,
   "pass": false
  },
  "auth": {
   "count": 62,
   "rps": null,
   "p50": 377.4,
   "p95": 755.1,
   "p99": 1016.7,
   "max": 1097.8,
   "error_rate": 0.35484,
   "pass": false
  },
  "ui": {
   "count": 19222,
   "rps": null,
   "p50": 140.7,
   "p95": 752.2,
   "p99": 1078.5,
   "max": 1857.4,
   "error_rate": 0.39548,
   "pass": false
  },
  "mcp": {
   "count": 6241,
   "rps": null,
   "p50": 101.4,
   "p95": 477.5,
   "p99": 668.4,
   "max": 1095.5,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 15600,
   "rps": null,
   "p50": 79.7,
   "p95": 527.8,
   "p99": 724.9,
   "max": 1423.3,
   "error_rate": 0.50391,
   "pass": false
  }
 }
}
```

Top statements:
```
16562|759192.7|45.84|16562|SELECT balance_ledger_check(acct)
24965|332061.1|13.30|24965|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
18955|314558.4|16.60|732202|SELECT p.id, p.received_at, p.amount, coalesce((SELECT sum(amount) FROM bill_allocation WHERE payment_id = p.id), $2) + coalesce((SELECT sum(amount) FROM refund
31388|304971.2|9.72|31388|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
5141|284010.9|55.24|107961|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
47391|274506.0|5.79|209936|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
22999|239631.6|10.42|22999|EXISTS ( SELECT FROM funding_hold h WHERE h.billing_account_id = NEW.billing_account_id AND h.amount <> coalesce((SELECT sum(s.amount) FROM funding_hold_source
10125|171129.3|16.90|10125|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
95226|163054.8|1.71|270701|SELECT * FROM "billing_account" WHERE id = ANY($1)
27472|153527.1|5.59|27472|SELECT * FROM "billing_account" WHERE id = $1 FOR UPDATE
15998|149251.2|9.33|15998|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
5166|136286.5|26.38|108486|WITH page AS (SELECT id, created_at, $3 AS inventory FROM product UNION ALL SELECT id, created_at, $4 FROM inventory_product ORDER BY created_at, id OFFSET $1 L
8555|136039.6|15.90|179655|SELECT * FROM "billing_account" ORDER BY created_at, id OFFSET $1 LIMIT $2
63962|134103.2|2.10|63962|INSERT INTO event (id, api, event_type, resource, resource_id, occurred_at, payload, operator, request_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
24687|125717.0|5.09|24687|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6,
16562|123314.5|7.45|16562|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
34|116767.4|3434.33|0|SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_id = c.id) OR p.termi
264655|107792.7|0.41|264655|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
43087|104499.7|2.43|138788|SELECT * FROM "billing_account" WHERE "customer_id" = ANY($1) ORDER BY created_at, id
5271|102792.8|19.50|110691|SELECT * FROM usage_record WHERE "product_id" = $1 ORDER BY event_at DESC, id OFFSET $2 LIMIT $3

```
