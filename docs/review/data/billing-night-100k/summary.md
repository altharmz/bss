# billing-night-100k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## compose, 100k

1 run (billing-night-20261229T041526); passed 1, reconciled 1; revision 6d3cc770a5b1; start state b6f4efe4.
Throughput 11.10 requests/s (11.10 answered), errors 0.000 %.

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 91.9 | 127.7 | 148.3 | 0.00 | 0.000 % |
| list | 34.1 | 70.7 | 104.6 | 1.00 | 0.000 % |
| mcp | 22.9 | 45.1 | 64.7 | 0.40 | 0.000 % |
| read | 16.2 | 36.0 | 52.6 | 4.98 | 0.000 % |
| ui | 28.8 | 60.0 | 85.4 | 1.94 | 0.000 % |
| usage-post | 28.5 | 50.3 | 66.7 | 1.00 | 0.000 % |
| write | 34.0 | 97.1 | 122.1 | 1.78 | 0.000 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| lt-app | 15.7 | 42.5 | 548 | 555 |
| lt-db | 31.8 | 288.8 | 2461 | 2699 |
| lt-mcp | 0.3 | 6.9 | 140 | 140 |
| lt-worker | 10.8 | 53.7 | 104 | 110 |
| (whole system) | 58.6 | 308.4 | 3253 | 3483 |

Idle before the load (whole system): CPU 21.2 %, memory 3099 MiB.
