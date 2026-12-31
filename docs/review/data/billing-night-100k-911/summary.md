# billing-night-100k-911

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## compose, 100k

1 run (billing-night-20261231T201010); passed 1, reconciled 1; revision 1cb64847a1fc; start state b6f4efe4.
Throughput 11.11 requests/s (11.11 answered), errors 0.000 %.

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 56.6 | 89.6 | 98.9 | 0.00 | 0.000 % |
| list | 31.8 | 65.1 | 100.5 | 1.00 | 0.000 % |
| mcp | 21.5 | 48.3 | 64.3 | 0.40 | 0.000 % |
| read | 15.3 | 33.6 | 50.3 | 4.99 | 0.000 % |
| ui | 26.4 | 55.7 | 76.3 | 1.92 | 0.000 % |
| usage-post | 26.6 | 50.0 | 68.1 | 1.00 | 0.000 % |
| write | 31.1 | 89.4 | 114.1 | 1.80 | 0.000 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| lt-app | 14.4 | 43.8 | 546 | 549 |
| lt-db | 33.7 | 275.0 | 2348 | 2634 |
| lt-mcp | 0.9 | 7.7 | 144 | 148 |
| lt-worker | 9.6 | 45.9 | 105 | 111 |
| (whole system) | 58.6 | 286.5 | 3142 | 3435 |

Idle before the load (whole system): CPU 3.3 %, memory 2423 MiB.
