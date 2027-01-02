# Task workflow: worktrees, slots and Make targets

The shared local workflow for every coding client (Claude, Codex, Kimi). Use **1 active
task = 1 issue = 1 branch = 1 linked Git worktree = 1 worker slot**. A task can have many
sessions and be handed between clients; a slot identifies no client, model or session. The
primary checkout stays clean on `master` and is for administration only (start, finish,
board work). Never switch branches in a task worktree or touch sibling worktrees. The
reasons behind the rules below are in [decisions/harness.md](decisions/harness.md).

## Normal agent workflow

Every regular operation has a Make target; use it instead of the equivalent raw Git, GitHub
or Docker commands (`make help` lists the common ones, `make help GROUP=all` every target).
Targets validate task identity, run the hooks and record telemetry; raw commands skip that.
Plain commands are fine where no target exists (source reading, `git diff`, `git log`,
`rg`). Run each target as a standalone command; a lifecycle target refuses a variable it
does not know and lists the ones it accepts.

| Step | Command | Where |
|---|---|---|
| Start and claim a task | `make start-task BSS_TASK_OWNER=<client>` | primary |
| Start a specific Ready issue, with explicit human approval | `make start-task BSS_TASK_OWNER=<client> ISSUE=<n> HUMAN_APPROVAL=<n>` | primary |
| Board work (show, add, move, priority, order, P0 issue) | `make board`, `make add-task`, `make move-task`, `make set-priority`, `make reorder-task`, `make reorder-tasks`, `make new-priority-task`: [board.md](board.md) | any |
| Resume / hand off a session | `make telemetry-collect` | task |
| Finish usage after `finish-task` by hand (its `telemetry_next_command`) | `make telemetry-watch TASK=<task-id>` | primary |
| Install UI dependencies (first time) | `make web-install` | task |
| Refresh the primary checkout's UI dependencies for `make deploy` (the human) | `make deploy-web-install` | primary |
| Format backend, harness scripts and UI | `make format` | task |
| Review task state / show the claimed issue | `make review-task` / `make show-task` | task |
| Commit selected files | `make commit MESSAGE="..." FILES="path/a path/b"` (or a JSON array; `MESSAGE_FILE=` / `FILES_FILE=`) | task |
| Update from master | `make sync-task` | task |
| Publish the branch | `make push` | task |
| Create or reuse the PR | `make create-pr` | task |
| Check PR and CI readiness | `make check-pr` (`WAIT=600` waits while pending) | task |
| Merge when policy permits | `make merge-task` | task |
| Finish and release the slot | `make finish-task SLOT=<slot>` | primary |
| Optional broader validation | `make check` | task |
| Lint / format harness Python | `make scripts-lint` / `make scripts-fmt` | task |

1. **Start.** From clean primary `master`, `make start-task BSS_TASK_OWNER=<client>`. It
   selects the next eligible Ready issue and a free slot, claims `agent:<client>`, moves the
   issue to Doing, creates the branch and worktree and records the session. Use exactly the
   returned issue, branch, slot and worktree; do not inspect the board or claim items first.
   If it fails or finds nothing, stop and report. If it succeeds, the claimed issue is
   approved work: report the issue, slot and worktree and carry on with steps 2-6 without
   asking the human whether to start. Stop only at a human gate (below), a `needs-human`
   decision or a data-model/large design change that needs a plan first.

   **A specific issue:** only when the human names it in the current conversation, add
   `ISSUE=<n> HUMAN_APPROVAL=<n>`. Never supply the marker on your own initiative. Only that
   issue is considered and every eligibility check still applies
   ([why](decisions/harness.md#human-approved-task-selection)).
2. **Work** in the returned worktree. `make format` skips the UI formatter when the branch has
   no changes under `frontend/` or `spec/`; run `make web-install` once before it formats UI
   files (and again after `make sync-task` pulls in UI changes). `make sync-task` merges
   `master` into the branch; it is needed only when `push`, `create-pr` or `check-pr` asks
   for it (both sides change a path).
3. **Commit** with `make commit`. It stages only the listed files and runs the pre-commit
   hook, the one local verification run ([Hooks and checks](#hooks-and-checks)). The full
   suite runs nightly, not per PR
   ([why](decisions/harness.md#the-full-suite-runs-nightly-not-per-pull-request-2026-12-25-882)).
   For a change you judge risky, `make test` on the finished work, before `make commit`, is
   optional: the pass is recorded for the content on disk and the hook runs no suite again.
   Run `make format` again after any edit, including a fix after a hook failure. If the
   change touches a shared test builder or factory (`tests/builders/**`,
   `tests/factories.py`), run every test file that imports it with `make test-files
   TESTS=...`: migration tests call builders on schemas older than head.
4. **PR.** `make create-pr` publishes the branch and opens (or reuses) the PR with
   `Fixes #N`. `make check-pr WAIT=600` reports readiness and waits for pending checks.
5. **Merge.** `make merge-task` when ready. A human-gated PR stays blocked until the human
   approves that PR at its exact head in the conversation; then pass
   `HUMAN_APPROVAL=<PR-number>:<40-char-head-SHA>`. Ask the human only when `next_command`
   asks for approval: while anything else is due (a sync, CI, a commit), it
   names that first.
6. **Finish.** After the merge, run `make finish-task SLOT=<slot>` from clean primary
   `master`. No human gate.

Every lifecycle target ends with its next step: a `Next: <command>` line, or `next_command`
in the JSON result (commit -> `make create-pr`, create-pr -> `make check-pr WAIT=600`,
check-pr ready -> `make merge-task`, merge-task -> `make finish-task SLOT=<slot>`,
finish-task -> `make start-task`). When a human gate is the only blocker left, `check-pr`
prints `Human approval needed for PR <n> at <sha>; after approval: make merge-task
HUMAN_APPROVAL=<n>:<sha>`.

**Long targets outlive a tool call.** `make commit` (the hook runs 2 to 12 minutes),
`make sync-task`, `make test`, `make web-shots` and `make check` take longer than one call.
Run them in the background or a persistent session and read the exit status from the task
itself, never through a pipe (a pipe hid a failed commit once). If a call was killed, run
`make review-task` before trying again, and never start a second copy while one runs. Heavy
test targets queue behind any other task's test run on the workstation
(`scripts/with-test-lock` prints `test lock: ... waiting`).

**Subagents** work in the returned task worktree only, with the same targets. The main agent
runs `make review-task` and reads the diff itself before `make commit`.

Issue comments (`gh issue comment`) are always allowed: add a short note when something
meaningful happens (a decision, a blocker, waiting on the human), not for every command.

Lifecycle targets print one result line (or JSON) by default; `VERBOSE=1` adds the context
lines. A generic failure names its cause (exception class, the command's first two
arguments, exit status, the sanitized first `gh` error line), never other stderr text.

**When a target fails:** read the error and fix the underlying state; prefer another
documented target; only if no target can represent the correction, take the smallest
non-destructive plain command and report it in your summary. Never bypass human approval or
the hooks, rewrite published history, force-push, hard-reset, force-remove a modified
worktree, prune Docker globally, or modify credentials you did not create.

**At a human gate** report the task, branch, PR, readiness, the policy requiring the human
and the exact next command, then stop. **On completion** report what changed, decisions,
tests and docs, validation results, the PR and its status, and whether the slot was
released. Deployment is outside this workflow.

Keep the tree unchanged while checks run; batch fixes. Long text can be passed as a file:
`BODY_FILE=`, `MESSAGE_FILE=`, `FILES_FILE=`, `PR_BODY_FILE=` (absolute paths, outside the
worktree: `make finish-task` refuses unknown files, even under `.task/`).

## Slots, startup and the local runtime

Slots live in `<checkout-parent>/<checkout-name>-agents/<slot>/` (`BSS_WORKER_ROOT` selects
another absolute root); the default pool is `worker1`..`worker3`, and an empty directory
with a valid name adds one. A slot holds `repo/` (the disposable worktree), `active.json`
(the reservation), `slot.lock` and `finish-*.json` checkpoints. Unknown entries or any
uncertain state make a slot unavailable and are preserved; a slot whose task is provably
merged, closed and clean is finished by the same logic as `finish-task` and reused. Never
delete a reservation to evade an occupied slot: `make release-slot SLOT=<slot>` (primary)
removes only `active.json`, after the worktree was removed by hand.

`make start-task` needs Git, the GitHub CLI with project write access and Python 3. The
client comes from `BSS_TASK_OWNER` (strongly preferred), else from `CODEX_THREAD_ID` or
`CLAUDECODE`; its `agent:<client>` label must exist. Only a clean primary `master` level with
`origin/master` is accepted. Selection follows [board.md](board.md); `blocked`,
`needs-human`, any `agent:` label, open blockers, existing task branches, worktrees and open
PRs exclude an issue. The branch is `issue-<n>-<kebab-title>` (at most 80 characters) from
`origin/master`; ports come from 21000-21998 in blocks of three (app, MCP, web). Failed
startup rolls back only what it created, without force.

`.task/runtime.json` (ignored) holds the task id and ports. Development secrets live outside
the worktree in `~/.config/bss/tasks/<task_id>/.env` (random `POSTGRES_PASSWORD` and
`BSS_SERVICE_SECRET`, mode 0600, never copied from the primary); task worktrees must not
contain `.env*` files. Local Compose goes through `./scripts/task-compose` (the Make targets
use it): project `bss-<task_id>`, images `bss-<task_id>-app:dev` / `-web:dev`, ports on
loopback; `--url app|mcp|web` prints a URL. `make down` keeps volumes; `make clean` deletes
this project's volumes. Usage telemetry is a separate persistent database
([telemetry-usage.md](telemetry-usage.md)); lifecycle targets record to it and only warn when
it is down.

## Local workspace

A plain clone without access to the project's board gets a workspace with
`make local-workspace NAME=<name>` (from the clean `master` of the clone; Git and Python 3,
no `gh`, no account, no fetch). It is a task worktree without an issue: the branch
`local-<name>` from the clone's `HEAD`, in the slot `local-<name>` (`<slot>/repo`), with
`.task/runtime.json` marked `"local": true`, ports by the same rules and fresh development
secrets in `~/.config/bss/tasks/local-<name>/.env` (0600, outside every worktree). The
Compose, load-test, reconcile, lab experiment and benchmark targets run in it as in a task
worktree; Compose project `bss-local-<name>`. Usage telemetry is not recorded. The board
lifecycle (`commit`, `push`, `sync-task`, `create-pr`, `check-pr`, `merge-task`) refuses
there, and `start-task`, `finish-task` and `release-slot` refuse a `local-` slot; a board
task never takes or recovers one. `NAME` is 1-26 lowercase letters, digits and single
hyphens.

`make local-workspace-remove NAME=<name>` (from the clone) stops the workspace's stacks and
removes its worktree, volumes, images, secrets and reservation. It is never forced: a
modified worktree or reports in `loadtest/out/` stop it, and a branch with commits not on
`master` is kept (it says so).

## Hooks and checks

`make hooks` (once, from either checkout) installs dispatchers that run the invoking
worktree's `scripts/pre-commit.sh` and `scripts/pre-push.sh`. What runs when, and why:
[harness.md](decisions/harness.md#development-cycle-and-gates).

- **pre-commit** refuses a commit unless the tree is exactly what is committed, then runs
  the import check (`make import-check`), lint and the tests the change needs; what it runs
  follows the change, and each skip is one line in its output
  ([rules](decisions/harness.md#tests-proportional-to-the-change-2026-11-15-369)).
- **Tests while developing: only the suites of the change.** The hook is the one full local
  run, so do not run the whole `make runtime-check` or `make test` by hand before a commit
  (except `make test` on a change you judge risky, above). Run the suites
  that cover the change: `make runtime-check RUNTIME_SUITES="scripts/test_task.py"` for
  harness scripts (include a suite whose fixtures copy the script), `make test-files
  TESTS=tests/a.py,tests/b.py` for backend tests.
- **pre-push** refuses bcrypt hashes, `.env*` paths, secret material under `deploy/`,
  branch deletions and non-fast-forwards.
- `make review-task` prints JSON about task identity, slot, runtime, changed files and
  suspicious paths; it reads no secrets and changes nothing. `make check` (optional) runs
  migration preflight, lint, the full backend suite, generated docs checks and the UI and
  browser checks, and reports every failed stage together. `make web-test` adds the
  `America/New_York` timezone when `frontend/src/` changed.

## Commit and publish a task

`make commit MESSAGE=... FILES=...` takes exact repository-relative file names (deletions
included; never a directory or glob), space-separated or as a JSON array; `FILES_FILE=` holds
one per line or a JSON array. It stages only those files, refuses unrelated or partially
staged ones (naming the `git add -- <files>` that fixes it) and runs `git commit` with hooks;
if the hook fails, what it staged is unstaged again. `DRY_RUN=1` validates only. Inherited
`GIT_*` variables are refused except `GIT_PAGER`, `GIT_EDITOR` and `GIT_SEQUENCE_EDITOR`.
The hook's full output is in `.git/pre-commit-logs/`.

`make push` publishes `HEAD` to the same-named branch on `origin` (no force, tags or other
refs). A task behind `origin/master` is published when the two sides share no path;
otherwise it asks for `make sync-task`, which merges `origin/master` without rewriting
history (conflicts keep the merge state: resolve them and `make commit`).

## Task pull requests and readiness

`make create-pr` pushes and creates the PR against `master` in `altharmz/bss`, or reuses a
matching open one; the title defaults to the latest commit subject (`PR_TITLE=` and
`PR_BODY_FILE=/absolute/path` override) and `Fixes #N` is always added.

`make check-pr` prints JSON readiness: PR, CI state, mergeability, human gate status,
commits behind base, `full_suite`, reason codes and `next_command`. Exit status: 0 ready, 1
failed or invalid, 2 pending, 3 policy blocked. `WAIT=<seconds>` (capped at 1800) polls
while GitHub is still working (CI, mergeability) and stops when the status is ready, failed
or blocked or only a local step is left; it never changes state. `full_suite` (`passed`,
`stale`, `missing` or `not-required`) is information only. `master-red` means a
`Nightly CI failed:` issue is open (`nightly_issue`): only its own task, or a PR that names
it as `#<n>` in its body because it fixes it, merges until it is closed.

Human gates: a `needs-human` label, or a changed path (or the old name of a renamed one)
among CLAUDE.md, AGENTS.md, `.claude/settings.json`, `.claude/hooks/`, `.codex/`,
`scripts/pre-commit.sh` and `.github/workflows/`. A GitHub approval does not satisfy them;
only `HUMAN_APPROVAL=<PR-number>:<full-head-SHA>` given after the human approved that head in
the conversation does. Never infer approval from earlier sessions or heads.

## Merge and finish

`make merge-task` re-runs the readiness gates and runs GitHub's squash merge pinned to the
expected head; no admin or auto-merge.

`make finish-task SLOT=<slot>` runs from clean primary `master`. It fast-forwards `master`
(and reruns once from the updated scripts when `scripts/` or the `Makefile` changed, so a
fix merged by the task applies to its own finish), verifies the merged PR, the closed issue
with Done board state, a clean worktree and Compose ownership, stops the task's containers
(load-test ones too), moves the benchmark and experiment runs of `loadtest/out/` to
`~/.local/share/bss/loadtest/reports-<issue>/`, removes the worktree without force and the task's unchanged `.env`,
and then the task's volumes, images and local branch
([what exactly](decisions/harness.md#task-leftovers-are-disposable)). It lists `removed` and
`kept` with reasons, closes the telemetry windows and starts the final-tail collector. A
`finish-<task>.json` checkpoint in the slot makes a partial failure retryable by rerunning
the same command. If primary predates this target, bootstrap with
`make -f /absolute/task/worktree/Makefile finish-task SLOT=<slot>`.
