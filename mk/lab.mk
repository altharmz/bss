## The local Kubernetes lab (#774): pinned tools and the k3d cluster lifecycle, run by
## scripts/lab.py. Every target here is in the `lab` group, none in `ops`
## (scripts/test_make_help.py). Guide: docs/lab.md; decisions: docs/decisions/platform.md.

.PHONY: lab-tools lab-up lab-stop lab-start lab-down lab-status lab-build lab-secrets lab-apply lab-restore lab-smoke

lab-tools: ## [lab] Install the pinned, SHA-256-verified lab tools into ~/.local/bin (kubectl, k3d, kustomize, helm, kubeconform, kube-linter); no sudo
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" tools

lab-up: ## [lab] Create (or start) the k3d lab: 1 server, 3 agents, a local registry; waits for 4 Ready nodes; warns below 20 GB of Docker memory
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" up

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

lab-build: ## [lab] Build the bss image from this clone, push it to the lab registry and print its digest (recorded outside the repository)
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" build

lab-secrets: ## [lab] Create the lab's Secrets in the cluster only: random values of at least 32 characters; existing ones are kept
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" secrets

lab-apply: ## [lab] Install CloudNativePG and the local overlay with the lab-build digest (not written to git): database, migration Job, api, worker, mcp; prints the time to Ready
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" apply

lab-restore: ## [lab] Replace the lab database with ~/.local/share/bss/loadtest/<NAME>.dump, migrate it and start the workloads again (NAME=seed100k)
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" restore "$(NAME)"

lab-smoke: ## [lab] scripts/smoke.sh and the MCP smoke against the lab, through port-forwards (127.0.0.1:8481 api, 8482 mcp)
	@python3 -B -u "$(HARNESS_DIR)scripts/lab.py" smoke
