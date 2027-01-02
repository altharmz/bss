# Platform: the Kubernetes lab (K-01 to K-17)

Index: [README.md](README.md).

The platform decisions for running bss on Kubernetes, approved on 2026-12-18 and recorded
here (issue #771) so every issue of the initiative implements against one public source.
Each decision gives its context, the decision, the options rejected, the reason and the
consequences. The production deployment is not part of this initiative: see K-01 and
[infra.md](infra.md).

## Scope

The strategic goal is a cloud-native BSS that can scale towards one million subscribers.
The current phase is **local only**:

- A **k3d lab** on the developer machine (k3s in Docker, K-03) runs the same image as
  Docker Compose, deployed by Argo CD from this repository (K-14).
- The scale-out changes (parallel billing and prepaid review, autoscaling, probes,
  observability, security baseline) are **validated at 10k and 100k subscribers** with
  controlled measurements (K-16, K-17).
- The phase ends with an **Architecture and Performance Review** (`docs/review/`), written
  from the 100k measurements: bottlenecks, scaling efficiency, resource needs, limitations
  and next steps. It is the phase's deliverable.
- **Planning for 1M is deferred** until after the review: remote or rented infrastructure,
  a provider choice, provisioning tools, cost estimates and a 1M dataset are not part of
  this phase.

Docker Compose stays first-class: `make up`, the smoke tests and the load tests keep
working unchanged, and production stays on Docker Compose (K-01).

## Portability rules

The lab is local, but nothing in it may tie the manifests to the lab. These rules hold for
every manifest and every result:

1. **One image per commit, by digest.** The api, worker, billing worker, MCP server and
   migration Job all run the same bss image (K-02), referenced by its digest (K-05), never
   by a moving tag.
2. **A sizing-only `local` overlay.** The Kustomize base describes the system; the `local`
   overlay may patch only sizing, replicas, placement, storage and PostgreSQL parameters
   (K-04). A test enforces it.
3. **Nothing k3d-specific in the base.** Storage classes, node names, registry addresses and
   similar lab details belong in the overlay, so the base deploys unchanged to another
   cluster.
4. **Every part scales out or fails over.** No component may assume it is the only
   instance unless it is kept single by a lock (the billing coordinator, K-09) or is an
   operator-managed primary with a replica to fail over to (K-06).
5. **Connection budgets derive from `max_connections`.** Pool sizes and autoscaling maxima
   are computed from PostgreSQL's `max_connections` and recorded beside it, not chosen
   independently (K-15).
6. **Every result records its environment.** A measurement names its Git revision, image
   digests, rendered-manifest hash, dataset and business date (K-17), so a result can be
   reproduced or compared on other hardware.

## Public-repository rules

The repository is public and part of a professional portfolio, so the lab is designed to
be readable and reproducible by anyone:

- **Anonymous, read-only Argo CD access.** Argo CD reads the repository over HTTPS without
  credentials (K-14).
- **No secrets in git.** Lab secrets are generated at install time and applied to the
  cluster only (K-12); no sealed, encrypted or placeholder secret is committed.
- **Reproducible from a clone without personal credentials.** No registry account, cloud
  account, token or key is needed to build and run the lab (K-05, K-12, K-14).
- **Public images pinned by digest.** Every third-party image in git is public and pinned
  by digest, as the Dockerfile base image is ([infra.md](infra.md#base-image)).
- **No git write-back.** No tool in the lab writes to the repository (no image updater
  commits, no bot pushes). Adding one needs its own approval.

**The public documentation (#792).** A reviewer meets the lab in three places, each with
one job: the README's "Kubernetes lab" section is the Quick Start (prerequisites, the
commands from a fresh clone to a healthy GitOps lab, expected times, how to regenerate a
dataset); [lab.md](../lab.md) is the runbook (every target, troubleshooting, clean-up);
[case-study/](../case-study/README.md) is the narrative (the architecture diagram, these
decisions in one line each, and the results). Decided with it:

- **Every case-study figure names its evidence and its make target.** A figure without a
  committed source (a results page or `docs/review/data/`) is not quoted; the make target
  is the one that measured it, with the variables used. `make docs-links` checks that
  every target named there exists, fenced blocks included
  ([harness.md](harness.md#development-cycle-and-gates)).
- **The Quick Start uses GitOps, not the imperative targets.** `make lab-gitops` is how the
  measured lab was built and needs no more commands than `make lab-apply` with its three
  siblings; the imperative path stays in the runbook.
- **Datasets are regenerated, not published.** The dumps are hundreds of megabytes and
  stay on the workstation; `make loadtest-seed` is deterministic per subscriber, so the
  README gives the commands that built the measured datasets instead.
- **The diagram is Mermaid in Markdown**, rendered by GitHub and diffable, not an image
  that goes stale. The screenshots (Argo CD, Grafana's API and billing pool dashboards)
  are captures of the measured runs' windows, kept beside the page.
- **What a plain clone cannot do yet is said plainly.** The lab needs no account, but the
  dataset generator, the experiments and the benchmarks run in a task worktree, which
  needs the project's board today; the README names the gap and its issue (#829) rather
  than a hand-made workaround.

## K-01: the lab is additive

**Context.** Production runs on a VPS with 1 vCPU and 2 GB of memory beside a production
VPN, deployed by `make deploy` (`scripts/deploy.sh`, `compose.prod.yaml`).

**Decision.** The Kubernetes lab is additive. It changes nothing in `make deploy`,
`scripts/deploy.sh`, `compose.prod.yaml`, `ops/` or the VPS.

**Rejected.** Moving production to Kubernetes.

**Reason.** The VPS cannot host a Kubernetes control plane and the application beside the
VPN; the lab's purpose is to measure, not to replace a working deployment.

**Consequences.** Lab work lives in its own files and `lab-` make targets; every lab issue
checks that `make deploy-check` passes and that the production paths are unchanged.
Docker Compose stays the development and production runtime.

## K-02: keep the transactional monolith

**Context.** Every money path (orders, billing, payments, prepaid balances) commits its
changes in one PostgreSQL transaction.

**Decision.** Keep the monolith. One image runs as the api, the worker, the billing
worker, the MCP server and the migration Job; each is a Deployment (or Job) with its own
command.

**Rejected.** Microservices with their own databases.

**Reason.** Splitting the database would turn single transactions into distributed ones
for no measured gain; the roles can already scale independently as separate workloads.

**Consequences.** Scaling is horizontal per role over one database, so the database and its
connection budget (portability rule 5) are the shared limits the review must measure.

## K-03: k3s through k3d

**Context.** The lab runs locally in WSL2, but its manifests should carry over to real
servers in a later phase.

**Decision.** Run k3s through k3d.

**Rejected.** kind; minikube.

**Reason.** k3s is a production distribution that runs multi-node, so the same manifests
carry over to real servers; k3d runs it in Docker with several nodes and a local registry.

**Consequences.** k3d-specific details (registry name, node layout, the local-path storage
class) stay in the `local` overlay and the lab make targets, never in the base.

**Implementation (#774).** These details were decided when the cluster was built
([lab.md](../lab.md)):

- The tools are pinned in `scripts/lab.py`, with upstream checksums, for linux/amd64 only.
  kube-linter publishes no checksum file, so its pin is the digest in its Sigstore
  bundle. All downloads are verified before any tool is installed.
- The memory check warns below 90 % of the 20 GB target, because a 20 GB WSL allocation
  shows up in Docker as about 19 GiB. It only reads the allocation.
- The kubeconfig is kept in `~/.local/share/bss/lab/`. It is never merged into
  `~/.kube/config`, so the lab does not change the user's current context.
- `lab-up` pulls the pinned images itself, with retries, before calling k3d. k3d rolls
  the whole cluster back on its first failed pull.
- The registry is on 127.0.0.1:5050 and Traefik on 127.0.0.1:8480 (HTTP) and, since #787,
  127.0.0.1:8443 (HTTPS). `make lab-up` publishes a port the config names on the load
  balancer of a cluster created before it (`k3d cluster edit --port-add`), so an existing
  lab gains HTTPS without a rebuild.

**Implementation (#776): the ingress.** The bundled Traefik serves one host,
`bss.lab.localhost` ([lab.md](../lab.md#access)), so the lab needs no `hosts` entry or
DNS (`.localhost` names are loopback, RFC 6761):

- Four standard `Ingress` objects route as the shared Caddy does in production: the MCP
  connector's exact paths (`pathType: Exact`, case-sensitive like Caddy's expression
  matcher), `/healthz` and `/billing-status` exactly, `/tmf-api` and `/internal` by
  prefix to the api, and everything else to the UI. Traefik ranks routers by the length
  of their rule, and `PathPrefix(/)` outranks `Path(/mcp)`, so the UI's catch-all has
  router priority 1.
- The API routes get the security headers from a Traefik `Middleware`
  (`customResponseHeaders`), the only controller-specific object in the base. The UI's
  headers come from its own image, so they do not depend on the ingress. Rejected:
  proxying the API through the UI's nginx (a second hop and a second routing table) and
  Gateway API filters (Traefik's Gateway provider is off in k3s, and the issue asks for an
  Ingress). A test keeps the Middleware equal to `frontend/security-headers.json`.
- Every route was served for `localhost` too, and `MCP_PUBLIC_URL` was
  `http://localhost:8480`: the MCP SDK refuses a plain-HTTP OAuth issuer on any other
  name, and the lab had no TLS. Rejected: keeping the connector on a port-forward (the
  ingress would not be its entry point) and patching the SDK's check. Since #787 (K-12)
  the connector's URL is `https://bss.lab.localhost:8443` and the `localhost` rules are
  gone.
- The host and `MCP_PUBLIC_URL` are in the base, as the port-forward address was before:
  the sizing-only overlay (K-04) cannot change them. Another environment needs its own
  host there; that is a decision for when one exists.
- Traefik replaces a client-sent `X-Forwarded-For`, so `APP_TRUST_FORWARDED` and
  `MCP_TRUST_FORWARDED` read the address Traefik saw. Behind k3d's load balancer that is
  one address for every workstation client, which is acceptable in a local lab.

## K-04: Kustomize with a sizing-only overlay

**Context.** The lab and any future environment need the same manifests with different
sizes, and load measurements need a test configuration that must never reach another
environment.

**Decision.** Kustomize: one base; a `local` overlay that may patch only sizing, replicas,
placement, storage and PostgreSQL parameters; and one `loadtest` component (`APP_ENV=test`,
`WORKER_FAKE_NOW`, as `compose.loadtest.yaml` does) used only for measurements. A test
enforces both restrictions.

**Rejected.** One Helm chart with values per environment.

**Reason.** A future environment stays a sizing overlay, and the rule is checkable: a test
can list what an overlay patches, which a values file with templated logic does not allow.

**Consequences.** Anything that is not sizing goes into the base. The `loadtest` component
is the only place the injected clock is enabled, so a normal lab install runs on the
system clock.

**Implementation (#775).** `deploy/k8s/base` and `deploy/k8s/overlays/local`
([lab.md](../lab.md#running-bss-on-the-lab)):

- The overlay may only patch with inline JSON patches (`add` or `replace`) on an allowed
  path list: replicas, container resources, placement fields, the PVC's storage class and
  size, and the `Cluster`'s instances, resources, storage, affinity and PostgreSQL
  parameters. It may also set `images` with `newName` only, to name the lab registry
  (portability rule 3); a tag or a digest there is rejected. `scripts/lab_manifests.py`
  holds the rule and `scripts/test_lab_manifests.py` applies it, and also checks that the
  rendered overlay differs from the base only in those fields.
- The `loadtest` component came with #786 (`deploy/k8s/components/loadtest`, K-17's
  implementation note): `component_violations` allows it only to add `APP_ENV=test` to
  the api, the worker and the billing workers and `WORKER_FAKE_NOW` (from a ConfigMap) to
  the workers, and allows no other component.
- `MCP_PUBLIC_URL` is in the base and names the port-forward `make lab-smoke` uses
  (`http://127.0.0.1:8482`), because the MCP smoke checks the issuer exactly. Since #776
  it names the ingress as `localhost` instead (K-03).

**Implementation (#777): the manifest checks.** `make lab-check` (`scripts/lab_checks.py`)
checks the manifests without a cluster ([lab.md](../lab.md#checks)). The commit hook runs
it when `deploy/`, a compose file, `mk/lab.mk` or `scripts/lab*.py` changes. These details
were decided here:

- **Schemas, offline.** kubeconform runs strict against schemas that `make lab-tools`
  installs. The Kubernetes ones are the `v1.37.4-standalone-strict` files of
  yannh/kubernetes-json-schema for the kinds in use, from a fixed commit, each pinned by
  SHA-256. The CRD ones are
  generated from manifests that are already verified: CloudNativePG's release manifest
  (the one `lab-apply` installs) and Traefik's Middleware CRD from the chart that k3s
  v1.37.4 bundles (42.4.1). The generator makes every object with `properties` refuse
  other keys, except where the CRD preserves unknown fields, as kubeconform's own
  converter does. A kind without a pinned schema fails, so a new kind comes with its pin.
  Rejected: kubeconform's default remote schema location (network at check time) and the
  datree CRD catalog (an unpinned third-party copy).
- **No network by construction.** Every tool runs with `HTTP(S)_PROXY` pointing at a
  closed local port. kube-linter's `schema-validation` check (an embedded kubeconform that
  downloads schemas) is never enabled: it made a run hang for 15 s whenever the network
  was slow.
- **kube-linter's configuration** (`deploy/kube-linter.yaml`): the default checks plus
  the RBAC, dangling-object and pod checks that apply to the lab. The one exclusion is
  `job-ttl-seconds-after-finished`: the migration Job is replaced on each apply, and a TTL
  would delete a failed migration before anyone read it. The objects are linted with the
  images pinned by a placeholder digest, as `lab-apply` deploys them. The checks that
  report something the lab chose deliberately were left out: three replicas, a rolling
  strategy for mcp's `Recreate`, a readiness probe on the worker, secrets read from
  environment variables, owner labels and annotations.
- **Components** are rendered on top of the `local` overlay, because a Kustomize component
  cannot be built by itself. Until the `loadtest` component exists, the check renders the
  `local` overlay only.
- **Compose drift** maps each `compose.prod.yaml` service to the workload that plays its
  role (app to api, worker, mcp). Each setting must reach that workload through its
  ConfigMap, its `env` or a Secret key, or be listed in `DRIFT_ALLOWED` with a reason. A
  listed setting that has disappeared from compose, or that is now in the lab, fails as
  well, so the list cannot go stale.
- **Secrets** (K-12): no file under `deploy/` may hold private-key material, a `Secret`
  with data or a sealed secret, and no render may contain a `Secret`. The pre-push hook
  runs the same file scan on the `deploy/` files of each pushed commit, and prints the
  file and the reason, never the value.

## K-05: the bss image by digest, without a registry account

**Context.** The cluster needs the image of the commit under test, and the repository must
stay reproducible from a clone (public-repository rules).

**Decision.** `make lab-build` builds the bss image from the clone and pushes it to the k3d
registry. It is deployed by digest through the Argo CD Application's image override, set by
a make target and never written to git. Third-party images are public and pinned by digest
in git.

**Rejected.** Publishing to GHCR from CI; Argo CD Image Updater with git write-back.

**Reason.** Anyone can reproduce the lab from a clone with no account or token, and git
stays read-only. Publishing to GHCR can be added later with its own approval.

**Consequences.** The manifests in git name the image without a digest; the digest in use
is a property of the cluster's Application and is recorded in each run manifest (K-17).

**Implementation (#775).** `make lab-build` tags the image with the commit (`-dirty` with
uncommitted changes), pushes it to `localhost:5050` and records the digest in
`~/.local/share/bss/lab/image.json`. Until Argo CD (#785), `make lab-apply` renders the
`local` overlay and replaces the image of every workload with that digest before applying;
nothing is written to git. Since #785, `make lab-gitops` sets the same digests as the image override of
the Argo CD Application `bss`, through the root Application's Helm values (K-14).
`make lab-smoke` (#830) expects the `bss-build` marker of the web image the lab deploys,
not of the last `make lab-build`: the root Application's web digest on a GitOps lab
(`make lab-bench-release` puts earlier digests back without rewriting `image.json`), the
recorded one on an imperative lab. A digest that is not the recorded one is mapped to its
build through the lab registry's tags (the tag is the build); none or several fail the
smoke, which never skips the marker check.

**Implementation (#776): the web image.** The admin UI is a second image, `bss-web`
(`docker/web/Dockerfile`): the UI built on the compose `web` service's Node image and
served by `nginxinc/nginx-unprivileged`, both pinned by digest, as user 101 on port 8080
with a read-only root filesystem. It is lab-only: Compose and production keep serving
the UI from `frontend/dist` (K-01). `make lab-build` builds and pushes both images with
one tag (the commit), which is also the UI's `bss-build` marker, and records both
digests; the overlay may name the registry for `bss` and `bss-web` only. This is not a
second application image in the sense of K-02: the UI holds no logic of the system and
was always deployed apart from it.

## K-06: PostgreSQL through CloudNativePG

**Context.** The database is the system's single shared component; the lab must also test
a failover.

**Decision.** Run PostgreSQL with the CloudNativePG operator: 1 instance normally, 2 for
the failover experiment.

**Rejected.** A plain StatefulSet; PostgreSQL outside the cluster.

**Reason.** Failover, backups and replicas come from an operator, and the choice holds on
larger infrastructure.

**Consequences.** PostgreSQL parameters (including `max_connections`) are set in the
Cluster resource and may be patched by the `local` overlay; the application reaches the
primary through the operator's read-write service.

**Implementation (#775).** CloudNativePG 1.31.0, installed by `make lab-apply` from the
upstream release manifest, verified by its published SHA-256 and with the operator image
pinned by digest (`scripts/lab_workloads.py`). PostgreSQL 16, the major version of the
Compose database and of the load-test dumps, pinned by digest. Superuser access is
disabled. `max_connections` is 100. The budget (portability rule 5) counts each app
process's pool plus its log-level poller connection, each worker's two connections, the
migration Job, 3 for tools and 5 for the operator: 57 of the 97 left after the 3
superuser slots. A test fails when replicas or pools exceed it. Since #780 the limit is
150 (K-15).

## K-07: liveness, readiness and startup probes

**Context.** `/healthz` checks the database. Used as a liveness probe, a database outage
would make Kubernetes restart every pod, which cannot help and adds load on recovery.

**Decision.** Liveness on `/livez` (the process answers, no database), readiness on
`/healthz` (the database is reachable), plus startup probes.

**Rejected.** `/healthz` for both.

**Reason.** A database outage must make pods unready, not restart them.

**Consequences.** The application gains a `/livez` endpoint; Docker Compose healthchecks
keep using `/healthz`.

**Implementation (#899): the database's liveness probe allows 5 minutes, not 30 s.** An API
overload (k6 `stress` at 100k, the nodes on 4 CPUs) made the kubelet restart a working
database: 2 restarts with 4 api pods, 5 with 5.

- **What the probe waited for is a CPU.** CloudNativePG 1.31's `/healthz` reads two states in
  the instance manager's memory (the primary lease's loop still tries; an immediate shutdown
  is not stuck) and asks neither PostgreSQL nor the API server. During the overload the
  database waited for a CPU up to 98 % of the time while it used 0.5 to 1, and its own limit
  never throttled it. The probe's p99 went from 0.02 s to between 4.5 and 9.7 s (its timeout
  is 5 s, and the kubelet retries). The kubelet on the same node was starved as well: its
  1-second housekeeping took up to 45 s.
- **`livenessProbeTimeout: 300`** on the Cluster: 30 failures in a row. In the worst
  minutes of the overloads about half of the probes still succeeded, so 3 failures in a row
  came up several times a run and 30 are not expected. A PostgreSQL or instance manager that exits
  does not need the probe: it is the container's main process, and the kubelet restarts it.
- **The price:** an instance manager that hangs is restarted after 5 minutes instead of 30 s.
  Readiness is unchanged and still takes the pod out of the Service after 30 s. With two
  instances (the failover experiment) a hung primary can also outlive its lease (15 s) by
  those minutes; the operator promotes only when no replica streams from the primary, so two
  primaries need a second failure.
- **Rejected:** more CPU requests for the database (a request weighs only against the pods
  and k3s of its own node, where the database already has the larger weight; Docker shares the
  CPUs equally between the node containers); fewer admitted requests per api pod (it changes
  what the api serves at the normal peak to protect a probe); no liveness probe (a hung
  instance manager would never be restarted).
- `make lab-bench-api` lists the containers that restarted during the load in its report.

**Implementation (#914): the database's memory limit derives from `max_connections`.** The
same overload with 5 api pods and the longer probe restarted the database once instead of 5
times. That restart was the kernel's: PostgreSQL reached the container's 3 GiB
(`OOMKilled`).

- **What held the memory**, from the kernel's process list at the kill: 1,168 MiB shared
  (`shared_buffers` 1GB and the rest), 1,836 MiB private to 131 PostgreSQL processes and
  225 MiB of their page tables, with no page cache left to give back. 103 of the processes
  were connections holding 14 to 18 MiB each.
- **5 GiB, computed.** `database_memory_needed` (`scripts/lab_manifests.py`) adds the shared
  memory, 19 MiB for each of the 160 connections, one `maintenance_work_mem` and 256 MiB for
  the rest: 4.6 GiB. A test fails when the limit is below it, so a larger `max_connections`
  comes with a larger limit, as it does with the replica maxima (portability rule 5). The
  LimitRange and the ResourceQuota follow. The request stays 2 GiB, about what the
  idle database holds (1.9 GB); at the normal load it holds about 2.7 GB, page cache
  included.
- **Measured with it** (31 December 2026, the same overload): no restart of the database, at
  most 3,937 MiB used
  ([data](../review/data/api-stress-100k-5pods-914/summary.md)).
- **Not covered:** `work_mem` (16MB) is per sort or hash, so many large sorts at once can
  still go over. In the kill's list three processes held more than 18 MiB (45 to 63).
- **Rejected:** fewer or smaller pools (they are the measured Compose sizing, and the api's
  maximum falls with them); a smaller `shared_buffers` (it moves the reads to the disk to
  make room for idle connections); a pooler such as PgBouncer (a new component, for the
  review to weigh).

## K-08: migrations as a PreSync Job

**Context.** Alembic migrations must run once, before the new application version starts.

**Decision.** Migrations run as a Kubernetes Job, as an Argo CD PreSync hook.

**Rejected.** Running them at application start; an init container.

**Reason.** One migrator, with a visible result: a failed Job stops the sync before any pod
of the new version starts.

**Consequences.** The application never migrates on start; the existing schema version
check ([infra.md](infra.md)) refuses to serve a mismatched schema.

**Implementation (#775).** The Job carries the PreSync hook annotations for #785. Until
then `make lab-apply` runs it between the database and the workloads, replacing it each
time (a Job's pod template is immutable). `backoffLimit` is 0: a failed migration is a
finding, not something to retry. Since #785 it is the PreSync hook of the Argo CD Application `bss`, which
comes after the Application `bss-database` that creates the database (K-14).

## K-09: parallel billing and prepaid review

**Context.** A billing run and the prepaid review process accounts one after another in one
worker. Accounts are already independent units with an outcome row and takeover of stale
runs.

**Decision.** A coordinator, kept single by the existing advisory lock, hands runs to a pool
of billing workers that claim accounts with `FOR UPDATE SKIP LOCKED`.

**Rejected.** A broker queue; threads.

**Reason.** Accounts are already independent units with an outcome row and takeover; the
database is already the queue, and a broker would add a second source of truth.

**Consequences.** The billing worker becomes its own workload that scales out (K-15); a
worker that dies leaves its accounts to be taken over, as a stale run is today.

**Design (#781, approved 2026-12-20).** [worker.md](worker.md#parallel-billing-run-and-prepaid-review-design-2026-12-20-781):
the queue is the table `billing_run_queue`. A drainer claims an account by deleting its
row `FOR UPDATE SKIP LOCKED` inside the account's own transaction, so a crash returns
the account to the queue and needs no lease. The coordinator always drains as well (the
Compose case: one worker, behaving as today). The pool is a `billing-worker` Deployment
running `python -m app.worker --role pool`. The full prepaid review uses per-account
claims from `review_queue`, not account ranges. `max_connections` becomes 160 for up to
4 pool workers.

**Implementation (#782): the billing run's pool.** As built, with the deviations from the
design listed in [worker.md](worker.md#as-built-billing-782); the lab part is
[lab.md](../lab.md#the-billing-worker-pool). These details were decided here:

- **One Deployment, `billing-worker`, at 1 replica until #784.** Its pod is the worker's:
  the same image, probes, init container, placement and 60 s of grace, a smaller memory
  request (192 MiB, a pool process holds no queues), its own ServiceAccount and a
  NetworkPolicy to the database alone. No disruption budget: the coordinator drains the
  queue itself, so losing every billing worker slows a run and never stops it.
- **The standby `worker` stays passive.** It does not drain: two roles in one process
  would make the takeover path and the drain path one. "N workers" in the measurements
  is the coordinator plus N-1 billing workers.
- **`make lab-restore` stops the workloads by label**, so a new workload with database
  sessions is stopped by adding its component to one list.
- **`make lab-experiment NAME=billing-scale`** measures the run at each worker count from
  a restore, with no load: the throughput and the digest comparison of the acceptance
  criteria, reproducible.

**Implementation (#783): the full prepaid review in the pool.** The same billing workers
claim the review's accounts from `review_queue` once no billing account is claimable
([worker.md](worker.md#as-built-prepaid-review-783)); no new workload, no change to the
connection budget. `bss_review_accounts_due` is on the api's `/metrics` for #784's second
trigger. `make lab-experiment NAME=review-scale` measures the review at each worker count
from a restore with the worker held at 0 until the billing workers are Ready.

## K-10: usage intake stays in the worker until measured

**Context.** Usage records arrive through the network usage feed and are rated by the
worker. Whether intake limits throughput at 100k is not yet known.

**Decision.** Usage intake stays in the worker unless the capacity assessment shows a
measured limit. Only then is a scalable intake designed, with Kafka partitioned by line as
the option to evaluate, after discussion.

**Rejected.** Adding Kafka up front; RabbitMQ.

**Reason.** A broker only on evidence. RabbitMQ would duplicate the PostgreSQL outbox and
journals that already give delivery guarantees.

**Consequences.** The usage ingestion capacity assessment is a measurement issue, not a
build issue; its result decides whether a design discussion follows.

**Outcome (#789, 22 December 2026): the intake stays in the worker; no broker.** Measured
with `make loadtest-ingest` on controlled runs of the 100k dataset
([results](../loadtest-results.md#usage-ingestion-789)): one worker stored 70/s (the 100k
peak) and 700/s for an hour each as offered, the lag at most 3.1 minutes (one wake-up);
its ceiling was about 1,000 records/s (14 times the peak), falling to about 850/s as the
month's partition grew to 3.4M rows; an hour's backlog at the peak drained in 110 s;
every record was stored once and `make reconcile` held after each run. The limit is the
worker's loop (a 120 s feed budget per wake-up, then the rest of the wake-up), not the
database, which used half a CPU with 99.6 % cache hits. So there is no measured limit at
100k and no scalable intake is proposed. For the 1M phase (700/s at the peak, at the
single worker's edge) the evidence points first at the loop and the partition, not a
broker: a feed with its own loop or process, and the month's partition sized against
memory (weekly partitions, #684's index reads); Kafka is evaluated only if those fall
short.

How it was measured, decided here:

- **A running business clock.** `WORKER_FAKE_CLOCK=running` (with `WORKER_FAKE_NOW`, test
  only) starts the worker's clock at the business date and lets it run: a clock that
  stands still never ends the feed's 120 s budget, so a fixed one would measure a feed
  without wake-ups. The stub's generator runs on the worker's clock (it was on the
  system clock), so the records are dated on the business date, and the worker refuses a
  usage rate on a fixed clock. Rejected: the system clock (no manifest, a different
  start state every day, K-17).
- **The clock starts after the dataset's history** (`make loadtest-bench-prepare AT=`,
  19:00 on 19 December for `100k`): at the default 00:31 the dataset's later commands
  fail every wake-up ("command decision precedes recorded history"), and a later date
  would bill 100,000 accounts and run the full review first.
- **A backlog by the generator** (`BSS_STUB_USAGE_BACKLOG`): it starts that many seconds
  before the clock, so its first call makes the outage's records at once. Rejected:
  stopping the worker for an hour (the stub's queue lives in the worker).
- **The stub acknowledges the queue's head without scanning the queue**: a load test's
  queue holds up to 1M records, and the scan per batch of 500 would have been the
  worker's own cost, not the BSS's.
- **No record lost or duplicated** is proven by the generator's numbering (every id of
  the run once, none missing) on top of `make reconcile`.

## K-11: security baseline

**Context.** The lab should show a production-grade baseline without extra controllers.

**Decision.** Pod Security Admission `restricted` on the application namespace, a
ServiceAccount per workload with no mounted token, and default-deny NetworkPolicies with
explicit allows.

**Rejected.** A policy engine in the cluster.

**Reason.** Built-in admission covers the baseline.

**Consequences.** Every workload meets the `restricted` profile (non-root, all capabilities
dropped, no privilege escalation, a seccomp profile) and is reachable only on the paths its
NetworkPolicy allows.

**Implementation (#778).** `deploy/k8s/base/serviceaccounts.yaml` and
`networkpolicies.yaml`; proven on the cluster by `make lab-netcheck`
([lab.md](../lab.md#security)). These details were decided here:

- **Accounts.** One ServiceAccount per workload, named after it, with
  `automountServiceAccountToken: false` on the account and on the pod, and no Role. The
  CloudNativePG pods keep the operator's account and its token: their instance manager
  needs the Kubernetes API. That is the one exception to "no bss pod mounts a token".
- **Policies.** `default-deny` (both directions, every pod) plus one policy per workload
  with its own ingress and egress, and `allow-dns` for every pod. A path is written at
  both ends, so the database's policy names its three clients, and each client's policy
  names the database. Peers outside the namespace are selected by the standard
  `kubernetes.io/metadata.name` label and the labels their charts set: Traefik in
  `kube-system`, as k3s installs it (K-03 keeps it, and the ingress already names it),
  the operator in `cnpg-system`, Prometheus in `monitoring` (#779). These names are in
  the base. Another cluster with other names needs a decision then, as for the ingress
  host.
- **The Kubernetes API from the database pods.** Its address is the cluster's own (the
  Service, then a node or the control plane), so the rule allows ports 443 and 6443 on the
  private ranges (RFC 1918) rather than a lab-specific address (portability rule 3). The
  internet stays closed.
- **Propagation.** k3s's policy controller applies a new pod's rules about 4 s after it
  starts, and rejects its connections until then. The migration Job (`backoffLimit: 0`)
  and the worker (whose next try comes after its startup probe has given up) start with a
  `wait-for-database` init container that waits up to 2 minutes for the database port.
  The api and mcp retry through their probes. Rejected: retries on the Job (a failed
  migration stays a finding, K-08) and a longer worker startup probe (a minute lost on
  every start).
- **What counts as denied.** k3s rejects a denied connection (ICMP port unreachable),
  which looks like a closed port. `make lab-netcheck` therefore counts a denial only when
  an allowed path reached the same target and port in the same run, with a control pod
  without policies for the internet. `scripts/test_lab_manifests.py` evaluates the same
  table against the rendered policies, so the table, the manifests and the cluster cannot
  drift apart.
- **The billing-worker pool during a run (#816).** KEDA keeps the pool at 0 on an idle
  lab (K-15), and the billing worker's paths need a pod to connect from. The run pauses
  the ScaledObject at the pool's current count, at least 1 (`paused-replicas`, the
  mechanism `make lab-restore` uses), and removes the pause afterwards in a `finally`,
  with SIGTERM and SIGHUP turned into an exception so the `finally` also runs then. An
  existing pause is respected: at 1 or more it is left alone, at 0 it is restored. Without
  KEDA an empty pool is scaled to 1 and back. Argo CD is not paused: it tracks the
  ScaledObject by its last applied configuration, which has no such annotation, so the
  pause is no drift (seen Synced throughout on the GitOps lab). Rejected: skipping the
  billing worker's paths on an idle lab (the policy would go unproven) and a probe pod
  with its labels (it would not prove the Deployment's own pod spec and account). A
  missing pod's hint names `make lab-gitops` on a lab Argo CD manages, where
  `make lab-apply` refuses.
- **kube-linter** cannot see the database pods (the operator creates them), so the
  policies that select them or name them as a peer carry a
  `ignore-check.kube-linter.io/dangling-*` annotation with the reason.

## K-12: lab secrets generated at install

**Context.** The application needs a database password, shared secrets and TLS, and the
repository is public.

**Decision.** `make lab-secrets` generates the lab secrets randomly at install time and
applies them to the cluster; they are never committed, and Argo CD manages no Secret. TLS
comes from cert-manager with a self-signed CA created in the cluster.

**Rejected.** Sealed Secrets; SOPS; Vault.

**Reason.** A sealed secret opens only with the key of the cluster that sealed it, so a
public clone could not use it. A lab needs nothing secret in git.

**Consequences.** Rebuilding the lab generates new secrets; nothing outside the cluster
depends on them. Argo CD's Applications reference Secrets by name only.

**Implementation (#775).** `make lab-secrets` creates `bss-db-credentials` (the database
owner, used by CloudNativePG's `initdb` and in each pod's `DATABASE_URL`) and
`bss-app-secrets` (`BSS_SERVICE_SECRET`, `BSS_SMOKE_SECRET`, `BSS_METRICS_TOKEN`), each
value 43 random URL-safe characters, passed to `kubectl` on stdin. An existing Secret is
kept, so the database keeps its password; new secrets mean a new lab.

**Implementation (#787): TLS.** cert-manager v1.21.4 (chart SHA-256-verified, its images
and the ACME solver's by digest, the namespace `cert-manager` at `restricted`) is the
platform Application `cert-manager` and, on an imperative lab, `make lab-tls`; the CA and
the certificates are the kustomization `deploy/k8s/tls` (the Application `bss-tls`, wave 2).
`make lab-ca` exports the CA's certificate ([lab.md](../lab.md#tls)). These details were
decided here:

- **A self-signed root behind a CA ClusterIssuer**, the pattern cert-manager documents for
  a private CA: the ClusterIssuer `lab-selfsigned` signs only the root `lab-ca` (10 years,
  ECDSA P-256), and the ClusterIssuer `lab-ca` issues every host's certificate from it.
  Rejected: a self-signed certificate per host (a browser would need each one trusted, and
  a new one at every renewal) and an Issuer per namespace (three copies of the CA).
- **Explicit Certificates, one per host, in the namespace of its Ingress.** The Ingresses
  (bss's in the base, Grafana's and Argo CD's from their chart values) name the Secret in
  their `tls`; the rendered-manifest tests hold the hosts, namespaces and Secret names of
  both sides equal. Rejected: cert-manager's ingress-shim annotations (the certificates
  would exist only on a cluster, so no test could check them). Argo CD's Secret is
  `argocd-ingress-tls`, not the chart's `argocd-server-tls`, which Argo CD's server reads
  for its own TLS; the server stays `insecure` behind Traefik.
- **Kept out of the base**, as the monitors and the ScaledObject are, so bss still
  deploys on a cluster without cert-manager's CRDs; there Traefik serves its default
  certificate.
- **HTTPS on 127.0.0.1:8443, and HTTP on 8480 kept, not redirected.** Traefik attaches each
  route to both entry points. The HTTPS URL is the documented entry point, the MCP
  connector's OAuth issuer (`MCP_PUBLIC_URL`) and what `make lab-smoke` checks, with the
  certificate verified against the in-cluster CA alone. k6 keeps plain HTTP so the
  measurements stay comparable with those before TLS (#780 to #786), and the Playwright
  smoke keeps it because its Chromium trusts no CA of ours. Rejected: a redirect to HTTPS
  (it would move the measured path, and the port would have to be in the base for the
  `Location`), and `--ignore-certificate-errors` for Playwright (it would check nothing).
- **The `localhost` name is gone** (#776's note): MCP clients use the lab host over HTTPS,
  and k6, which used `localhost` because its container's resolver does not know
  `.localhost` names, is given the name with `--add-host`.
- **The harness trusts the CA alone.** `make lab-smoke` exports the CA's certificate from
  the cluster (`tls.crt` only, never the key) and gives the smokes `CURL_CA_BUNDLE` and
  `SSL_CERT_FILE` pointing at it, so a certificate of any other issuer fails them.
- **Small.** The startup-check Job and the metrics monitors are off; the controller, the
  webhook and the CA injector are kept (the injector writes the webhook configurations'
  CA bundles, which the Application `cert-manager` ignores).
- **`charts.jetstack.io` answers Python's default User-Agent with 403**, so the lab tools'
  downloads and `make lab-gitops`'s index check send `bss-lab-tools`.

## K-13: observability

**Context.** The application already exposes Prometheus metrics and has alert rules
([infra.md](infra.md#metrics-2026-11-07)).

**Decision.** kube-prometheus-stack with ServiceMonitors, the existing alerts as a
PrometheusRule and dashboards from git; Loki and Alloy as an optional logs profile.

**Rejected.** A hosted monitoring service; logs always on.

**Reason.** Everything stays local and reproducible; the logs stack costs about 700 MB and
is needed only for investigations.

**Consequences.** One alert definition serves Compose and the lab; the logs profile is
installed by its own make target when needed.

**Implementation (#779).** `make lab-monitoring` installs kube-prometheus-stack 96.8.2
(SHA-256-verified) with `deploy/k8s/monitoring/stack-values.yaml`, then the kustomization
`deploy/k8s/monitoring`; `make lab-monitoring-check` proves it on the cluster
([lab.md](../lab.md#monitoring)). These details were decided here:

- **Generated from `ops/monitoring`.** The PrometheusRule is the groups of
  `ops/monitoring/alerts.yml` unchanged, and the Compose dashboard is reused with the lab's
  data source. `make lab-monitoring-generate` writes both and the lab's own dashboards
  (from `scripts/lab_monitoring.py`). `make lab-check` and the tests fail on any
  difference, so nothing is copied by hand. The monitors set the `job` labels of
  `prometheus-scrape.example.yml`, so the same expressions work in both places.
- **The worker has no target.** It serves no `/metrics`: its series are read from the
  database by the api's scrape, as under Compose. Stopping it is seen through
  `BssWorkerDown` (10 minutes), not through a target going down. Rejected: a metrics
  endpoint in the worker. Its state is already in the database the api reads, so the
  endpoint would add an application change and a target but no information.
- **Separate from the base.** The monitors and rules live in `deploy/k8s/monitoring`,
  not in `deploy/k8s/base`, so bss still deploys on a cluster without the monitoring
  CRDs. The ServiceMonitors are in `bss`, because the operator reads the bearer token
  (`BSS_METRICS_TOKEN`) from the monitor's own namespace; Prometheus selects monitors
  and rules in every namespace.
- **Trimmed to the budget (1.25 GB).** No Alertmanager (the lab notifies no one), no
  admission webhook (the rules are checked offline instead), no monitors for the control
  plane that k3s runs in one process. The kubelet's and API server's series are cut to
  what the default rules and dashboards read: k3s exports about 61,000 control-plane
  series through the kubelet alone, about half of Prometheus's memory. The Grafana data
  source is provisioned once, so no sidecar watches for more.
- **Nothing from the internet at run time.** Every chart image is pinned by digest (a
  `make lab-check` step renders the chart offline and fails on a tag); Grafana's plugin
  preinstall, update checks and news feed are off.
- **`privileged` namespace.** The node exporters need the host's network and `/proc`.
  The `monitoring` namespace says so explicitly; `bss` stays `restricted` (K-11).
- **Grafana password.** Generated into the Secret `grafana-admin` in the cluster, kept
  on reinstall, never written to git or the disk (K-12).

**Implementation (#788): the logs profile.** `make lab-logs-on` (or `LOGS=1` on `make
lab-gitops` and `make lab-up`) sets the root Application's `logs` value; the app-of-apps
then renders the Application `logs` (Loki 3.7.11 from the community chart 22.6.0, Alloy
v1.23.0 from chart 1.17.0, both SHA-256-verified against their indexes, images by digest,
values in `deploy/k8s/logs`) and adds Grafana's Loki data source
([lab.md](../lab.md#logs-optional)). These details were decided here:

- **Argo CD only.** The issue asks for an optional Argo CD application, and the lab is
  GitOps-managed; an imperative install as well would be a second path to keep equal.
  `make lab-up LOGS=1` turns the profile on when it starts a GitOps lab; on a fresh
  cluster it says that `make lab-gitops LOGS=1` does it, which the same variable on one
  `make` line gives. `make lab-gitops` keeps the root's value unless `LOGS` is given.
- **One Application with both charts** (two Helm sources and the values reference), so
  the namespace `logs` and its Pod Security labels have one owner. Rejected: two
  Applications, which would both manage the namespace's metadata.
- **Off means nothing runs and nothing is kept.** The Application carries Argo CD's
  resources finalizer, so pruning it deletes everything it created; Loki's StatefulSet
  deletes its volume claim with it (`persistentVolumeClaimRetentionPolicy`), and `make
  lab-logs-off` deletes the namespace and checks that nothing is left. Rejected: a
  replica count of 0 (the objects, the volume and Grafana's data source would stay).
- **Grafana's data source comes with the profile**, as a second values file of
  `kube-prometheus-stack` added only while it is on. Helm replaces lists, so the file
  repeats the Prometheus entry, and a test holds it equal to `stack-values.yaml`'s.
  Rejected: Grafana's data-source sidecar (about 77 MiB, turned off in #779), and a Loki
  data source that is always there and fails while the profile is off.
- **Alloy as one Deployment reading through the Kubernetes API** (`loki.source.kubernetes`),
  not a DaemonSet reading `/var/log/pods`. It needs no host path, so the namespace stays
  `restricted` (K-11), and one pod costs less than four. Its ClusterRole allows only
  listing pods and reading their logs. The cost is API-server traffic, one log stream per
  container; with about 60 containers Alloy's client-side rate limit delays the first
  streams by seconds, which does not matter for an investigation.
- **The request id is structured metadata, not a label.** A label per request would make
  a stream per request; `level` and `process` (a handful of values) are labels. A query
  is `{namespace="bss"} | request_id="<id>"`.
- **Loki monolithic on the filesystem**, one replica, 3 days of retention as Prometheus,
  `auth_enabled: false` (one tenant), no gateway, caches, canary, rules sidecar or usage
  report. Rejected: object storage (MinIO), which the lab's size does not need. The
  community chart (`grafana-community`) is pinned, because the `loki` chart in Grafana's
  own repository has become Grafana Enterprise Logs'.
- **A NetworkPolicy in `logs`** denies ingress by default and lets only Alloy and Grafana
  reach Loki's port 3100. It ships in Loki's values (`extraObjects`), so the profile has
  no third source.
- **The proof is `make lab-logs-check`**: a request through the ingress, its
  `X-Request-Id`, and the lines found through Grafana's data source (the path a person
  takes in Explore), with the profile's memory against the 700 MB budget.

### Tracing (#935 to #938)

Approved by the human on 1 January 2027 (from #921). Part A, `app/tracing.py`, traces an API
request and its SQL; the MCP connector and the billing worker follow (#936), then Tempo as an
optional lab profile (#937), then the measured overhead (#938).

- **Off until `BSS_TRACING_URL` is set.** The OpenTelemetry SDK and its OTLP/HTTP exporter are
  in the production image and not even imported before that. No auto-instrumentation package.
  Only the local stack passes the setting on (`compose.override.yaml`); the lab gets it with
  Tempo (#937), and production's compose file does not name it.
- **A tracer provider of our own, never the global one.** `opentelemetry-api` is installed
  through `mcp`, whose spans must not reach our collector.
- **Spans:** the request (method, route template, status), the wait for a pooled connection,
  each statement (its text with placeholders, by a cursor class on the pool). Every span has the
  request id, every log line of a traced request the trace id. Commits, rollbacks and the
  fetches of a server-side cursor have no span.
- **Nothing of a customer.** No parameter, query string, body, header or exception message. A
  value composed into a statement (`sql.Literal`) becomes `?`, and so does anything whose kind is
  not known. An error is its type and SQLSTATE: PostgreSQL's messages quote the row, so the
  SDK's recording of exceptions is not used.
- **A collector that is down costs no request anything.** Spans wait in a queue of 2,048 per
  process and the oldest go when it is full; one batch gets 3 s, and a stopping process 2 s
  for the last (the SDK alone waits up to 30 s).
- **Sampling at the entry point**, 10 % by default (`BSS_TRACING_SAMPLE`). A request that is not
  sampled has no spans. A caller's `traceparent` counts only with the MCP connector's service
  secret: anyone else could choose what is sampled.
- **An MCP tool call is the entry point of its request** (#936): one trace from the tool (its
  name, and only a name of ours) to the SQL. The connector sends its decision also when it did
  not sample, so the API does not start a trace without the call.
- **In the worker every wake-up and every account is a trace of its own**, each sampled by
  itself (#936, decided by the agent under the human's approval of 1 January 2027). A run of
  100,000 accounts is then about 10,000 small traces at 10 %, found by `bss.run_date` or by the
  `wake-…` id, not one trace nobody can open. An account's trace holds its outcome and never its
  id: the log line of its failure has both. Claiming an account belongs to the wake-up; an idle
  billing worker of the pool, which looks every 2 s, makes no spans.
- **One span has at most 500 children**; the rest are counted in `bss.spans_left_out`. It bounds a
  long wake-up, and the queue drops what a full-sampling run makes faster than it is sent.
- **Rejected:** one trace per run with the accounts inside (too big to keep or open, and lost as
  a whole by one decision); sampling only the run (all accounts or none).
- **Limits for #938:** at 10 % at most 5 % more API CPU and 5 % higher p95. Full sampling is
  measured without a limit.
- **Measured (#938, 2 January 2027):** at 10 % +4.9 % API CPU, within the limit, and +5.7 % `read`
  p95, 0.7 points over it; the runs' own spread is larger than that margin. The default share
  stays 10 %, since tracing is off everywhere unless it is turned on, and production does not
  name it: turning it on there needs a decision that accepts this cost or a smaller share. Full
  sampling costs 26 % and 49 %, so a load test traces 10 %
  ([results](../loadtest-results.md#tracing-its-overhead-and-what-limits-the-api-938)).
- **Possible later:** linking a queued command to the request that caused it (a schema change).
- **Rejected:** auto-instrumentation (it records what we do not choose, and patches libraries
  globally); tail sampling in a collector (every span is then made and sent).

**Implementation (#937): the traces profile.** `make lab-traces-on` sets the root Application's
`traces` value; the app-of-apps then renders the Application `traces` (Tempo 3.1.2 from the
community chart 3.2.2, SHA-256-verified, its image by digest), Grafana's Tempo data source,
and the component `deploy/k8s/components/tracing` on the Applications bss and bss-database
([lab.md](../lab.md#traces-optional)). As the logs profile, but:

- **bss's side is a Kustomize component**, the second one K-04 allows: the collector's address
  and the share for the four roles that make spans, and the one NetworkPolicy to Tempo. With
  the profile off no pod has the address, so none exports. Rejected: an address that is always
  set (bss would send into nothing, and log it), and the ConfigMap `bss-config` (pods do not
  restart when it changes).
- **Both Applications of bss get the component** (K-14's split): each deletes the other's
  kinds after it, so bss keeps the env entries and bss-database the NetworkPolicy. With the
  component on bss alone the policy was in neither and every export was refused; a test now
  holds each component to the split.
- **`SAMPLE=` is the root's value `tracesSample`**, patched over the component by the
  Application: #938 compares shares at one commit, so the share cannot be in git.
- **Its own provisioning file in Grafana** (`traces.yaml`). Helm merges the map of files, so no
  entry is repeated and it stands beside the logs profile's.
- **The chart's configuration is written out**, because its receivers cannot be switched off:
  OTLP over HTTP alone. Its Service still names the other ports; nothing listens there.
- **NetworkPolicies as a third source** (`deploy/k8s/traces/policy`): the chart has no place for
  extra objects, and its own policy admits one port only. Tempo may call nobody.
- **The proof makes MCP calls until one is sampled**, at most 50, so it needs no second sampling
  rule in the product for the check.
- **Memory:** a container with these settings held 115 MiB after 45 s of 1,200 spans a second.
- **Under overload spans are lost, not Tempo** (#948, 2 January 2027). Tempo refuses what is
  beyond 1 MB of spans a second, and never merges its blocks (`max_compaction_objects: 1`). The
  merging was the cause of #938's restarts: each took about 1.5 CPUs and up to 150 MiB more. In a
  container with the lab's limits, 2,600 spans a second reached 358 of 384 MiB and a restart
  without the two settings, 312 MiB with the intake bound alone, and 220 MiB with both.
  On the lab at full sampling, `steady` and then `stress` on one pod, which had killed Tempo six
  times, ran without a restart: at most 267 MiB, nothing refused, every load step's traces
  readable. Killed by hand in the middle of that load, Tempo was Ready again after 22 s.
  Unmerged blocks make a search open more files, which 24 hours of a lab's traces allow.
  Rejected: `compaction_disabled` (it also stops the deletion of blocks older than 24 hours, so
  the volume would fill), and a larger memory limit (the profile's budget is 300 MB).

## K-14: GitOps with anonymous, read-only Argo CD

**Context.** The lab should be rebuilt from git alone, and autoscaled workloads must not be
reset by the GitOps controller.

**Decision.** Argo CD reads the public repository anonymously over HTTPS, read-only, as an
app-of-apps with sync waves and no write-back. Workloads scaled by the HPA or KEDA carry no
`replicas` in git, and their Applications ignore `/spec/replicas`.

**Rejected.** Deploy keys or GitHub credentials; Flux.

**Reason.** No credential exists to leak; the lab is rebuilt from git alone; autoscalers
and GitOps do not fight.

**Consequences.** `make lab-gitops` resolves the revision on GitHub itself and waits for that
commit in every Application that reads this repository, asking Argo CD to refresh those at
another one (#949): "Synced" alone only says that the lab matches the commit Argo CD saw last.
Sync waves order the operators, the database, the migration Job (K-08)
and the workloads. A change reaches the lab only through a merged commit (or a pinned
revision for measurements, K-17).

**Implementation (#780): the api without `replicas`.** The api Deployment has no
`replicas` in git; its HorizontalPodAutoscaler owns the count, and a test keeps the field
out of the base and the overlay. Until Argo CD (#785) ignores `/spec/replicas`, `kubectl
apply` already leaves a field that git does not name alone. One case needs a hand:
`make lab-restore` scales the api to 0, and an autoscaler never scales up from 0, so the
restore and `make lab-apply` set an autoscaled Deployment below its minimum back to the
minimum.

**Implementation (#785): Argo CD.** `make lab-gitops` installs Argo CD 3.6.6 (chart
argo-cd 10.20.12, SHA-256-verified, images by digest, the namespace `argocd` at
`restricted`) and the root Application `lab`, which reads the app-of-apps
`deploy/argocd/apps` anonymously from the public repository at `REVISION`
([lab.md](../lab.md#gitops)). These details were decided here:

- **The app-of-apps is a Helm chart of Applications.** The revision and the image digests
  are the only state outside git; Helm values on the root, which `make lab-gitops` creates,
  carry them to every Application. Rejected: plain Application manifests (each would name
  its revision in git, so a pinned revision for a measurement would need a commit, and
  the root's self-heal would undo a digest set on a child); an ApplicationSet (a
  controller for seven fixed Applications).
- **Waves: the platform (0), `bss-database` (1), `bss` (2), `bss-monitoring` and
  `bss-autoscaling` (3).** (`bss-tls` joined wave 2 with #787, K-12.) The platform Applications are the pinned charts from their
  public Helm repositories with the values files the imperative targets use. The
  monitors and the ScaledObject come last: the ScaledObject is not Ready until the
  Deployment it scales exists, and a wave waits for health: Argo CD gets a health check
  for Applications (it has had none by default since 1.8). The wait is not exact: an
  Application that has just synced can report Healthy for a moment before the health of
  what it created is known, so the migration may start before the database is Ready
  (measured: about 70 s before). The migration's own wait for the database (K-08's init
  container, 2 minutes) and the sync retries cover it; no ordering relies on the wave
  alone. Rejected: a health check of our own for the Cluster (Argo CD's built-in one
  already reports it Progressing until it is Ready; the race is in the Application's
  health, not the Cluster's).
- **`make lab-gitops` repeats a sync of the root that Argo CD gave up** (#927). Argo CD never
  repeats an automated sync of the same commit and values once its retries are used up, and
  a first pull over a slow connection (up to 14 minutes) outlasts them. The wait patches an
  `operation` onto the root, with the same retries. Only onto the root: it applies the
  Applications and runs nothing itself, while the sync of `bss` runs the migration, whose
  failure is a finding (K-08). Rejected: more retries or a longer backoff in git (any number
  is a guess about a connection, and it also slows a sync that fails for a real reason).
- **The migration is the PreSync hook of `bss`, and the database is in `bss-database`
  (K-08).** A PreSync hook runs before anything of its Application is applied, so a
  migration in the same Application as the database would wait forever on a fresh
  cluster. `bss-database` holds the namespace and what the migration needs (accounts,
  policies, configuration, limits and quota, the database); `bss` the rest. The two are
  kustomizations over the `local` overlay that delete each other's kinds, and a check
  holds them to an exact split of it, so a new kind fails until it is placed. Rejected:
  restructuring the base into two kustomizations (the base and the overlay would change
  for one consumer); a Sync-phase hook in a later wave (K-08 decided PreSync, and its
  failure semantics are the point).
- **The image override is the `bss` Application's `kustomize.images`**, set from the
  root's values: `make lab-gitops` sets it after `make lab-build` (the issue's `make
  lab-deploy` is this target: one entry point, and the name `deploy` stays production's).
- **Platform charts are checked against their index.** Argo CD fetches a chart itself and
  checks no digest, so `make lab-gitops` refuses to start unless each repository's index
  gives the pinned version the SHA-256 pinned in `scripts/lab_*.py`. Rejected: vendoring
  the charts into git (megabytes of third-party templates in the repository). The
  CloudNativePG operator comes from its chart 0.30.0 (operator 1.31.0, the same image
  digest and names as the release manifest of `make lab-apply`), because Argo CD cannot
  apply a remote manifest and keep `make lab-check` offline.
- **Namespaces.** `monitoring` and `keda` are created by their platform Applications with
  the labels of their `namespace.yaml` (a test holds them equal), and the bss
  kustomizations of those directories leave the Namespace out, so no object has two
  owners. The namespace `bss` and the database carry `Prune=false,Delete=false`.
- **The imperative targets and GitOps do not mix.** `make lab-apply`, `lab-monitoring`
  and `lab-autoscaling` refuse a lab Argo CD manages; `make lab-gitops` refuses a lab
  they installed. `make lab-restore` and `make lab-experiment` turn automated sync off
  for every Application while they run (the root first, as it would restore the others'
  policies from git) and give it back to the root at the end.
- **Trimmed.** No Dex, no notifications, the ApplicationSet controller at 0 replicas, the
  chart's NetworkPolicies with all other ingress denied, the admin password Argo CD
  generates at first start (Grafana's is still `grafana-admin`, created by `make
  lab-gitops` before the stack starts, K-12).

## K-15: KEDA scales the billing worker pool

**Context.** The billing worker pool (K-09) has work only around billing runs; idle
replicas hold database connections.

**Decision.** KEDA scales the pool on the metric `bss_billing_accounts_due`: unclaimed
accounts plus accounts claimed but not finished, so the pool never scales in under running
transactions. A `fallback` replica count applies when the metric is missing or stale; the
termination grace period exceeds the longest account; the maximum derives from
`max_connections`; the cooldown is 5 minutes. The api keeps a plain HPA on CPU.

**Rejected.** KEDA's PostgreSQL scaler; a CronJob with a fixed count; an HPA on CPU.

**Reason.** It scales on the backlog itself; it adds no new path to the database (the metric
comes from the application's existing metrics endpoint through Prometheus); scale-in and
metric loss are safe by construction.

**Consequences.** The application exposes `bss_billing_accounts_due`; the connection budget
for the pool is written beside `max_connections` (portability rule 5).

**Design (#781, approved 2026-12-20).** `bss_billing_accounts_due` is the number of
`billing_run_queue` rows of running runs. A claimed row is deleted only at commit, so
the count includes the accounts in flight. `bss_review_accounts_due` is the second
trigger, for the full prepaid review. The pool's maximum is derived as
`pool_max_replicas` beside `api_max_replicas`.

**Implementation (#782): the metric and the budget, before KEDA.** The api's
`/metrics` exposes `bss_billing_accounts_due` (one count over `billing_run_queue` joined
to the running runs), and `bss_worker_connected` counts the billing workers' sessions
(`application_name` `bss-billing-worker`) beside the worker's. `pool_max_replicas`
(`scripts/lab_manifests.py`) is the largest pool whose pods, with a rollout's extra one,
fit in what is left after the api at its maximum: 4 with `max_connections` 160 (151 of
157). The quota counts the pool at that maximum. #784 adds the ScaledObject. Since #783
`/metrics` also exposes `bss_review_accounts_due` (the rows of `review_queue`).

**Implementation (#784): KEDA and the ScaledObject.** `make lab-autoscaling` installs KEDA
2.21.2 (pinned chart, images by digest, the namespace `keda` at `restricted`) and
`deploy/k8s/autoscaling/scaledobject.yaml` ([lab.md](../lab.md#autoscaling)). These
details were decided here:

- **The ScaledObject is kept out of `base`**, as the monitors are (K-13): bss deploys on a
  cluster without KEDA's CRDs, and without KEDA the pool keeps its count while the
  coordinator drains alone. `billing-worker` has no `replicas` in git (K-14), and the
  connection budget and the quota count it at the ScaledObject's maximum, which a test
  holds equal to `pool_max_replicas` (4).
- **Two Prometheus triggers, one per queue**: `bss_billing_accounts_due` at 1,000 accounts
  per billing worker and `bss_review_accounts_due` at 250 (about 20 s and 12 s of one
  drainer's work, from the #782 and #783 measurements), `max()` over the api pods,
  `activationThreshold` 0 (any queued account is a real run or review; the coordinator
  drains a short one before a pod starts, and the cooldown only holds an idle pod).
  Polling every 15 s.
- **Missing and stale are errors.** `ignoreNullValues: "false"` makes an empty answer fail
  the scaler instead of reading as 0, and each query is guarded by `time() -
  max(timestamp(...)) < 90`: Prometheus returns a sample up to 5 minutes old when no
  staleness marker was written (after its own restart, for one), and a stale count could
  scale a running pool to nothing. Three missed 30 s scrapes are the limit.
- **The fallback: 2, `currentReplicasIfHigher`, after 3 failed polls.** A blind
  autoscaler should not take workers from a run in flight, so a larger pool is kept;
  a smaller one is raised to 2. Rejected: `static` (it would scale a 4-worker run in to 2
  on a metric outage), the maximum (it holds every pool connection for any outage).
  **A KEDA limit, recorded:** KEDA applies a fallback only to a pool above 0, because an
  HPA at 0 replicas computes nothing (KEDA 2.21's scale executor only logs in that case).
  A pool at 0 with the metric lost stays at 0, and a run started then is drained by the
  coordinator alone, as under Compose: slower, never wrong.
- **Cooldown 300 s and the HPA's scale-in stabilization 300 s**, written out.
- **The grace period stays 60 s.** The slowest account any drainer logged in three
  experiment runs (1.551 s) plus `lock_timeout` (30 s) is well below it, and the scale-in
  stopped billing workers in about 7 s; a test holds the grace above
  `POOL_SLOWEST_ACCOUNT` (`scripts/lab_manifests.py`) plus `lock_timeout`.
- **No admission webhooks** (one pod less; their checks of one ScaledObject per workload
  are made by the manifest tests), and the operator watches only `bss`.
- **Pausing, not scaling, by hand.** `make lab-restore` and the `billing-scale` and
  `review-scale` measurements hold the pool with KEDA's
  `autoscaling.keda.sh/paused-replicas` annotation and remove it afterwards, so nothing
  fights KEDA over the count.
- **`make lab-experiment NAME=billing-autoscale`** proves the acceptance criteria on one
  daily run ([lab-experiments.md](../lab-experiments.md#keda-autoscaling-of-the-billing-worker-pool-784)).
  The forced scale-in cuts the ScaledObject's maximum to 1, a scale-in by the HPA KEDA
  drives with the same SIGTERM as any other. The stale case stops Prometheus, removes
  the api's ServiceMonitor and starts Prometheus again, the one way a real Prometheus
  serves a sample with no newer one and no staleness marker.
- **The coordinator is killed when the pool asks for more workers than are Ready (#894)**,
  not at the first Ready billing worker. KEDA asks for all four within one poll, and they
  may all turn Ready within the 4 s the harness took from the first one to the kill, which
  failed a sound run. From the request for them to the first Ready, the saved runs show
  about 10 s or more. The lock holder is read before the pool in each poll, and the Ready
  count is read after the delete, so a pass proves the kill was inside the scale-out.
  Rejected: dropping the criterion (the phase is there for a takeover while the pool grows);
  the first Ready worker with the lock holder read earlier (all four can turn Ready between
  two polls).

**Implementation (#780): the api's autoscaler and the budget it derives from.**
`deploy/k8s/base/availability.yaml` ([lab.md](../lab.md#availability)). These details
were decided here:

- **CPU at 70 % of the request, 2 to 5 pods.** Utilization is of the 500m request, so
  the api scales out well before a pod reaches its CPU limit. The minimum is 2 so that
  one lost pod never stops the API. Scale-in waits 5 minutes (the default, written out).
- **The maximum is derived, not chosen.** The budget now counts each Deployment at its
  most: the api at the autoscaler's maximum, and every Deployment with one extra pod,
  because a rollout's surge, a deleted pod's replacement and an eviction's replacement
  each open their connections while the old pod still holds its own for its grace
  period. `api_max_replicas` (`scripts/lab_manifests.py`) gives the whole api pods left
  after the worker and the others, less that extra pod, and a test fails when
  `maxReplicas` differs. The api's rollout is pinned to `maxSurge: 1, maxUnavailable: 0`,
  so the extra pod is one and the api never drops below its count. The budget may use
  every connection up to `max_connections` less the superuser's: the 3 tool connections
  are already its headroom.
- **`max_connections` 150.** With 100 the derived maximum was 2, the minimum: no room to
  scale. 150 gives 5 (132 api connections, 147 of 147). Rejected: smaller pools or one
  process per pod (both change the measured Compose sizing) and a pooler (PgBouncer is a
  new component, for the review to propose if the 100k measurements show the need).
  This entry took PostgreSQL's memory to stay within 3 GiB, at a few MB a connection; under
  load a connection holds about 19 MiB, and the limit is now computed (#914, K-07).
- **The overlay may size the autoscaler.** `minReplicas` and `maxReplicas` are on the
  sizing list (K-04); the budget test runs on the overlay too, so it cannot go over.

**Implementation (#780): availability.** In the same file and `limits.yaml`:

- **Disruption budgets** for api, worker and web, `maxUnavailable: 1` (a count that holds
  whatever the autoscaler chose), with `unhealthyPodEvictionPolicy: AlwaysAllow` so a
  broken pod never blocks a drain. mcp has none: one pod on a `ReadWriteOnce` volume,
  where a budget would only block every drain of its node.
- **Spread over the agents** with a topology spread constraint (`maxSkew: 1` per node,
  `DoNotSchedule`, `nodeTaintsPolicy: Honor` so a drained node is not counted,
  `matchLabelKeys: [pod-template-hash]` so a rollout spreads its new pods on their own)
  and a required node affinity away from `node-role.kubernetes.io/control-plane`, which
  replace the preferred anti-affinity of #775. The label is the standard one, so the rule
  holds on any cluster (portability rule 3). kube-linter's `no-anti-affinity` check knows
  only anti-affinity and is excluded with that reason. mcp stays where its local volume is.
- **LimitRange and ResourceQuota.** The quota is computed, not guessed:
  `quota_needed` sums every pod at its most (as the budget counts them), two database
  instances for the failover experiment, the migration Job and the netcheck probes, and a
  test fails when the quota is below it. The LimitRange gives a pod without resources
  (one the operator or a tool creates) a small default and caps any container at the
  database's size, so the quota can never be bypassed by a pod that names nothing.
- **The api's CPU limit is one CPU per process (2).** With 1 CPU for its two processes, a
  pod started during a drain spent its first minute throttled (65 % of the CFS periods)
  importing the app, answered its first requests in 1 to 2.5 s and so went over the
  in-flight bound (`BSS_MAX_IN_FLIGHT`, the pool size): 8 requests got 503. The request
  stays 500m, so the autoscaler and the quota's requests are unchanged; the quota's
  limits grew with it. Rejected: raising `BSS_MAX_IN_FLIGHT` in the lab (a lab-only
  weakening of the overload protection Compose measures).

## K-16: k6 outside the cluster

**Context.** Load measurements compare runs, so the load generator must not change what it
measures.

**Decision.** k6 runs outside the cluster, on its own cpuset.

**Rejected.** k6 pods inside the cluster.

**Reason.** The load generator must not compete with the system under test.

**Consequences.** The run manifest (K-17) records the cpusets of the generator and the
cluster.

**Implementation (#780): the experiment harness.** `make lab-experiment`
(`scripts/lab_experiment.py`, [lab.md](../lab.md#experiments)) runs the load-test image's
k6 with `docker run` on its own cpuset and the host's network, against the ingress. These
details were decided here:

- **One client address.** Behind Traefik every request has the address Traefik saw (K-03),
  so the sign-in throttle (20 a minute per address) would refuse k6's sign-ins. k6 gains a
  `SHARED_ADDRESS` mode: its setup signs in one operator every 3.2 s and the `ui` VUs
  share the operators' sessions. Rejected: trusting a client-sent `X-Forwarded-For` in
  Traefik (a lab-only weakening of the throttle the experiments should not need).
- **Throwaway operators.** The harness creates an admin and 20 users with one random
  password in an api pod, changes their first password through the UI's endpoints and
  disables them at the end, as `make lab-e2e` does. The load-test operators' password is
  not read, so nothing outside the cluster is needed (K-12). k6 also sets the session
  cookie by hand once: the lab's app marks it `Secure`, which k6 keeps off plain HTTP.
- **The load of the billing experiments.** `worker-baseline` and `worker-failover` run
  k6's steady mix at 0.2x, the share #281's `billing-night` scenario gives the night's
  daily run; pod-kill and drain run at the 1x peak. Measured first at 1x: the run of
  100,000 accounts took 59 minutes; the api answered 154 requests with 503 from its
  in-flight bound during it (and 101 in the 5 minutes before it, just after the restore),
  and write p99 reached 1.9 s in the 5 minutes after it. Rejected: 1x with the
  normal-operation targets waived for these two (the targets are the rule for every
  phase), and a larger in-flight bound in the lab (it would hide the overload Compose
  shows). Since #806 the 1x peak during a daily run is a requirement and both run at 1x
  (below, "Implementation (#806)").
- **Phases from k6's own clock.** One k6 run covers the whole experiment; its CSV output
  (millisecond timestamps) is cut into the phases afterwards, so a phase boundary never
  restarts the load. A failure window is at least 60 seconds, so a fast recovery is not
  judged on a handful of requests.
- **Reconciliation as a comparison.** `make reconcile` runs before and after. A check that
  failed before (the known #797 finding on `seed100k`) must not grow; every other check
  must pass. Requiring a clean pass would fail every experiment on a finding that no
  experiment can cause or fix.
- **The worker-failover reference.** The digest is compared with a `worker-baseline` run of
  the same date from the same restored dataset: the same catch-up, uninterrupted, under
  the same load. Billing follows dates, so k6's writes (dated today) do not change the
  run of an earlier date. Rejected: a digest from the Compose load-test stack (another
  dump state) and a copy of the database inside the cluster (K-17's frozen template comes
  with the measurement issues).
- **A settled dump per day.** After a restore of `seed100k` (last billed 4 November) the
  worker's first wake-up renews the missed prepaid periods of the whole gap, about
  2 h 55 min on the lab, and a catch-up waits behind it. `make lab-dump` writes the settled
  database (`pg_dump -Fc` in the database pod) for `make lab-restore`, so both worker
  experiments start from the same settled state, as the load tests' settled dumps do; the
  worker experiments also wait for the lock holder's first whole wake-up before they
  start. Rejected: `CREATE DATABASE ... TEMPLATE` inside the cluster (K-17's frozen
  template, with the measurement issues; it crashed the load-test database once, #404).
- **What the drain takes.** `kubectl drain --pod-selector` evicts only the api, worker and
  web pods, on an agent that holds neither the database nor mcp: their volumes are local
  to the node (`local-path`), so their pods could not move, and the monitoring stack's
  Prometheus would lose its data. The node is cordoned like any drain and uncordoned at
  the end.

**Implementation (#790): the reliability experiments and the suite.** `rollout`,
`rollback`, `node-stop`, `db-failover` and `db-outage` (`scripts/lab_reliability.py`) run
in the same harness and phases; `make lab-experiments` (`scripts/lab_suite.py`) runs the
nine ([lab.md](../lab.md#experiments)). These details were decided here:

- **A release is the deployed image with one change.** `rollout` builds `FROM` the
  deployed bss image by digest with a version label only, `rollback` with
  `BSS_HEALTH_DRILL=unhealthy` as well (the production rollback drill's switch: `/healthz`
  answers 503), and pushes it to the lab registry; nothing is rebuilt, so the release
  differs in its digest (and, for `rollback`, in readiness) alone. The harness sets it on
  the Application `bss` (its `kustomize.images`, while sync is paused) and starts a sync
  by setting the Application's `operation`, as Argo CD's API does. Rejected: a commit
  per release (the experiment would write to git, and a pinned revision, K-17, would
  have to move); `make lab-build` from a changed checkout (minutes per build, and more
  than one change).
- **A sync started by the harness carries the Application's sync options**, as Argo CD's
  API copies them. The first rollout's operation had none: without
  `RespectIgnoreDifferences` Argo CD applied the api without `replicas` over a
  last-applied configuration that had them (`make lab-restore` applies the api at its
  minimum, K-14), so the api fell from 5 pods to 1 and a billing worker started, and the
  rollout answered 3 % of the requests with the in-flight bound's 503.
- **No automated sync during a reliability experiment.** Each waits, before it changes
  anything, until no Application runs an operation and none syncs automatically, and
  pauses again whatever got its automated sync back. A pause made right after the
  previous experiment's resume raced the root's running sync, which re-enabled automated
  sync on the children: Argo CD synced the broken release again 30 s after the rollback,
  and its selfHeal removed db-failover's second instance while it was being copied.
- **The rollback is Argo CD's.** The harness sends what `argocd app rollback` sends: a
  sync of the latest history entry's revision and source (with its images). Rejected:
  the `argocd` CLI or the API with the admin password (a credential the harness would
  hold, against K-14's no-credential rule); putting the good digest back and syncing
  (a rollout, not a rollback).
- **When a release has failed.** Its first api pod not Ready 90 s after it was created
  (a healthy api pod is Ready within 60 s, the `pod-kill` limit). Argo CD alone would
  report the Application Degraded only after the Deployment's `progressDeadlineSeconds`,
  600 s. The report records the first failed probe, the detection, the rollback and the
  recovery.
- **mcp is judged apart.** It is one pod on a ReadWriteOnce volume with the `Recreate`
  strategy (its tokens live in SQLite), so every release replaces it with a gap; the failure windows'
  criteria cover the other groups and the report gives mcp's requests and failures
  beside them. Rejected: an image per Deployment (the overlay names one bss image for
  all, K-05), which would release the api alone and hide the gap.
- **node-stop's node** is an agent without a bss pod on a volume claim (the database and
  mcp could not move: their volumes are local to the node) with the most bss pods, an api
  pod first; one without Prometheus first. With three agents the database's primary (which
  db-failover moves), mcp and Prometheus can hold one each, as in the first suite: then
  Prometheus stops with the node and comes back with it, and the report names it. The lab runs one
  Traefik and one CoreDNS, which a node-stop would take with it, so they are moved off
  that node first (the node cordoned, their pods deleted, uncordoned once their
  replacements are Ready elsewhere): the experiment is about bss's pods, and a cluster
  beyond the lab replicates both. The move polls the pods itself: `kubectl wait -l` also waits
  for the deleted pod, and its name decides whether that fails (#929). Kubernetes notices the node after its grace period and
  evicts its pods after their toleration (300 s by default; 10 s for bss's since #825);
  nothing of the experiment's is tuned. "Errors only from requests in flight on that node" is read as: every failed
  request started before Kubernetes took the node's api and web pods out of the
  endpoints (a request sent to them before that has nowhere else to go), or got no answer
  at all. The second kind went over a keep-alive connection through the stopped node: k3d's
  load balancer spreads connections over every node, and a connection through a stopped
  one hangs until k6 gives up (60 s), wherever the pods behind it run. The report counts
  each kind.
- **The ingress has 3 s to follow the endpoints** (#930, 1 January 2027; decided by the
  agent under the human's approval of that day's design decisions). Traefik learns of a change after the API server has it and applies
  changes at most every 2 s (`providersThrottleDuration`, its default), so for a moment it
  still sends requests to a pod that is gone, and the final validation failed by one 504 of
  12,052 requests. Measured on the idle lab with two probe pods behind Traefik, 40 changes:
  the last request went to the removed pod 0.6 s (median) and at most 1.8 s after the change,
  and 1.2 s and at most 2.2 s when another Service had changed just before, as on a node
  stop. Within 3 s a 502 or 504, Traefik's own answers for a pod it cannot reach, is
  allowed and counted apart in the report; any other answered error, or one later, still
  fails. Rejected: allowing nothing (the verdict then depends on whether a request falls into
  that moment); a shorter throttle in Traefik (it only shrinks it, and it rebuilds the
  routes more often); any status within the 3 s (a 500 or 503 is the application's).
- **db-failover** deletes the primary with no grace period after the second instance
  (K-06) has caught up; CloudNativePG promotes the replica. Two instances only for the
  experiment: it scales the Cluster to 2 first and back to 1 at the end (CloudNativePG
  removes the replica, so the primary may end up on another node than before). The
  digest of the latest daily run must be unchanged.
- **db-outage cuts the port and the sessions.** NetworkPolicies add up, so a deny policy
  cannot take away what `bss-db` allows: the harness patches `bss-db` without the rule
  that admits the workloads (replication, the operator and Prometheus keep theirs), waits
  until an api pod can no longer connect, then terminates every session of the `bss`
  role, whose pooled connections would otherwise outlive the policy. `pg_stat_activity`
  is sampled every 2 s for the 120 s of the cut and must show no app session; the policy
  is put back from the copy taken before.
- **503 while the database is gone.** The api answered requests that lost their database
  with 500; it now answers 503 `databaseUnavailable` ([infra.md](infra.md#database-unavailable-503-2026-12-22-790)),
  so the database experiments require every failed request (mcp apart) to be a 503:
  the ingress's for an unready api, or the api's own.
- **The suite.** Every experiment starts from `make lab-bench-prepare`'s controlled state
  (K-17; a copy of the template settled on DATE since #824, minutes instead of a restore). `worker-failover`
  and `billing-autoscale` compare their digest with an uninterrupted run from the same
  start, so the suite runs `worker-baseline` first unless `EXPECT=` names a reference;
  `billing-autoscale` runs without its own restore. A failed experiment does not stop
  the suite: each undoes its change, and the next starts from a fresh copy. The suite
  ends with `make lab-bench-release`.
- **The 1x experiments run without the billing work, at the api's peak size.** A fresh
  copy's first wake-up reviews the prepaid accounts with the billing pool for minutes; the
  first suite's `drain` met it in its first normal phase (5 % errors, p95 2.9 s; the 1x
  peak during billing is #806). `pod-kill`, `drain` and the five of #790 therefore wait
  until that review is done, its queue empty and the pool at 0; not for the rest of the
  wake-up, the day's prepaid commands one at a time for two hours on the day after the
  dump, under which `pod-kill` met every target. They also hold the api at its
  autoscaler's maximum (its minimum raised for the run): from 2 pods the autoscaler
  scaled out 80 s into the load and the in-flight bound answered 503s meanwhile, and a
  plain scale to 5 was taken back to 3 by the autoscaler's memory of idle minutes.

**Implementation (#825): rollout and node-stop within the in-flight bound.** Both lost
requests to the bound of the api ([infra.md](infra.md#request-bound-2026-11-19-341)); each
had causes of its own ([results](../lab-experiments.md#rollout-and-node-stop-825)).

- **A sync leaves the held minimum alone.** The experiment raises the autoscaler's minimum
  to 5 to hold the peak's size, and the rollout's own sync put git's 2 back: the api went
  through the rollout with 4 pods. The harness now adds `/spec/minReplicas` to the
  Application's `ignoreDifferences` for the run (its syncs carry
  `RespectIgnoreDifferences`) and removes it at the end. Not in git: outside an experiment
  the minimum is git's.
- **A release's api pods build their routes and specs before they serve**, in the lifespan
  ([infra.md](infra.md#warm-start-2026-12-25-825)). It is in the application, not the
  manifests: a readiness probe reaches one of the pod's two processes, and
  `minReadySeconds` waits without building anything (30 s of it changed nothing in #790).
- **A lost node**: `api`, `worker` and `web` leave a node 10 s after Kubernetes marks it
  NotReady or unreachable (`tolerations`, `tolerationSeconds: 10`), not after the default
  300 s. Until then the pods that are left carry the whole load: 3 of 5 api pods hold 60
  requests in flight instead of 100, and every burst on the lab's one machine tripped the
  bound for the five minutes. The node's 50 s grace period already filters a short blip,
  and all three are safe to start twice: api and web hold no state, and a second worker is
  a standby (the billing lock decides). mcp and the database keep the default; their
  volumes are on the node. Rejected: more api pods (the connection budget, K-15, is
  spent at 5) and a higher bound (it only moves the wait into the pool, #341).
- **node-stop's failure window lasts at least 240 s.** With the pods replaced after about
  90 s, requests that hung on a connection through the stopped node (k6 gives up after
  60 s) ended in the normal phase after. The longer window is judged whole: an answered
  error after the pods left the endpoints (and the ingress followed, #930) still fails it.
  Rejected: leaving requests with
  no answer out of the normal phase, which would hide them in every experiment.
- **The stopped node's database sessions are not the cause.** Sampled every second, the
  standby worker held the billing lock 26 s after the stop (its next try) and no api
  request waited for a lock of the stopped worker. So the keepalives of K-06's cluster stay
  as they are, and no `idle_in_transaction_session_timeout` is set on the coordinator or
  the api. `docker stop` ends the node's processes, which close their connections; a node
  that loses its power leaves them to the keepalives (about 90 s, #782).

**Implementation (#806): the 1x peak during the daily billing run.**

- **It is a requirement** (the human, 26 December 2026), though not one of #281's scenarios.
  `worker-baseline`, `worker-failover` and `worker-coordinator-failover` run k6 at 1x with
  the api held at its autoscaler's maximum, as every other experiment.
- **The database's CPU limit is 4, not 2.** With the billing pool running the database was
  throttled in about every CFS period at 2 CPUs. The peak then just fitted (write p99 1.2 s in
  quiet minutes), and a burst of load on the host was enough for the rest: the sessions kept
  their pooled connections, the api's processes reached `BSS_MAX_IN_FLIGHT` and answered 503,
  and in the end the liveness probe, served in the same container, timed out and the kubelet
  restarted the database ([measurements](../lab-experiments.md#the-1x-peak-during-the-daily-run-806)). At 4
  it uses about 3. The load-test stack's database has no CPU limit inside its 4-CPU cpuset,
  so the lab was the stricter of the two. The LimitRange's largest container and the quota
  follow; the request stays 500m.
- **Rejected:** a higher `BSS_MAX_IN_FLIGHT` (out of scope, and it only moves the wait into
  the pool, #341); fewer billing workers during the day (a longer run for a
  limit the reference stack does not have); larger checkpoints (`max_wal_size`: the
  first suspicion, but in the stalls little WAL was written and few sessions waited for I/O).
- **The daily run itself is judged by the targets**, but for the takeover in the failovers.
  Before, no phase covered the run before the kill, and a `worker-failover` with 1 % of its
  requests failed there passed.
- **Not solved by this:** an overload beyond the peak can still starve the database until its
  liveness probe fails (#899; the probe now allows 5 minutes, K-07).

## K-17: controlled measurements

**Context.** The review compares runs (10k against 100k, before and after a change, Compose
against Kubernetes); a difference must have one cause.

**Decision.** Each run pins the Git revision (Argo CD at a commit SHA, auto-sync paused),
the image digests and a hash of the rendered manifests; starts from a database copied from
a frozen template of the restored dataset; uses the same business date through
`WORKER_FAKE_NOW` (the `loadtest` component, K-04); and records all of it in a run manifest.

**Rejected.** Measuring against a moving `HEAD`; restoring a dump per run.

**Reason.** A difference between runs must come from the variable under test only. Copying
a template database is fast and identical every time; restoring a dump is slow.

**Consequences.** Each result in the review cites its run manifest (portability rule 6);
a run without one is not used.

**Implementation (#786).** `make lab-bench-prepare` and `lab-bench-release`
(`scripts/lab_bench.py`, [lab.md](../lab.md#measurement-mode)), `make
loadtest-bench-prepare` and `loadtest-bench-compare` (`loadtest/bench.py`,
[loadtest.md](../loadtest.md#controlled-runs)). These details were decided here:

- **The business date is not in git and not in the manifests' hash.** The component adds
  `WORKER_FAKE_NOW` from the ConfigMap `bss-loadtest`, which the prepare writes in the
  cluster, as `make lab-secrets` writes the Secrets; the reference is not optional, so a
  pod of the component without the date fails instead of running on the system clock.
  The date is recorded as the manifest's `business_date`, and the configuration hash
  stays one per configuration, so runs of one setup on two dates compare on the date
  alone. Rejected: the date in the root's Helm values as an Argo CD Kustomize patch (each
  date a new configuration hash); a literal in git (a commit per date).
- **The component is switched on by the root's values.** A `loadtest` value adds it to
  the Application `bss` (`kustomize.components`); the database Application is untouched,
  since the component patches only Deployments. The pin patches the root's
  `targetRevision`, its `revision` and `loadtest` values with automated sync on, waits for
  every Application to settle at the commit, then pauses them all; the release does the
  reverse. `APP_ENV=test` goes to the api and the workers (the services
  `compose.loadtest.yaml` runs under it that the measurements exercise); mcp, which only
  calls the api, keeps its settings.
- **The run database keeps its name.** The restored dataset is renamed to the template
  `bench_<dataset>`, frozen (`IS_TEMPLATE`, no connections, the dump's name and SHA-256 in
  its comment), and each prepare drops `bss` and creates it from the template, so the
  workloads' configuration is the one of a normal install. A template is reused only when
  its comment names the same dump and SHA-256. Rejected: a run database under a new name
  per run (a configuration change per run, outside git); restoring the dump per run
  (K-17's rejection: at 100k the restore took 539 s, a copy 29 to 32 s).
- **`STRATEGY FILE_COPY`.** PostgreSQL 15 and later copy a template by writing every page
  to the WAL (`WAL_LOG`); for a database of gigabytes `FILE_COPY` (a checkpoint, then a
  file copy) is faster and leaves the WAL alone. One copy per prepare, never many at once
  (#404).
- **The start state is measured before anything runs on it**: the exact rows of every
  table (planner estimates would come from the template's copied statistics), `make
  reconcile`'s checks with their violations, and its billing digest of the latest daily
  run that billed an account (an empty run would digest nothing), hashed together. Two
  prepares from one template give one hash; the workers start afterwards, on the date.
- **The manifests' hash is rendered from the pinned commit**, through `git archive`, as
  the Applications render it (the `local` overlay with the component, the monitoring and
  autoscaling kustomizations, the deployed digests), not from the checkout, which may
  differ. On Compose, `scripts/task-compose` refuses to print the resolved configuration
  (it holds secrets), so the configuration hash is taken from `docker inspect` of the
  running services, secret values replaced by whether they are set.
- **A comparison names its one variable.** `make loadtest-bench-compare` refuses two
  manifests that differ in any field but `VARY=` and what it implies (a revision brings
  its images and manifests, a platform its configuration, a dataset its start state), and
  across platforms compares the images by the bss image's content, a SHA-256 of its
  layers and configuration: with Docker's containerd image store the lab's pushed image
  and the stack's never share an id (each build's index digest covers its attestations),
  though one build's layers are the same. Rejected: a warning that
  still exits 0 (a script comparing results would not notice).

**Implementation (#791): the API benchmarks.** `make loadtest-bench-api` (`loadtest/run.py`)
and `make lab-bench-api` (`scripts/lab_bench_api.py`) run the Compose and the lab side of
one benchmark as controlled runs; `make bench-summary` (`loadtest/summary.py`) summarizes
the repeated runs into `docs/review/data/` ([README](../review/data/README.md)). These
details were decided here:

- **The same four CPUs.** The load-test stack runs on cpuset `4-7`
  (`LOADTEST_SUT_CPUS`); the lab's k3d node containers had no cpuset, so the cluster used
  all twelve logical CPUs, k6's two among them (against K-16). For a run, `make
  lab-bench-api` pins every node container to `4-7` with `docker update` and puts each
  one's cpuset back afterwards (an empty one, every CPU, as the whole range); while the
  Compose side runs, the lab's nodes are moved off `4-9` the same way. Both platforms get
  the same four logical CPUs, the lab's control plane, Argo CD and monitoring included:
  that overhead is part of what Kubernetes costs, reported as the idle cost. Rejected:
  the lab on all CPUs (k6 and the cluster would compete, and a difference would be the
  CPU count's); a larger cpuset for the lab only.
- **Limits are each platform's own.** Within the four CPUs, the containers' and pods'
  limits are the ones each platform is configured with (the stack's `compose.loadtest.yaml`,
  the lab's `local` overlay), recorded in the run manifest's `configuration`, which
  `VARY=platform` lets differ. Rejected: copying the stack's per-container limits onto the
  pods (the lab would no longer be the overlay K-04 describes).
- **The usage feed off on both.** The prepares start the stack and the lab without the stub
  network's feed (the lab has none; `make loadtest` turns it on at the peak), so the API
  is measured alone, as K-17 requires one variable. The feed's capacity has its own
  benchmark (#789). k6's `usage-post` group (5/s) still posts usage through the API.
- **The api at its autoscaler's maximum.** As in the 1x experiments (#790), the lab's api is
  held at the HPA's maximum (5 pods) for the run, after the first wake-up's review is done
  and the billing pool idle; the autoscaler's own behaviour is the scaling benchmark's
  subject.
- **The scaling benchmark holds the api at N pods (#826).** `make lab-bench-api REPLICAS=N`
  sets the api's autoscaler's minimum and maximum both to N for the run (Argo CD is paused
  in measurement mode, so it does not revert the patch) and puts both back afterwards; the
  report's `scale.replicas` is N, so `make bench-summary BY=replicas` computes the
  efficiency from the same runner and report format as every other API benchmark. The
  samples also count the api pods `kubectl top` sees (`api_pods_min`, `api_pods_max`),
  which shows a held count held. `REPLICAS=hpa` leaves the autoscaler free and records
  `autoscaler: free` with its range and the pods it ran, not a `replicas` (an efficiency
  over a count the autoscaler chose would mix two variables, against K-17). Rejected:
  `kubectl scale` with the autoscaler removed (the HPA would have to be recreated
  afterwards, and an aborted run would leave the lab without one); a separate runner for
  the scaling benchmark.
- **The idle cost first.** Both runners sample the whole system under test for 120 s
  before k6 starts (`docker stats` of the lt-* containers summed; of the node containers
  on the lab) and report it beside the totals under load, with the CPU and memory per
  component (`kubectl top pods`, grouped into the bss components, the ingress and the
  platform's namespaces).
- **One computation for both, over the steady window.** Each run's report keeps k6's
  whole-run numbers from its summary (`groups_of`; the lab's report takes
  `loadtest/run.py`'s format). The summary computes a steady run's groups from k6's CSV
  over the steady window, from 60 s after the first paced request to the last, as the
  experiments judge their phases (`WARMUP_SECONDS`): the first Compose run answered 120
  requests with the in-flight bound's 503 in its first minute, the app cold after the
  prepare's idle minutes, which a 30-minute steady state should not carry. The sign-ins
  come before the window (on the lab, setup's shared-address sign-ins), so the window
  starts from the paced groups. A window's verdict is #281's targets per group and the
  reconciliation; the whole run's verdict, its errors and k6's dropped iterations are
  reported beside it. Rejected: k6's summary for the verdict (the cold start decides it);
  a warm-up stage in `main.js` (a change to the load the earlier results were measured
  with).
- **Outliers are rerun, and kept.** A run whose spread stands out against the others of
  its set is rerun (the issue's validation step); the summary uses the undisturbed runs,
  and the disturbed ones are committed beside it under their own name with the reason.
- **A run reconciles** when `make reconcile` after it keeps every check that passed at the
  start and a known finding (#797) does not grow (`bench.reconcile_holds`, the experiments'
  rule).
- **The summary.** The median with the minimum and maximum over the runs (`statistics.median`:
  the mean of the middle two for an even count); scaling efficiency is throughput with N
  over N times the throughput with the smallest N. The copies under `docs/review/data/`
  replace the names of the workstation's other containers with their count and CPU.

**Implementation (#824): the template settled on the business date.** `make
lab-bench-prepare SETTLED=1` copies from `bench_<dataset>_<date>` instead of the dataset's
template, and `make lab-experiments` always does ([lab.md](../lab.md#measurement-mode)). The
human delegated the approval of this task in the conversation; these details were decided
here:

- **Why the catch-up waited (#790's suite).** Under `WORKER_FAKE_NOW` the worker's clock
  stands still (`FixedClock`). The prepaid pass's time budget (`COMMAND_BUDGET`, 60 s,
  [prepaid.md](prepaid.md)) is measured on that clock, so it never runs out: the first
  wake-up of a copy on the day after the dump attempts the date's renewal of every prepaid
  account in one go (about 100,000 commands, one account per transaction, almost two hours
  at 100k), where on the system clock it would stop after a minute and leave the rest to
  the next wake-ups. Then, at 100k, the date's full review reaches the notification pass,
  which queued its events for minutes without a heartbeat: the liveness probe (the file
  touched by the heartbeat, older than 3 minutes three times) killed the lock holder
  there, found when the first settle at 100k looped (killed at 19:44 and 20:02 UTC on
  24 December, exit 137). Its restart takes the review again from the start (the date's
  review is finished only by a whole wake-up): lifecycle about 300 s, entitlements about
  360 s, then killed in the notifications again, about every 18 minutes, for ever. A
  catch-up requested meanwhile is taken only by a restart's wake-up, so #790's 600 s wait
  ended first, and the lock holder's log went with each killed container. The
  notification pass now beats after each event and each message sent, and its
  `accounts` detector after each account it reads under its lock (the second settle,
  with only the first, was killed the same way: the liveness file last touched at the
  end of the dunning step while the detector read accounts) ([notifications.md](notifications.md)), as every other per-account pass does; the
  lab's image is rebuilt with it (`make lab-build lab-gitops`). At 10k the second wake-up
  reviews the 1,459 accounts the first one changed (#292's marks) in 36 to 43 s and the
  third about a second.
- **A template per business date, settled once.** The prepare copies the dataset's
  template into `bss`, starts the workloads on the date (the pool with KEDA), waits until
  the worker that holds the billing lock logs a *quiet* wake-up (no date billed, no request,
  no renewal or prepaid command, not the date's full review, under 30 s in all) with the
  review queue empty, stops the workloads and freezes `bss` as `bench_<dataset>_<date>`.
  Its comment records the dataset template's identity, the date, the bss image's digest,
  the pinned revision and every wake-up of the settle (time, step durations, accounts
  reviewed); the lock holder's wake-up lines and warnings are kept beside the run manifest
  (`settle-worker.log`). It is kept while the dataset template, the date and the bss image
  are the same: the image is the code that did the date's work; a revision that changes only
  manifests does not change what the worker wrote. A copy's first wake-up then reviews no
  account and takes about a second (measured at 10k: 1.5 s), so every experiment starts at
  once and the nine run in one sitting. Rejected: `WORKER_FAKE_CLOCK=running` in the
  component (the budgets would run out, but the clock would move with the harness's own
  timing, so two copies would not do the same work, and the two hours of commands would
  still run under every experiment); running the billing experiments outside measurement
  mode from a restore on the system clock, as #780 did (no pinned revision, no shared
  start state, a 9-minute restore per experiment, against K-17); a longer wait for the
  catch-up (each copy would still spend two hours first).
- **A release gives the pool back to KEDA.** A prepare that fails or is stopped after it
  stopped the workloads leaves the ScaledObject paused; Argo CD reports it Suspended, and
  the release waited for Healthy until it was killed. `make lab-bench-release` now resumes
  KEDA before it waits, and a prepare that fails or is stopped while the workloads are
  stopped starts them again at their counts first: the stopped settle had left the api at
  0 replicas (Argo CD leaves `replicas` to the autoscaler, which does not scale from 0),
  and mcp, which checks its identity against the api at start, in a crash loop.
- **`.localhost` without the DNS server.** In the fifth suite run WSL's DNS server stopped
  answering `bss.lab.localhost` ("Temporary failure in name resolution"; glibc asks it, as
  `hosts: files dns` says), and worker-baseline failed on its first request. RFC 6761 makes
  every `.localhost` name this machine, so `scripts/lab.py` answers those names itself for
  every lab script (its `socket.getaddrinfo` sends them to `127.0.0.1`; TLS still checks
  the name). Rejected: a `hosts` entry (a change to the workstation outside the repository,
  needing root); URLs with `127.0.0.1` and a `Host` header (every call site, and the
  certificate's name).
- **The cost.** A settle per date and image, as long as the date's work (about two hours at
  100k), and a third copy of the dataset in the database volume (the template, the settled
  template and the run database: about 12.5 GB at 100k in the 20 GiB volume). `FRESH=1`
  settles again; `make lab-bench-release DROP_TEMPLATES=1` drops both templates.
- **The catch-up's date is the workers' date.** The billing experiments ask for the first
  unbilled date before the business date of measurement mode (the ConfigMap's
  `WORKER_FAKE_NOW`), not before the system's date: a catch-up past the workers' date
  would never start.
- **A timed-out wait on the worker keeps its log.** The waits for the worker's first
  wake-up, for the billing work to end and for a catch-up's run to start keep the lock
  holder's wake-up lines and warnings (every worker's when no pod holds the lock) in the
  report directory (`timeout-<pod>.log`) and name the file in the error: #790's timeout
  left nothing to say what the worker was doing.
- **The worker's clock behind the api's.** Measurement mode pins only the workers' clock;
  the api keeps the system clock, days after the business date. The sixth suite run's
  worker-baseline found two places where the two clocks meet (kept log
  `timeout-worker-7d48f6696d-l5sb4.log`): the worker marked a request picked at its own
  time, before the api's `requested_at`, so the check `worker_request_picked_after_requested`
  refused it and the catch-up could never start (#790's 600 s wait had this cause too);
  and k6's payments, stamped on the system clock, signal a short renewal on every wake-up
  while the worker's clock stands at its first decision, so it decided again at the same
  instant with another available amount and `prepaid_funding_shortfall`'s one decision per
  instant failed the whole wake-up ("funding decision mismatch"). Now a request is marked
  picked and done no earlier than its previous step (`GREATEST(now, requested_at)`,
  `GREATEST(now, picked_at)`: a no-op when the clocks agree), and a command decided at the
  worker's `now` or later is not a candidate until the clock moves on (on the system clock
  it always has). Under a fixed clock a top-up therefore does not complete a short renewal
  during the run, which no billing experiment measures. Rejected: the pinned clock in the
  api (every record the load writes would carry one instant); a running worker clock (see
  above: the settled start state needs a clock that stands still); dropping the
  constraint or the one-decision rule, which hold on the system clock.
- **A run's duration is the harness's (#880).** `billing_run`'s `started_at` and
  `finished_at` are written on the workers' clock, so under measurement mode they are equal
  and billing-autoscale reported a run of 0.0 s. `RunWatch` (`scripts/lab_experiment.py`)
  reads the run's status every 2 s and times it on the harness's clock: from the request to
  the end (billing-autoscale's "run took", as worker-baseline's), and from its first sight to
  its end (billing-scale's seconds, accounts per second and speed-up, and worker-memory's
  run, which do not count the wait for the worker's next wake-up). billing-autoscale follows
  it on a thread, so a run that ends during a later phase is still timed to its own end. A
  run taken over counts from its first attempt, where `started_at` is the last attempt's.
  Rejected: a timestamp on the database's clock (a new column, for the lab only).

**Implementation (#862): the campaign's runners.** The benchmark campaign at 10k and 100k
runs once per benchmark, not three times (the human's decision, 26 December 2026: about 30
hours of machine time instead of 40 and more). These details were decided here:

- **A single run is said to be one.** `make bench-summary` writes that no figure has a
  measured spread when every set is one run; a run is repeated only when it is invalid (a
  loaded host, a failed reconcile, a harness error) or plainly contradicts its neighbours, and
  a missed target is a result. Rejected: a spread borrowed from #791's three runs (another
  dataset and load).
- **100k starts from a dump settled on the business date, on both platforms.** From the
  19 December dump the first wake-up under a pinned clock renews every prepaid account (75
  minutes of commands, #824); the lab's API benchmark does not wait for it and Compose's
  does, so the two would measure different states. The lab settles once with the campaign's
  image, `make lab-dump` saves it, and `DUMP=` gives it to both. Rejected: settling on
  Compose as well (two settles are two states); a business date on the dump's own day (its
  history ends in the evening, after the pinned clock).
- **The worker scaling benchmarks are controlled runs of their own**
  (`make lab-bench-scale`): a prepare and a manifest per count, on the API benchmark's four
  CPUs, reports the summary reads. `make lab-experiment`'s versions keep restoring a dump on
  the system clock, for a lab without Argo CD. Rejected: an adapter over their reports (one
  start state for no count, and no manifest).
- **The full review runs on a clock that starts at DATE and runs.** The entitlement pass comes
  after the prepaid commands, whose 60 s budget never ends on a clock that stands still:
  each count would spend 75 minutes there. The start state and the date stay pinned.
- **The horizontal scaling benchmark offers more than one pod can answer** (`stress`, not
  `steady`): at a fixed 1x arrival rate the throughput is the offered load at any count, and
  the efficiency would say nothing. It counts answered requests, since an overloaded api's
  503 is instant.
- **The night and the soak keep the usage feed**, on a running clock as #789's ingestion runs:
  they measure the whole system, where the API benchmarks measure the API alone.
