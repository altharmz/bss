# Case study: a telecom BSS from Docker Compose to a measured Kubernetes lab

bss is a billing and subscriber management system for a telecom-style subscription
business, built on the TM Forum Open APIs: a FastAPI application, a billing worker, an MCP
connector and a React admin console over one PostgreSQL database. It runs in production
with Docker Compose on a small server. This case study follows the work that took it onto
Kubernetes: a local multi-node cluster that runs the same image, is deployed from this
public repository by Argo CD, and is measured against Docker Compose at 10k and 100k
subscribers.

Every figure below links to its evidence and names the make target that reproduces it.
The runbook is [lab.md](../lab.md); the decisions, with the options rejected, are
[decisions/platform.md](../decisions/platform.md); to build the lab yourself, follow the
README's [Quick Start](../../README.md#kubernetes-lab).

## In short

- **The question.** Can a transactional billing monolith scale out on Kubernetes without
  giving up its money guarantees, and what does the platform cost compared with Docker
  Compose?
- **The approach.** Keep the monolith and one database (K-02); make the billing run and
  the prepaid review parallel inside it, behind one coordinator (K-09); prove every claim
  with a scripted experiment or a controlled, repeated benchmark that reconciles the
  money before and after.
- **The result so far.** At the 1x peak on the 10k dataset both platforms meet every
  latency and error target; the lab adds a few milliseconds a request and costs about
  0.75 CPU and 6.7 GiB more for the platform itself. The 100k daily billing run goes
  from 29 to 11 minutes with four workers, with the same billing digest. Under load, the
  api loses no request to a pod kill, a node drain or a broken release, and answers only
  503s (with `Retry-After`) through a database failover and a two-minute database outage
  (the single-pod MCP connector is judged apart); two experiments still lose requests and
  are open.
- **The constraints.** Local only, additive (Compose and production unchanged), public
  and reproducible: no account, token or key, and no secret in git.

## Starting point

| | |
|---|---|
| Application | FastAPI on PostgreSQL 16, one image for the api, the billing worker and the MCP connector; money in `Decimal`, one injected clock ([overview.md](../overview.md)) |
| Production | Docker Compose on a small VPS, beside shared PostgreSQL and Caddy ([operations.md](../operations.md)) |
| Billing | one worker holds an advisory lock and runs the daily billing run of every account due, one transaction per account ([billing-worker.md](../billing-worker.md)) |
| Load test | a 100,000-subscriber synthetic dataset and k6 scenarios on a 4-CPU budget of a laptop: the 1x peak met with a factor of two to spare ([loadtest-results.md](../loadtest-results.md#summary)) |

The goal of the phase ([platform.md](../decisions/platform.md#scope)) is a cloud-native
system that can grow towards a million subscribers. This phase is local only: a k3d lab,
validated at 10k and 100k, ending in the
[Architecture and Performance Review](../review/architecture-performance-100k.md) (#793),
which planning for 1M starts from.

## Architecture

```mermaid
flowchart LR
    user([Browser, MCP client, k6])
    subgraph k3d["k3d cluster bss-lab: 1 server, 3 agents (Docker on the workstation)"]
        traefik["Traefik ingress<br/>bss / grafana / argocd .lab.localhost:8443"]
        subgraph bss["namespace bss (restricted Pod Security, default-deny NetworkPolicies)"]
            web["web<br/>nginx, the built UI<br/>2 pods"]
            api["api<br/>uvicorn, 2 processes per pod<br/>2-5 pods (HPA on CPU)"]
            mcp["mcp<br/>MCP connector<br/>1 pod, RWO volume"]
            worker["worker<br/>coordinator + standby<br/>advisory lock"]
            pool["billing-worker<br/>pool 0-4 pods"]
            migrate["bss-migrate Job<br/>PreSync hook"]
            db[("bss-db<br/>PostgreSQL 16<br/>CloudNativePG")]
        end
        subgraph platform["platform namespaces"]
            argocd["Argo CD<br/>app-of-apps"]
            prom["Prometheus + Grafana"]
            keda["KEDA"]
            certm["cert-manager<br/>in-cluster CA"]
            cnpg["CloudNativePG operator"]
        end
        registry[("local registry<br/>images by digest")]
    end
    github[("github.com/altharmz/bss<br/>public, read anonymously")]

    user --> traefik
    traefik --> web & api & mcp
    mcp --> api
    api & worker & pool & migrate --> db
    worker -. "claims queue" .- pool
    github --> argocd
    argocd -->|"sync"| bss
    prom -->|"scrape /metrics"| api
    keda -->|"accounts due"| prom
    keda -->|"scale 0-4"| pool
    cnpg --> db
    certm --> traefik
    registry --> bss
```

- **One image, one database.** The api, both worker roles, the MCP connector and the
  migration Job run the bss image of one commit, by digest (K-02, K-05). The database
  is a CloudNativePG cluster (K-06); the connection budget derives from its
  `max_connections`, and the autoscalers' maxima derive from the budget
  ([lab.md](../lab.md#connections)).
- **The billing pool.** The worker holding the advisory lock is the coordinator: it
  starts, takes over and closes each run. The billing workers only claim queued accounts
  of the running run, one transaction each; a killed one rolls its account back (K-09,
  [billing-worker.md](../billing-worker.md#the-billing-queue-and-the-pool)). KEDA scales
  the pool from 0 to 4 on the accounts due, read through Prometheus (K-15).
- **Git is the source.** Argo CD reads the public repository anonymously; the only state
  outside git is the revision and the image digests of the last local build (K-14). The
  `local` overlay may change only sizing, replicas, placement, storage and PostgreSQL
  parameters (K-04), so the base deploys unchanged to another cluster.
- **Secure by default.** Every bss pod meets the `restricted` profile and runs under its
  own ServiceAccount without a token; default-deny NetworkPolicies allow only the paths
  each workload needs (K-11). Secrets are generated in the cluster at install (K-12).

## Decisions

The decisions K-01 to K-17, approved on 18 December 2026 before the work began, each
with its context, the options rejected and the consequences, are in
[platform.md](../decisions/platform.md):

| Decision | In one line |
|---|---|
| [K-01](../decisions/platform.md#k-01-the-lab-is-additive) | the lab is additive: Docker Compose, the load tests and production stay unchanged |
| [K-02](../decisions/platform.md#k-02-keep-the-transactional-monolith) | keep the transactional monolith and one database; scale it out, do not split it |
| [K-03](../decisions/platform.md#k-03-k3s-through-k3d) | k3s through k3d: a multi-node cluster in Docker, with no `sudo` |
| [K-04](../decisions/platform.md#k-04-kustomize-with-a-sizing-only-overlay) | Kustomize with a sizing-only `local` overlay, enforced by a test |
| [K-05](../decisions/platform.md#k-05-the-bss-image-by-digest-without-a-registry-account) | the bss image by digest from a local registry; no registry account |
| [K-06](../decisions/platform.md#k-06-postgresql-through-cloudnativepg) | PostgreSQL through CloudNativePG, with a replica for the failover experiment |
| [K-07](../decisions/platform.md#k-07-liveness-readiness-and-startup-probes) | liveness without the database, readiness with it: an outage makes pods unready, never restarts them |
| [K-08](../decisions/platform.md#k-08-migrations-as-a-presync-job) | migrations as a Job before the rollout; a failed migration changes no Deployment |
| [K-09](../decisions/platform.md#k-09-parallel-billing-and-prepaid-review) | the billing run and the prepaid review in parallel: one coordinator, a pool that claims accounts |
| [K-10](../decisions/platform.md#k-10-usage-intake-stays-in-the-worker-until-measured) | usage intake stays in the worker until a measurement says otherwise (it did not) |
| [K-11](../decisions/platform.md#k-11-security-baseline) | Pod Security Admission, a ServiceAccount per workload, default-deny NetworkPolicies |
| [K-12](../decisions/platform.md#k-12-lab-secrets-generated-at-install) | secrets generated at install, in the cluster only; none in git, not even sealed |
| [K-13](../decisions/platform.md#k-13-observability) | Prometheus and Grafana from git, the Compose alert rules reused; logs optional |
| [K-14](../decisions/platform.md#k-14-gitops-with-anonymous-read-only-argo-cd) | GitOps with anonymous, read-only Argo CD; no write-back |
| [K-15](../decisions/platform.md#k-15-keda-scales-the-billing-worker-pool) | KEDA scales the billing pool on the queue, with a safe fallback when the metric is lost |
| [K-16](../decisions/platform.md#k-16-k6-outside-the-cluster) | k6 outside the cluster, on its own CPUs, so the load generator does not compete with what it measures |
| [K-17](../decisions/platform.md#k-17-controlled-measurements) | controlled measurements: a pinned revision, a frozen dataset, a recorded start state |

## What was measured

**Where the numbers come from.** A laptop CPU (AMD Ryzen 5 PRO 4650U, 6 cores and 12
threads) in WSL2, 20 GB for Docker. In the benchmarks the system under test is pinned to 4
logical CPUs and k6 to 2 others (K-16). These are not server numbers; they compare
designs and platforms on one machine. Every run records its revision, image digests,
manifest hash, dataset and business date (portability rule 6), and every experiment runs
`make reconcile` before and after: every money check that passed before must pass after
([loadtest.md](../loadtest.md#reconciliation)). The 10k and 100k datasets are
regenerated with `make loadtest-seed` (README, "Datasets").

### Compose against Kubernetes

k6's `steady` mix at 1x for 30 minutes on the 10k dataset, three controlled runs per
platform from the same start state, revision and image
([loadtest-results.md](../loadtest-results.md#compose-against-kubernetes-791); per-run
data: [review/data/api-steady-10k](../review/data/api-steady-10k/summary.md)):

| Figure | Compose | Kubernetes lab | Reproduce |
|---|---|---|---|
| Requests a second (offered 56) | 55.83 | 56.03 | `make loadtest-bench-api SCENARIO=steady DATASET=10k DATE=2026-12-22 RUNS=3` and `make lab-bench-api SCENARIO=steady DATASET=10k DATE=2026-12-22 RUNS=3 REVISION=<commit>` |
| Errors | 0.000 % | 0.000 % | the same |
| Slowest group's p99 | 142.9 ms (`write`) | 170.7 ms (`ui`) | the same |
| CPU under load, whole system | 1.39 CPUs | 2.15 CPUs | the same |
| Memory idle, whole system | 2.1 GiB | 8.6 GiB | the same |
| The medians and ranges of all six runs | | | `make bench-summary NAME=api-steady-10k RUNS="loadtest/out/bench-*-10k-*/steady-*"` |

Both meet every target (p95 below 1 s, p99 below 1.5 s, errors below 0.1 % per group)
with the slowest p99 at a tenth of the limit. The bss components use about the same CPU on
both; the difference is the platform: k3s itself, Prometheus and Grafana, Argo CD, KEDA,
cert-manager and the operator. Steady at 100k, stress and the scaling benchmarks are the
rest of the campaign (#826).

![Grafana's bss lab: API dashboard over a lab run of the steady benchmark on 23 December 2026: about 11 requests a second per api pod for 30 minutes, p50 near 25 ms and p95 near 90 ms, no 5xx and no refused requests](images/grafana-api-steady-10k.png)

### Scaling the billing run and the prepaid review

From one restored `seed100k` dump, no load, the billing digest compared at every count
([lab-experiments.md](../lab-experiments.md#the-parallel-billing-run-782)):

| Figure | Value | Evidence | Reproduce |
|---|---|---|---|
| The daily run of 100,000 accounts, 1 / 2 / 4 workers | 1,750 s / 990 s / 668 s (57, 101, 150 accounts a second), every digest equal | [billing-scale](../lab-experiments.md#billing-scale) | `make lab-experiment NAME=billing-scale WORKERS="1 2 4"` |
| The full prepaid review's lifecycle pass, 1 / 2 / 4 workers | 113.3 s / 77.5 s / 58.2 s, every review digest equal | [review-scale](../lab-experiments.md#review-scale) | `make lab-experiment NAME=review-scale WORKERS="1 2 4"` |
| The coordinator killed while the pool bills | the standby holds the lock 13.1 s later; 530 accounts billed with no coordinator; same digest | [worker-coordinator-failover](../lab-experiments.md#worker-coordinator-failover) | `make lab-experiment NAME=worker-coordinator-failover` |
| KEDA's scale-out from 0 | first billing worker Ready 35.5 s after the run's request, 4 after 65.1 s; back to 0 347 s after the run's end | [billing-autoscale](../lab-experiments.md#billing-autoscale) | `make lab-experiment NAME=billing-autoscale` |
| The metric lost, then stale | the fallback holds 4 billing workers; the pool is never scaled in blind | [billing-autoscale](../lab-experiments.md#billing-autoscale) | the same |
| Memory per worker pod | billing workers about 115 MiB throughout; the coordinator peaks at 302 MiB (268 MiB with the heap trim) | [worker-memory](../lab-experiments.md#worker-memory) | `make lab-experiment NAME=worker-memory VARIANTS=default,trim` |

The speed-up flattens because the database, the workers and the cluster share 6 cores
of one laptop; where the ceiling lies on real nodes is a question the [review](../review/architecture-performance-100k.md#10-projections-and-assumptions) leaves to the next phase.

![Grafana's bss lab: billing pool dashboard over three controlled prepares of the 10k benchmark on 22 and 23 December 2026: at each fresh copy's first wake-up the accounts due rise to about 9,500 and drain within minutes; both worker replicas are available, apart from each prepare's restart, and one holds the billing lock](images/grafana-billing-pool.png)

### Failure experiments

Each runs k6's `steady` mix through the ingress from start to end and is judged in
phases: 5 minutes of normal operation before, the failure window, the recovery, 5 minutes
after, and the reconciliation ([lab.md](../lab.md#experiments)). The results of #790 ran
unattended from the controlled state of `make lab-experiments DATASET=100k
DATE=2026-12-20` ([lab-experiments.md](../lab-experiments.md#the-reliability-experiments-790)):

| Experiment | Verdict | Failure window and recovery | Reproduce |
|---|---|---|---|
| An api pod killed | pass | 2,882 requests, none failed; the replacement Ready 26.1 s after | `make lab-experiment NAME=pod-kill` |
| A node drained | pass | 3,042 requests, none failed; drained in 29.2 s | `make lab-experiment NAME=drain` |
| A release that fails readiness | pass | none failed (mcp apart); its pod never served; Argo CD rolled it back, every pod on the release of git 80.1 s later | `make lab-experiment NAME=rollback` |
| The database primary deleted | pass | every failed request a 503; the replica promoted and Ready 22.5 s after; digest unchanged | `make lab-experiment NAME=db-failover` |
| The database cut off for 2 minutes | pass | every failed request a 503; every api pod Ready 15.8 s after the cut ended; no restart; digest unchanged | `make lab-experiment NAME=db-outage` |
| The billing lock holder killed mid-run | pass | the standby holds the lock 13.7 s later; the run completes with the uninterrupted run's digest | `make lab-experiment NAME=worker-failover` (after `NAME=worker-baseline`, [#780](../lab-experiments.md#worker-baseline-and-worker-failover)) |
| A new release rolled out | **fail** | 98 requests answered 503 by the new pods' in-flight bound in the last 10 s (#825) | `make lab-experiment NAME=rollout` |
| An agent node stopped | **fail** | 822 failed, most before Kubernetes took the node's pods out of the endpoints (52 s to NotReady); replaced after the 300 s toleration (#825) | `make lab-experiment NAME=node-stop` |
| The api under 1x to 5x load | ceiling found | 2 to 5 pods; 1x within the targets, 2x 0.24 % errors, 3x 5 % ([#780](../lab-experiments.md#autoscale)) | `make lab-experiment NAME=autoscale` |

The experiments found and fixed real defects on the way: a request without its database
answered 500 instead of 503, the api came back 40 s after the database because of the
pool's reconnect back-off, a new api pod was throttled into 503s by a CPU limit of 1, and
Argo CD re-synced a broken release after the rollback. Each finding and its fix is in
[lab-experiments.md](../lab-experiments.md).

### The platform itself

| Figure | Value | Evidence | Reproduce |
|---|---|---|---|
| A fresh cluster to a healthy GitOps lab | 433 s (`make lab-gitops` 324 s), images from Docker's cache | [lab.md](../lab.md#gitops) | `make lab-up lab-secrets lab-build lab-gitops` |
| The manifests checked offline | every check in 14 s, from a fresh clone | [lab.md](../lab.md#checks) | `make lab-check` |
| The NetworkPolicies proven with real connections | 52 checks passed in 30 s | [lab.md](../lab.md#proving-it) | `make lab-netcheck` |
| A controlled start: the 4.1 GB database copied from its frozen template | 29 to 32 s, against 539 s for the restore it replaces; two prepares identical in every field | [lab.md](../lab.md#measurement-mode) | `make lab-bench-prepare DATASET=100k DATE=2026-12-20` |
| Usage intake without a broker (K-10) | 700 records a second for an hour stored as offered; one worker stores 988 a second | [loadtest-results.md](../loadtest-results.md#usage-ingestion-789) | `make loadtest-ingest RATE=700` |
| The monitoring stack's memory | 0.97 GB of its 1.25 GB budget | [lab.md](../lab.md#monitoring) | `make lab-monitoring-check` |

![The Argo CD applications view after make lab-gitops on a fresh cluster: eight Applications, all Healthy and Synced](../images/lab-argocd-applications.png)

## Open and next

- **Open findings:** rollout and node-stop lose requests to the api's in-flight bound
  (#825); the billing experiments do not yet run under the unattended suite (#824); the
  1x peak during the daily billing run misses the targets (#806); legacy refund lines in
  the 100k dump fail one reconciliation check, the same before and after every run
  (#797).
- **Reproducing from a plain clone:** nothing needs an account. The lab runs from the
  clone; the dataset generator, the experiments and the benchmarks run in a workspace
  that `make local-workspace NAME=<name>` creates without GitHub (#829).
- **Next:** the remaining benchmarks at 10k and 100k (#826), then the Architecture and
  Performance Review at 100k (#793), the deliverable of this phase. Planning for one
  million subscribers, remote infrastructure and costs follow the review.
