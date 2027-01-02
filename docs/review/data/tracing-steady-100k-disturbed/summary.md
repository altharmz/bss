# tracing-steady-100k-disturbed

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 100k, sample 0.1

1 run (steady-20270102T005622); passed 1, reconciled 1; revision 8684868bf32e; start state b6f4efe4.
Throughput 55.99 requests/s (55.99 answered), errors 0.000 %.
Measured over the steady window, the first 60 s of load left out (540 s); over the whole k6 run 1 of 1 runs passed, errors 0.047 %.

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| list | 44.0 | 122.5 | 243.9 | 5.00 | 0.000 % |
| mcp | 32.7 | 98.6 | 223.9 | 2.00 | 0.000 % |
| read | 24.1 | 79.7 | 168.2 | 25.00 | 0.000 % |
| ui | 42.2 | 123.0 | 227.3 | 9.72 | 0.000 % |
| usage-post | 34.8 | 101.3 | 210.3 | 5.00 | 0.000 % |
| write | 47.1 | 165.2 | 333.4 | 9.27 | 0.000 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 77.8 | 109.0 | 1568 | 1585 |
| db | 59.5 | 101.5 | 3505 | 3919 |
| ingress | 7.4 | 9.8 | 132 | 143 |
| mcp | 2.0 | 16.2 | 144 | 169 |
| platform: argocd | 2.5 | 14.7 | 604 | 707 |
| platform: cert-manager | 0.4 | 0.7 | 110 | 111 |
| platform: cnpg-system | 0.5 | 0.6 | 49 | 50 |
| platform: keda | 0.9 | 1.3 | 141 | 142 |
| platform: kube-system | 1.3 | 1.5 | 96 | 99 |
| platform: monitoring | 8.0 | 13.0 | 1148 | 1174 |
| platform: traces | 21.0 | 158.0 | 236 | 378 |
| web | 0.2 | 0.2 | 5 | 6 |
| worker | 1.9 | 9.9 | 192 | 194 |
| (whole system) | 243.7 | 404.2 | 12733 | 13287 |

Idle before the load (whole system): CPU 55.2 %, memory 11517 MiB.
