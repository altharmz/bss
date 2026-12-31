# soak-100k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## compose, 100k

1 run (soak-20261228T215910); passed 1, reconciled 1; revision 6d3cc770a5b1; start state b6f4efe4.
Throughput 55.84 requests/s (55.84 answered), errors 0.000 %.

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 70.3 | 131.6 | 162.9 | 0.00 | 0.000 % |
| list | 35.1 | 73.9 | 108.3 | 5.00 | 0.000 % |
| mcp | 23.5 | 50.7 | 73.5 | 2.00 | 0.000 % |
| read | 16.3 | 42.3 | 69.6 | 24.98 | 0.001 % |
| ui | 29.6 | 66.2 | 95.9 | 9.90 | 0.000 % |
| usage-post | 25.7 | 55.3 | 80.2 | 5.00 | 0.001 % |
| write | 36.6 | 102.5 | 151.7 | 8.96 | 0.000 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| lt-app | 73.8 | 153.0 | 661 | 670 |
| lt-db | 57.7 | 272.0 | 2632 | 2800 |
| lt-mcp | 1.6 | 10.2 | 144 | 144 |
| lt-worker | 3.0 | 58.8 | 104 | 111 |
| (whole system) | 136.1 | 370.6 | 3540 | 3712 |

Idle before the load (whole system): CPU 22.5 %, memory 2528 MiB.
