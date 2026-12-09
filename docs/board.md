# Task board

How work is tracked on the GitHub Project board. Read this before any board operation
(creating, moving, claiming, closing an item). The session-start protocol ("continue") is
in [.claude/commands/continue.md](../.claude/commands/continue.md).

GitHub Project **BSS** (private, owner `altharmz`, repo `altharmz/bss`). It tracks
**issues**: bugs, human-only tasks, ideas and small tasks. All planned work lives in
issues; the board (`make board`) is the backlog, and `docs/` holds no backlog or slice
tracker (design and decisions only). Agent-facing docs point at the board, not at an epic
or a list of issue numbers (`make docs-links ISSUES=1` flags a closed issue named as
planned work).

**IDs** (looked up 2026-10-28; `gh project field-list 1 --owner altharmz` if they change):

| What | Value |
|------|-------|
| Project number / owner | `1` / `altharmz` |
| Project id | `PVT_kwHOEpM-b84BpHA0` |
| Status field id | `PVTSSF_lAHOEpM-b84BpHA0zhnkE7M` |
| Status option ids | Inbox `f75ad846` · Ready `abe5d139` · Doing `47fc9ee4` · Waiting `98f1210e` · Done `98236657` |
| Priority field id (2026-11-24) | `PVTSSF_lAHOEpM-b84BpHA0zhrP5BI` |
| Priority option ids | P0 `0c8ba284` · P1 `08fef3c3` · P2 `fd42a13c` · P3 `1df9b3bf` |

Labels: `ops` `vps` `harness` `docs` `gui` `bug` `idea` `blocked` `vpn-adjacent`
(anything near the VPN rules), `needs-human`, and per-client owner labels such as
`agent:claude`, `agent:codex` and `agent:kimi`.

**Priority** is the project's single-select Priority field, not a label: `P0` urgent, `P1`
high, `P2` normal, `P3` low, one value per item; an empty field counts as P3. There are no
`P0`-`P3` labels ([tracking.md](decisions/tracking.md#board-priority)).

### Statuses

- **Inbox**: new, not triaged; scope, priority or value still unclear. Never start work
  from Inbox without the human's OK.
- **Ready**: triaged, with a clear goal, acceptance criteria as a task-list checklist,
  labels and no open blockers. Take the next item by the Priority field: P0 first, then
  P1, P2, P3; an empty field counts as P3. Among several with the same priority, take the
  one highest on the board.
- **Doing**: actively worked on. An agent may own multiple Doing items when separate
  worker slots are available. It has an `agent:<client>` owner label (or `needs-human`)
  and, for code work, a branch `issue-<n>-<slug>`.
- **Waiting**: blocked by something outside the agent's control (another
  issue, a VPS step, the human's decision). Every move to Waiting gets a comment
  `Waiting on: <what> — unblocks when: <condition>`.
- **Done**: finished and verified against the acceptance criteria. Normally set by the
  board workflows when a PR with `Fixes #N` is merged or the issue is closed. Close an
  issue yourself only when it is verified against its acceptance criteria and the board
  did not already do it (see Merging and closing).

### Adding a task ("add a task / bug / idea")

- Search first (`gh issue list --search`); if one exists, comment on it instead.
- Create the issue with `make add-task TITLE="..." BODY_FILE=/abs/path LABELS="a,b"
  [PRIORITY=P1|P2|P3]` (a clear title, short context, a task-list checklist and labels;
  `PRIORITY=` sets the Priority field). It lands in Inbox by default.
- If the human gave enough detail and said it should be done soon, put it straight into
  Ready (`STATUS=Ready`) and say where you placed it.

### Planning ("plan / prepare X")

- Refine the issue: goal, scope, acceptance criteria checklist, dependencies, labels;
  split into sub-issues if it is more than one session of work.
- An open dependency: move it to Waiting with the "Waiting on" comment
  (`make move-task ISSUE=<n> STATUS=Waiting WAITING_ON="..." UNBLOCKS_WHEN="..."` posts
  it). Otherwise move it to Ready (`make move-task ISSUE=<n> STATUS=Ready`) and ask where
  it sits in priority. Do not start implementing unless told to.

### Changing priority with human approval

Changing an existing issue's Priority field or its manual board order requires explicit
human approval in the conversation for the issue and intended change. A request to
implement work does not itself approve changing priority or manual board order.
An explicit human request to work on a specific issue authorizes selecting that issue
with `make start-task BSS_TASK_OWNER=<client> ISSUE=<n> HUMAN_APPROVAL=<n>`; the matching
approval marker must refer to that request in the current conversation. It bypasses
selection order only and leaves priority, board order and every eligibility check
unchanged (see [worktrees.md](worktrees.md#normal-agent-workflow)). Leave other agents'
owned work untouched.

An approved priority change is `make set-priority ISSUE=<n> PRIORITY=<P0..P3>
HUMAN_APPROVAL=<n>`: it sets the issue's Priority field and confirms it on the board. An approved
board order change is `make reorder-task ISSUE=<n> [AFTER=<m>] HUMAN_APPROVAL=<n>`: the
item moves first on the board, or directly after issue `<m>`, and the new order is
confirmed. The `HUMAN_APPROVAL` marker records the agent's assertion that the human
approved this change; the script cannot verify the conversation, so the approval
requirement rests on the agent, as the human-review rules do. Use `make start-task` to
claim/start work.

`make new-priority-task TITLE=... BODY=... [LABELS=...]` creates an explicitly approved
issue with Priority P0 first in Ready and stops. It does not claim ownership, check slot availability,
create a worktree or credentials, or start runtime. Start it later through the independent
`make start-task BSS_TASK_OWNER=<client>` selection/claim workflow. A creation failure
after GitHub created the issue identifies its number; inspect it before retrying to
avoid duplicates.

### needs-human items

Never move a `needs-human` item to Doing for yourself. You may prepare it (exact commands,
checklist, expected results) as a comment, then leave it in Ready for the human. When the
human confirms it is done, close it (see Merging and closing).

Board automation (auto-add, item closed, pull request merged) is best-effort; the Make
helpers add an item or set Done themselves when it is late. See
[harness.md](decisions/harness.md#github-board-automation).

### Merging and closing

All work goes on a branch and a PR; the steps are in
[worktrees.md](worktrees.md#normal-agent-workflow). An agent merges its own PR and closes an
issue (`gh issue close`) once it is verified against the acceptance criteria and the board
did not already close it. Never work on an item owned by another agent. CI red: fix it on the
same branch; if you cannot, move the item to Waiting with a `Waiting on:` comment and leave
the PR open.

**Never self-merge without explicit approval** (these wait for the human's review and explicit approval in the
conversation; an earlier approval of the work or the allow list does not count):

- an item, or a PR, labelled `needs-human`;
- a PR that touches a file that grants permissions, runs code or defines policy: `CLAUDE.md`,
  `AGENTS.md`, `.claude/settings.json`, `.claude/hooks/`, `.codex/`, `scripts/pre-commit.sh` or
  `.github/workflows/`. Other `docs/` and `.claude/` files (this file, `.claude/commands/`) are
  not gated.

Approval must name the concrete PR at its exact current head in the current conversation;
new commits require renewed approval. How to pass it:
[worktrees.md](worktrees.md#task-pull-requests-and-readiness).

**Never**, for any PR: `gh pr merge --admin`, merging with failing or pending checks, a
direct push to `master`, a force-push. No hook checks labels, paths, `--admin` or API
merges, so these rules rest on you; `make merge-task` is the only supported way to merge,
and the guard blocks force pushes.

**Red master.** If `master` goes red (the nightly full run; pushes to `master` start no
run), the first step of the next "continue" is: revert the offending PR (on a branch, as a
PR), note it on the `Nightly CI failed:` issue the run opened (open one if it is missing),
then carry on in the normal order. The revert PR follows the same flow.

**Repo setting.** The repository allows squash merges only and deletes merged branches
(`gh repo edit --enable-squash-merge --enable-merge-commit=false
--enable-rebase-merge=false --delete-branch-on-merge`); this is the human's setting, not an agent's.

### Mechanics

For explicitly requested board triage or administration (not normal startup:
`make start-task` claims work), the board snapshot is `make board` (open items by status
with their Priority field
in board order; `JSON=1` adds item ids and positions). Fetch only relevant issue bodies,
with explicit JSON fields (the human-readable view can query deprecated Projects classic
fields and fail): `gh issue view <n> --json number,title,body,labels,comments`. Manual
`gh project` commands are for recovery only, with the IDs above.

Board workflows do: item added → Inbox, PR linked →
Doing, PR merged / item closed → Done, item reopened → Inbox.
