"""scripts/deploy.sh: releases, pointers, retention and the rollback (stdlib only).

No Docker, no network: every test runs the real deploy.sh in a throwaway git repository
with fake `ssh`, `rsync`, `docker`, `timeout` and `curl` first on PATH, and fakes of the
smoke scripts at their real paths. Each fake appends its argv (one JSON line) to
calls.log and answers from a rules file: lines `regex<TAB>exit code<TAB>stdout`, matched
against the space-joined argv (program name first); the first match wins, the default is
exit 0 with empty output. `\\n` in stdout is a newline; `a ||| b` (in stdout or exit
code) answers a, then b.
Remote state (pointers, release.env, health) is simulated through those rules;
assertions are on the order of the recorded remote commands, matched by regex.
"""

import json
import os
import pty
import re
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FAKE = r"""#!/usr/bin/env python3
import json, os, re, subprocess, sys
name = os.path.basename(sys.argv[0])
args = [name] + sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")
if name == "timeout":
    sys.exit(subprocess.call(sys.argv[2:]))
joined = " ".join(args)
if name == "ssh" and "docker load" in joined:
    sys.stdin.buffer.read()  # the image stream
with open(os.environ["FAKE_RULES"]) as rules:
    for number, line in enumerate(rules):
        line = line.rstrip("\n")
        if not line:
            continue
        pattern, code, out = (line.split("\t") + ["", ""])[:3]
        if re.search(pattern, joined):
            if " ||| " in out or " ||| " in code:
                # successive answers, the last one repeats
                counter = os.environ["FAKE_RULES"] + f".{number}"
                seen = int(open(counter).read()) if os.path.exists(counter) else 0
                open(counter, "w").write(str(seen + 1))
                def pick(value):
                    answers = value.split(" ||| ")
                    return answers[min(seen, len(answers) - 1)]
                out, code = pick(out), pick(code)
            if out:
                sys.stdout.write(out.replace("\\n", "\n") + "\n")
            sys.exit(int(code or 0))
sys.exit(0)
"""

TASK_COMPOSE = """#!/usr/bin/env bash
# fake: the UI build writes index.html with the bss-build marker of the given tag
mkdir -p frontend/dist/assets
printf '<html><meta name="bss-build" content="%s"></html>\\n' "$2" > frontend/dist/index.html
echo 'x' > frontend/dist/assets/a.js
"""

NEW = "new1234"
PREV = "prev123"
OLD = "old0000"


# Under the pre-commit hook git exports GIT_DIR, GIT_INDEX_FILE and friends; inherited,
# they would point every git call here (and deploy.sh's own) at the real repository.
CLEAN_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k == "GIT_PAGER"}


def run(cmd, **kwargs):
    kwargs.setdefault("env", CLEAN_ENV)
    return subprocess.run(cmd, check=False, **kwargs)  # noqa: S603 - test-owned commands in disposable repositories


def release_env(tag, rev):
    return f"tag={tag}\\ncommit={tag}full\\nalembic_rev={rev}\\ndeployed_at=2026-11-01T00:00:00Z"


class DeployHarness(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bss-deploy-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        self.bin = self.tmp / "bin"
        self.log = self.tmp / "calls.log"
        self.rules = self.tmp / "rules"
        self.bin.mkdir()
        for name in ("ssh", "rsync", "docker", "timeout", "curl"):
            self._exe(self.bin / name, FAKE)
        scripts = self.repo / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy(ROOT / "scripts/deploy.sh", scripts / "deploy.sh")
        shutil.copy(ROOT / "scripts/billing-status-check.sh", scripts / "billing-status-check.sh")
        for name in ("web-smoke.sh", "mcp-smoke.sh", "mcp-oauth-smoke.py"):
            self._exe(scripts / name, FAKE)
        self._exe(scripts / "task-compose", TASK_COMPOSE)
        for name in ("compose.yaml", "compose.prod.yaml"):
            shutil.copy(ROOT / name, self.repo / name)
        versions = self.repo / "alembic/versions"
        versions.mkdir(parents=True)
        (versions / "0001_x.py").write_text('revision = "0001"\n')
        (self.repo / ".gitignore").write_text(
            ".env.prod\n.env.smoke\n.deployed\n.deployed.tmp\nfrontend/\n"
        )
        (self.repo / ".env.prod").write_text("BSS_SERVICE_SECRET=x\nBSS_SMOKE_SECRET=y\n")
        (self.repo / ".env.smoke").write_text("BSS_SMOKE_SECRET=y\n")
        git = [shutil.which("git"), "-C", str(self.repo)]
        for step in (
            ["init", "-q"],
            ["add", "."],
            ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"],
        ):
            run([*git, *step]).check_returncode()

    @staticmethod
    def _exe(path, text):
        path.write_text(text)
        path.chmod(0o755)

    # A healthy remote: CURRENT=prev123 (rev 0001), PREVIOUS=old0000, both stored with
    # their images; every release goes healthy unless a rule says otherwise.
    def base_rules(self, current=PREV, previous=OLD, cur_rev="0001", prev_rev="0001"):
        rules = [
            (r"cat bss/CURRENT", 0, current),
            (r"cat bss/PREVIOUS", 0, previous),
            (rf"cat bss/releases/{NEW}/release\.env", 0, release_env(NEW, "0001")),
            (rf"cat bss/releases/{PREV}/release\.env", 0, release_env(PREV, cur_rev)),
            (rf"cat bss/releases/{OLD}/release\.env", 0, release_env(OLD, prev_rev)),
            (r"cat bss/DEPLOYED", 0, "DEPLOYED-PLACEHOLDER"),
            (r"TAG=(\w+) .* ps -q (\w+)", 0, "cid"),
            (r"docker inspect -f '\{\{\.State\.Health\.Status\}\}'", 0, "healthy"),
            (r"billing-status", 0, '{"status":"ok"} 200'),
        ]
        return rules

    def run_deploy(self, rules, *args, env=None, answers=None):
        """answers: typed into a terminal on stdin (a pty), else stdin is not a terminal."""
        self.rules.write_text("".join(f"{p}\t{c}\t{o}\n" for p, c, o in rules))
        self.log.write_text("")
        full_env = {
            **CLEAN_ENV,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "FAKE_LOG": str(self.log),
            "FAKE_RULES": str(self.rules),
            "TAG": NEW,
            "HOME": str(self.tmp),
            **(env or {}),
        }
        full_env.pop("DRY_RUN", None)
        full_env.update(env or {})
        stdin = subprocess.DEVNULL
        if answers is not None:
            master, stdin = pty.openpty()
            self.addCleanup(os.close, master)
            self.addCleanup(os.close, stdin)
            os.write(master, answers.encode())
        result = run(
            [shutil.which("bash"), "scripts/deploy.sh", *args],
            cwd=self.repo,
            env=full_env,
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,  # one stream, in the order the script wrote it
            text=True,
            timeout=120,
        )
        self.out = result.stdout
        self.calls = [
            " ".join(json.loads(line)) for line in self.log.read_text().splitlines() if line
        ]
        return result.returncode

    def commit(self):
        result = run(
            [shutil.which("git"), "-C", str(self.repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
        )
        result.check_returncode()
        return result.stdout.strip()

    def make_deployed(self):
        """The output of the Makefile's own `deployed` recipe in the test repository."""
        makefile = (ROOT / "Makefile").read_text()
        recipe = re.search(r"^deployed:.*\n((?:\t.*\n)+)", makefile, re.M).group(1)
        (self.repo / "Makefile").write_text("deployed:\n" + recipe)
        result = run(
            [shutil.which("make"), "-s", "deployed"], cwd=self.repo, capture_output=True, text=True
        )
        return result.stdout + result.stderr

    def deployed_rules(self, rules):
        """The new commit reads back from DEPLOYED (the deploy's own record)."""
        return [(p, c, self.commit() if o == "DEPLOYED-PLACEHOLDER" else o) for p, c, o in rules]

    def index(self, pattern, start=0):
        for i, call in enumerate(self.calls[start:], start):
            if re.search(pattern, call):
                return i
        return -1

    def assertCalled(self, pattern, start=0):
        i = self.index(pattern, start)
        self.assertGreaterEqual(i, 0, f"no call matches {pattern!r}:\n" + "\n".join(self.calls))
        return i

    def assertNotCalled(self, pattern, start=0):
        i = self.index(pattern, start)
        self.assertEqual(i, -1, f"unexpected call {pattern!r}: {self.calls[i] if i >= 0 else ''}")

    def assertBefore(self, first, second, start=0):
        a = self.assertCalled(first, start)
        b = self.assertCalled(second, start)
        self.assertLess(a, b, f"{first!r} should come before {second!r}")


# The deploy's own `up -d` of the new tag; everything after it is armed.
UP_NEW = rf"TAG={NEW} .* up -d"
UP_PREV = rf"TAG={PREV} .* up -d"
# Anything that writes compose files into ~/bss itself: an rsync from the workstation, or
# the copy out of a stored release (activate_release).
COMPOSE_INTO_HOME = (
    r"rsync .*compose\.yaml compose\.prod\.yaml vps-test:bss/$"
    r"|cp releases/\w+/compose\.yaml releases/\w+/compose\.prod\.yaml \."
)
# The migration one-off reads the new release's own compose files, with ~/bss as the
# project directory (its .env).
MIGRATE_FROM_RELEASE = (
    rf"cd bss && +IMAGE_NAME=bss-app TAG={NEW} docker compose --project-directory \. "
    rf"-f releases/{NEW}/compose\.yaml -f releases/{NEW}/compose\.prod\.yaml "
    r"run --rm --no-deps (-e \S+ )?app alembic upgrade head"
)
NEW_UNHEALTHY = [(rf"TAG={NEW} .* ps -q \w+", 0, "cidnew"), (r"inspect .* cidnew", 0, "unhealthy")]
# The old automatic rollback, kept for scripted rollback drills (#625)
ROLLBACK = {"BSS_DEPLOY_ON_FAILURE": "rollback"}


class AutomaticRollback(DeployHarness):
    """BSS_DEPLOY_ON_FAILURE=rollback: a failed check rolls back without asking."""

    def run_deploy(self, rules, *args, env=None, answers=None):
        if not args:
            env = {**ROLLBACK, **(env or {})}
        return super().run_deploy(rules, *args, env=env, answers=answers)

    def assertRolledBackToPrev(self):
        up = self.assertCalled(UP_NEW)
        stop = self.assertCalled(rf"TAG={NEW} .* stop app worker mcp", up)
        prev_up = self.assertCalled(UP_PREV, stop)
        self.assertCalled(rf"releases/{PREV}/compose\.yaml", stop)
        web = self.assertCalled(
            rf"rsync -a --exclude index\.html releases/{PREV}/web/ web/", prev_up
        )
        self.assertCalled(rf"rsync -a --delete releases/{PREV}/web/ web/", web)
        self.assertCalled(
            rf"printf '%s\\n' '{PREV}' > CURRENT\.tmp && mv CURRENT\.tmp CURRENT", prev_up
        )
        self.assertCalled(r"rm -f PREVIOUS", prev_up)
        self.assertNotCalled(rf"'{NEW}' > CURRENT\.tmp")
        self.assertIn(f"ROLLED BACK to {PREV}", self.out)
        return up

    def test_1_health_gate_failure_rolls_back_without_downgrade(self):
        rules = NEW_UNHEALTHY + self.base_rules()
        rules = [(r"cat bss/DEPLOYED", 0, f"{PREV}full")] + rules
        self.assertEqual(self.run_deploy(rules), 1, self.out)
        self.assertRolledBackToPrev()
        self.assertNotCalled(r"alembic downgrade")
        self.assertIn("containers did not become healthy", self.out)
        record = (self.repo / ".deployed").read_text()
        self.assertIn(f"tag={PREV}\n", record)
        self.assertIn("checks=rolled-back\n", record)
        self.assertIn(f"rolled_back_from={NEW}\n", record)

    def test_2_schema_downgrade_runs_in_the_new_image_before_the_previous_up(self):
        rules = [(rf"cat bss/releases/{NEW}/release\.env", 0, release_env(NEW, "0042"))]
        rules += NEW_UNHEALTHY + [(r"cat bss/DEPLOYED", 0, f"{PREV}full")]
        rules += self.base_rules(cur_rev="0041")
        self.assertEqual(self.run_deploy(rules), 1, self.out)
        self.assertRolledBackToPrev()
        down = self.assertCalled(rf"TAG={NEW} .* run --rm --no-deps app alembic downgrade 0041")
        self.assertLess(down, self.index(UP_PREV, self.index(UP_NEW)))

    def test_3_refused_downgrade_brings_the_new_release_back(self):
        rules = [
            (rf"cat bss/releases/{NEW}/release\.env", 0, release_env(NEW, "0042")),
            (r"alembic downgrade", 1, "refusing: prepaid data exists"),
        ]
        rules += NEW_UNHEALTHY + self.base_rules(cur_rev="0041")
        self.assertEqual(self.run_deploy(rules), 1, self.out)
        up = self.assertCalled(UP_NEW)
        down = self.assertCalled(r"alembic downgrade 0041", up)
        self.assertCalled(UP_NEW, down + 1)
        self.assertNotCalled(UP_PREV)
        self.assertNotCalled(r"> CURRENT\.tmp")
        self.assertNotCalled(r"rm -f PREVIOUS")
        self.assertIn("ROLLBACK REFUSED", self.out)
        self.assertIn("would lose data", self.out)
        self.assertNotIn("did not finish within", self.out)
        self.assertIn("docs/operations.md", self.out)

    def test_4_migration_failure_changes_nothing(self):
        rules = [(r"alembic upgrade head", 1, "boom")] + self.base_rules()
        self.assertEqual(self.run_deploy(rules), 1, self.out)
        self.assertNotCalled(r" up -d")
        self.assertNotCalled(r"stop app worker mcp")
        self.assertNotCalled(r"alembic downgrade")
        self.assertNotCalled(r"> CURRENT\.tmp|> PREVIOUS\.tmp|rm -f PREVIOUS")
        self.assertIn("nothing changed on the server", self.out)
        self.assertIn(f"{PREV} is still serving", self.out)
        self.assertNotIn("ROLLED BACK", self.out)

    def test_4b_migration_failure_leaves_the_compose_files_of_the_running_release(self):
        # #256: ~/bss/compose*.yaml must still be the serving release's after this failure
        rules = [(r"alembic upgrade head", 1, "boom")] + self.base_rules()
        self.assertEqual(self.run_deploy(rules), 1, self.out)
        migrate = self.assertCalled(MIGRATE_FROM_RELEASE)
        self.assertLess(
            self.assertCalled(
                rf"rsync .*compose\.yaml compose\.prod\.yaml vps-test:bss/releases/{NEW}/"
            ),
            migrate,
        )
        self.assertNotCalled(COMPOSE_INTO_HOME)
        # the secrets still arrive before the migration that needs them
        self.assertLess(self.assertCalled(r"rsync .*\.env\.prod vps-test:bss/\.env"), migrate)

    def test_4c_compose_files_reach_the_home_directory_only_at_up(self):
        rules = self.deployed_rules(self.base_rules())
        self.assertEqual(self.run_deploy(rules), 0, self.out)
        migrate = self.assertCalled(MIGRATE_FROM_RELEASE)
        copied = self.assertCalled(COMPOSE_INTO_HOME)
        self.assertLess(migrate, copied)
        self.assertRegex(self.calls[copied], rf"cp releases/{NEW}/compose\.yaml")
        self.assertLess(copied, self.index(UP_NEW))

    def test_5_late_web_smoke_failure_rolls_back(self):
        # DEPLOYED reads back the new commit, then (after the rollback) the previous one
        rules = [
            (rf"web-smoke\.sh .* {NEW}$", 1, ""),
            (r"cat bss/DEPLOYED", 0, f"{self.commit()} ||| {PREV}full"),
        ]
        rules += self.base_rules()
        self.assertEqual(self.run_deploy(rules), 1, self.out)
        sync = self.assertCalled(rf"rsync -a --delete releases/{NEW}/web/ web/")
        self.assertLess(self.index(UP_NEW), sync)
        self.assertGreater(self.assertCalled(rf"web-smoke\.sh .* {NEW}$"), sync)
        self.assertRolledBackToPrev()
        self.assertCalled(rf"web-smoke\.sh .* {PREV}$", self.index(UP_PREV))
        self.assertIn(
            f"ROLLED BACK to {PREV} ({PREV}full); the failure was: web smoke test failed", self.out
        )

    def test_11_drill_forces_a_rollback_after_the_health_gate(self):
        rules = [(r"cat bss/DEPLOYED", 0, f"{PREV}full")] + self.base_rules()
        code = self.run_deploy(rules, env={"BSS_DEPLOY_DRILL": "fail-after-health"})
        self.assertEqual(code, 1, self.out)
        self.assertIn("drill: forced failure after the health gate", self.out)
        self.assertIn("BSS_DEPLOY_DRILL", self.out)
        self.assertRolledBackToPrev()

    def test_the_report_comes_before_the_rollback(self):
        rules = [(rf"cat bss/releases/{NEW}/release\.env", 0, release_env(NEW, "0042"))]
        rules += NEW_UNHEALTHY + [(r"cat bss/DEPLOYED", 0, f"{PREV}full")]
        rules += self.base_rules(cur_rev="0041")
        self.assertEqual(self.run_deploy(rules), 1, self.out)
        self.assertRolledBackToPrev()
        report = self.out.index("that did not pass")
        self.assertLess(report, self.out.index("BSS_DEPLOY_ON_FAILURE=rollback"))
        self.assertLess(report, self.out.index("Rolling back from"))
        self.assertIn(
            f"Rollback: to bss-app:{PREV} (commit {PREV}full), schema 0042 -> 0041", self.out
        )


class FailedChecks(DeployHarness):
    """#625: after `up`, failed checks are reported together and never roll back by themselves."""

    assertRolledBackToPrev = AutomaticRollback.assertRolledBackToPrev
    WEB_FAILS = (rf"web-smoke\.sh .* {NEW}$", 1, "")

    def assertKept(self, failed):
        self.assertNotCalled(r"stop app worker mcp|alembic downgrade")
        self.assertNotCalled(UP_PREV)
        self.assertNotIn("ROLLED BACK", self.out)
        # the pointers move as after a passing deploy: make rollback goes back to PREV
        moved = self.calls[self.assertCalled(rf"'{NEW}' > CURRENT\.tmp")]
        self.assertIn(f"'{PREV}' > PREVIOUS.tmp", moved)
        self.assertIn(f"NEW RELEASE KEPT: bss-app:{NEW} serves; failed: {failed}", self.out)
        self.assertIn(f"to go back to {PREV}: make rollback", self.out)
        record = (self.repo / ".deployed").read_text()
        self.assertIn(f"tag={NEW}\n", record)
        self.assertIn("checks=failed-kept\n", record)
        self.assertIn(f"failed_checks={failed}\n", record)

    def test_without_a_terminal_the_release_is_kept_and_every_check_runs(self):
        rules = [self.WEB_FAILS, (r"mcp-smoke\.sh", 1, "")]
        rules += self.deployed_rules(self.base_rules())
        self.assertEqual(self.run_deploy(rules), 1, self.out)
        self.assertIn("No terminal to ask on: keeping the new release", self.out)
        self.assertNotIn("[k]eep", self.out)
        # both failures, and the checks after them still ran
        web = self.assertCalled(rf"web-smoke\.sh .* {NEW}$")
        self.assertCalled(r"mcp-oauth-smoke\.py", web)
        self.assertRegex(self.out, r"FAILED +web-smoke +web smoke test failed")
        self.assertRegex(self.out, r"FAILED +mcp-smoke +MCP smoke test failed")
        self.assertIn(f"Running:  bss-app:{NEW} (commit {self.commit()}, alembic 0001)", self.out)
        self.assertIn(
            f"Rollback: to bss-app:{PREV} (commit {PREV}full), no schema change", self.out
        )
        self.assertKept("web-smoke mcp-smoke")

    def test_an_unhealthy_release_skips_the_smokes_and_is_kept(self):
        rules = NEW_UNHEALTHY + self.base_rules()
        self.assertEqual(self.run_deploy(rules), 1, self.out)
        self.assertNotCalled(r"> DEPLOYED\.tmp|web-smoke|mcp-smoke|healthz")
        self.assertRegex(self.out, r"FAILED +health +containers did not become healthy")
        self.assertRegex(self.out, r"SKIPPED +oauth-smoke +the health check failed")
        self.assertKept(
            "health deployed healthz billing-status web-sync web-smoke mcp-smoke oauth-smoke"
        )

    def test_keep_by_answer(self):
        rules = [self.WEB_FAILS] + self.deployed_rules(self.base_rules())
        self.assertEqual(self.run_deploy(rules, answers="k\n"), 1, self.out)
        self.assertIn(
            f"[k]eep the new release / [r]etry the failed checks / roll [b]ack to {PREV} "
            "(no schema change)?",
            self.out,
        )
        self.assertKept("web-smoke")

    def test_keep_shows_in_make_deployed(self):
        rules = [self.WEB_FAILS] + self.deployed_rules(self.base_rules())
        self.assertEqual(self.run_deploy(rules, answers="k\n"), 1, self.out)
        self.assertIn(
            "kept although checks failed: web-smoke - make rollback goes back",
            self.make_deployed(),
        )

    def test_retry_runs_the_failed_checks_again(self):
        rules = [(rf"web-smoke\.sh .* {NEW}$", "1 ||| 0", "")]
        rules += self.deployed_rules(self.base_rules())
        self.assertEqual(self.run_deploy(rules, answers="r\n"), 0, self.out)
        self.assertIn("Retrying the checks that did not pass: web-smoke", self.out)
        self.assertEqual(
            len([c for c in self.calls if re.search(rf"web-smoke\.sh .* {NEW}$", c)]), 2
        )
        # the checks that passed are not run again
        self.assertEqual(len([c for c in self.calls if re.search(r"mcp-smoke\.sh", c)]), 1)
        self.assertNotCalled(r"stop app worker mcp")
        self.assertIn("checks=passed\n", (self.repo / ".deployed").read_text())

    def test_retry_that_fails_again_asks_again(self):
        rules = [self.WEB_FAILS] + self.deployed_rules(self.base_rules())
        self.assertEqual(self.run_deploy(rules, answers="r\nk\n"), 1, self.out)
        self.assertEqual(self.out.count("[k]eep the new release"), 2, self.out)
        self.assertKept("web-smoke")

    def test_rollback_by_answer_after_an_invalid_one(self):
        rules = [self.WEB_FAILS, (r"cat bss/DEPLOYED", 0, f"{self.commit()} ||| {PREV}full")]
        rules += self.base_rules()
        self.assertEqual(self.run_deploy(rules, answers="x\nb\n"), 1, self.out)
        self.assertIn("Please answer k, r or b.", self.out)
        self.assertRolledBackToPrev()
        self.assertIn("the failure was: web smoke test failed", self.out)

    def test_the_environment_keep_overrides_the_terminal(self):
        rules = [self.WEB_FAILS] + self.deployed_rules(self.base_rules())
        code = self.run_deploy(rules, env={"BSS_DEPLOY_ON_FAILURE": "keep"}, answers="b\n")
        self.assertEqual(code, 1, self.out)
        self.assertNotIn("[k]eep", self.out)
        self.assertKept("web-smoke")

    def test_without_a_previous_release_rollback_is_not_offered(self):
        rules = [self.WEB_FAILS, (r"cat bss/CURRENT", 1, ""), (r"cat bss/PREVIOUS", 1, "")]
        rules += self.deployed_rules(self.base_rules())
        self.assertEqual(self.run_deploy(rules, answers="b\nk\n"), 1, self.out)
        self.assertIn("[k]eep the new release / [r]etry the failed checks?", self.out)
        self.assertIn("Please answer k, r.", self.out)
        self.assertIn("Rollback: not possible", self.out)
        self.assertIn("no previous release to go back to", self.out)
        self.assertNotCalled(r"stop app worker mcp")


class ManualRollback(DeployHarness):
    def manual_rules(self, **kw):
        # the server runs prev123 (CURRENT) and keeps old0000 (PREVIOUS)
        return [(r"cat bss/DEPLOYED", 0, f"{OLD}full")] + self.base_rules(**kw)

    def test_6_no_previous_release(self):
        rules = [(r"cat bss/PREVIOUS", 1, "")] + self.manual_rules()
        self.assertEqual(self.run_deploy(rules, "--rollback"), 1, self.out)
        self.assertIn("cannot roll back: no previous release", self.out)
        self.assertNotCalled(r" up -d")
        self.assertNotCalled(r"stop app worker mcp")

    def test_6b_previous_image_missing(self):
        rules = [(rf"docker image inspect {re.escape('bss-app')}:{OLD}", 1, "")]
        rules += self.manual_rules()
        self.assertEqual(self.run_deploy(rules, "--rollback"), 1, self.out)
        self.assertIn("cannot roll back: no previous release", self.out)
        self.assertNotCalled(r" up -d")

    def test_7_manual_rollback_succeeds(self):
        self.assertEqual(self.run_deploy(self.manual_rules(), "--rollback"), 0, self.out)
        stop = self.assertCalled(rf"TAG={PREV} .* stop app worker mcp")
        self.assertCalled(rf"TAG={OLD} .* up -d", stop)
        self.assertCalled(rf"'{OLD}' > CURRENT\.tmp", stop)
        self.assertCalled(r"rm -f PREVIOUS", stop)
        self.assertNotCalled(r"docker build|alembic upgrade|mcp-oauth-smoke")
        self.assertCalled(rf"web-smoke\.sh .* {OLD}$")
        record = (self.repo / ".deployed").read_text()
        self.assertIn(f"commit={OLD}full\n", record)
        self.assertIn(f"tag={OLD}\n", record)
        self.assertIn("checks=rolled-back\n", record)
        self.assertIn(f"rolled_back_from={PREV}\n", record)

    def test_8_dry_run_changes_nothing(self):
        rules = self.manual_rules(cur_rev="0041", prev_rev="0040")
        code = self.run_deploy(rules, "--rollback", env={"DRY_RUN": "1"})
        self.assertEqual(code, 0, self.out)
        self.assertIn(PREV, self.out)
        self.assertIn(OLD, self.out)
        self.assertIn("schema downgrade: yes", self.out)
        for pattern in (r" up -d", r"\bstop\b", r"downgrade", r"\bmv\b", r"\brm\b", r"> \w"):
            remote = [
                c for c in self.calls if c.startswith(("ssh", "rsync")) and "--dry-run" not in c
            ]
            self.assertFalse(
                [c for c in remote if re.search(pattern, c)], f"mutating call {pattern!r}"
            )
        self.assertFalse((self.repo / ".deployed").exists())

    def test_make_deployed_reads_a_rolled_back_record(self):
        self.assertEqual(self.run_deploy(self.manual_rules(), "--rollback"), 0, self.out)
        self.assertIn(f"rolled back from {PREV}", self.make_deployed())


class Retention(DeployHarness):
    def test_9_image_prune_keeps_current_and_previous(self):
        tags = [NEW, "aaa1111", "bbb2222", "ccc3333", PREV, "ddd4444", OLD, "<none>"]
        images = "\\n".join(
            f"bss-app:{tag} id{tag.strip('<>')} 2026-11-{8 - n:02d} 10:00:00 +0000 UTC"
            for n, tag in enumerate(tags)
        )
        rules = [
            (r"docker images", 0, images),
            (r"ls bss/releases", 0, f"{NEW}\\n{PREV}\\n{OLD}\\naaa1111"),
        ]
        rules += self.deployed_rules(self.base_rules())
        self.assertEqual(self.run_deploy(rules), 0, self.out)
        rmi = self.calls[self.assertCalled(r"docker rmi")]
        self.assertIn("bss-app:ccc3333", rmi)
        self.assertIn("bss-app:ddd4444", rmi)
        self.assertIn(f"bss-app:{OLD}", rmi)  # neither CURRENT nor PREVIOUS any more
        self.assertIn("idnone", rmi)  # a dangling image goes by its ID
        for kept in (NEW, PREV, "aaa1111", "bbb2222"):
            self.assertNotIn(f"bss-app:{kept}", rmi)
        # pointers moved: PREVIOUS = the old CURRENT, CURRENT = the new tag
        moved = self.calls[self.assertCalled(r"> CURRENT\.tmp")]
        self.assertIn(f"'{PREV}' > PREVIOUS.tmp", moved)
        self.assertIn(f"'{NEW}' > CURRENT.tmp", moved)
        rm = self.calls[self.assertCalled(r"rm -rf")]
        self.assertIn(f"releases/{OLD}", rm)
        self.assertIn("releases/aaa1111", rm)
        self.assertNotIn(f"releases/{NEW}", rm)
        self.assertNotIn(f"releases/{PREV}", rm)
        self.assertIn("checks=passed", (self.repo / ".deployed").read_text())

    def test_redeploying_current_keeps_previous(self):
        rules = self.deployed_rules(self.base_rules(current=NEW, previous=PREV))
        self.assertEqual(self.run_deploy(rules), 0, self.out)
        self.assertNotCalled(r"> PREVIOUS\.tmp|rm -f PREVIOUS")
        self.assertCalled(rf"'{NEW}' > CURRENT\.tmp")

    def test_release_dir_is_stored_before_the_new_release_starts(self):
        rules = self.deployed_rules(self.base_rules())
        self.assertEqual(self.run_deploy(rules), 0, self.out)
        env = self.assertCalled(
            rf"tag={NEW}\\ncommit=\w+\\nalembic_rev=0001\\ndeployed_at=.* > release\.env\.tmp"
        )
        self.assertLess(env, self.index(UP_NEW))
        self.assertCalled(
            rf"rsync .*compose\.yaml compose\.prod\.yaml vps-test:bss/releases/{NEW}/"
        )
        self.assertCalled(rf"rsync .*frontend/dist/ vps-test:bss/releases/{NEW}/web/")
        self.assertBefore(
            rf"rsync -a --exclude index\.html releases/{NEW}/web/ web/",
            rf"rsync -a releases/{NEW}/web/index\.html web/index\.html",
        )

    def test_10_bootstrap_records_the_running_release(self):
        rules = [
            # missing until the bootstrap writes it
            (r"cat bss/CURRENT", 1, " ||| old123"),
            (r"cat bss/PREVIOUS", 1, ""),
            (r"docker ps -q --filter label=com\.docker\.compose\.project=bss", 0, "cidold"),
            (r"docker inspect -f '\{\{\.Config\.Image\}\}' cidold", 0, "bss-app:old123"),
            (r"exec -T app alembic current", 0, "0001 (head)"),
        ]
        rules += self.deployed_rules(self.base_rules())
        # bootstrap reads DEPLOYED before the deploy writes it; the same rule serves both
        self.assertEqual(self.run_deploy(rules), 0, self.out)
        made = self.assertCalled(r"mkdir -p releases/old123")
        bootstrap = self.calls[made]
        self.assertIn("cp compose.yaml compose.prod.yaml releases/old123/", bootstrap)
        self.assertIn("alembic_rev=0001", bootstrap)
        cur = self.assertCalled(r"'old123' > CURRENT\.tmp")
        self.assertLess(cur, self.index(UP_NEW))
        # before the new release's compose files replace the running one's in ~/bss
        self.assertLess(cur, self.assertCalled(COMPOSE_INTO_HOME))
        moved = self.calls[self.assertCalled(rf"'{NEW}' > CURRENT\.tmp")]
        self.assertIn("'old123' > PREVIOUS.tmp", moved)

    @unittest.skipUnless(shutil.which("rsync"), "needs rsync")
    def test_deploy_dry_run_lists_the_release_files_and_touches_no_server(self):
        (self.bin / "rsync").unlink()  # the real rsync, into a local scratch directory
        code = self.run_deploy(self.base_rules(), env={"DRY_RUN": "1"})
        self.assertEqual(code, 0, self.out)
        self.assertIn(f"releases/{NEW}/compose.yaml", self.out)
        self.assertIn(f"releases/{NEW}/web/index.html", self.out)
        self.assertIn(f"1 files under releases/{NEW}/web/assets/", self.out)
        self.assertNotIn(".env.smoke", self.out.replace(".env.smoke is not shipped", ""))
        self.assertFalse([c for c in self.calls if c.startswith("ssh")])

    def test_first_deploy_ever_says_no_rollback_is_possible(self):
        rules = [(r"cat bss/CURRENT", 1, ""), (r"cat bss/PREVIOUS", 1, "")]
        rules += self.deployed_rules(self.base_rules())
        self.assertEqual(self.run_deploy(rules), 0, self.out)
        self.assertIn("no rollback possible", self.out)
        moved = self.calls[self.assertCalled(rf"'{NEW}' > CURRENT\.tmp")]
        self.assertNotIn("PREVIOUS.tmp", moved)


# BSS_DEPLOY_DRILL / BSS_ROLLBACK_DRILL: the switches of the live rollback drill (#254).
FAIL_POINTS = [
    "health",
    "deployed",
    "healthz",
    "billing-status",
    "web-sync",
    "web-smoke",
    "mcp-smoke",
    "oauth-smoke",
]
REMOVE_ONEOFFS = r"label=com\.docker\.compose\.oneoff=True.*docker rm -f"


class EdgeSmoke(DeployHarness):
    def test_web_smoke_defaults_to_the_mcp_host_that_resolves(self):
        # vpn2811.duckdns.org stopped resolving (NXDOMAIN) and failed the fd7ee52 deploy
        # (#453); bss2811 reaches the same Caddy through the host's SNI router on 443.
        env = {k: v for k, v in CLEAN_ENV.items() if k not in ("WEB_URL", "MCP_URL")}
        with unittest.mock.patch.dict(CLEAN_ENV, env, clear=True):
            rules = self.deployed_rules(self.base_rules())
            self.assertEqual(self.run_deploy(rules), 0, self.out)
        self.assertCalled(rf"web-smoke\.sh https://bss2811\.duckdns\.org {NEW}$")
        self.assertCalled(r"mcp-smoke\.sh https://bss2811\.duckdns\.org caddy")
        self.assertNotIn("vpn2811", "\n".join(self.calls) + self.out)


class Drills(DeployHarness):
    assertRolledBackToPrev = AutomaticRollback.assertRolledBackToPrev

    def reset_counters(self):
        for counter in self.tmp.glob("rules.*"):
            counter.unlink()

    def test_no_drill_passes_no_drill_environment(self):
        rules = self.deployed_rules(self.base_rules())
        self.assertEqual(self.run_deploy(rules), 0, self.out)
        self.assertNotCalled(r"BSS_MIGRATION_DRILL|BSS_HEALTH_DRILL")
        self.assertCalled(r"run --rm --no-deps app alembic upgrade head")
        self.assertNotIn("!!!", self.out)

    def test_fail_migration_changes_nothing(self):
        rules = [(r"alembic upgrade head", 1, "drill: forced migration failure")]
        rules += self.base_rules()
        code = self.run_deploy(rules, env={"BSS_DEPLOY_DRILL": "fail-migration"})
        self.assertEqual(code, 1, self.out)
        self.assertIn("BSS_DEPLOY_DRILL=fail-migration", self.out)
        self.assertCalled(
            r"run --rm --no-deps -e BSS_MIGRATION_DRILL=fail app alembic upgrade head"
        )
        self.assertNotCalled(r" up -d|stop app worker mcp|alembic downgrade")
        self.assertNotCalled(r"> CURRENT\.tmp|> PREVIOUS\.tmp|rm -f PREVIOUS")
        self.assertIn(f"nothing changed on the server; {PREV} is still serving", self.out)

    def test_slow_migration_times_out_removes_the_oneoff_and_changes_nothing(self):
        rules = [(r"alembic upgrade head", 124, "")] + self.base_rules()
        code = self.run_deploy(rules, env={"BSS_DEPLOY_DRILL": "slow-migration"})
        self.assertEqual(code, 1, self.out)
        up = self.assertCalled(
            r"run --rm --no-deps -e BSS_MIGRATION_DRILL=slow app alembic upgrade"
        )
        self.assertCalled(REMOVE_ONEOFFS, up)
        self.assertNotCalled(r" up -d|stop app worker mcp|> CURRENT\.tmp")
        self.assertNotCalled(COMPOSE_INTO_HOME)
        self.assertIn("did not finish within 120s", self.out)
        self.assertIn(f"{PREV} is still serving", self.out)

    def test_unhealthy_starts_the_new_release_with_the_health_drill_and_rolls_back(self):
        rules = NEW_UNHEALTHY + [(r"cat bss/DEPLOYED", 0, f"{PREV}full")] + self.base_rules()
        code = self.run_deploy(rules, env={"BSS_DEPLOY_DRILL": "unhealthy", **ROLLBACK})
        self.assertEqual(code, 1, self.out)
        self.assertCalled(rf"&& BSS_HEALTH_DRILL=unhealthy IMAGE_NAME=bss-app TAG={NEW} .* up -d")
        self.assertRolledBackToPrev()
        prev_up = self.calls[self.assertCalled(UP_PREV)]
        self.assertNotIn("BSS_HEALTH_DRILL", prev_up)
        self.assertIn("containers did not become healthy", self.out)

    def test_every_fail_after_point_rolls_back_at_that_point(self):
        for point in FAIL_POINTS:
            with self.subTest(point=point):
                self.reset_counters()
                # DEPLOYED reads back the new commit, then (after the rollback) the previous one;
                # a failure at the health gate comes before the deploy's own read
                deployed = f"{PREV}full" if point == "health" else f"{self.commit()} ||| {PREV}full"
                rules = [(r"cat bss/DEPLOYED", 0, deployed)] + self.base_rules()
                env = {"BSS_DEPLOY_DRILL": f"fail-after-{point}", **ROLLBACK}
                code = self.run_deploy(rules, env=env)
                self.assertEqual(code, 1, self.out)
                self.assertIn("drill: forced failure after", self.out)
                self.assertIn(f"(BSS_DEPLOY_DRILL=fail-after-{point})", self.out)
                self.assertRolledBackToPrev()
                # the rollback's own smokes reuse the functions with the drill points
                self.assertCalled(rf"web-smoke\.sh .* {PREV}$", self.index(UP_PREV))

    def test_a_fail_point_fails_only_its_check_and_the_rest_still_run(self):
        # #625: every check after `up` runs; only a failed health gate skips the smokes
        for point in FAIL_POINTS:
            with self.subTest(point=point):
                self.reset_counters()
                rules = self.deployed_rules(self.base_rules())
                code = self.run_deploy(rules, env={"BSS_DEPLOY_DRILL": f"fail-after-{point}"})
                self.assertEqual(code, 1, self.out)
                self.assertRegex(self.out, rf"FAILED +{point} +drill: forced failure after")
                self.assertNotCalled(r"stop app worker mcp")
                record = (self.repo / ".deployed").read_text()
                if point == "health":
                    self.assertNotCalled(r"> DEPLOYED\.tmp|web-smoke|mcp-oauth-smoke")
                    self.assertIn("failed_checks=health deployed ", record)
                else:
                    self.assertCalled(r"mcp-oauth-smoke\.py")
                    self.assertIn(f"failed_checks={point}\n", record)

    def test_warn_prune_only_warns(self):
        rules = self.deployed_rules(self.base_rules())
        code = self.run_deploy(rules, env={"BSS_DEPLOY_DRILL": "warn-prune"})
        self.assertEqual(code, 0, self.out)
        self.assertEqual(self.out.count("WARNING: pruning"), 3, self.out)
        self.assertNotCalled(r"prune-smoke-clients|docker images|docker rmi|ls bss/releases|rm -rf")
        moved = self.calls[self.assertCalled(r"> CURRENT\.tmp")]
        self.assertIn(f"'{PREV}' > PREVIOUS.tmp", moved)
        self.assertIn("checks=passed", (self.repo / ".deployed").read_text())
        self.assertNotIn("ROLLED BACK", self.out)

    def test_drill_values_are_checked_before_anything_runs(self):
        cases = [
            ({"BSS_DEPLOY_DRILL": "nonsense"}, (), "unknown BSS_DEPLOY_DRILL=nonsense"),
            (
                {"BSS_DEPLOY_DRILL": "fail-after-lunch"},
                (),
                "unknown BSS_DEPLOY_DRILL=fail-after-lunch",
            ),
            ({"BSS_DEPLOY_DRILL": "unhealthy"}, ("--rollback",), "applies to a deploy"),
            ({"BSS_ROLLBACK_DRILL": "slow-downgrade"}, (), "applies to --rollback"),
            ({"BSS_ROLLBACK_DRILL": "nonsense"}, ("--rollback",), "unknown BSS_ROLLBACK_DRILL"),
            ({"BSS_DEPLOY_ON_FAILURE": "ask"}, (), "unknown BSS_DEPLOY_ON_FAILURE=ask"),
            ({"BSS_DEPLOY_ON_FAILURE": "keep"}, ("--rollback",), "applies to a deploy"),
        ]
        for env, args, message in cases:
            with self.subTest(env=env, args=args):
                self.assertEqual(self.run_deploy(self.base_rules(), *args, env=env), 1, self.out)
                self.assertIn(message, self.out)
                self.assertFalse(
                    [c for c in self.calls if c.startswith(("ssh", "rsync", "docker"))]
                )


class RollbackDrill(DeployHarness):
    def test_slow_downgrade_refuses_and_keeps_the_current_release(self):
        rules = [(r"alembic downgrade", 124, ""), (r"cat bss/DEPLOYED", 0, f"{OLD}full")]
        rules += self.base_rules(cur_rev="0041", prev_rev="0040")
        code = self.run_deploy(rules, "--rollback", env={"BSS_ROLLBACK_DRILL": "slow-downgrade"})
        self.assertEqual(code, 1, self.out)
        self.assertIn("BSS_ROLLBACK_DRILL=slow-downgrade", self.out)
        down = self.assertCalled(
            rf"TAG={PREV} .* run --rm --no-deps -e BSS_MIGRATION_DRILL=slow "
            r"app alembic downgrade 0040"
        )
        self.assertCalled(REMOVE_ONEOFFS, down)
        self.assertCalled(rf"TAG={PREV} .* up -d", down)
        self.assertNotCalled(rf"TAG={OLD} .* up -d")
        self.assertNotCalled(r"> CURRENT\.tmp|rm -f PREVIOUS")
        self.assertIn("ROLLBACK REFUSED", self.out)
        self.assertIn("did not finish within 120s and was rolled back", self.out)
        self.assertNotIn("would lose data", self.out)

    def test_manual_rollback_without_the_drill_passes_no_drill_environment(self):
        rules = [(r"cat bss/DEPLOYED", 0, f"{OLD}full")]
        rules += self.base_rules(cur_rev="0041", prev_rev="0040")
        self.assertEqual(self.run_deploy(rules, "--rollback"), 0, self.out)
        self.assertCalled(r"run --rm --no-deps app alembic downgrade 0040")
        self.assertNotCalled(r"BSS_MIGRATION_DRILL")


if __name__ == "__main__":
    unittest.main()
