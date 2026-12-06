# Codex project instructions

Read and follow [CLAUDE.md](CLAUDE.md); it is the shared instruction file. Start new work
with `make start-task BSS_TASK_OWNER=codex`; your board label is `agent:codex`.

Codex specifics:

- `apply_patch` is the equivalent of Claude's Edit/Write. `.codex/hooks.json` runs the shared
  shell guard (`.claude/hooks/guard.py --codex`, which also blocks bare `git add`, `commit`
  and `push`: use `make commit` and `make push`) and `.codex/patch-guard.sh` (never edit
  `.env*` or `design-ref/`).
- Run `make` targets as a bare command (`make test`, `make lint`): no `>` redirect, pipe,
  `&&` or `;` in the same call. `~/.codex/rules` allows `make` only when the call is exactly
  that; otherwise Codex asks for approval. Read the output from the tool result.
- `.codex/rules/default.rules` is the tracked command allow list; install it to
  `~/.codex/rules/default.rules` (see the file). `make commit` is permanently authorized by
  `.codex/rules/commit.rules`.
- A commit also writes the primary repository's `.git`, so the executor's writable roots
  must include the primary checkout and the worker root (`/home/petrg/projects/bss` and
  `/home/petrg/projects/bss-agents`). A filesystem denial is not a reason to disable a guard
  or ask for edit consent again.
- `make show-task` prints the claimed issue; raw `gh` is for `gh issue comment` only.
