## The local Kubernetes lab (#774): pinned tools and the k3d cluster lifecycle, run by
## scripts/lab.py. Every target here is in the `lab` group, none in `ops`
## (scripts/test_make_help.py). Guide: docs/lab.md; decisions: docs/decisions/platform.md.

.PHONY: lab-tools lab-up lab-stop lab-start lab-down lab-status lab-build lab-secrets lab-apply lab-restore lab-dump lab-smoke lab-e2e lab-check lab-netcheck lab-monitoring lab-monitoring-generate lab-monitoring-check lab-autoscaling lab-tls lab-ca lab-gitops lab-experiment lab-experiments lab-bench-prepare lab-bench-release lab-bench-api lab-bench-scale lab-logs-on lab-logs-off lab-logs-check lab-traces-on lab-traces-off lab-traces-check

lab-tools: ## [lab] Install the pinned, SHA-256-verified lab tools into ~/.local/bin (kubectl, k3d, kustomize, helm, kubeconform, kube-linter); no sudo
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" tools

lab-up: ## [lab] Create (or start) the k3d lab: 1 server, 3 agents, a local registry; waits for 4 Ready nodes; warns below 20 GB of Docker memory; LOGS=1 turns the logs profile on (on a GitOps lab; else make lab-gitops LOGS=1 does), TRACES=1 the traces profile
	@LOGS="$(LOGS)" TRACES="$(TRACES)" SAMPLE="$(SAMPLE)" python3 -B -u "$(HARNESS_DIR)scripts/lab.py" up

lab-stop: ## [lab] Stop the lab's nodes and registry, freeing CPU and memory (kept for lab-start)
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" stop

lab-start: ## [lab] Resume a stopped lab and wait for its nodes
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" start

lab-down: ## [lab] Delete the lab cluster and its registry
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" down

lab-status: ## [lab] Show the lab's nodes, registry and KUBECONFIG
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" status

# bss on the lab (#775): the image, the secrets, the install, a dataset and the smoke tests,
# run by scripts/lab_workloads.py through scripts/lab.py.

lab-build: ## [lab] Build the bss image and the admin UI's web image from this clone, push them to the lab registry and print their digests (recorded outside the repository)
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" build

lab-secrets: ## [lab] Create the lab's Secrets in the cluster only: random values of at least 32 characters; existing ones are kept
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" secrets

lab-apply: ## [lab] Install CloudNativePG and the local overlay with the lab-build digests (not written to git): database, migration Job, api, worker, mcp, web and the ingress; prints the time to Ready
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" apply

lab-restore: ## [lab] Replace the lab database with ~/.local/share/bss/loadtest/<NAME>.dump, migrate it and start the workloads again (NAME=seed100k)
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" restore "$(NAME)"

lab-dump: ## [lab] Write the lab database as it is now to ~/.local/share/bss/loadtest/<NAME>.dump for lab-restore, with the workloads running; never overwrites (NAME=)
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" dump "$(NAME)"

lab-smoke: ## [lab] scripts/smoke.sh against the api (port-forward 127.0.0.1:8481), then over HTTPS through the ingress (https://bss.lab.localhost:8443, its certificate verified against the in-cluster CA) the web smoke and the MCP smoke
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" smoke

lab-e2e: ## [lab] The Playwright CSP smoke (every screen, signed in as a throwaway admin) through the ingress; needs make web-install
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" e2e

# The manifest and secret checks without a cluster (#777), run by scripts/lab_checks.py:
# the commit hook runs them when deploy/, a compose file, this file or a lab script changes.

lab-check: ## [lab] Check the manifests offline: kustomize build, kubeconform (strict, pinned schemas), kube-linter (deploy/kube-linter.yaml), no secret under deploy/, the sizing-only overlay, compose drift, the lab group; needs make lab-tools
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" check

# The security baseline on the running lab (#778), run by scripts/lab_netcheck.py: every
# allowed and denied network path tried with a real connection, the pods' ServiceAccount
# tokens and a privileged pod's admission.

lab-netcheck: ## [lab] Prove the NetworkPolicies on the lab: each allowed and denied path in a table, tried with a real connection from its own pod; no bss pod mounts a token; a privileged pod is rejected
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" netcheck

# Monitoring (#779), run by scripts/lab_monitoring.py: kube-prometheus-stack from the pinned
# chart, the monitors, the alert rules generated from ops/monitoring/alerts.yml and the
# dashboards (deploy/k8s/monitoring).

lab-monitoring: ## [lab] Install Prometheus (3-day retention) and Grafana (https://grafana.lab.localhost:8443, a generated admin password) from the pinned chart, then the bss monitors, alert rules and dashboards; after make lab-apply
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" monitoring

lab-monitoring-generate: ## [lab] Write deploy/k8s/monitoring's PrometheusRule from ops/monitoring/alerts.yml and its dashboards (the ops dashboard and the lab's own); make lab-check fails when they are out of date
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" monitoring-generate

lab-monitoring-check: ## [lab] On the lab: every Prometheus target up, the bss alert rules loaded, the firing alerts listed, the stack's memory within 1.25 GB (kubectl top)
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" monitoring-check

# Autoscaling (#784), run by scripts/lab_autoscaling.py: KEDA from the pinned chart and the
# ScaledObject of the billing-worker pool (deploy/k8s/autoscaling).

lab-autoscaling: ## [lab] Install KEDA from the pinned chart and the ScaledObject that scales billing-worker from 0 to its maximum on the accounts due (bss_billing_accounts_due, bss_review_accounts_due via Prometheus); after make lab-monitoring
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" autoscaling

# TLS (#787), run by scripts/lab_tls.py: cert-manager from the pinned chart, the in-cluster CA
# and a certificate per lab host (deploy/k8s/tls); the CA's certificate exported.

lab-tls: ## [lab] Install cert-manager from the pinned chart, the in-cluster CA and a certificate per lab host (bss, Grafana, Argo CD), served by Traefik on https://<host>.lab.localhost:8443; waits until they are Ready; after make lab-apply (GitOps installs the same)
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" tls

lab-ca: ## [lab] Export the in-cluster CA's certificate (never its key) to ~/.local/share/bss/lab/ca.crt, to trust in a browser if you choose, and check that https://bss.lab.localhost:8443 serves a certificate of it
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" ca

# GitOps (#785), run by scripts/lab_gitops.py: Argo CD from the pinned chart and the root
# Application of the app-of-apps deploy/argocd, read anonymously from the public repository.

lab-gitops: ## [lab] Install Argo CD (no Dex, no notifications, no repository credential) and the root Application reading deploy/argocd anonymously from github.com/altharmz/bss at REVISION (default master), with the lab-build digests as its image override (not in git); waits until every Application is Synced and Healthy (REVISION=<commit or branch>) (LOGS=1|0: the logs profile on or off; unset keeps it) (TRACES=1|0 [SAMPLE=<share>]: the traces profile)
	@REVISION="$(REVISION)" LOGS="$(LOGS)" TRACES="$(TRACES)" SAMPLE="$(SAMPLE)" python3 -B -u "$(HARNESS_DIR)scripts/lab.py" gitops

# Failure experiments and the autoscaling run (#780), run by scripts/lab_experiment.py: k6
# outside the cluster, three phases judged apart, make reconcile before and after, a report
# in loadtest/out/lab-<name>-<time>/.

lab-experiment: ## [lab] Run an experiment under k6 load on the lab, judged in phases with make reconcile before and after (NAME=pod-kill|drain|worker-baseline|worker-failover|worker-coordinator-failover|autoscale|rollout|rollback|node-stop|db-failover|db-outage [EXPECT=<reconcile report>] [PHASE_SECONDS=300]; rollout and rollback need a GitOps lab, #790), or NAME=billing-scale|review-scale [WORKERS="1 2 4"] [DUMP=<dump>]: one daily run (billing-scale) or full prepaid review (review-scale, #783) per worker count from a restore, timed, digests compared; or NAME=billing-autoscale [DUMP=<dump>] [EXPECT=<reconcile report>] (#784): KEDA's scale-out, scale-in, metric loss and a coordinator kill in one run from a restore; or NAME=worker-memory [VARIANTS=default,trim] [POOL=3] [STEADY_SECONDS=1800] [DUMP=<dump>] (#683): each worker pod's memory through the full review, the daily run and steady wake-ups, per allocator variant; report in loadtest/out/
	@EXPECT="$(EXPECT)" PHASE_SECONDS="$(PHASE_SECONDS)" WORKERS="$(WORKERS)" DUMP="$(DUMP)" VARIANTS="$(VARIANTS)" POOL="$(POOL)" STEADY_SECONDS="$(STEADY_SECONDS)" python3 -B -u "$(HARNESS_DIR)scripts/lab.py" experiment "$(NAME)"

# The suite (#790), run by scripts/lab_suite.py: the nine reliability and scaling
# experiments, each from make lab-bench-prepare's controlled start state.

lab-experiments: ## [lab] Run the nine experiments unattended, each from the controlled start state of make lab-bench-prepare SETTLED=1 (pod-kill, drain, node-stop, rollout, rollback, db-failover, db-outage, worker-failover, billing-autoscale; worker-baseline first as the digest reference unless EXPECT=), one report each and a suite report in loadtest/out/lab-experiments-*/; ends with make lab-bench-release (DATASET=10k|100k DATE=YYYY-MM-DD [DUMP=<dump>] [REVISION=<commit SHA>] [ONLY="<names>"] [EXPECT=<reconcile report>] [PHASE_SECONDS=300])
	@DATASET="$(DATASET)" DATE="$(DATE)" DUMP="$(DUMP)" REVISION="$(REVISION)" ONLY="$(ONLY)" EXPECT="$(EXPECT)" PHASE_SECONDS="$(PHASE_SECONDS)" python3 -B -u "$(HARNESS_DIR)scripts/lab.py" experiments

# Measurement mode (#786, K-17), run by scripts/lab_bench.py: a controlled run's start on a
# GitOps lab - the revision pinned, the loadtest component on, the run database copied from
# a frozen template, the business date set, a run manifest written.

lab-bench-prepare: ## [lab] Start a controlled run (K-17): Argo CD pinned to a commit with sync paused and the loadtest component (APP_ENV=test, the workers on DATE), the database copied from the frozen template of the dataset (timed), the start state measured, a run manifest in loadtest/out/bench-lab-*/; SETTLED=1 copies from the template settled on DATE instead (made once per date and bss image: the workers run on a copy until a wake-up finds nothing to do, #824) (DATASET=10k|100k DATE=YYYY-MM-DD [DUMP=<dump>] [REVISION=<commit SHA>] [FRESH=1] [SETTLED=1])
	@DATASET="$(DATASET)" DATE="$(DATE)" DUMP="$(DUMP)" REVISION="$(REVISION)" FRESH="$(FRESH)" SETTLED="$(SETTLED)" python3 -B -u "$(HARNESS_DIR)scripts/lab.py" bench-prepare

lab-bench-release: ## [lab] End measurement mode: Argo CD back at the revision it followed (master by default), the loadtest component off, automated sync on; the templates stay ([DROP_TEMPLATES=1] drops them)
	@DROP_TEMPLATES="$(DROP_TEMPLATES)" python3 -B -u "$(HARNESS_DIR)scripts/lab.py" bench-release

# The API benchmark (#791), run by scripts/lab_bench_api.py: RUNS controlled runs of a k6
# scenario, the nodes on the load-test stack's cpuset, reports beside the run manifests.

lab-bench-api: ## [lab] The API benchmark on the lab (#791): RUNS controlled runs (make lab-bench-prepare each), the node containers on the load-test stack's cpuset (LAB_SUT_CPUS, default 4-7), the api at its autoscaler's maximum (REPLICAS=N: held at N pods, recorded as scale.replicas for make bench-summary BY=replicas; REPLICAS=hpa: left to its autoscaler), the idle cost, k6's scenario through the ingress, CPU and memory per component, make reconcile after each; ends with make lab-bench-release (SCENARIO=steady|stress|smoke DATASET=10k|100k DATE=YYYY-MM-DD [RUNS=3] [REVISION=<commit SHA>] [DURATION=] [STEP=<minutes per stress step, 10m>] [REPLICAS=N|hpa]); with the traces profile on, where the traced requests' time went
	@SCENARIO="$(SCENARIO)" DATASET="$(DATASET)" DATE="$(DATE)" RUNS="$(RUNS)" REVISION="$(REVISION)" DURATION="$(DURATION)" STEP="$(STEP)" DUMP="$(DUMP)" REPLICAS="$(REPLICAS)" python3 -B -u "$(HARNESS_DIR)scripts/lab.py" bench-api

# The worker scaling benchmarks (#862), run by scripts/lab_bench_scale.py: the daily run and
# the full prepaid review per worker count, each count a controlled run.

lab-bench-scale: ## [lab] The worker scaling benchmarks as controlled runs (#862): per count of WORKERS a make lab-bench-prepare with the worker held, the node containers on LAB_SUT_CPUS, then one daily billing run (NAME=billing-scale) or the date's full prepaid review (NAME=review-scale), timed, make reconcile, the digest compared with the first count's; keda leaves the pool to KEDA; a report beside each run manifest for make bench-summary BY=workers; ends with make lab-bench-release (NAME=billing-scale|review-scale DATASET=10k|100k DATE=YYYY-MM-DD [WORKERS="1 2 4 keda"] [DUMP=<dump>] [REVISION=<commit SHA>])
	@DATASET="$(DATASET)" DATE="$(DATE)" WORKERS="$(WORKERS)" DUMP="$(DUMP)" REVISION="$(REVISION)" python3 -B -u "$(HARNESS_DIR)scripts/lab.py" bench-scale "$(NAME)"

# The optional logs profile (#788), run by scripts/lab_logs.py: Loki and Alloy as the Argo CD
# Application logs, with Grafana's Loki data source, only while it is on.

lab-logs-on: ## [lab] Turn the optional logs profile on (GitOps lab): Loki (3 days) and Alloy collecting every pod's logs, bss's JSON lines parsed (request id as structured metadata), and Grafana's Loki data source; waits until every Application is Synced and Healthy
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" logs-on

lab-logs-off: ## [lab] Turn the logs profile off: Argo CD deletes Loki, Alloy and Loki's volume, then the namespace logs goes; checks that nothing of it is left
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" logs-off

lab-logs-check: ## [lab] With the logs profile on: a request through the ingress, its X-Request-Id found in Loki through Grafana's data source, the lines printed; the profile's memory within 700 MB (kubectl top)
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" logs-check

# The optional traces profile (#937), run by scripts/lab_traces.py: Tempo as the Argo CD
# Application traces, Grafana's Tempo data source, and bss's tracing, only while it is on.

lab-traces-on: ## [lab] Turn the optional traces profile on (GitOps lab, an image with app/tracing.py): Tempo (24 hours), Grafana's Tempo data source, and bss sending the spans of its requests, MCP calls and billing there; waits until every Application is Synced and Healthy ([SAMPLE=<share of requests traced, 0 to 1>], default 0.1)
	@SAMPLE="$(SAMPLE)" python3 -B -u "$(HARNESS_DIR)scripts/lab.py" traces-on

lab-traces-off: ## [lab] Turn the traces profile off: bss stops sending, Argo CD deletes Tempo and its volume, then the namespace traces goes; checks that nothing of it is left
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" traces-off

lab-traces-check: ## [lab] With the traces profile on: MCP calls until one was sampled, its trace found in Tempo through Grafana's data source from the tool call down to a SQL statement; the profile's memory within 300 MB (kubectl top)
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" traces-check
