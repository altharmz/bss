## The local Kubernetes lab (#774): pinned tools and the k3d cluster lifecycle, run by
## scripts/lab.py. Every target here is in the `lab` group, none in `ops`
## (scripts/test_make_help.py). Guide: docs/lab.md; decisions: docs/decisions/platform.md.

.PHONY: lab-tools lab-up lab-stop lab-start lab-down lab-status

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
