#!/usr/bin/env bash
# make promo-video's recording step (#624, frontend/e2e-promo/README.md): Playwright films
# the built UI while the film's agent makes real calls to the local MCP connector.
#
# The agent gets a temporary local write token, created here and revoked on every exit
# path: success, a failed recording, Ctrl-C. The token lives only in this process's
# environment (never on a command line, in a file or in the output); the recording
# container inherits it by name. The disposable sign-in users are cleared the same way.
#
# TASK_COMPOSE and TEST_LOCK replace ./scripts/task-compose and ./scripts/with-test-lock in
# the tests (scripts/test_promo.py).
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
compose=${TASK_COMPOSE:-./scripts/task-compose}
lock=${TEST_LOCK:-./scripts/with-test-lock}
e2e_users=("$compose" run --rm -v "$PWD/frontend/.e2e:/e2e" app python -m tests.e2e_users)

# A run killed outright (SIGKILL cannot be trapped) leaves its token live: revoke those first.
"$compose" run --rm -T --no-deps mcp python -m bss_mcp.tokens list 2>/dev/null \
  | awk '$2 ~ /^promo-[0-9]{8}-[0-9]{6}$/ && $NF == "-" { print $1 }' \
  | while read -r stale; do
    "$compose" run --rm -T --no-deps mcp python -m bss_mcp.tokens revoke "$stale" >/dev/null \
      && echo "promo: revoked the token $stale an interrupted run left"
  done

name="promo-$(date -u +%Y%m%d-%H%M%S)"
err=$(mktemp)
token=$("$compose" run --rm -T --no-deps mcp python -m bss_mcp.tokens create "$name" --scope write 2>"$err")
id=$(sed -n 's/^id \([0-9a-f]\{1,\}\) .*/\1/p' "$err")
if [ -z "$token" ] || [ -z "$id" ]; then
  echo "promo: the temporary MCP token was not created:" >&2
  grep -v '^The token' "$err" >&2
  rm -f "$err"
  exit 1
fi
rm -f "$err"
echo "promo: temporary MCP token $id ($name, write scope)"

finish() {
  local rc=$?
  trap - EXIT INT TERM
  if "$compose" run --rm -T --no-deps mcp python -m bss_mcp.tokens revoke "$id" >/dev/null; then
    echo "promo: revoked the temporary MCP token $id"
  else
    echo "promo: could not revoke the token $id: run make mcp-token-revoke ID=$id" >&2
    rc=1
  fi
  "${e2e_users[@]}" cleanup >/dev/null || rc=1
  "$compose" rm -sf web-preview >/dev/null 2>&1
  exit "$rc"
}
child=
stop() {
  [ -n "$child" ] && kill -TERM -- "-$child" 2>/dev/null  # its whole process group
  exit "$1"
}
trap finish EXIT
trap 'stop 130' INT
trap 'stop 143' TERM

mkdir -p frontend/.e2e
"${e2e_users[@]}" cleanup || exit 1
"${e2e_users[@]}" prepare || exit 1
export PROMO_MCP_TOKEN=$token PROMO_MCP_URL=http://mcp:8080/mcp PROMO_SLOW=${PROMO_SLOW:-8}
unset token
# In the background, in its own process group (set -m): a signal runs the traps at once and
# stops the whole recording, not only the lock wrapper. No TTY (-T, stdin /dev/null): a
# background group must never wait on the terminal.
set -m
"$lock" "$compose" run --rm -T -e PROMO_MCP_TOKEN -e PROMO_MCP_URL -e PROMO_SLOW e2e \
  npx playwright test -c playwright.promo.config.ts </dev/null &
child=$!
set +m
wait "$child"
