# stress (2026-12-29T21:09:08+00:00)

Verdict: **FAIL**. laptop CPU (Ryzen 5 PRO 4650U) in WSL2, the SUT on a 4-CPU cpuset; not a server.
SUT cpuset 4-7, k6 cpuset 8-9.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 67.47 | 56.7 | 455.4 | 661.2 | 25.454% | no |
| list | 34349 | 13.49 | 68.8 | 653.7 | 981.3 | 26.630% | no |
| write | 54379 | 21.36 | 134.1 | 1315.8 | 2022.2 | 16.484% | no |
| auth | 149 | 0.06 | 190.6 | 704.6 | 834.6 | 19.463% | no |
| ui | 52120 | 20.48 | 75.6 | 622.8 | 1008.0 | 18.488% | no |
| mcp | 13739 | 5.4 | 60.3 | 401.1 | 579.9 | 0.000% | yes |
| usage-post | 34349 | 13.49 | 68.4 | 492.3 | 683.1 | 25.046% | no |

| Container | CPU avg % | CPU max % | RAM avg MB | RAM max MB | RAM growth |
|---|---|---|---|---|---|
| lt-db | 98.5 | 184.7 | 1594.7 | 2008.1 | 127.9% |
| lt-app | 183.3 | 275.4 | 951.3 | 1261.6 | 98.0% |
| lt-worker | 3.9 | 40.6 | 93.9 | 94.9 | 1.4% |
| lt-mcp | 4.8 | 22.0 | 146.5 | 147.5 | 0.6% |

```
{
 "thresholds (k6 exit 0)": false,
 "k6 summary collected": true,
 "requests": 360837,
 "error_rate": 0.22197,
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
   "p50": 16.3,
   "p95": 41.0,
   "p99": 67.0,
   "max": 279.4,
   "error_rate": 0,
   "pass": true
  },
  "list": {
   "count": 3149,
   "rps": null,
   "p50": 31.3,
   "p95": 71.7,
   "p99": 102.6,
   "max": 305.6,
   "error_rate": 0,
   "pass": true
  },
  "write": {
   "count": 5517,
   "rps": null,
   "p50": 39.4,
   "p95": 107.0,
   "p99": 155.9,
   "max": 586.3,
   "error_rate": 0,
   "pass": true
  },
  "auth": {
   "count": 40,
   "rps": null,
   "p50": 79.1,
   "p95": 261.8,
   "p99": 284.2,
   "max": 286.8,
   "error_rate": 0,
   "pass": true
  },
  "ui": {
   "count": 5987,
   "rps": null,
   "p50": 31.7,
   "p95": 75.2,
   "p99": 123.7,
   "max": 283.2,
   "error_rate": 0,
   "pass": true
  },
  "mcp": {
   "count": 1259,
   "rps": null,
   "p50": 21.0,
   "p95": 48.1,
   "p99": 74.0,
   "max": 231.7,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 3149,
   "rps": null,
   "p50": 28.2,
   "p95": 55.8,
   "p99": 77.8,
   "max": 238.9,
   "error_rate": 0,
   "pass": true
  }
 },
 "2": {
  "read": {
   "count": 31125,
   "rps": null,
   "p50": 30.1,
   "p95": 123.0,
   "p99": 254.3,
   "max": 1843.2,
   "error_rate": 0.00042,
   "pass": true
  },
  "list": {
   "count": 6225,
   "rps": null,
   "p50": 46.7,
   "p95": 160.1,
   "p99": 314.5,
   "max": 1048.2,
   "error_rate": 0.00064,
   "pass": true
  },
  "write": {
   "count": 11145,
   "rps": null,
   "p50": 56.5,
   "p95": 271.4,
   "p99": 590.8,
   "max": 2228.9,
   "error_rate": 0.00054,
   "pass": true
  },
  "auth": {
   "count": 20,
   "rps": null,
   "p50": 169.2,
   "p95": 298.6,
   "p99": 327.0,
   "max": 334.1,
   "error_rate": 0,
   "pass": true
  },
  "ui": {
   "count": 11892,
   "rps": null,
   "p50": 51.5,
   "p95": 169.2,
   "p99": 329.8,
   "max": 1203.5,
   "error_rate": 8e-05,
   "pass": true
  },
  "mcp": {
   "count": 2490,
   "rps": null,
   "p50": 30.5,
   "p95": 98.0,
   "p99": 205.7,
   "max": 769.0,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 6225,
   "rps": null,
   "p50": 38.1,
   "p95": 122.8,
   "p99": 271.9,
   "max": 1323.1,
   "error_rate": 0.00064,
   "pass": true
  }
 },
 "3": {
  "read": {
   "count": 46875,
   "rps": null,
   "p50": 154.2,
   "p95": 414.4,
   "p99": 573.7,
   "max": 1236.2,
   "error_rate": 0.13382,
   "pass": false
  },
  "list": {
   "count": 9375,
   "rps": null,
   "p50": 175.7,
   "p95": 585.4,
   "p99": 840.5,
   "max": 1372.1,
   "error_rate": 0.13301,
   "pass": false
  },
  "write": {
   "count": 15993,
   "rps": null,
   "p50": 266.7,
   "p95": 1236.2,
   "p99": 1703.4,
   "max": 3393.1,
   "error_rate": 0.07472,
   "pass": false
  },
  "auth": {
   "count": 23,
   "rps": null,
   "p50": 429.9,
   "p95": 642.8,
   "p99": 684.5,
   "max": 696.2,
   "error_rate": 0.13043,
   "pass": false
  },
  "ui": {
   "count": 16229,
   "rps": null,
   "p50": 156.7,
   "p95": 602.9,
   "p99": 867.9,
   "max": 1828.1,
   "error_rate": 0.09434,
   "pass": false
  },
  "mcp": {
   "count": 3750,
   "rps": null,
   "p50": 123.1,
   "p95": 346.6,
   "p99": 495.5,
   "max": 893.6,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 9375,
   "rps": null,
   "p50": 186.2,
   "p95": 439.9,
   "p99": 605.3,
   "max": 1783.7,
   "error_rate": 0.13195,
   "pass": false
  }
 },
 "5": {
  "read": {
   "count": 78000,
   "rps": null,
   "p50": 95.8,
   "p95": 533.8,
   "p99": 745.0,
   "max": 1799.7,
   "error_rate": 0.47988,
   "pass": false
  },
  "list": {
   "count": 15600,
   "rps": null,
   "p50": 63.1,
   "p95": 788.8,
   "p99": 1119.5,
   "max": 2208.8,
   "error_rate": 0.50615,
   "pass": false
  },
  "write": {
   "count": 21724,
   "rps": null,
   "p50": 244.9,
   "p95": 1707.5,
   "p99": 2303.0,
   "max": 3643.2,
   "error_rate": 0.35735,
   "pass": false
  },
  "auth": {
   "count": 66,
   "rps": null,
   "p50": 354.9,
   "p95": 792.9,
   "p99": 925.6,
   "max": 1049.6,
   "error_rate": 0.39394,
   "pass": false
  },
  "ui": {
   "count": 18012,
   "rps": null,
   "p50": 117.2,
   "p95": 838.8,
   "p99": 1181.0,
   "max": 2031.3,
   "error_rate": 0.44992,
   "pass": false
  },
  "mcp": {
   "count": 6240,
   "rps": null,
   "p50": 99.3,
   "p95": 468.5,
   "p99": 638.6,
   "max": 1548.4,
   "error_rate": 0,
   "pass": true
  },
  "usage-post": {
   "count": 15600,
   "rps": null,
   "p50": 166.8,
   "p95": 566.8,
   "p99": 756.3,
   "max": 1397.4,
   "error_rate": 0.47192,
   "pass": false
  }
 }
}
```

Top statements:
```
5101|490519.0|96.16|107121|SELECT *, (SELECT octet_length(d.pdf) FROM customer_bill_document d WHERE d.customer_bill_id = customer_bill.id) AS pdf_size, (SELECT d.rendered_at FROM custome
16832|453918.6|26.97|16832|SELECT balance_ledger_check(acct)
25746|349836.1|13.59|25746|INSERT INTO usage_record (id, network_record_id, kind, quantity, roaming, throttled, msisdn, imsi, event_at, event_date, product_id, billing_account_id, status,
47637|247590.4|5.20|200625|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
4929|174891.2|35.48|103509|WITH page AS (SELECT id, created_at, $3 AS inventory FROM product UNION ALL SELECT id, created_at, $4 FROM inventory_product ORDER BY created_at, id OFFSET $1 L
75407|171671.9|2.28|75407|INSERT INTO event (id, api, event_type, resource, resource_id, occurred_at, payload, operator, request_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
99837|165931.1|1.66|275141|SELECT * FROM "billing_account" WHERE id = ANY($1)
31515|162411.9|5.15|31515|SELECT a.id, ( (SELECT coalesce(sum(amount), $2) FROM payment WHERE billing_account_id = a.id AND status = $3) - (SELECT coalesce(sum(amount + tax_amount), $4)
10290|157964.3|15.35|10290|INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id, request, amount, reason, description, failure_reason, operator, requested_at,
16832|133321.5|7.92|16832|INSERT INTO payment (billing_account_id, currency, amount, received_at, payment_method, status, payment_method_name, payment_method_type) VALUES ($1, $2, $3, $4
8052|129021.7|16.02|169092|SELECT * FROM "billing_account" ORDER BY created_at, id OFFSET $1 LIMIT $2
14132|126999.6|8.99|14132|UPDATE product_order_item SET state = $1 WHERE id = $2 RETURNING *
29742|104991.9|3.53|29742|EXISTS ( SELECT FROM funding_hold h WHERE h.billing_account_id = NEW.billing_account_id AND h.amount <> coalesce((SELECT sum(s.amount) FROM funding_hold_source
266881|103167.4|0.39|266881|SELECT u.*, s.token_hash FROM app_session s JOIN app_user u USING (username) WHERE s.token_hash = $1 AND NOT u.disabled AND u.role <> $4 AND s.expires_at > $2 A
43610|100816.1|2.31|136294|SELECT * FROM "billing_account" WHERE "customer_id" = ANY($1) ORDER BY created_at, id
25385|97287.0|3.83|25385|INSERT INTO idempotency_key (operator, method, route, key, request_hash, status_code, response, location, created_at, retained) VALUES ($1, $2, $3, $4, $5, $6,
16432|97089.5|5.91|16432|SELECT product_offering_on($1, $2) AS id
6691|96434.3|14.41|7297|SELECT p.*, o.id AS offering_id, o.name AS offering_name, o.code AS offering_code, o.details AS offering_details, s.id AS specification_id, s.name AS specificat
39959|90071.7|2.25|84126|SELECT DISTINCT ON (product_id) * FROM funded_interval WHERE product_id = ANY($1) ORDER BY product_id, lower(period) DESC, authorized_at DESC, supersedes_interv
6368|76406.2|12.00|6368|EXISTS ( SELECT FROM funding_conversion_bill t JOIN funding_hold_conversion c ON c.hold_id = t.hold_id WHERE t.billing_account_id = NEW.billing_account_id AND c

```
