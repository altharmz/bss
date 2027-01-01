# lab experiments (2026-12-31T23:06:44+00:00)

Verdict: **FAIL**: 8 of 9 experiments passed. Dataset 100k, business date 2026-12-20.

| Experiment | Verdict | Minutes | Start state | Report | Summary |
|---|---|---|---|---|---|
| pod-kill | pass | 29.2 | b6f4efe448ccbcfd | loadtest/out/lab-pod-kill-20270101T021739 | pod-kill: every criterion of every phase passed. |
| drain | pass | 20.2 | b6f4efe448ccbcfd | loadtest/out/lab-drain-20270101T023759 | drain: every criterion of every phase passed. |
| node-stop | FAIL | 3.4 | b6f4efe448ccbcfd | loadtest/out/lab-node-stop-20270101T025810 | error: CalledProcessError: Command '['~/.local/bin/kubectl', '--kubeconfig', '~/.local/share/bss/lab/kubeconfig', '-n', 'kube-system', 'wait', '--for=condition=Ready', 'pod', '-l', 'app.kubernetes.io/name=traefik', '--timeout=180s']' returned non-zero exit status 1. |
| rollout | pass | 23.0 | b6f4efe448ccbcfd | loadtest/out/lab-rollout-20270101T030133 | rollout: every criterion of every phase passed. |
| rollback | pass | 22.3 | b6f4efe448ccbcfd | loadtest/out/lab-rollback-20270101T032434 | rollback: every criterion of every phase passed. |
| db-failover | pass | 31.6 | b6f4efe448ccbcfd | loadtest/out/lab-db-failover-20270101T034655 | db-failover: every criterion of every phase passed. |
| db-outage | pass | 21.6 | b6f4efe448ccbcfd | loadtest/out/lab-db-outage-20270101T041829 | db-outage: every criterion of every phase passed. |
| worker-baseline (reference) | pass | 31.8 | b6f4efe448ccbcfd | loadtest/out/lab-worker-baseline-20270101T044008 | worker-baseline: every criterion of every phase passed. |
| worker-failover | pass | 31.8 | b6f4efe448ccbcfd | loadtest/out/lab-worker-failover-20270101T051148 | worker-failover: every criterion of every phase passed. |
| billing-autoscale | pass | 22.3 | b6f4efe448ccbcfd | loadtest/out/lab-billing-autoscale-20270101T054336 | billing-autoscale: every criterion of every phase passed. |

## Grafana

- pod-kill: [api](https://grafana.lab.localhost:8443/d/bss-lab-api?from=1798758404123&to=1798760158568)
- drain: [api](https://grafana.lab.localhost:8443/d/bss-lab-api?from=1798760158570&to=1798761369609)
- node-stop: [api](https://grafana.lab.localhost:8443/d/bss-lab-api?from=1798761369610&to=1798761575823)
- rollout: [api](https://grafana.lab.localhost:8443/d/bss-lab-api?from=1798761575824&to=1798762953996)
- rollback: [api](https://grafana.lab.localhost:8443/d/bss-lab-api?from=1798762953998&to=1798764290848)
- db-failover: [api](https://grafana.lab.localhost:8443/d/bss-lab-api?from=1798764290849&to=1798766185487), [postgresql](https://grafana.lab.localhost:8443/d/bss-lab-postgresql?from=1798764290849&to=1798766185487)
- db-outage: [api](https://grafana.lab.localhost:8443/d/bss-lab-api?from=1798766185488&to=1798767483434), [postgresql](https://grafana.lab.localhost:8443/d/bss-lab-postgresql?from=1798766185488&to=1798767483434)
- worker-baseline: [api](https://grafana.lab.localhost:8443/d/bss-lab-api?from=1798767483434&to=1798769390236), [postgresql](https://grafana.lab.localhost:8443/d/bss-lab-postgresql?from=1798767483434&to=1798769390236), [billing](https://grafana.lab.localhost:8443/d/bss-lab-billing?from=1798767483434&to=1798769390236)
- worker-failover: [api](https://grafana.lab.localhost:8443/d/bss-lab-api?from=1798769390238&to=1798771296778), [postgresql](https://grafana.lab.localhost:8443/d/bss-lab-postgresql?from=1798769390238&to=1798771296778), [billing](https://grafana.lab.localhost:8443/d/bss-lab-billing?from=1798769390238&to=1798771296778)
- billing-autoscale: [api](https://grafana.lab.localhost:8443/d/bss-lab-api?from=1798771296780&to=1798772632667), [postgresql](https://grafana.lab.localhost:8443/d/bss-lab-postgresql?from=1798771296780&to=1798772632667), [billing](https://grafana.lab.localhost:8443/d/bss-lab-billing?from=1798771296780&to=1798772632667)
