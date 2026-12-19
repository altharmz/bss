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
- The registry is on 127.0.0.1:5050 and Traefik on 127.0.0.1:8480.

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
- Every route is served for `localhost` too, and `MCP_PUBLIC_URL` is
  `http://localhost:8480`: the MCP SDK refuses a plain-HTTP OAuth issuer on any other
  name, and the lab has no TLS yet. With TLS (#787) the connector moves to the lab host
  and the second name goes. Rejected: keeping the connector on a port-forward (the
  ingress would not be its entry point) and patching the SDK's check.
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
- The `loadtest` component comes with the first measurement issue that needs it.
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
nothing is written to git.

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
superuser slots. A test fails when replicas or pools exceed it.

## K-07: liveness, readiness and startup probes

**Context.** `/healthz` checks the database. Used as a liveness probe, a database outage
would make Kubernetes restart every pod, which cannot help and adds load on recovery.

**Decision.** Liveness on `/livez` (the process answers, no database), readiness on
`/healthz` (the database is reachable), plus startup probes.

**Rejected.** `/healthz` for both.

**Reason.** A database outage must make pods unready, not restart them.

**Consequences.** The application gains a `/livez` endpoint; Docker Compose healthchecks
keep using `/healthz`.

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
finding, not something to retry.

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

## K-14: GitOps with anonymous, read-only Argo CD

**Context.** The lab should be rebuilt from git alone, and autoscaled workloads must not be
reset by the GitOps controller.

**Decision.** Argo CD reads the public repository anonymously over HTTPS, read-only, as an
app-of-apps with sync waves and no write-back. Workloads scaled by the HPA or KEDA carry no
`replicas` in git, and their Applications ignore `/spec/replicas`.

**Rejected.** Deploy keys or GitHub credentials; Flux.

**Reason.** No credential exists to leak; the lab is rebuilt from git alone; autoscalers
and GitOps do not fight.

**Consequences.** Sync waves order the operators, the database, the migration Job (K-08)
and the workloads. A change reaches the lab only through a merged commit (or a pinned
revision for measurements, K-17).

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

## K-16: k6 outside the cluster

**Context.** Load measurements compare runs, so the load generator must not change what it
measures.

**Decision.** k6 runs outside the cluster, on its own cpuset.

**Rejected.** k6 pods inside the cluster.

**Reason.** The load generator must not compete with the system under test.

**Consequences.** The run manifest (K-17) records the cpusets of the generator and the
cluster.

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
