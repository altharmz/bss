# api-steady-100k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## compose, 100k

1 run (steady-20261226T173140); passed 1, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Throughput 56.01 requests/s (56.01 answered), errors 0.000 %.
Measured over the steady window, the first 60 s of load left out (1740 s); over the whole k6 run 1 of 1 runs passed, errors 0.000 %.

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| list | 32.4 | 72.6 | 107.9 | 5.00 | 0.000 % |
| mcp | 20.3 | 43.0 | 63.5 | 2.00 | 0.000 % |
| read | 16.9 | 43.4 | 71.9 | 25.01 | 0.000 % |
| ui | 29.9 | 67.7 | 97.6 | 9.84 | 0.000 % |
| usage-post | 25.1 | 53.4 | 75.4 | 5.00 | 0.000 % |
| write | 38.2 | 105.0 | 156.7 | 9.16 | 0.000 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| lt-app | 74.8 | 145.2 | 694 | 703 |
| lt-db | 51.4 | 244.9 | 2349 | 2592 |
| lt-mcp | 1.7 | 8.7 | 148 | 152 |
| lt-worker | 1.7 | 29.4 | 90 | 91 |
| (whole system) | 129.7 | 313.7 | 3280 | 3532 |

Idle before the load (whole system): CPU 1.4 %, memory 2476 MiB.

## lab, 100k

1 run (steady-20261226T234516); passed 1, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Throughput 55.83 requests/s (55.83 answered), errors 0.001 %.
Measured over the steady window, the first 60 s of load left out (1740 s); over the whole k6 run 1 of 1 runs passed, errors 0.022 %.

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| list | 43.9 | 106.8 | 177.2 | 5.00 | 0.000 % |
| mcp | 35.1 | 86.1 | 136.8 | 2.00 | 0.000 % |
| read | 23.9 | 66.6 | 121.9 | 25.00 | 0.000 % |
| ui | 42.9 | 107.6 | 167.9 | 9.86 | 0.000 % |
| usage-post | 35.8 | 84.5 | 147.9 | 5.00 | 0.011 % |
| write | 47.0 | 148.1 | 231.0 | 8.97 | 0.000 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 86.9 | 106.1 | 1534 | 1544 |
| db | 62.1 | 113.6 | 2655 | 2862 |
| ingress | 8.8 | 10.7 | 93 | 99 |
| mcp | 1.9 | 18.0 | 146 | 146 |
| platform: argocd | 2.6 | 18.9 | 525 | 649 |
| platform: cert-manager | 0.5 | 0.8 | 126 | 128 |
| platform: cnpg-system | 0.5 | 0.8 | 59 | 60 |
| platform: keda | 1.0 | 1.3 | 157 | 159 |
| platform: kube-system | 1.4 | 1.8 | 115 | 118 |
| platform: monitoring | 8.1 | 20.7 | 1124 | 1159 |
| web | 0.2 | 0.2 | 9 | 9 |
| worker | 2.4 | 11.9 | 193 | 194 |
| (whole system) | 220.0 | 443.4 | 9312 | 9482 |

Idle before the load (whole system): CPU 85.2 %, memory 8828 MiB.
