# Operations

How to develop, test, deploy and watch bss. This is a summary with links; the binding
rules are in [CLAUDE.md](../CLAUDE.md) and [decisions/](decisions/README.md) (sections
named in brackets below), which win where the two differ.

## Local development (WSL2)

Everything runs in containers: `docker compose` merges `compose.yaml` with
`compose.override.yaml` (local PostgreSQL `db`, the app with hot reload on
`127.0.0.1:8081` (`APP_PORT`), read-only source mounts; Node services for the UI). **Use the make
targets; do not invent commands** (`make help`).

| Target | What |
|---|---|
| `make up` / `make down` / `make logs` / `make ps` | start, migrate (an app on an older schema answers 503) and wait for healthy, stop, last 5 min of app logs, status |
| `make migrate` | `alembic upgrade head` against the local stack |
| `make seed` | demo data (US names, USD amounts, numbered mobile, categories and catalogs) **through the public TMF API** with a FixedClock that walks 120 days forward, billing each day; refuses `APP_ENV=prod` and any database but the local one; a second run is a no-op (`tests/seed.py`, `tests/ops/test_seed.py`) |
| `make worker-once` | one wake-up of the billing worker, then exit (there is no long-running local worker) |
| `make stripe-reconcile [DAYS=7]` | Stripe's charges against the card payments, both ways, read-only ([below](#payment-adapter)) |
| `make -s voucher-issue COUNT= AMOUNT= CURRENCY=` / `make voucher-list [UNREDEEMED=1]` | issue prepaid vouchers (codes once, as CSV on stdout) / count them by amount and currency, never codes ([Prepaid vouchers](#prepaid-issuing-vouchers)) |
| `make psql` | interactive psql in the local db (the db port is not published) |
| `make test` | `pytest -n auto` in the app container |
| `make lint` / `make fmt` | ruff check + format check + mypy against mypy-baseline.txt / auto-format (the writable `tools` service) |
| `make mypy-baseline` | drop the errors fixed since from mypy-baseline.txt (it never adds one; [infra.md](decisions/infra.md#conventions)) |
| `make smoke` | `scripts/smoke.sh` against the published app port: `/healthz`, `/`, `/billing-status` |
| `make progress` | write `.progress/PROGRESS.md` and `.progress/status.json` locally (not committed) from [progress/scope.yaml](progress/scope.yaml) and the code |
| `make docs` / `make docs-check` | regenerate [api/](api/README.md) and [db/](db/README.md) / fail if the committed ones differ |
| `make clean` | stop the stack **and drop the local database volume** |
| `make web-install` | the only step that downloads npm packages (`npm ci`, exactly the lockfile) |
| `make deploy-web-install` | the same `npm ci`, **primary checkout only** (`web-install` is refused there): run it when `make deploy` fails its UI build with "run make deploy-web-install" after `package-lock.json` changed |
| `make web-dev` / `web-build` / `web-lint` / `web-test` / `web-types` / `web-fmt` / `web-e2e` | the UI, always in the `web` / `web-offline` containers; offline targets fail with "run make web-install" if node_modules does not match the lockfile |
| `make hooks` | install the shared pre-commit and pre-push hook dispatchers |
| `make spec-verify-upstream` | re-fetch the spec blob SHAs from GitHub and compare with `spec/README.md` (network) |
| `make bill-fonts` | rebuild the reduced bill fonts in `app/billing/fonts` from the DejaVu 2.37 release (network; fontTools in a throwaway venv; [bills.md](decisions/bills.md#smaller-bill-pdfs-719-2026-12-14)) |

The local PostgreSQL runs with `fsync`, `full_page_writes` and `synchronous_commit` off
for test speed - not crash-safe; recover with `make clean && make up` ([decisions/infra.md](decisions/infra.md#conventions),
"Conventions"). Node never runs on the host ([decisions/frontend.md](decisions/frontend.md#frontend-conventions)).

## Tests

| Suite | Command | What it covers |
|---|---|---|
| Backend | `make test` (`pytest -n auto`) | every test gets its own database cloned from a template migrated to head and dropped afterwards (`tests/conftest.py`); every API response is validated against `spec/` (`tests/apiclient.py`); hypothesis properties with 50 examples (`dev`) or 200 in `make check` (`ci`, `HYPOTHESIS_PROFILE`) |
| Migrations | part of `make test`; the data tests of deployed migrations (`migration_history`) in `make test-all`, the nightly run and the hook when `alembic/` changes | upgrade on an empty database, downgrade to base and up again, as a NOSUPERUSER database owner like production; data-carrying upgrades of single migrations such as 0002 and 0004, and 0005's comments (`tests/schema/test_migrations.py`, `tests/schema/test_nonsuperuser_migration.py`) |
| Worker processes | part of `make test` | real `python -m app.worker` processes on a pinned clock, SIGTERM and SIGKILL (`tests/worker/test_worker_signals.py`) |
| UI unit/component | `make web-test` | vitest, twice (UTC and `America/New_York`) |
| UI tests, late answers | `make web-test-late` | the same tests with every stubbed answer 40 ms late: finds assertions made too early; by hand (`WEB_FILES`, `WEB_WORKERS`, `WEB_DELAY_MS`) |
| UI lint | `make web-lint` | tsc, eslint, prettier |
| UI end-to-end | `make web-e2e` | Playwright on the built UI against the seeded local stack, read-only |
| Generated docs | `make docs-check` | docs/api and docs/db match the code |

**Test order.** `make test`, `make test-smoke` and `make test-files` run the backend tests in
a shuffled order (pytest-randomly, #730): modules, and the tests within each module, in a new
order on every run. The last lines of a run name its seed:
`test order: shuffled with --randomly-seed=<n> (make test SEED=<n> repeats it)`. A failure
that does not happen alone is order-dependent: repeat the run with `SEED=<n>` (any of the
three targets; plain pytest takes `--randomly-seed=<n>`), then narrow it to the failing test's
module and the modules before it in the same worker. `-p no:randomly` runs in collected order,
as `make test-changed`, `make test-recorded` and `make test-marked` do (testmon).

## Hooks

- **Pre-commit** (`scripts/pre-commit.sh`, installed by `make hooks`): refuses the commit
  unless the working tree is exactly what is committed, then runs lint and
  the tests the change affects (the whole backend suite for pins, images or migrations), plus UI and generated-docs checks when their sources change, and the lab's
  manifest checks (`make lab-check`) when `deploy/`, a compose file, the lab's targets or
  the `ops/monitoring` files the lab's monitoring is generated from change.
  It is the one local test run of a development cycle; the full `make test` is nightly in CI
  (`make nightly-status`) and by hand for a risky change. Never skipped.
- **Pre-push** (`scripts/pre-push.sh`): scans only the commits being pushed and refuses a
  bcrypt hash, an added `.env*` path (other than `.env.example`), secret material under
  `deploy/` (a private key, a `Secret` with data), a branch deletion or a non-fast-forward. Details: [decisions/harness.md](decisions/harness.md#development-cycle-and-gates).

## Deploy

`make deploy` runs `scripts/deploy.sh`, the **only** script allowed to change anything on
the VPS; `make verify` is the same. The commit was already tested by the pre-commit
hook, so deploying does not test again; it exits non-zero and prints remote logs when
anything fails. `make check` (`lint`, `test` with hypothesis `ci`, `docs-check`,
`web-lint`, `web-test`, `web-e2e`) runs on demand - for a change that needs stronger
testing.

**Shared secrets are at least 32 characters.** Outside `APP_ENV` `dev` and `test` (the VPS
runs `staging`) the app and mcp refuse to start when `BSS_SERVICE_SECRET`,
`BSS_SMOKE_SECRET`, `BSS_SELFCARE_SECRET` or `BSS_METRICS_TOKEN` is set and shorter; the
error names the variable, never its value. Empty still means off. Generate each one with
`openssl rand -hex 32` (#703).

**Self-care requests bound to one customer (#732).** `BSS_SELFCARE_BINDING` in the
workstation's `.env.prod` is `warn` (default: log and count) or `enforce` (refuse). Switch to
`enforce` when the deployed self-care app sends `X-Bss-Customer-Id` and
`bss_selfcare_unbound_total` no longer grows; `reason="header"` means the app does not send it
yet. Set it back to `warn` if customers are refused
([users.md](decisions/users.md#requests-bound-to-one-customer-732)).

VPS releases disable account PIN verification for protected prepaid actions by default.
To require verification, set `BSS_ACCOUNT_PIN_REQUIRED=true` in the workstation's
`.env.prod`. Production Compose passes the setting to the app on each release.

What `deploy.sh` does, in order:

1. **Refuses a dirty tree** (`git status --porcelain`): the image tag is the commit hash.
2. **Refuses without the smoke secret** (`BSS_SMOKE_SECRET`) in the local `.env.smoke`,
   and without the service and smoke secrets in `.env.prod`. Builds the UI locally with the
   commit as its `bss-build` marker. `DRY_RUN=1` stops here and lists exactly what would
   be shipped.
3. Opens **one SSH master connection** for the whole deploy (timeouts, keepalives,
   `BatchMode`; one retry only when opening it fails).
4. Checks that vps-infra's `shared` network exists ("deploy vps-infra first").
5. **Builds the runtime image locally** - never on the VPS - and ships it with `docker
   save | gzip | ssh docker load`, skipped when the server already has an image with the
   same fingerprint (layers + config).
6. On the first deploy after releases were introduced (no `~/bss/CURRENT` yet) it records
   the running release as one (**bootstrap**: tag from the running app container, compose
   files and `web/` from `~/bss`, commit from `DEPLOYED`, `alembic current`) and makes it
   `CURRENT`. With nothing running it says no rollback is possible for this deploy.
7. Syncs `.env.prod` (as `~/bss/.env`), and stores the release in
   `~/bss/releases/<tag>/`: compose files, the exact UI files (`web/`) and `release.env`
   (`tag`, `commit`, `alembic_rev` = the newest migration of the commit, `deployed_at`).
   The compose files in `~/bss` itself are not touched yet.
8. **Runs the migrations** with the new image before the app serves traffic (with a
   deadline), from the compose files in `releases/<tag>/`. A failure up to here changes
   nothing that serves: the old containers keep running, the schema is unchanged (all
   pending migrations run in one transaction, `alembic/env.py`) and
   `~/bss/compose*.yaml` are still the running release's; the message says "nothing
   changed on the server; `<tag>` is still serving". (`~/bss/.env` is already the new
   one: it is not kept per release.)
   A migration waits at most `MIGRATION_LOCK_TIMEOUT` (default 5 s) for a table lock, so
   it never queues the serving release's requests behind it: when a long statement or
   transaction holds the table, the migration log ends in `canceling statement due to lock
   timeout` and the deploy stops with the message above. Nothing was changed, so a retry
   is safe; deploy again, at a quieter moment if it repeats ([decisions/infra.md](decisions/infra.md#migration-lock-timeout-2026-12-13-693)).
9. `up` of the new release (its compose files copied from `releases/<tag>/` to `~/bss`) - **the point of no
   return**: from here on a failed check never rolls back by itself; the remaining checks
   still run, then the deploy reports them and asks ([Rollback](#rollback)).
   Waits until **`app`, `worker` and `mcp` are healthy** (240 s); if they are not, the
   steps below are skipped and reported.
10. Atomically writes the full Git commit to `~/bss/DEPLOYED`, reads it back and
   requires an exact match. The smoke output prints the commit and image tag. The same
   commit goes to the workstation's `.deployed` (gitignored) with tag, subject, last
   migration, UTC time and `checks=running`; after the last step `checks=passed`.
   `make deployed` prints it and the commits since.
   Smoke on the VPS: `/healthz` and `/billing-status` (200 must say `ok` or
   `running`; 503 one of `stale|failed|running|none`; `scripts/billing-status-check.sh`,
   shared with `make smoke`).
11. Syncs the UI **into** `~/bss/web` from `releases/<tag>/web/`, on the server (hashed
    assets, then `index.html`, then a `--delete` pass; the directory is never replaced,
    so Caddy's bind mount keeps it, and it always equals a stored release).
12. **Web smoke** through Caddy (`scripts/web-smoke.sh`; Caddy asks for no login, the app
    is the boundary): this build's `index.html`, a deep link and a hashed asset without
    credentials, `/internal/v1/context` 401 JSON from the app without them, with the
    read-only smoke secret 200 JSON with `operator` = `smoke`, a TMF list with
    `X-Result-Count` and no `X-Total-Count` (#312), `POST` -> 403 from the app, `/healthz` open.
13. Runs the MCP discovery, authentication and OAuth smoke checks through Caddy, then the
    **OAuth login smoke** (`scripts/mcp-oauth-smoke.py`) as the `mcp` smoke user from
    `.env.smoke` (`MCP_SMOKE_USER`, `MCP_SMOKE_PASSWORD`): read scope only, one read tool,
    a write tool refused, refresh, revoke. Without those lines it prints SKIPPED.
    The web, MCP and OAuth smokes retry a request that got no answer (3 attempts, 3 s
    apart, each retry logged) when that is safe - a GET, or a request that never reached
    the server; a wrong answer fails at once ([decisions/infra.md](decisions/infra.md#smoke-retries-2026-11-08)).
14. Every check passed (or the human kept the release, [Rollback](#rollback)): the pointers move - `PREVIOUS` = the old `CURRENT`, `CURRENT` = this
    tag (a re-deploy of `CURRENT` leaves `PREVIOUS` alone). Then it prunes the smoke's MCP
    client registrations (a warning on failure), old `bss-app` images (the 3 newest, and
    never `CURRENT` or `PREVIOUS`; nothing else is touched) and every `releases/` directory
    but `CURRENT`'s and `PREVIOUS`'s. Pruning failures are warnings and never roll back.

A deploy is **reversible unless a schema downgrade refuses** because it would lose data
written since the deploy ([Rollback](#rollback)). `DEPLOYED` records the backend that
runs; `.deployed` with `checks=running` after a deploy means the script was interrupted
after `up`.
Production config, limits and the constraints of the VPS (VPN ports, no prune, nothing
published on 0.0.0.0): see [decisions/infra.md](decisions/infra.md). Never run `docker build`
on the VPS.

## Rollback

`scripts/deploy.sh` keeps the last two releases on the VPS: `~/bss/releases/<tag>/` for
`CURRENT` and `PREVIOUS` (`~/bss/CURRENT`, `~/bss/PREVIOUS`, one tag each) and their
`bss-app` images. Secrets are not part of a release: there is one `~/bss/.env`. Decisions:
[decisions/infra.md](decisions/infra.md#rollback-on-choice-2026-12-04).

**After failed checks: report, then ask.** A deploy never rolls back by itself. When a
check after `up` of a new release fails (`up`, health gate, `DEPLOYED`, `/healthz`,
`/billing-status`, UI sync, web, MCP or MCP OAuth smoke), the remaining checks still run
(not after a failed `up` or health gate: the smokes are skipped). Then one report lists
every failed or skipped check with its reason, what runs (tag, commit, alembic revision)
and what a rollback would do (target tag and commit, schema downgrade `<rev> -> <rev>` or
none), and on a terminal the deploy asks:

```
[k]eep the new release / [r]etry the failed checks / roll [b]ack to <tag> (schema <rev> -> <rev>)?
```

- `k` keeps the release: `CURRENT`/`PREVIOUS` move as after a passing deploy (so `make
  rollback` still goes back one step), `.deployed` gets `checks=failed-kept` and
  `failed_checks=<names>`, `make deployed` shows them, and `make deploy` exits 1.
- `r` runs the checks that did not pass again and asks again if one still fails. Use it
  when the cause was the link (a stalled proxy or SSH tunnel, curl exit 28).
- `b` rolls back with the steps below and exits 1 with "DEPLOY FAILED, ROLLED BACK to
  `<tag>` (`<commit>`); the failure was: ...". Not offered without a previous release.
- Any other answer asks again; end of input keeps.

Without a terminal (stdin not a TTY) or with `BSS_DEPLOY_ON_FAILURE=keep` the release is
kept, the report and the `make rollback` hint are printed and the deploy exits 1.
`BSS_DEPLOY_ON_FAILURE=rollback` rolls back without asking, for scripted rollback drills.

**Manual:** `make rollback` goes from `CURRENT` to `PREVIOUS` and exits 0. A chosen
rollback and `make rollback` run the same steps:

1. Refuse with "cannot roll back: no previous release on the server - deploy instead" when
   there is no previous tag, or its `releases/` entry or image is missing.
2. Stop `app worker mcp` of the release being left.
3. If the two `alembic_rev` differ: `alembic downgrade <previous rev>` **in the image of the
   release being left** (only it contains the downgrade scripts), with the migration
   deadline.
4. Copy the previous release's compose files to `~/bss`, `up` it, wait for health.
5. Sync its `web/` into `~/bss/web` on the server (same three passes as a deploy).
6. Write `DEPLOYED`, `CURRENT=<previous>`, delete `PREVIOUS`.
7. Smoke it: deployed commit, `/healthz`, `/billing-status`, web smoke with the previous
   build, MCP smoke (no OAuth smoke).
8. `.deployed`: the previous commit and tag, `checks=rolled-back`,
   `rolled_back_from=<tag>`; `make deployed` prints "rolled back from ...".

**One step only.** After a rollback there is no `PREVIOUS`: a second `make rollback` fails
with "no previous release - deploy instead". Rollback never restores a database dump.

**Refused downgrade.** A lossy downgrade refuses once the data it would drop exists (e.g.
`0030`, the prepaid `0034`-`0047`, [below](#prepaid-recovery-and-rollback)). Then nothing
is forced: the release being left is brought back up and the script stops with "ROLLBACK
REFUSED: the schema downgrade to `<rev>` failed ... `<tag>` is running again. Restoring
needs a vps-infra dump". What the human does then: fix forward (a new commit, `make
deploy`), or - only if the data written since the deploy may be lost - restore the
pre-deploy vps-infra dump (vps-infra's tooling, not this repo) and roll back by hand.

### Schema version check

The app and the worker compare the database's `alembic_version` with the newest migration
in their image (#722, [decisions/infra.md](decisions/infra.md#schema-version-check-2026-12-15-722)):

- **Behind** (an older revision, or no `alembic_version`): the worker exits 2 with
  `worker: schema <db> is behind the code's <head>: run the migration` (compose restarts
  it, and it stays down until the schema is migrated); the app logs the same at ERROR,
  answers `/healthz` 503 `{"status": "degraded", "db": "up", "schema": "behind"}` and every
  other route 503 `schemaBehind`. Run `alembic upgrade head` in the release's image; the app
  reads the version again every 10 s while behind and serves without a restart.
- **Ahead** (a revision the image has no script for): a WARNING only. That is the deploy
  window (the new release's migration ran, the old containers still serve) and a downgrade
  that did not finish; the release serves.

A deploy and a rollback never meet "behind": the migration runs before `up`, and a rollback
downgrades before starting the previous release (a refused downgrade leaves the release being
left running, at its own revision). A start after a failed or timed-out migration, or after
restoring an older dump without the upgrade, does.

**Plan first:** `make rollback DRY_RUN=1` prints the current and previous tag, commit and
`alembic_rev`, "schema downgrade: yes|no", the compose files and the UI files that would
change, and changes nothing.

**Drill switches** (for the human-approved live drill only; printed loudly at the start,
inert unless set). `BSS_DEPLOY_DRILL=<mode> make deploy`:

| Mode | Effect |
|---|---|
| `fail-migration`, `slow-migration` | the migrations fail, or overrun the 120 s deadline, inside their transaction (`alembic/env.py`): nothing may change |
| `unhealthy` | the new release starts with `BSS_HEALTH_DRILL=unhealthy`, its `/healthz` answers 503, the health gate fails and the deploy asks |
| `fail-after-<point>` | that check fails right after its step and the deploy asks; points: `health`, `deployed`, `healthz`, `billing-status`, `web-sync`, `web-smoke`, `mcp-smoke`, `oauth-smoke` |
| `warn-prune` | the three cleanup steps fail; they only warn and the deploy still passes |

A drill that must roll back answers `b`, or runs with `BSS_DEPLOY_ON_FAILURE=rollback`.
`BSS_ROLLBACK_DRILL=slow-downgrade make rollback` makes the schema downgrade overrun its
deadline: the rollback must refuse and leave the current release running. Runbooks:
issue #239 (no schema change) and #254 (every scenario, with the drill migration `0064`).

## Prepaid: recovery and rollback

**Rollback barrier.** Migrations `0034`-`0047` carry the prepaid schema. Each downgrade
refuses to run once the data it would lose exists: `0034` refuses any prepaid account or
bucket (so the first prepaid account created on a deployed instance ends clean
downgrade past `0033`); the later ones refuse retained holds, commands, command runs,
funded intervals and service grants, shortfall observations, manual suspensions,
balance actions, journal keys and transfer-fee charges. Do not delete history to make
a downgrade pass. A [rollback](#rollback) downgrades the schema together with the image
and stops with "ROLLBACK REFUSED" when one of these refuses; an older image over a newer
schema is never started. With prepaid history the supported recovery is forward (a fixed
image).

**Stuck or failed commands** (read-only first; the UI shows the same on the account):

1. `list_prepaid_commands` / `GET /internal/v1/prepaid/command?state=failedTechnical`
   (and `state=pending`) name the commands that did not finish. A **pending** command
   with `needs_topup` is not a fault: it completes after a credit (top-up, payment,
   released hold) on a later worker tick.
2. A **failedTechnical** command is retried by the worker with backoff; once the cause is
   fixed, `retry_prepaid_command` (or the UI's Retry) clears the backoff. Retry never
   posts: it re-queues the same identity, hold and request, so it cannot double-charge.
3. An uncertain HTTP response to a top-up, adjustment, hold, transfer or order is resent
   with the **same Idempotency-Key**; the response journal returns the first answer.
   A new key is a new action.
4. A held amount that must not wait (a lapsed operator hold, a cancelled order) is
   released by the worker; reserve holds lapse before any later spend. Read
   `balanceActionHistory` before correcting a balance, and correct with a new
   adjustment or reversal, never by editing rows.
5. After a VPS reboot nothing needs doing: the worker resumes pending commands and
   renewals from the database on its first tick.

## Prepaid: issuing vouchers

Vouchers are redeemed on a TMF654 top-up (`voucher` with the matching amount and
currency) and issued only by `python -m app.vouchers` (#727; decision in
[prepaid.md](decisions/prepaid.md#issuing-vouchers-727)). Issue them once the voucher
batch is paid for; each code is spendable money.

- **Issue.** `issue --count N --amount 10.00 --currency USD` inserts N new vouchers in one
  transaction (all or none) and then writes them **once** to stdout as CSV:
  `code,amount,currency,issued_at`. Codes are 20 random Crockford base32 characters
  (100 bits) as `XXXXX-XXXXX-XXXXX-XXXXX`; redemption needs the code exactly as printed.
  The log gets only the count, amount and currency. `count` is 1 to 10000; `amount` is
  positive exact cents.
- **Count.** `list [--unredeemed]` prints `amount,currency,count`, never codes.
- **Locally:** `make -s voucher-issue COUNT=10 AMOUNT=10.00 CURRENCY=USD > vouchers.csv`
  and `make voucher-list UNREDEEMED=1`.
- **On the VPS (the human runs it):** outside `APP_ENV=dev`/`test` (the VPS is `staging`;
  unset reads as `prod`) `issue` refuses without `--confirm`:
  `make -s remote CMD="python -m app.vouchers issue --count 100 --amount 10.00 --currency USD --confirm" > vouchers.csv`
  (`-s` keeps make's own echo out of the file). Keep the CSV where only the distributor of
  the vouchers can read it, and delete it once handed over. The codes are not printed
  again, but they are stored in plaintext: anyone with database read access can see them
  (hashing them is a recorded follow-up idea).
- A failed `issue` (a refused argument, a lost connection before the commit) issued
  nothing and printed no code: run it again.

## Network adapter

`BSS_NETWORK_ADAPTER` selects how network commands reach the partner
([network.md](decisions/network.md#tmf641-client-adapter-2026-12-23-issue-661)):

- `stub` (the default): the deterministic stand-in; every environment runs it today.
- `tmf641`: a TMF641 v4.2.0 service ordering client. Each command is a `POST /serviceOrder`
  (`externalId` = the command id) to `BSS_TMF641_URL`, the partner's `serviceOrdering` API
  root (https outside dev and test), with `Authorization: Bearer $BSS_TMF641_TOKEN` when set
  and `BSS_TMF641_TIMEOUT` seconds per request (default 10); the worker then polls
  `GET /serviceOrder/{id}`. It covers service ordering only: numbers, porting, eSIM
  profiles and the device check answer "temporarily unavailable" and the usage feed is
  empty, so it suits a partner (or an MVNE) that speaks TMF641 for orders.

Any other value, or `tmf641` without a valid URL, fails startup. Switching is the human's:
`compose.prod.yaml` passes none of these variables yet, so enabling `tmf641` means adding
them (by name, values in `.env.prod`) to the `app` and `worker` services. Commands already
sent keep their reference and are polled by whichever adapter runs, so switch with no
command `acknowledged` (`GET /internal/v1/network/command?state=acknowledged` is empty).

## Payment adapter

`BSS_PAYMENT_ADAPTER` selects how card charges reach the gateway
([payments.md](decisions/payments.md#stripe-in-test-mode-922)):

- `stub` (the default): the deterministic stand-in; every environment runs it today.
- `stripe`: Stripe in test mode, with `BSS_STRIPE_SECRET_KEY` (a `sk_test_` or `rk_test_` key)
  and `BSS_STRIPE_TIMEOUT` seconds per request (default 10). `BSS_STRIPE_WEBHOOK_SECRET`
  turns on its webhook ([payments.md](decisions/payments.md#stripes-webhook-923)); without it
  the worker's polling alone reads the charges.

Any other value, or `stripe` without a test-mode key, fails startup; a live key is refused.

A card saved with one adapter cannot be charged by the other. With `stripe`, a card of the
stub is declined ("save it again"). The stub takes any token, so after the way back a card of
Stripe "succeeds" with no money behind it: remove those cards first.

**The switch** is the human's:

1. Create the test-mode key at Stripe and, for the webhook, an endpoint for
   `https://<host>/internal/v1/payment/stripe/webhook` with the events listed in
   [payments.md](decisions/payments.md#stripes-webhook-923). Its signing secret is
   `BSS_STRIPE_WEBHOOK_SECRET`.
2. Wait until no charge is open: `GET /internal/v1/payment/command?state=sent` and
   `?state=pending` are empty. A `sent` charge of the other adapter stays `sent`.
3. Set `BSS_PAYMENT_ADAPTER=stripe`, `BSS_STRIPE_SECRET_KEY` and `BSS_STRIPE_WEBHOOK_SECRET`
   for the app **and** the worker, then restart both. Locally they are read from `.env`;
   `compose.prod.yaml` passes none of them yet, so they are added there (names only).
4. Remove the stub's cards and save them again. Until then automatic top-ups, scheduled
   top-ups and renewals by card are declined.
5. Save Stripe's test card 4242 4242 4242 4242 through its form, top up with it and run the
   reconciliation.

**The way back** to the stub: stop new charges, wait as in step 2, run the reconciliation and
keep its output, remove the cards saved at Stripe, set `BSS_PAYMENT_ADAPTER=stub` for both and
restart. Keep the key set: the reconciliation still needs it. A charge left `sent` stays so and
is logged on every wake-up; it is settled by switching to `stripe` again.

**Reconciliation** ([payments.md](decisions/payments.md#reconciliation-with-stripe-924)):
`make stripe-reconcile DAYS=7` locally, `python -m app.payment_reconciliation --days 7` in the
app's container elsewhere. It changes nothing. Exit 0: everything matches; 1: it printed a
`DIFFERENT` line per charge; 2: it could not compare. For a difference, open the PaymentIntent
at Stripe and `GET /internal/v1/payment/command/{id}`:

- *took …, no payment is recorded yet*: the worker is not reading it; check the worker first.
- *took …, no such command* or *a charge the command did not store*: refund it at Stripe.
- *recorded a payment; at Stripe it is …*: the balance rose without money; correct it with a
  new adjustment, never by editing rows.

## Backups

**Not part of this repository.** vps-infra dumps every database on the host, this one
included, by cron; bss has no backup or restore tooling ([decisions/infra.md](decisions/infra.md#shared-infrastructure-vps-infra), "Shared
infrastructure"). Make sure a fresh dump exists before any migration that alters or
removes data. Restore drill passed on 2026-11-08 (issue #9) with the cron dump
`20261108-021501` (alembic `0060`): restored locally in 4.8 s, then into the live `bss`
database in 5.1 s; `alembic upgrade head` brought it to `0063` with the same tables and enums
as production, and a fresh pre-drill dump put today's data back (about 12 min downtime). To
repeat it: stop app, worker and mcp, take a fresh dump, drop and recreate `bss`, restore,
upgrade, restore the fresh dump, start (the upgrade before the start: on an older schema the
app answers 503 and the worker exits 2, [Schema version check](#schema-version-check)). There is **no `/backup-status` endpoint** in bss; backup
monitoring, if any, belongs to vps-infra.

**Dump size and time at 100k subscribers** (#282, 2026-11-11), measured in the local
load-test stack on the dataset of #289/#293 (`make loadtest-restore NAME=seed100k`, migrated
to `0076`, so `usage_record` partitioned): `pg_dump -Fc` of the bss database took **82.5 s**
and wrote **580.9 MB** (database 4.6 GB, of which `usage_record` 2.8 GB with 6.8M rows,
three days of usage). The same data at `0075`, unpartitioned, dumped to 580.7 MB. Workstation:
Ryzen 5 PRO 4650U (6 cores / 12 threads), WSL2 with 15 GB; `lt-db` pinned to cpuset `4-7`
(both threads of cores 2 and 3) with 3 GB; the dump piped from the container to the host.
The `usage_record` partitions alone dumped to 281.6 MB in 35.2 s (about 41.5 bytes per
record). At the target of 2M records a day that is about 83 MB of dump per day of usage,
and the 13-month window holds about 790M records, about 33 GB of dump, before retention
drops the oldest month. So the usage window, not the subscriber count, sets the nightly
dump's size and time; the rest of the database at 100k dumps to about 300 MB.

## API request limits

The app accepts up to `BSS_MAX_BODY_BYTES=1048576` bytes per request by default.
Set a positive integer in bytes. Two POST routes have fixed limits independent of this
setting. Wholesale invoices accept 64 MiB of CSV. Catalog import jobs accept 1,337,432
bytes including the base64 URL and job fields, with a 1,000,000-byte decoded document.

For HTTP 413 `bodyTooLarge`, reduce the request size. For HTTP 400 `bodyTooDeep`,
reduce JSON nesting to at most 64 arrays and objects, counting the root. Check the
request log and `bss_http_requests_total` by method, route and status.

## Monitoring

| Signal | Where | Meaning |
|---|---|---|
| `GET /healthz` | app, unauthenticated | 200 when the app can reach the database and its schema is not older than the code, else 503 (`{"db": "down"}`, or `{"db": "up", "schema": "behind"}`: see [Schema version check](#schema-version-check)) |
| `GET /billing-status` | app, unauthenticated | billing freshness: 200 `ok`/`running`, 503 `stale`/`failed`/`running`(overdue)/`none` ([billing-worker.md](billing-worker.md#billing-status)) |
| `GET /metrics` | app and mcp, bearer token ([ops/monitoring/](../ops/monitoring/README.md)) | Prometheus text format; 404 until `BSS_METRICS_TOKEN` is set. HTTP rate/latency by route template, requests in flight and those refused at the per-process bound (`bss_http_in_flight`, `bss_http_rejected_overload_total`, alert `BssOverloadRejections`; 503 `overloaded` beyond `BSS_MAX_IN_FLIGHT`, [infra.md](decisions/infra.md#request-bound-2026-11-19-341)), requests whose database statement ran past `DB_STATEMENT_TIMEOUT_MS` (default 15000 ms, `0` = no bound; 503 `statementTimeout`, logged as `statement timeout on ...` with the route, `bss_http_statement_timeout_total{route}`, alert `BssStatementTimeouts` per route, [infra.md](decisions/infra.md#statement-timeout-2026-12-11-679)), queue depth and age (prepaid commands waiting for a top-up are counted apart in `bss_prepaid_commands_awaiting_funds`, #445; `usage_bar` and port-in `port_request` too, #721), the network usage feed's last arrival (`bss_usage_last_record_age_seconds`; alert `BssUsageFeedStalled` above 3 h while products are active, #721), billing freshness, what the billing runs left unbilled over every date (`bss_billing_accounts_unbilled{reason}`: distinct accounts `failed` or `blocked`, an account can be in both; `bss_billing_oldest_unbilled_age_seconds`, from 00:00 of the first unbilled date, 0 when none; `bss_billing_runs_failed{kind}`: failed daily runs, `accounts` or `run`; alerts `BssAccountsUnbilled` after 15 min, `BssAccountsUnbilledTooLong` above 3 days, `BssBillingRunFailed` for a whole-run failure, [infra.md](decisions/infra.md#metrics-2026-11-07), #877), product counts, `bss_usage_record_default_rows` (usage records of a month without its partition; alert `BssUsageDefaultPartition` when > 0) (database series cached 30 s, `bss_db_up 0` when the read fails). The billing worker has no endpoint; the app's scrape sees its database session: `bss_worker_connected` (1 while a session holds the ownership lock; alert `BssWorkerDown` after 10 min at 0) and `bss_worker_active_statement_seconds` (age of the oldest statement running on a `bss-worker` or `bss-billing-worker` connection, 0 when idle; alert `BssWorkerStalled` above 30 min for 5 min) ([worker.md](decisions/worker.md#worker-liveness-in-metrics-2026-12-13-692)), and `bss_billing_accounts_due` (the queued accounts of running billing runs, a claimed account counted until its transaction commits; the pool's scaling signal, [billing-worker.md](billing-worker.md#the-billing-queue-and-the-pool)) and `bss_review_accounts_due` (the accounts the full prepaid review must still evaluate, counted the same way, #783; [billing-worker.md](billing-worker.md#the-full-prepaid-review-in-the-pool)). The app counts in Prometheus multiprocess mode (`PROMETHEUS_MULTIPROC_DIR`, default `/tmp/prometheus` on the tmpfs). A scrape sums all `WEB_CONCURRENCY` processes, and gauges are `livesum`, so `bss_build_info` equals the number of processes. There are no `process_*` / `python_*` series: container CPU and memory come from `docker stats`. mcp runs one process and is unchanged |
| app healthcheck | `Dockerfile` | bash `/dev/tcp` probe of `/healthz` every 60 s |
| worker healthcheck | `compose.prod.yaml` | `/tmp/worker-alive` younger than 180 s |
| logs | `make logs` (local), json-file with rotation on the VPS | JSON lines, one per request; 500s with their traceback; see "Finding a request by its ID" |

Each alert of `ops/monitoring/` links its runbook: [runbooks.md](runbooks.md).

### Finding a request by its ID

Every response carries `X-Request-Id` (a valid inbound one is echoed). Every log line of that
request has the same `request_id`, the app's unhandled-error log included; a worker wake-up
uses `wake-<8 hex>`, and an MCP tool call passes its ID on to the app request it makes.

```
make logs | jq 'select(.request_id=="<id>")'
```

Docker healthchecks are **informational only**: nothing restarts or replaces an
`unhealthy` container (`restart: unless-stopped` reacts to exits). Real alerting is the
external monitor polling `/healthz` and `/billing-status` (configured outside this
repository).

### Security scan

`.github/workflows/security.yml` scans the Python packages, the UI packages and the runtime
image every night at 01:45 UTC ([decisions/infra.md](decisions/infra.md#supply-chain-scanning-2026-11-08)).
When a run is red:

1. Read the failing job's log. The gate prints one line per blocking finding
   (`package version id severity fix-versions`) and any ignore-file problem: an expired
   review-by, a date more than 60 days ahead, or a malformed line. Trivy prints a table.
2. **Fix it:** change the pin deliberately ([decisions/infra.md](decisions/infra.md), "Dependencies are
   pinned"), or bump the base image digest for an OS package. Open an issue for the fix.
3. **Or accept it for now:** add `<id> <review-by> <reason>` to
   `ops/security/audit-ignore.txt` (pip, npm), or a `# reason` line plus `<id> exp:<date>` to
   `.trivyignore` (image). The date is at most 60 days ahead, and the reason names the issue
   that tracks the fix. An expired entry turns the run red again, which forces a new review.

Exit code 2 from the gate means the tool's JSON changed shape or the tool crashed. Fix the
gate or the tool pin; don't accept anything in that case.

The job `base-image` does not gate anything: when `python:3.12-slim` has a newer digest
than the `Dockerfile` pin, it comments once per digest on the open issue
`Base image: a newer python:3.12-slim digest` with the `.trivyignore` entries that digest
clears. When it clears any, bump the base image
([decisions/infra.md](decisions/infra.md#base-image)) and remove those entries in the same
task; then close the issue.

## The agent harness

Every regular operation is a `make` target and agents are told to use them
([worktrees.md](worktrees.md)). The few hard guard rails exist against **agent mistakes, not a
hostile agent** ([decisions/harness.md](decisions/harness.md#the-guard)):

- `.claude/settings.json`: `allow` (make, read-only git and gh, read/edit of the sources),
  `deny` (reading or editing `.env*`, edits under `design-ref/`).
- `.claude/hooks/guard.py`: a short pattern matcher run before every shell command - blocks
  reading secrets, destructive docker cleanups, force/delete pushes and skipping the git
  hooks. Cases: `.claude/hooks/guard-cases.txt`, run by `scripts/test_guard.py`.
- `.claude/hooks/format.sh`: formats edited Python (ruff) and UI files (prettier) in
  containers.
- **Approval rules**: commit and push need none. Agents merge their own PRs only under the
  [board rules](board.md#merging-and-closing); deployment is human-only and outside
  development. A data-model or large design change starts with a plan (CLAUDE.md).
