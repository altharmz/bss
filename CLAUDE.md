# bss

FastAPI + PostgreSQL BSS on the TMF Open APIs, with a React admin UI; developed locally in
WSL2. Design decisions and their reasons are in [docs/decisions/](docs/decisions/README.md):
read the file for an area before changing it, and record new decisions there.

## Workflow

Every operation has a `make` target (`make help`); use it, and say so when you had to use a
plain command instead. Start work with `make start-task BSS_TASK_OWNER=<client>` from the
primary checkout and work in the worktree it returns; a claimed task is approved work, so
carry on without asking. Each lifecycle target prints the next one (`Next:` /
`next_command`): follow it through `make commit`, `create-pr`, `check-pr` and `merge-task`,
then `make finish-task SLOT=<slot>` from the primary checkout. Ask the human only when
`check-pr` asks for approval. On "continue" or a session without a request, follow
[continue.md](.claude/commands/continue.md). On resume or hand-off run
`make telemetry-collect`. Board rules: [docs/board.md](docs/board.md).

Repository edits, issue comments, commits and pushes on task branches need no approval.
Deployment is the human's: never run, track or suggest it; the VPS and its VPN are off limits.

## Judgment the checks cannot make

- Propose a plan before a data-model change or a large design change.
- A feature or fix comes with a test that fails without it; never weaken a test to pass.
- Commit one finished slice at a time (code, tests, migration, generated docs together).
- Add new tables, operations and screens to `docs/progress/scope.yaml`.
- Implement what the vendored TMF specs in `spec/` define and skip the rest
  ([tmf-api.md](docs/decisions/tmf-api.md)); billing follows dates, not status
  ([data-model.md](docs/decisions/data-model.md)).
- Never read, print or commit `.env`, `.env.prod` or `.env.smoke` (use `.env.example`).
- A production MCP token is created by the human; never add an unauthenticated MCP mode.
- If the guard (`.claude/hooks/guard.py`) blocks something legitimate, say so.
