# Architecture and Performance Review at 100k subscribers

This review closes the local phase of the Kubernetes initiative
([platform.md](../decisions/platform.md#scope)): a k3d lab that runs the same image as
Docker Compose, validated at 10k and 100k subscribers. It says what was built, what was
measured, what limits it and what the next phase should do first.

**How to read the figures.** Every statement with a number is one of three kinds:

| Label | Meaning |
|---|---|
| **Measured** | read from a committed result; the source is linked or named beside it |
| **Projection** | calculated from measured figures; the formula and its inputs are shown |
| **Assumption** | taken as true without a measurement; the review says what would test it |

Sections 2 to 7 hold measured results unless a line says otherwise. All projections are in
[section 10](#10-projections-and-assumptions).

## 1. In short

- **The billing monolith scales out without losing its money guarantees.** One, two and four
  workers give the same billing digest, and killing a worker or the coordinator bills nobody
  twice (measured).
- **On one small host, Docker Compose is the better platform.** Both platforms carry the normal
  peak within every target, but on the same four CPUs Kubernetes reaches its ceiling earlier
  (86 against 140 answered requests a second) and needs 0.9 CPU and 5.9 GiB more under the
  same load (measured, one run each).
- **Kubernetes earns its cost in recovery.** A killed pod, a drained node, a rollout and a
  broken release lose no API request, and a database failover answers only clean 503s for
  under half a minute (measured). The Compose stack has no equivalent of these.
- **More API pods do not help on one host.** They share its CPUs, and they admit more
  requests into an overload, which makes it slower to refuse (measured).
- **The lab cannot answer the question that matters next:** how the system scales over several
  real machines. All nodes of the lab share one laptop CPU.

## 2. Architecture as implemented

One PostgreSQL database and one bss image, run in five roles. The diagram and the decisions,
one line each, are in the [case study](../case-study/README.md#architecture); the reasons
and rejected options are in [platform.md](../decisions/platform.md).

| Part | As built | Scales by |
|---|---|---|
| `api` | FastAPI, 2 processes a pod, a bound on the requests in flight per process | CPU autoscaler, 2 to 5 pods |
| `worker` | a coordinator that holds the billing advisory lock, and a standby | fails over, does not scale |
| `billing-worker` | claims queued accounts with `FOR UPDATE SKIP LOCKED`, one transaction an account | KEDA, 0 to 4 pods on the accounts due |
| `mcp` | the MCP connector | one pod on a `ReadWriteOnce` volume |
| `web` | nginx with the built UI | 2 pods |
| Migrations | a PreSync Job; a failed one stops the release | once a release |
| Database | PostgreSQL 16 through CloudNativePG | one primary; a replica in the failover experiment |
| Platform | k3s, Traefik, Argo CD, Prometheus and Grafana, KEDA, cert-manager | - |

Three properties shaped the results:

- **The database is the queue** (K-09). An account is claimed by deleting its queue row inside
  the account's own transaction, so a crash returns it. No broker and no lease are needed.
- **The database is the shared limit.** Pool sizes and both autoscalers' maxima derive from
  `max_connections` (160).
- **Liveness never depends on the database** (K-07). An outage makes API pods unready and does
  not restart them.

## 3. How it was measured

- **Host.** One laptop CPU (AMD Ryzen 5 PRO 4650U, 6 cores and 12 threads) in WSL2, 20 GB for
  Docker. In the benchmarks the system under test has logical CPUs 4 to 7 and k6 has 8 and 9
  (K-16). These figures compare designs on one machine; they are not server numbers.
- **Controlled runs** (K-17). Both platforms start from a copy of the same frozen dataset, on a
  pinned business date, with the revision, image content and configuration hash recorded.
  `make reconcile` runs before and after.
- **Repetition.** Steady at 10k has three runs a platform. **Every benchmark of #862 has one
  run**, so its figures have no measured spread and small differences are not evidence.
- **Validity.** A run of #862 counts only if the workstation stayed idle during its load. An
  invalid run is repeated; a run that misses a target is kept as the result.
- **Targets** (#281), per group of endpoints: p95 below 1 s, p99 below 1.5 s, errors below
  0.1 %. The daily run takes under 90 minutes and the usage feed lags by under 5 minutes.

The 1x load is the approved peak hour of 100,000 subscribers. The same load is used on the 10k
dataset, so the two datasets compare data volume, not traffic.

## 4. Docker Compose against Kubernetes

### Steady load at 1x

| Measured | Compose 10k | Lab 10k | Compose 100k | Lab 100k |
|---|---|---|---|---|
| Runs | 3 | 3 | 1 | 1 |
| Errors | 0.000 % | 0.000 % | none | 0.022 % |
| `read` p50 / p95 / p99, ms | 18.8 / 48.3 / 79.2 | 22.4 / 59.0 / 108.9 | 16.9 / 43.4 / 71.9 | 23.9 / 66.6 / 121.9 |
| `write` p50 / p95 / p99, ms | 40.9 / 98.1 / 142.9 | 43.2 / 105.9 / 163.0 | 38.2 / 105.0 / 156.7 | 47.0 / 148.1 / 231.0 |
| CPU under load, whole system | 1.39 | 2.15 | 1.30 | 2.20 |
| Memory under load, whole system | 2.8 GiB | 9.6 GiB | 3.2 GiB | 9.1 GiB |
| Verdict | pass | pass | pass | pass |

Sources: [10k](../loadtest-results.md#compose-against-kubernetes-791); 100k: "Compose against
Kubernetes at 100k (#862)" in the same document.

- **Both pass on both datasets**, with the slowest p99 far below the limit.
- **Ten times the data costs little** at this load. The queries stay on their indexes.
- **The platform is what costs.** At 10k the bss components use about the same CPU on both (1.39
  against 1.52); the rest is k3s, monitoring, Argo CD and the operators.

### Stress: 1x, 2x, 3x and 5x

100k, the same four CPUs, five API pods on the lab, one run each:

| Step | Compose: answered/s, errors | Lab: answered/s, errors |
|---|---|---|
| 1x | 53.4, 0.003 % | 54.3, 0.09 % (two groups over the target) |
| 2x | 109.0, 0.05 % (`ui` 0.12 %, over the target) | 85.5, 15.2 % |
| 3x | 139.8, 12.4 % | 84.1, 40.5 % |
| 5x | 135.7, 44.7 % | 64.0, 71.0 % |

- **The lab reaches its ceiling before 2x, Compose between 2x and 3x.**
- **The lab's figures from 2x up include a fault that is now fixed.** The overload starved the
  database's liveness probe of CPU, and the kubelet restarted the database five times during
  this run (#899, [K-07](../decisions/platform.md#k-07-liveness-readiness-and-startup-probes)).
- **With that fix the lab carries more, and a second fault showed.** At a later revision the lab
  answers 105.4 requests a second at 2x with 0.6 % errors, and 92.1 at 3x. The database
  restarted once instead of five times: the kernel killed it at its 3 GiB memory limit, which
  did not cover the connections it allows (#914). The revision also has a higher CPU limit for
  database (#806), and each side is one run, so the gain cannot be assigned to one change.
- **With the corrected limit (5 GiB) the database does not restart.** It reached 3,937 MiB. The
  lab answers 106.4 requests a second at 2x with 0.02 % errors and every group inside its
  targets, and 113.5 at 3x with 23.6 % errors (one run, `api-stress-100k-5pods-914`).

10k, five API pods on the lab, one run each:

| Step | Compose: answered/s, errors | Lab: answered/s, errors |
|---|---|---|
| 1x | 54.8, none | 54.2, 0.14 % (four groups over the target) |
| 2x | 108.6, 0.04 % | 103.9, 1.4 % |
| 3x | 141.7, 11.3 % | 87.1, 38.8 % |
| 5x | 136.2, 44.2 % | 77.1, 65.5 % |

- **Compose meets every target at 2x on this dataset**, and its ceiling is the same as at 100k:
  CPU sets it, not the amount of data.
- The lab's run predates #899's fix; the database's memory samples show two restarts.

## 5. Scaling efficiency

### API pods

Stress on the lab, the pod count held, one run a count. Errors are over the whole run:

| API pods | 100k: errors | 100k: `read` p95 at 2x | 10k: errors | 10k: `read` p95 at 2x |
|---|---|---|---|---|
| 1 | 43.2 % | 294 ms | 41.1 % | 280 ms |
| 2 | 30.9 % | 239 ms | 32.3 % | 351 ms |
| 3 | 33.9 % | 300 ms | 33.1 % | 437 ms |
| 4 | 41.3 % | 999 ms | 34.3 % | 481 ms |
| 5 | 44.3 % | 1,434 ms | 38.7 % | 669 ms |
| autoscaler, 2 to 5 | 36.4 % | 648 ms | 36.1 % | 876 ms |

- **Two pods had the fewest errors on both datasets.** The step from one to two is large; the
  steps after it add no API CPU (1.4 to 1.6 CPUs at every count).
- **More pods make an overload slower to refuse.** The bound on requests in flight is per
  process, so each pod admits 20 more requests onto the same CPUs.
- **Part of the 100k column is the database restart of #899.** It hit the runs with 3, 4 and 5
  pods and with the autoscaler; for 3 pods and the autoscaler this is read from the
  database's memory samples. The runs with 1 to 4 pods at 10k had no restart and show the
  same slowdown with each pod.
- **This is a result about one host.** It does not say that API pods fail to scale over
  separate machines.

### Billing and review workers

One run a count, no API load. The count includes the coordinator:

| Workers | Daily run, 100k accounts | Efficiency | Daily run, 10k | Efficiency | Full review, 100k | Efficiency |
|---|---|---|---|---|---|---|
| 1 | 1,814.9 s | 1.00 | 201.2 s | 1.00 | 135.0 s | 1.00 |
| 2 | 983.5 s | 0.92 | 109.0 s | 0.92 | 78.1 s | 0.86 |
| 4 | 610.3 s | 0.74 | 70.7 s | 0.71 | 49.0 s | 0.69 |
| KEDA, from 0 | 627.9 s | - | 83.6 s | - | - | - |

- **The daily run meets its 90-minute target at every count**, in 30 minutes with one worker.
- **The curve does not depend on the size of the dataset.**
- **Starting from zero costs 3 % at 100k** (627.9 against 610.3 s) and more on a short run (18 %
  at 10k), because the pool needs about a minute to start.
- **The outcome is equal at every count**: the billing digest and the review digest.
- With four workers the nodes use 3.5 of their 4 CPUs, so this host cannot show what more
  workers would do.

The review of the 10k dataset (768 accounts) took 52.8, 29.2 and 17.9 s with 1, 2 and 4 workers.

## 6. Resource use and bottlenecks

| Measured | Compose | Lab |
|---|---|---|
| Idle, 10k | 0.16 CPU, 2.1 GiB | 0.53 CPU, 8.6 GiB |
| A billing worker's memory | - | about 115 MiB, flat through a run |
| The coordinator's memory, peak | 276 to 288 MiB | 268 MiB with the heap trim |

Sources: [comparison](../loadtest-results.md#compose-against-kubernetes-791),
[worker memory](../lab-experiments.md#worker-memory-per-pod-683).

In the order in which they limit the system on this host:

1. **CPU of the host.** Both the API ceiling and the four-worker billing run end at the four CPUs.
2. **The database's CPU when billing meets the peak.** With the peak API load during the daily
   run, a limit of 2 CPUs was not enough: sessions held their connections while they waited
   for a CPU, and the API reached its bound. At 4 CPUs both experiments pass
   ([#806](../lab-experiments.md#the-1x-peak-during-the-daily-run-806)).
3. **The admission bound per process.** It protects the API, but it grows with the pod count and
   not with the capacity behind it.
4. **One usage intake loop.** One worker stores about 1,000 records a second, 14 times the 100k
   peak, and slows as the month's partition grows
   ([#789](../loadtest-results.md#usage-ingestion-789)). It is not a limit at 100k, so no broker
   was added (K-10).
5. **The worker does one thing at a time.** While it billed, it did not read the usage feed: the
   lag reached 28.7 minutes in the billing night (below). Since #911 the run pauses about once a
   minute for the feed, and the same night's lag is at most 2.1 minutes.
6. **The database's memory grows with its connections.** About 16 MiB of private memory each
   under load, more than the design assumed (#914).

**Long runs, Compose, 100k, one run each** (measured;
"Compose against Kubernetes at 100k (#862)" in
[loadtest-results.md](../loadtest-results.md)):

| Run | Result |
|---|---|
| Soak: 6 hours at 1x with the usage feed | pass: 1,207,126 requests, 6 refused; feed lag at most 77 s; memory growth 12.6 % database, 3.2 % app, 1.1 % worker (limit 20 %) |
| Billing night: 2 hours at 20 % of the load, one daily run, one database dump | pass: 100,000 accounts in 27.4 min, no request failed; feed lag up to 28.7 min, over the 5-minute target, which this scenario did not judge |
| The same night with #911, the lag judged | pass: 100,000 accounts in 26.8 min, no request failed; feed lag at most 2.1 min ([data](data/billing-night-100k-911/summary.md)) |
| Usage ingestion: 70 records a second for an hour | 256,581 records, each stored once; lag at most 67 s |

## 7. Financial integrity

- **Every controlled run and every experiment is reconciled before and after.** No valid run
  introduced a violation, including the runs with 71 % errors at 5x.
- **The one failing check was old data.** 526 refund lines held tax amounts as binary floats from
  code replaced in November. The same 526 were found before and after each run, and a migration
  repaired them (#797); the check passes since.
- **Parallel billing is exact.** The digest at 2 and 4 workers equals the one-worker digest, on
  the lab at 100k and in the test suite.
- **No double billing under failure.** Killing the coordinator, terminating billing workers with
  open transactions and losing the scaling metric each ended with 100,000 accounts billed once
  and the digest of an uninterrupted run.
- **No usage record is lost or stored twice**, up to the intake's ceiling and through an hour's
  backlog.

## 8. Reliability and recovery

The results of the final validation on 1 January 2027, at 100k on a fresh cluster
([reports](data/final-validation-100k/suite.md), [section 14](#14-validation)). The API experiments
ran under 1x load. "Failed" leaves out MCP, which is judged apart:

| Experiment | Verdict | What clients saw | Recovery |
|---|---|---|---|
| API pod killed | pass | no failed request | replacement Ready after 18.3 s |
| Node drained | pass | no failed request | drained in 34.3 s |
| New release rolled out | pass | no failed request | every pod on the new image after 124.7 s |
| Broken release | pass | no failed request; the bad pod never served | back on the good release 65.5 s after the rollback |
| Node stopped | **fail, by one request** (#930) | 724 failed of 11,572: 710 sent before the node's pods left the endpoints, 13 without an answer, and one 504 sent just after | every pod replaced after 82.4 s |
| Database primary deleted | pass | 903 failed of 3,544, all 503 | replica Ready after 23.0 s |
| Database cut off for 2 min | pass | 5,317 failed of 6,455, all 503 | API Ready 14.7 s after the cut |
| Billing coordinator killed | pass | no failed request | lock taken after 18.5 s; equal digest |
| Billing autoscaling under faults | pass | no load | no account billed twice; pool back at 0; equal digest |

- **MCP requests are judged apart.** Its single pod is replaced on every release, so its
  requests fail until the new pod is up.
- **The stopped node is the one open result.** It passed on 26 December (#825). Its criterion
  allows no answered error for a request sent after the pods left the endpoints, and the ingress
  learns of that a moment later. The cause is likely that delay; it is not proven (#930).
- **Earlier runs, with their failures and fixes,** are in
  [lab-experiments.md](../lab-experiments.md).

The experiments found defects that ordinary tests had not: a lost database answered 500 instead
of 503; the API came back 40 s after its database; a CPU limit throttled new pods into refusing
requests; probes killed the billing coordinator and the database while they were busy, not dead.
Each is fixed.

## 9. Security, delivery and limits

**Security** (K-11, K-12). The `bss` namespace enforces the `restricted` profile, no
application pod mounts a ServiceAccount token, and default-deny NetworkPolicies are proven with
real connections (52 checks, [lab.md](../lab.md#proving-it)). Secrets are generated in the
cluster. Two exceptions are deliberate: the `monitoring` namespace is `privileged` for the node
exporters, and the database pods keep the token their operator needs.

**Delivery** (K-14). Argo CD reads the public repository without a credential, and nothing writes
back. A fresh anonymous clone reached a healthy lab in 660 s (#792), from warm image caches. On
1 January 2027, with every image downloaded over a slow connection, the same install needed a
second start and one manual step ([section 14](#14-validation), #927).

**Production is on its own path** (K-01). The lab needed no change to `compose.prod.yaml` or the
deploy script. These production paths did change since the initiative began:

| Path | Change | Made by |
|---|---|---|
| `compose.prod.yaml` | one line: the self-care binding mode, `BSS_SELFCARE_BINDING` | #732, outside the initiative |
| `scripts/deploy.sh` | one line: a pipe that no longer closes early | #879, outside the initiative |
| `ops/monitoring/` | worker memory alert and panel | #683, part of the initiative |
| `ops/monitoring/`, `ops/security/` | runbook links, billing alerts, one audit entry | #723, #877 and other work outside it |

So the criterion "no diff in `compose.prod.yaml`, `scripts/deploy.sh` or `ops/`" does not hold as
written. The deploy
script's tests pass (`make deploy-check`).

**Limits of the architecture**

- **One writable database.** Every role scales until it does not.
- **`mcp` is a single pod** and is briefly unavailable in every release.
- **A stopped node loses the requests in flight to it** until Kubernetes notices, about a minute.
- **The billing coordinator is a single active process.** The standby takes over in 10 to 25 s.

**Limits of the evidence**

- One laptop: the nodes share a CPU, a disk and a kernel, and there is no real network between
  them.
- One run a benchmark at 100k.
- The peak during the daily run holds only while the workstation is otherwise idle.
- The autoscaler was tested only where more pods could not add capacity.

## 10. Projections and assumptions

Nothing in this section was measured. It shows which part would reach its limit first at
1,000,000 subscribers.

**Assumptions**

| | Assumption | What would test it |
|---|---|---|
| A1 | Work grows in proportion to subscribers: ten times the accounts, requests and usage | a 1M dataset |
| A2 | The cost of an account or a request does not grow with the size of the tables | the same dataset; 10k against 100k supports it only in that range |
| A3 | Billing follows Amdahl's law, with the serial share seen on this host | a run with 8 workers on separate machines |
| A4 | A server CPU does the same work as a CPU of this laptop | the same benchmark on a server |

**Projections**

| Question | Formula | Result |
|---|---|---|
| Serial share of the daily run | s = (T4/T1 - 1/4) / (1 - 1/4), T4/T1 = 610.3/1,814.9 | s = 0.115 |
| Check against 2 workers | T1 × (s + (1 - s)/2) | 1,012 s; measured 983.5 s |
| Daily run, 1M, 4 workers | 10 × 610.3 s (A1, A2) | 102 min, over the 90-minute target |
| Workers for 90 min at 1M | n ≥ (1 - s) / (5,400/18,149 - s) (A1 to A3) | 4.9, so 5 workers with no margin |
| CPUs for the API peak at 1M | 10 × 56 requests/s ÷ (109.0/4 per CPU), Compose at 2x (A1, A2, A4) | about 21 CPUs, database included |
| Usage intake at 1M | 10 × 70/s, against a measured ceiling of 988/s falling to 837/s | 700/s, 71 to 84 % of one worker |

Read these as an order of magnitude. The CPU figure is the weakest: at 2x Compose was just over
the error target of one group.

## 11. Lessons learned

- **A probe must not measure how busy a process is.** Twice a liveness probe killed a healthy
  process under load: the billing coordinator (#824) and the database (#899).
- **Budget memory as well as connections.** The connection budget was computed and tested; the
  memory those connections need was a guess, and it was wrong (#914).
- **Scale what is short.** API pods add admission, not CPU. On a full host that turns fast
  refusals into slow ones.
- **Take the harness as seriously as the system.** Several failed experiments were faults of the
  harness, and one passed run had missed its targets until the rule was corrected (#806).
- **Control the host.** Background activity on the workstation changed results more than some of
  the changes under test, so later runs start only on an idle machine and record its state.
- **Reconcile money around every run.** It turned "the run completed" into "the run is correct",
  and it found old data nobody was looking for.

## 12. Recommendations for the next phase

1. **Measure on separate machines before anything else.** The main question, whether API pods and
   billing workers scale over nodes, cannot be answered on this lab.
2. **Keep production on Docker Compose at today's size.** One host gains nothing from the
   platform's cost. Reconsider when recovery without a person, or more than one host, is a
   requirement.
3. **Size the database first.** It is the one part that cannot scale out. Give it CPU headroom for
   billing and the API peak together.
4. **Bound requests by capacity, not by pod.** Lower the bound per process as the autoscaler's
   maximum rises, or limit admission in front of the pods.
5. **On a single host of this size, cap the API at 2 pods.**
6. **Give the usage feed its own loop** before 1M, then size the month's partition against memory.
   #911 makes it run during billing, still in the same process. Evaluate a broker only if both
   fall short.
7. **Repeat the runs that decide something.** Three runs a point for the benchmarks that will
   choose the 1M design.

## 13. Unresolved findings

| Finding | State |
|---|---|
| The database restarts under an API overload | the probe's part is fixed (#899: 5 restarts, then 1); the one left was its memory limit (#914). Resolved: the run with both fixes shows none |
| The usage feed waits while the daily run bills | resolved (#911): the run pauses about once a minute for the feed. The 100k billing night of 31 December shows a lag of at most 124 s, against 1,721 s before |
| `billing-autoscale` had no passing run since its harness fix (#894) | resolved: it passed at 100k on 31 December |
| UI requests miss the 0.1 % error target in the 1x step of most lab stress runs (0.25 to 1.4 %) | open; in the four runs examined every failure is a 503, in small bursts, most of them from the calls the subscriber page makes in parallel. That fits the bound on requests in flight; it is not proven. Operators should rarely notice: the UI sends a refused read again (`frontend/src/api/client.ts`) |
| `node-stop` failed in the final validation: one 504 in 12,052 requests, sent just after the stopped node's pods left the endpoints (#930) | open, accepted as such by the human on 1 January 2027; whether the criterion should allow the ingress a short delay is decided in #930 |
| `node-stop` can also stop in its own preparation, by chance (#929) | open; a fault of the harness, no effect on the application |
| A stopped node may not start again: the lab holds about 115 of the host's default 128 inotify instances | documented ([Troubleshooting](../lab.md#troubleshooting)); the host's limit has to be raised by its owner |
| A slow first download of the images leaves `make lab-gitops` stuck, and running it again does not restart the sync (#927) | open; worked around by hand |
| `make test` fails in a local workspace: two tests of the harness meet its refusal to commit and push (#928) | open; the suite passes in a task worktree |
| "No diff in the production files since the initiative began" does not hold as written ([section 9](#9-security-delivery-and-limits)) | accepted by the human on 1 January 2027 |
| `mcp` is unavailable during its own rollout | accepted for the lab |
| `pillow` has an advisory without a fixed release (#857) | accepted until 2027-02-22 |

## 14. Validation

The full sequence ran on 31 December 2026 and 1 January 2027, from a fresh anonymous clone of
`master` (`fbc8d575`) and a new cluster. The review's own branch differs from it only in documents.
**Every step passed except `node-stop`**, and two needed help (marked).

| Step | Result |
|---|---|
| Clean installation: `lab-tools`, `lab-up`, `lab-secrets`, `lab-build` | pass; 4 Ready nodes in 62 s, images built in 228 s |
| GitOps delivery: `lab-gitops` | **passed with help**: failed after 47 min on a slow connection, and the rerun needed the root Application's sync restarted by hand (#927). It then took 29 min, and all 10 Applications were Synced and Healthy |
| No repository credential in the `argocd` namespace | pass |
| API, UI, certificate and MCP through the ingress: `lab-smoke` | pass over HTTPS, and again at the end |
| Browser test through the ingress: `lab-e2e` | pass |
| Network policies and pod security: `lab-netcheck` | pass, 52 of 52 checks |
| Monitoring: `lab-monitoring-check` | pass; 0.86 GB of 1.25 GB |
| Manifests and secrets: `lab-check` | pass |
| The optional logs profile: `lab-logs-on`, `lab-logs-check`, `lab-logs-off` | pass; a request id finds its log lines in Grafana, 211 MB of 700 MB, nothing left after it is off |
| Docker Compose: `up`, `smoke`, `mcp-smoke` | pass (`mcp-smoke` ran once before the stack was up, and passed when repeated) |
| Regression tests: `make test` | pass in the task worktree: 4,378 tests and 62 script suites. In the clone's local workspace two harness tests fail (#928) |
| Deployment scripts: `deploy-check` | pass |
| The nine experiments at 100k: `lab-experiments` | **8 of 9 pass**, and so does the reference run ([suite](data/final-validation-100k/suite.md)). `node-stop` fails (below) |
| Financial reconciliation | passes before and after each of these runs; the three billing digests are equal |

**`node-stop` ran three times.**

1. In the suite it stopped in its preparation, before any node was stopped (#929).
2. Alone, every pod was replaced after 112 s, but the node did not start again within 600 s: the
   host was out of inotify instances. This run has no report.
3. With four of the lab's helpers (cert-manager, Grafana, kube-state-metrics and the Prometheus
   operator) at 0 to leave room, as in #825, it ran to its end and failed one criterion
   ([report](data/final-validation-100k/node-stop.md), #930). It was not repeated.

**The workstation** stayed in standby through the experiments. By #862's stricter rule for
benchmarks the suite's record would not count: the CPU probe was slow in 38 minutes, 33 of them
while a daily billing run was using the machine. The experiments are judged by their own criteria.

**Not run again:** the benchmarks at 10k and 100k (sections 4 to 7 rest on the committed data),
the six-hour soak, and the scaling of the API by its autoscaler (#780, #862).

**The acceptance criteria** of every issue of the initiative were checked again. The checklist is a
comment on [#793](https://github.com/altharmz/bss/issues/793).
