# Task board

How work is tracked on the GitHub Project board. Read this before any board operation
(creating, moving, claiming, closing an item). The session-start protocol ("continue") is
in [.claude/commands/continue.md](../.claude/commands/continue.md); the task steps are in
[worktrees.md](worktrees.md#normal-agent-workflow).

GitHub Project **BSS** (private, owner `altharmz`, repo `altharmz/bss`) tracks **issues**:
bugs, human-only tasks, ideas and small tasks. All planned work lives in issues; the board
(`make board`) is the backlog, and `docs/` holds no backlog (design and decisions only).
Agent-facing docs point at the board, not at an epic or a list of issue numbers
(`make docs-links ISSUES=1` flags a closed issue named as planned work).

**IDs**, for manual recovery only (looked up 2026-10-28; `gh project field-list 1 --owner
altharmz` if they change):

| What | Value |
|------|-------|
| Project number / owner | `1` / `altharmz` |
| Project id | `PVT_kwHOEpM-b84BpHA0` |
| Status field id | `PVTSSF_lAHOEpM-b84BpHA0zhnkE7M` |
| Status option ids | Inbox `f75ad846` · Ready `abe5d139` · Blocked `98f1210e` · Doing `47fc9ee4` · Done `98236657` |
| Priority field id (2026-11-24) | `PVTSSF_lAHOEpM-b84BpHA0zhrP5BI` |
| Priority option ids | P0 `0c8ba284` · P1 `08fef3c3` · P2 `fd42a13c` · P3 `1df9b3bf` |

Labels: `ops` `vps` `harness` `docs` `gui` `bug` `idea` `blocked` `vpn-adjacent`
(anything near the VPN rules), `needs-human`, and per-client owner labels such as
`agent:claude`, `agent:codex` and `agent:kimi`.

**Priority** is the project's single-select Priority field, not a label: `P0` urgent, `P1`
high, `P2` normal, `P3` low; an empty field counts as P3
([tracking.md](decisions/tracking.md#board-priority)).

### Statuses

- **Inbox**: new, not triaged. Never start work from Inbox without the human's OK.
- **Ready**: triaged, with a clear goal, acceptance criteria as a task-list checklist,
  labels and no open blockers. `make start-task` takes the next one by Priority (P0 first),
  then by board position.
- **Doing**: actively worked on, with an `agent:<client>` owner label (or `needs-human`)
  and, for code work, a branch `issue-<n>-<slug>`. An agent may own several, one per slot.
- **Blocked** (named Waiting until December 2026; `STATUS=Waiting` still works): blocked by
  something outside the agent's control (another issue, a VPS step, the human's decision),
  with a comment `Waiting on: <what> — unblocks when: <condition>`. The scripts check a
  status by its option id, so renaming an option on the board does not break them
  ([tracking.md](decisions/tracking.md#blocked-status)).
- **Done**: finished and verified. Set by the board workflows when a PR with `Fixes #N` is
  merged or the issue is closed (item added → Inbox, PR linked → Doing, merged or closed →
  Done, reopened → Inbox). The workflows are best-effort; the Make helpers add an item or
  set Done themselves when it is late
  ([harness.md](decisions/harness.md#github-board-automation)).

### Adding and planning

- **Add** ("add a task / bug / idea"): search first (`gh issue list --search`) and comment
  on an existing issue instead. Otherwise `make add-task TITLE="..." BODY_FILE=/abs/path
  LABELS="a,b" [PRIORITY=P1|P2|P3]` with a clear title, short context, a task-list
  checklist and labels. It lands in Inbox; `STATUS=Ready` when the human gave enough detail
  and wants it soon (say where you placed it).
- **Plan** ("plan / prepare X"): refine goal, scope, acceptance criteria, dependencies and
  labels; split into sub-issues if it is more than one session of work. With an open
  dependency `make move-task ISSUE=<n> STATUS=Blocked WAITING_ON="..." UNBLOCKS_WHEN="..."`
  (it posts the comment), otherwise `make move-task ISSUE=<n> STATUS=Ready` and ask where it
  sits in priority. Do not start implementing unless told to.

### Priority and order need the human

Changing an issue's Priority field or its board order needs the human's explicit approval
in the conversation for that issue and change; a request to implement work does not approve
it. Then: `make set-priority ISSUE=<n> PRIORITY=<P0..P3> HUMAN_APPROVAL=<n>` or
`make reorder-task ISSUE=<n> [AFTER=<m>] HUMAN_APPROVAL=<n>` (first on the board, or right
after `<m>`); both confirm the result on the board. To place several issues use
`make reorder-tasks ISSUES=<n1,n2,...> [AFTER=<m>] HUMAN_APPROVAL=<n1,n2,...>`: it puts them
consecutively in the listed order (the first one first on the board or right after `<m>`),
needs the approval to list the same issues, reads the board once before and at most twice
after (not three times per issue), and names the issues it found out of place. The marker records the agent's
assertion that the human approved; the script cannot verify the conversation. The same
holds for `make start-task ... ISSUE=<n> HUMAN_APPROVAL=<n>`, which only bypasses the
selection order.

`make new-priority-task TITLE=... BODY=... [LABELS=...]` creates an approved P0 issue first
in Ready and stops (no claim, slot or worktree; start it with `make start-task`). If it
fails after GitHub created the issue, it names the number: inspect it before retrying.

Never move a `needs-human` item to Doing yourself. You may prepare it (exact commands,
checklist, expected results) as a comment and leave it in Ready; when the human confirms it
is done, close it. Leave other agents' owned work untouched.

### Merging and closing

All work goes on a branch and a PR. An agent merges its own PR with `make merge-task` and
closes an issue (`gh issue close`) only when it is verified against the acceptance criteria
and the board did not already close it. CI red: fix it on the same branch; if you cannot,
move the item to Blocked and leave the PR open.

**Never self-merge without explicit approval** of the concrete PR at its exact current head
in the current conversation (an earlier approval or the allow list does not count; new
commits need renewed approval):

- an item or PR labelled `needs-human`;
- a PR that touches a file that grants permissions, runs code or defines policy: `CLAUDE.md`,
  `AGENTS.md`, `.claude/settings.json`, `.claude/hooks/`, `.codex/`, `scripts/pre-commit.sh`
  or `.github/workflows/`. Other `docs/` and `.claude/` files are not gated.

How to pass the approval: [worktrees.md](worktrees.md#task-pull-requests-and-readiness).
**Never**, for any PR: `gh pr merge --admin`, merging with failing or pending checks, a
direct push to `master`, a force-push. No hook checks labels, paths or API merges, so these
rules rest on you; the guard blocks force pushes.

**Red master.** If `master` goes red (the nightly full run; pushes to `master` start no
run), the first step of the next "continue" is: revert the offending PR (on a branch, as a
PR), note it on the `Nightly CI failed:` issue the run opened (open one if it is missing,
label `bug`), then carry on in the normal order. The issue names the first failing commit
when the search in the failed run found one. `merge-task` refuses every PR but the one that
names the issue until it is closed, so close it when the fix is merged;
`make nightly-status` shows where `master` stands.

**Repo setting** (the human's): squash merges only, merged branches deleted.

### Mechanics

For explicitly requested board triage (not normal startup), `make board` shows the open
items by status with their Priority in board order (`JSON=1` adds item ids and positions).
Fetch issue bodies with explicit JSON fields (the human-readable view can query deprecated
Projects classic fields and fail): `gh issue view <n> --json number,title,body,labels,comments`.
Manual `gh project` commands are for recovery only, with the IDs above.
