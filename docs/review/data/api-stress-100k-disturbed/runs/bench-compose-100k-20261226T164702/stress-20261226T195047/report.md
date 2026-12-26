# stress (2026-12-26T16:55:10+00:00)

Verdict: **FAIL**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 67.53 | 124.9 | 643.1 | 1238.6 | 30.468% | no |
| list | 34349 | 13.51 | 172.2 | 927.0 | 1782.6 | 29.660% | no |
| write | 52513 | 20.65 | 240.5 | 1853.7 | 3265.7 | 20.239% | no |
| auth | 173 | 0.07 | 113.3 | 1455.1 | 2540.8 | 30.636% | no |
| ui | 48293 | 18.99 | 121.7 | 796.3 | 1466.3 | 25.389% | no |
| mcp | 13739 | 5.4 | 86.5 | 567.6 | 1125.5 | 0.015% | yes |
| usage-post | 34349 | 13.51 | 131.1 | 670.9 | 1316.2 | 34.502% | no |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 121.4 | 282.6 | 2504.0 | 2683.9 | 37.5% |
| lt-app | 224.4 | 348.5 | 980.0 | 1311.7 | 103.8% |
| lt-worker | 1.7 | 41.0 | 90.8 | 92.2 | 2.1% |
| lt-mcp | 6.7 | 24.6 | 142.2 | 144.9 | 2.4% |

```
{
 "thresholds (k6 exit 0)": false,
 "k6 summary collected": true,
 "requests": 355168,
 "error_rate": 0.27399,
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
   "p50": 41.0,
   "p95": 949.4,
   "p99": 2112.2,
   "max": 12423.4,
   "error_rate": 0.03822,
   "pass": false
  },
  "list": {
   "count": 3149,
   "rps": null,
   "p50": 78.5,
   "p95": 1326.5,
   "p99": 2786.7,
   "max": 9975.4,
   "error_rate": 0.03144,
   "pass": false
  },
  "write": {
   "count": 5470,
   "rps": null,
   "p50": 87.0,
   "p95": 2046.1,
   "p99": 4329.9,
   "max": 15854.8,
   "error_rate": 0.02486,
   "pass": false
  },
  "auth": {
   "count": 40,
   "rps": null,
   "p50": 71.3,
   "p95": 130.6,
   "p99": 154.1,
   "max": 154.9,
   "error_rate": 0,
   "pass": true
  },
  "ui": {
   "count": 5794,
   "rps": null,
   "p50": 72.8,
   "p95": 956.4,
   "p99": 2198.0,
   "max": 10820.4,
   "error_rate": 0.03279,
   "pass": false
  },
  "mcp": {
   "count": 1259,
   "rps": null,
   "p50": 60.3,
   "p95": 810.2,
   "p99": 1913.1,
   "max": 10032.9,
   "error_rate": 0,
   "pass": false
  },
  "usage-post": {
   "count": 3149,
   "rps": null,
   "p50": 58.3,
   "p95": 1099.7,
   "p99": 2242.3,
   "max": 8253.2,
   "error_rate": 0.03811,
   "pass": false
  }
 },
 "2": {
  "read": {
   "count": 31125,
   "rps": null,
   "p50": 84.0,
   "p95": 1091.0,
   "p99": 1881.8,
   "max": 5753.3,
   "error_rate": 0.224,
   "pass": false
  },
  "list": {
   "count": 6225,
   "rps": null,
   "p50": 137.2,
   "p95": 1603.5,
   "p99": 2629.5,
   "max": 5054.2,
   "error_rate": 0.20016,
   "pass": false
  },
  "write": {
   "count": 10027,
   "rps": null,
   "p50": 187.3,
   "p95": 3008.2,
   "p99": 4818.4,
   "max": 9282.8,
   "error_rate": 0.14351,
   "pass": false
  },
  "auth": {
   "count": 35,
   "rps": null,
   "p50": 828.5,
   "p95": 2548.3,
   "p99": 2866.2,
   "max": 2894.6,
   "error_rate": 0.42857,
   "pass": false
  },
  "ui": {
   "count": 9406,
   "rps": null,
   "p50": 87.8,
   "p95": 1186.9,
   "p99": 2117.8,
   "max": 5584.2,
   "error_rate": 0.16851,
   "pass": false
  },
  "mcp": {
   "count": 2490,
   "rps": null,
   "p50": 83.1,
   "p95": 995.6,
   "p99": 1704.6,
   "max": 4577.6,
   "error_rate": 0.0008,
   "pass": false
  },
  "usage-post": {
   "count": 6225,
   "rps": null,
   "p50": 71.6,
   "p95": 1131.7,
   "p99": 1914.1,
   "max": 5476.2,
   "error_rate": 0.26185,
   "pass": false
  }
 },
 "3": {
  "read": {
   "count": 46875,
   "rps": null,
   "p50": 172.6,
   "p95": 474.2,
   "p99": 696.1,
   "max": 2612.7,
   "error_rate": 0.16062,
   "pass": false
  },
  "list": {
   "count": 9375,
   "rps": null,
   "p50": 231.5,
   "p95": 686.8,
   "p99": 976.0,
   "max": 2981.5,
   "error_rate": 0.15573,
   "pass": false
  },
  "write": {
   "count": 15439,
   "rps": null,
   "p50": 311.6,
   "p95": 1370.8,
   "p99": 1922.0,
   "max": 4298.6,
   "error_rate": 0.09359,
   "pass": false
  },
  "auth": {
   "count": 24,
   "rps": null,
   "p50": 440.5,
   "p95": 731.4,
   "p99": 797.4,
   "max": 815.6,
   "error_rate": 0.16667,
   "pass": false
  },
  "ui": {
   "count": 15482,
   "rps": null,
   "p50": 164.3,
   "p95": 599.1,
   "p99": 923.4,
   "max": 3057.7,
   "error_rate": 0.13396,
   "pass": false
  },
  "mcp": {
   "count": 3750,
   "rps": null,
   "p50": 144.7,
   "p95": 417.2,
   "p99": 679.0,
   "max": 2011.8,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 9375,
   "rps": null,
   "p50": 202.3,
   "p95": 481.9,
   "p99": 711.7,
   "max": 2380.5,
   "error_rate": 0.1856,
   "pass": false
  }
 },
 "5": {
  "read": {
   "count": 78000,
   "rps": null,
   "p50": 103.0,
   "p95": 546.1,
   "p99": 756.8,
   "max": 1552.8,
   "error_rate": 0.47726,
   "pass": false
  },
  "list": {
   "count": 15600,
   "rps": null,
   "p50": 141.0,
   "p95": 804.5,
   "p99": 1095.2,
   "max": 2012.6,
   "error_rate": 0.47327,
   "pass": false
  },
  "write": {
   "count": 21577,
   "rps": null,
   "p50": 257.7,
   "p95": 1774.4,
   "p99": 2291.1,
   "max": 3798.0,
   "error_rate": 0.3526,
   "pass": false
  },
  "auth": {
   "count": 74,
   "rps": null,
   "p50": 373.6,
   "p95": 680.0,
   "p99": 730.4,
   "max": 803.1,
   "error_rate": 0.45946,
   "pass": false
  },
  "ui": {
   "count": 17611,
   "rps": null,
   "p50": 92.7,
   "p95": 784.4,
   "p99": 1139.9,
   "max": 2257.2,
   "error_rate": 0.47766,
   "pass": false
  },
  "mcp": {
   "count": 6240,
   "rps": null,
   "p50": 27.1,
   "p95": 470.1,
   "p99": 675.4,
   "max": 1197.9,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 15600,
   "rps": null,
   "p50": 18.7,
   "p95": 543.1,
   "p99": 761.4,
   "max": 1656.4,
   "error_rate": 0.53596,
   "pass": false
  }
 }
}
```

Top statements:
```
15802|1166810.8|73.84|15802|SELECT balance_ledger_check(acct)
22498|581652.8|25.85|22498|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
43792|512761.6|11.71|187508|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
4793|472200.2|98.52|100653|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
28697|425167.5|14.82|28697|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
17730|360705.6|20.34|661248|SELECT p.id, p.received_at, p.amount, coalesce((SELECT sum(amount) FROM bill_allocation WHERE payment_id = p.id), $2) + coalesce((SELECT sum(amount) FROM refund
21901|347947.3|15.89|21901|EXISTS ( SELECT FROM funding_hold h WHERE h.billing_account_id = NEW.billing_account_id AND h.amount <> coalesce((SELECT sum(s.amount) FROM funding_hold_source
25266|320628.3|12.69|25266|SELECT * FROM "billing_account" WHERE id = $1 FOR UPDATE
9703|310124.0|31.96|9703|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
15528|301232.4|19.40|15528|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
61189|289784.2|4.74|61189|INSERT INTO event (id, api, event_type, resource, resource_id, occurred_at, payload, operator, request_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
90192|268898.5|2.98|253157|SELECT * FROM "billing_account" WHERE id = ANY($1)
15802|242465.3|15.34|15802|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
23721|233785.4|9.86|23721|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6,
7564|220327.9|29.13|158844|SELECT * FROM "billing_account" ORDER BY created_at, id OFFSET $1 LIMIT $2
4782|210615.8|44.04|100422|WITH page AS (SELECT id, created_at, $3 AS inventory FROM product UNION ALL SELECT id, created_at, $4 FROM inventory_product ORDER BY created_at, id OFFSET $1 L
30714|183352.0|5.97|319735|WITH rates AS MATERIALIZED ( SELECT customer_bill_id, amount, applied_tax FROM applied_customer_billing_rate WHERE customer_bill_id = ANY($1) ), net AS ( SELECT
27|183129.4|6782.57|0|SELECT c.*, coalesce(s.observed_at IS NULL OR c.attempted_at > s.observed_at OR EXISTS (SELECT FROM bundle_renewal_quote q WHERE q.command_id = c.id) OR p.termi
35757|179226.4|5.01|208319|SELECT * FROM "product_order_item" WHERE id = ANY($1)
4786|173135.4|36.18|100506|SELECT * FROM usage_record WHERE "product_id" = $1 ORDER BY event_at DESC, id OFFSET $2 LIMIT $3

```
