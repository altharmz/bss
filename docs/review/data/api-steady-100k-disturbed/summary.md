# api-steady-100k-disturbed

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

## compose, 100k

2 runs (steady-20261226T115455, steady-20261226T125059); passed 0, reconciled 2; revision 6e0b10ce9da0; start state b6f4efe4.
Throughput 55.83 (55.81-55.85) requests/s (55.38 (55.12-55.65) answered), errors 0.803 (0.365-1.241) %.
Measured over the steady window, the first 60 s of load left out (1740 s); over the whole k6 run 0 of 2 runs passed, errors 0.783 (0.353-1.213) %.

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| list | 49.7 (48.7-50.7) | 397.7 (242.2-553.2) | 1206.8 (754.5-1659.2) | 5.00 | 0.937 (0.528-1.345) % |
| mcp | 34.5 (33.4-35.5) | 273.4 (186.1-360.8) | 844.5 (565.4-1123.5) | 2.00 | 0.000 % |
| read | 24.4 (23.2-25.6) | 300.1 (169.8-430.5) | 955.9 (633.7-1278.0) | 25.01 | 1.036 (0.455-1.618) % |
| ui | 45.1 (42.1-48.2) | 293.3 (183.9-402.7) | 899.4 (520.8-1278.0) | 9.79 (9.78-9.81) | 0.560 (0.188-0.931) % |
| usage-post | 36.6 (36.2-37.1) | 326.7 (176.0-477.4) | 1034.2 (650.0-1418.3) | 5.00 | 0.770 (0.356-1.183) % |
| write | 53.0 (49.9-56.0) | 484.6 (281.1-688.0) | 1776.2 (986.2-2566.1) | 9.03 (8.99-9.06) | 0.542 (0.304-0.780) % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| lt-app | 111.3 (105.0-117.7) | 340.8 (279.8-401.7) | 669 (653-685) | 680 (667-694) |
| lt-db | 73.2 (69.5-76.9) | 254.1 (241.6-266.5) | 2623 (2549-2696) | 2763 (2762-2764) |
| lt-mcp | 2.7 (2.6-2.8) | 18.9 (9.9-28.0) | 145 (141-150) | 146 (142-150) |
| lt-worker | 2.0 (1.8-2.2) | 40.2 (35.6-44.8) | 90 (90-90) | 93 (91-94) |
| (whole system) | 189.2 (179.3-199.1) | 549.5 (493.6-605.3) | 3527 (3442-3612) | 3674 (3659-3689) |

Idle before the load (whole system): CPU 16.9 (1.6-32.2) %, memory 2888 (2576-3200) MiB.
