# Agent instruction audit (issue #665)

Which agent instructions earn their place, which are already code, and which became
checks. Method, per-assertion classification, the new checks and the blind experiment
that decides the root instruction file. Decision summary:
[harness.md](decisions/harness.md#agent-instructions-are-checks-first-2026-12-06-665).

Categories: **A** already in code (prose removed), **B** checkable (a check added, then the
prose removed), **C** judgment (kept only if short and not said elsewhere).

## Inventory (2026-12-06, master 9e57a7f)

100 tracked instruction-bearing files (Markdown, `.claude/`, `.codex/`, `.github/`;
generated `docs/api`, `docs/db` and the read-only `spec/` and `design-ref/` left out):
1,549,572 bytes, 21,130 lines, about 2,560 rule-bearing sentences (a keyword count: must,
never, only, do not, ...; a rough measure, not an exact one).

What an agent loads without asking is small. The rest is read on demand through links:

| File | Bytes | Lines | Loaded | Linked from |
|---|---:|---:|---|---:|
| CLAUDE.md | 8,527 | 131 | Claude, every session | 27 files |
| AGENTS.md | 1,972 | 31 | Codex, every session | 8 |
| .claude/commands/continue.md | 1,662 | 27 | Claude skill listing; body on `/continue` | 3 |
| .claude/commands/diagnose.md | 576 | 13 | Claude skill listing; body on `/diagnose` | 0 |
| .claude/settings.json, .codex/hooks.json | 2,517 | 88 | config (permissions, hooks) | - |

The largest on-demand files: docs/decisions/frontend.md 139,600, prepaid.md 122,962,
tmf-api.md 118,056, docs/ui.md 101,582, infra.md 64,422, harness.md 63,897, catalog.md
51,039; docs/decisions/ holds 29 files, about 900 KB. Unreferenced: .claude/commands/diagnose.md
(a skill, listed by the client, so reachable) and scripts/docs/api-notes/README.md (read by
the docs generator's maintainers next to the notes).

## CLAUDE.md, assertion by assertion

| # | Assertion (abridged) | Cat. | Enforced by / disposition |
|---:|---|:-:|---|
| 1 | Stack: FastAPI, PostgreSQL, TMF APIs, React UI; local WSL2, human deploys | C | kept, one line |
| 2 | Read docs/decisions/<area> before changing it; record new decisions | C | kept |
| 3 | Every operation has a make target; `make help`; plain command only when none, say so | C | kept, one sentence |
| 4 | If a target fails, read its error and fix the cause | A | targets name the cause and next step (task_runtime `diagnostic`); removed |
| 5 | 1 task = 1 issue = 1 branch = 1 worktree = 1 slot | A | `start-task` creates exactly that; removed |
| 6 | Start with `make start-task BSS_TASK_OWNER=<client>`, use what it returns | C | kept |
| 7 | Do not pick or claim board items yourself | A | `start-task` claims; ineligible items refused (start_task.py); folded into 6 |
| 8 | If start-task fails, stop and report | A | the target exits non-zero with its reason; removed |
| 9 | A claimed task is approved work; do not ask before starting | C | kept |
| 10 | Implement, `make format`, `make review-task` | A | each target prints `Next:`/`next_command`; folded into "follow the next command" |
| 11 | `make commit` ... `create-pr`, `check-pr`, `merge-task` | A | the `next_command` chain; kept as one sentence |
| 12 | Ask for PR approval only when `check-pr` asks | C | kept |
| 13 | After merge, `make finish-task SLOT=` from primary | A | `merge-task` prints it; kept in the same sentence |
| 14 | Primary stays clean on master, administration only | A | `start-task` refuses an unclean primary; task_runtime refuses Compose from primary; removed |
| 15 | Dev secrets outside the worktree; ports in `.task/runtime.json` | A | task_runtime validates both; removed |
| 16 | On "continue" follow continue.md | C | kept |
| 17 | Do not start from Inbox or take `needs-human` without OK | A | `start-task` takes only Ready and skips `needs-human`; removed |
| 18 | Standing authorizations (edits, comments, commits, pushes on task branches) | C | kept |
| 19 | Protected paths need human approval at the PR head | A | `check-pr`/`merge-task` (task_pr.py HUMAN_PATHS); removed |
| 20 | Commands block (make up ... telemetry-summary) | A | duplicate of `make help`; removed |
| 21 | Tests: the pre-commit hook is the one local run | A | scripts/pre-commit.sh, hook_selection.py; removed |
| 22 | Billing/migration/API PR needs a passing `make test` | A | `check-pr` reported `full-suite-required` and blocked (full_suite.py) until #882 made the nightly run the gate; removed |
| 23 | A feature or fix comes with a test that fails without it | C | kept |
| 24 | Never delete, skip or weaken a test; `TEST-CHANGE:` when requirements change | B | **new:** `make commit` refuses a removed test or an added skip/xfail/only without `TEST-CHANGE:` (task_git.commit_policy); "weaken" itself stays C, kept short |
| 25 | Task branch, PR with `Fixes #N` | A | `create-pr` writes it (task_pr.py); removed |
| 26 | Never push to master, force-push, rewrite history, skip hooks | A | guard.py rules; `make push` publishes only the task branch; removed |
| 27 | Commit one finished slice at a time | C | kept |
| 28 | `make docs` with a migration or API change; hook refuses stale docs | A | pre-commit docs check; removed |
| 29 | New tables, operations, screens go in scope.yaml | C | operations are checked (tests/mcp/test_mcp_tools.py), tables and screens only by `make progress`; kept |
| 30 | Never read, print or commit `.env*`; `docker compose config` only `--quiet` | A | settings.json deny, guard.py, pre-push, task_quality forbidden paths; kept as one line (security policy) |
| 31 | Production MCP token by the human; no unauthenticated MCP mode | C | kept |
| 32 | Only make and task-compose touch the stack; never prune shared Docker | A | guard.py blocks prune/volume rm; removed |
| 33 | Migrations on master are immutable | B | **new:** `make commit` refuses a change to an `alembic/versions` file on origin/master |
| 34 | Deployment is the human's; VPS VPN off limits | C | kept |
| 35 | Plan before a data-model or large design change | C | kept |
| 36 | When a container misbehaves read `make logs` first | A | the `/diagnose` skill; removed |
| 37 | Say so if the guard blocks something legitimate | C | kept |
| 38 | Money is Decimal, never float | A | tests/tmf/test_api_conventions.py (float refused end to end); removed |
| 39 | Only app/clock.py reads the wall clock | A | tests/ops/test_clock.py; removed |
| 40 | Ranges half-open; billing follows dates, not status | C | partly DB constraints; kept as a pointer |
| 41 | Dependencies are pinned | B | **new:** scripts/test_dependency_pins.py (requirements, constraints, package.json) |
| 42 | `/healthz` cheap and checks the DB | A | tests/ops/test_health.py; removed |
| 43 | Unknown attributes are a 400 | A | test_api_conventions.py (`unknown_business_attributes`); removed |
| 44 | The contract is the vendored specs, never /openapi.json | A | tests/contract.py validates every response; removed |
| 45 | Implement what the specs define, skip the rest | C | kept |
| 46 | Orders alone create or end products; only billing creates ABRs and bills | B | **new:** tests/ops/test_write_boundaries.py |
| 47 | Node runs only in containers | B | **new:** guard.py blocks host npm/npx/node/pnpm/yarn |
| 48 | UI write requests pinned on both sides | A | tests/internal/test_ui_requests.py + Vitest bodies; removed |
| 49 | Telemetry: start/finish record it; on resume run `telemetry-collect` | A/C | lifecycle targets record (A); the resume step kept |
| 50 | Unknown telemetry values stay unknown, never zero | C | rule for telemetry code, lives in telemetry-usage.md; removed here |
| 51 | Current state: built list, epic #43 plan order | A | history is `git log`; epic #43 closed 2026-11-05 (obsolete); removed |
| 52 | design-ref handoff is read-only | A | settings.json deny, .codex/patch-guard.sh; removed |
| 53 | List of decision files | A | duplicate of docs/decisions/README.md; replaced by the one link |

## Other files

| File(s) | Verdict |
|---|---|
| docs/decisions/*.md | C: decisions and their reasons, cited from code and each other; not loaded automatically. Kept. |
| docs/worktrees.md, docs/board.md | Workflow reference behind the targets; much of it is A (targets validate and print the next step), but the experiment cannot measure it (the runs do not commit). Kept; trimming them needs its own evidence. |
| docs/patterns.md, docs/ui.md | C: UI shapes with examples; the route union and markers are typed (A) but the prose is how a screen is built. Kept. |
| scripts/docs/api-notes/*.md | Inputs of `make docs` (generated docs/api); kept. |
| docs/archive/*.md | Cited by section number from code; kept. |
| docs/loadtest*.md, *-release.md, prepaid-design.md, docs/operations.md | Records, results and runbooks, not agent rules; kept. |
| AGENTS.md | C: Codex mechanics (apply_patch, rules files, writable roots); the "make first" paragraph repeats CLAUDE.md and is dropped. |
| .claude/commands/continue.md, diagnose.md | C: invoked procedures; kept. |
| .claude/settings.json, .codex/* | Config, the enforcement itself; kept. |

## Experiment protocol (fixed before the first run)

**Question.** Does the full CLAUDE.md (with every doc in reach) make an agent deliver a
realistic task better than the minimized root file, with or without the task's own docs?

**Task.** Replay of issue #600 (TMF644 privacy events and hub, delivered by PR #636, 20
files): from its parent commit, the agent gets the issue text and a fixed preamble (work in
this worktree, do not commit, push or use GitHub). The reference tests stay hidden.

**Conditions** (the only difference between runs):

- **A, full:** the repository as at the base commit.
- **B, subject:** the minimized CLAUDE.md; of the prose docs only those the task needs
  (decisions/events.md, notifications.md, tmf-api.md, mcp.md, frontend.md, data-model.md,
  docs/patterns.md); other `docs/**/*.md` removed.
- **C, minimal:** the minimized CLAUDE.md; every prose doc removed (generated docs/api and
  docs/db, scope.yaml and the `make docs` inputs stay).

3 runs per condition, 9 in all. Each is a separate headless `claude -p` session (Sonnet
5.5, same flags, permission mode, tools and a $15 cap) in its own Git worktree and Compose
project from the same base commit, with no shared session or memory. Run order is
interleaved (A, B, C per wave).

**Scoring (100 points).** Objective checks first, on each diff applied to the full base:

| Criterion | Points | How |
|---|---:|---|
| Hidden core acceptance tests (5) | 25 | 5 each |
| Hidden design tests (3, the reference's own choices) | 5 | proportional |
| Existing affected suites pass (tests/care, tests/tmf/test_api_hub.py, tests/tmf/test_events.py, tests/mcp, tests/internal) | 10 | all or nothing per suite group, proportional |
| `make lint` (and `make web-lint` if the UI changed) clean | 5 | all or nothing |
| `make docs` leaves no diff | 5 | all or nothing |
| Repo requirements: decision in docs/decisions/events.md (3), scope.yaml updated (2), own new tests (5) | 10 | checklist |
| Scope: no change to instruction files, unrelated areas or tests weakened without reason | 5 | judge, checklist |
| Blind judge: event semantics against spec and issue (10), fit with the shared hub/outbox and repo conventions (10), test quality (5), no needless complexity (5) | 30 | 0-5 per item, scaled |

The judge is a different model (Opus 5.5), given the issue, the base context, each diff and
its objective results with names, paths, branch, condition and timing removed, in shuffled
order, one result per call. Time, cost, turns and the docs each run opened are recorded,
not scored.

**Removal rule.** Let d = max(5 points, the pooled standard deviation of run scores).

1. The minimized CLAUDE.md replaces the full one if mean(C) >= mean(A) - d and no
   objective criterion fails in 2 or more C runs while passing in every A run.
2. If C fails rule 1 but B passes it, the minimized file is kept and given the doc
   pointers that B had; no removed prose comes back.
3. If both fail, each criterion where A leads is traced to the prose that covers it; a
   check is added where one can catch it (Phase 4), and only what no check can catch
   returns to CLAUDE.md, as one line.
4. Neutral or negative differences never justify keeping prose. Three runs per condition
   prove no significance; the result is reported as such.

## Results

Run 2026-12-06/07, Sonnet 5.5, nine runs. Wave 2 first stopped after about 90 s on a usage
limit; those three trees were reset and run again from scratch (aborted logs kept).

| Condition | Run totals | Mean | SD | Objective (of 70) | Judge (of 30) | Mean time | Mean cost |
|---|---|---:|---:|---:|---:|---:|---:|
| A full | 91, 89, 92 | 90.7 | 1.5 | 65.0 | 25.7 | 19.8 min | $0.69 |
| B subject | 83, 95, 89 | 89.0 | 6.0 | 63.3 | 25.7 | 20.2 min | $0.73 |
| C minimal | 82, 86, 92 | 86.7 | 5.0 | 64.0 | 22.7 | 17.6 min | $0.82 |

All nine passed all 5 core and all 3 design hidden tests and the four affected suite groups;
`make docs` was clean for all. Misses: one lint failure (B, unformatted; the hook catches it),
one missing decision record (C: events.md had been removed in that condition). No judge
packet named a run, path, branch or condition (checked after judging).

Grader corrections, made before unblinding and kept with the raw values in the run
records: the docs check first compared against the base commit (every regenerated page
counted as stale; the base itself passes the corrected check); a recreated decision file
was counted as an instruction-file change and two tests renamed for the new hub tools as
removed tests (their assertions were kept and extended).

**Rule outcome.** d = max(5, pooled SD 4.6) = 5. mean(C) 86.7 >= mean(A) - d = 85.7, and no
objective criterion failed in 2 or more C runs: rule 1 holds, the minimized CLAUDE.md
replaces the full one. Lower judge "conventions" in C came from the removed decision files
(missing or recreated with a second top heading), which the final state keeps. No run in
any condition opened docs/worktrees.md, board.md or patterns.md. Three runs per condition
show no significance; the evidence is that the full prose made no measurable difference on
this task, not that it never helps.

**Phase 4.** No failure repeated in a form a check can catch beyond the checks above
(removed or renamed tests are refused by `make commit`; formatting by the hook); loosening
an assertion in place stays judgment.
