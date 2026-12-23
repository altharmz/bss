# api-steady-10k-disturbed

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

## compose, 10k

1 runs (steady-20261223T003129); passed 1, reconciled 1; revision f5bd4173c54e; start state daaca850.
Throughput 55.91 requests/s, errors 0.036 %.
Measured over the steady window, the first 60 s of load left out (1740 s); over the whole k6 run 0 of 1 runs passed, errors 0.148 %.

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| list | 68.4 | 190.6 | 378.1 | 5.00 | 0.046 % |
| mcp | 43.8 | 123.2 | 260.1 | 2.00 | 0.000 % |
| read | 34.5 | 131.1 | 286.0 | 25.01 | 0.055 % |
| ui | 70.1 | 208.7 | 395.5 | 9.87 | 0.017 % |
| usage-post | 56.2 | 157.9 | 336.7 | 5.00 | 0.011 % |
| write | 71.1 | 231.2 | 485.1 | 9.03 | 0.019 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| lt-app | 137.1 | 263.9 | 702 | 714 |
| lt-db | 86.4 | 234.8 | 2402 | 2563 |
| lt-mcp | 3.2 | 12.3 | 139 | 139 |
| lt-worker | 3.9 | 44.8 | 93 | 94 |
| (whole system) | 230.6 | 433.6 | 3335 | 3509 |

Idle before the load (whole system): CPU 12.9 %, memory 1949 MiB.

## lab, 10k

1 runs (steady-20261223T044212); passed 1, reconciled 1; revision f5bd4173c54e; start state daaca850.
Throughput 55.77 requests/s, errors 0.023 %.
Measured over the steady window, the first 60 s of load left out (1740 s); over the whole k6 run 0 of 1 runs passed, errors 0.045 %.

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| list | 45.5 | 126.4 | 848.3 | 5.00 | 0.012 % |
| mcp | 32.3 | 92.9 | 654.6 | 2.00 | 0.000 % |
| read | 24.2 | 78.8 | 642.6 | 24.99 | 0.018 % |
| ui | 47.1 | 135.5 | 505.7 | 9.75 | 0.053 % |
| usage-post | 39.3 | 106.7 | 747.3 | 5.00 | 0.023 % |
| write | 48.9 | 136.7 | 591.1 | 9.03 | 0.013 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 89.6 | 148.5 | 1461 | 1479 |
| db | 55.1 | 96.8 | 2715 | 2803 |
| ingress | 9.2 | 12.7 | 148 | 162 |
| mcp | 1.9 | 17.2 | 147 | 147 |
| platform: argocd | 2.8 | 21.9 | 687 | 777 |
| platform: cert-manager | 0.5 | 0.8 | 142 | 143 |
| platform: cnpg-system | 0.4 | 0.6 | 68 | 69 |
| platform: keda | 1.0 | 1.4 | 187 | 188 |
| platform: kube-system | 1.3 | 1.9 | 104 | 106 |
| platform: monitoring | 7.9 | 13.7 | 1233 | 1270 |
| web | 0.2 | 0.2 | 10 | 10 |
| worker | 2.8 | 20.0 | 181 | 182 |
| (whole system) | 219.3 | 384.1 | 10080 | 10257 |

Idle before the load (whole system): CPU 49.8 %, memory 8911 MiB.
