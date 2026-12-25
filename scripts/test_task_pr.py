"""Task PR integration with real disposable Git and fake GitHub; no real mutations."""

import contextlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import full_suite
import task_pr
import task_telemetry
from task_runtime import InvalidRuntime
from test_task_git import GitTests


class PrTests(unittest.TestCase):
    call = GitTests.call
    write_metadata = GitTests.write_metadata
    runtime_setup = GitTests.runtime_setup
    quality_setup = GitTests.quality_setup
    git_setup = GitTests.setUp

    def setUp(self):
        self.git_setup()
        self.head = self.call(["git", "rev-parse", "HEAD"]).stdout.strip()
        # The full suite passed at the fixture's head (full_suite.RECORD, ignored as in the
        # repository); the full-suite tests take it away or move the head.
        exclude = (
            self.work / self.call(["git", "rev-parse", "--git-path", "info/exclude"]).stdout.strip()
        )
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a") as output:
            output.write(".testmon/\n")
        self.record = self.work / full_suite.RECORD
        self.record.parent.mkdir()
        tree = self.call(["git", "rev-parse", "HEAD^{tree}"]).stdout.strip()
        self.record.write_text(json.dumps({"head": self.head, "tree": tree}))
        self.pr = {
            "number": 123,
            "url": "https://github.com/altharmz/bss/pull/123",
            "state": "OPEN",
            "body": "A focused change.\n\nFixes #77\n",
            "baseRefName": "master",
            "headRefName": self.task,
            "headRefOid": self.head,
            "isCrossRepository": False,
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "reviewDecision": "",
            "labels": [],
            "statusCheckRollup": [
                {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"}
            ],
            "changedFiles": 1,
        }
        self.fixture = self.base / "github.json"
        self.state = {
            "pr": self.pr,
            "issue": {"number": 77, "state": "OPEN", "labels": []},
            "files": [[{"filename": "scripts/task_pr.py"}]],
            "behind": 0,
        }
        self.env["BSS_TEST_GITHUB"] = str(self.fixture)
        fake = self.bin / "gh"
        fake.write_text(
            "#!/usr/bin/env python3\n"
            "import json,os,sys\n"
            "from pathlib import Path\n"
            "p=Path(os.environ['BSS_TEST_GITHUB']); d=json.loads(p.read_text()); a=sys.argv[1:]\n"
            "assert '--repo' in a or a[0]=='api'\n"
            "if a[:2]==['issue','view']: out=d['issue']\n"
            "elif a[:2]==['pr','list']: out=[{'number':123}] if d['pr'] else []\n"
            "elif a[:2]==['pr','view']: out=d['pr']\n"
            "elif a[:2]==['pr','create']:\n"
            " if d.get('fail_create'): print('private API error',file=sys.stderr); sys.exit(1)\n"
            " assert a[a.index('--base')+1]=='master'\n"
            " body=Path(a[a.index('--body-file')+1]).read_text()\n"
            " d['pr']=d['new_pr']; d['pr']['body']=body\n"
            " d['creates']=d.get('creates',0)+1; p.write_text(json.dumps(d)); sys.exit(0)\n"
            "elif '/files?' in a[-1]:\n"
            " print('\\n'.join(json.dumps(page) for page in d['files'])); sys.exit(0)\n"
            "elif '/issues?' in a[-1]: out=d.get('bugs',[])\n"
            "elif '/compare/master...' in a[-1]: out={'behind_by':d['behind']}\n"
            "elif a[-1].endswith('...master'):\n"
            " out={'files':d.get('incoming',[{'filename':'scripts/task_pr.py'}])}\n"
            "else: sys.exit(2)\n"
            "print(json.dumps(out))\n"
        )
        fake.chmod(0o755)

    def command(self, operation="check-pr", real_repository=False):
        self.fixture.write_text(json.dumps(self.state))
        before = os.getcwd()
        output, errors = io.StringIO(), io.StringIO()
        try:
            os.chdir(self.work)
            with (
                patch.dict(os.environ, self.env, clear=True),
                patch.object(sys, "argv", ["task_pr.py", operation]),
                contextlib.redirect_stdout(output),
                contextlib.redirect_stderr(errors),
                contextlib.ExitStack() as stack,
            ):
                # Production refuses local remotes. Only this fixture mapping is replaced;
                # publication itself uses real Git and normal hooks against our bare remote.
                if not real_repository:
                    stack.enter_context(patch.object(task_pr, "repository"))
                code = task_pr.main()
        finally:
            os.chdir(before)
        if operation == "create-pr":
            self.state = json.loads(self.fixture.read_text())
            if self.state["pr"] is not None:
                self.pr = self.state["pr"]
        return code, output.getvalue(), errors.getvalue()

    def outcome(self, expected, code):
        result, output, error = self.command()
        self.assertEqual(result, code, error)
        data = json.loads(output.splitlines()[-1])
        self.assertEqual(data["status"], expected)
        return data

    def test_green_and_telemetry_unavailable(self):
        docker = self.bin / "docker"
        docker.write_text("#!/bin/sh\necho private-telemetry-error >&2\nexit 1\n")
        data = self.outcome("ready", 0)
        self.assertEqual(data["ci"], "passed")
        code, _, error = self.command()
        self.assertEqual(code, 0)
        self.assertIn("event not recorded", error)
        self.assertNotIn("private-telemetry-error", error)

    def test_ci_states_and_missing(self):
        for status, conclusion, expected, code in (
            ("IN_PROGRESS", "", "pending", 2),
            ("COMPLETED", "FAILURE", "failed", 1),
            ("COMPLETED", "CANCELLED", "failed", 1),
        ):
            self.pr["statusCheckRollup"][0].update(status=status, conclusion=conclusion)
            self.outcome(expected, code)
        self.pr["statusCheckRollup"] = []
        self.outcome("pending", 2)
        self.state["pr"] = None
        self.outcome("missing", 1)

    def test_legacy_commit_status(self):
        self.pr["statusCheckRollup"] = [{"__typename": "StatusContext", "state": "ERROR"}]
        self.outcome("failed", 1)
        self.pr["statusCheckRollup"][0]["state"] = "SUCCESS"
        self.outcome("ready", 0)

    def test_mergeability_stale_draft_and_unknown(self):
        for field, value, expected, code in (
            ("mergeable", "CONFLICTING", "failed", 1),
            ("mergeable", "UNKNOWN", "pending", 2),
            ("mergeStateStatus", "BLOCKED", "blocked", 3),
            ("mergeStateStatus", "BEHIND", "pending", 2),
            ("isDraft", True, "pending", 2),
            ("headRefOid", "a" * 40, "pending", 2),
        ):
            old = self.pr[field]
            self.pr[field] = value
            self.outcome(expected, code)
            self.pr[field] = old
        self.state["behind"] = 1
        self.assertIn("base-behind", self.outcome("pending", 2)["reasons"])

    def test_behind_master_is_ready_when_nothing_is_shared(self):
        self.state["behind"] = 3
        self.state["incoming"] = [{"filename": "app/api/bills.py"}]
        data = self.outcome("ready", 0)
        self.assertEqual((data["base_behind"], data["reasons"]), (3, []))
        # A rename on master away from a path the PR changes is shared.
        self.state["incoming"] = [
            {"filename": "scripts/moved.py", "previous_filename": "scripts/task_pr.py"}
        ]
        data = self.outcome("pending", 2)
        self.assertEqual(data["reasons"], ["base-behind"])
        self.assertEqual(
            data["next_command"], "make sync-task, make push, then make check-pr WAIT=600"
        )

    def test_a_migration_on_each_side_or_an_unlisted_incoming_side_needs_a_sync(self):
        self.state["behind"] = 1
        self.state["files"] = [[{"filename": "alembic/versions/0081_task.py"}]]
        self.state["incoming"] = [{"filename": "alembic/versions/0081_master.py"}]
        self.assertIn("base-behind", self.outcome("pending", 2)["reasons"])
        self.state["files"] = [[{"filename": "docs/a.md"}]]
        self.state["incoming"] = [{"filename": f"f{n}.txt"} for n in range(300)]
        self.assertIn("base-behind", self.outcome("pending", 2)["reasons"])

    def test_review_and_human_policy(self):
        for decision in ("REVIEW_REQUIRED", "CHANGES_REQUESTED"):
            self.pr["reviewDecision"] = decision
            self.outcome("blocked", 3)
        self.pr["reviewDecision"] = "APPROVED"
        for filename in (
            "CLAUDE.md",
            "AGENTS.md",
            ".claude/settings.json",
            ".claude/hooks/guard.py",
            ".claude/hooks/guard-cases.txt",
            ".codex/hooks.json",
            ".codex/rules/commit.rules",
            ".github/workflows/ci.yml",
            "scripts/pre-commit.sh",
        ):
            with self.subTest(filename=filename):
                self.state["files"] = [[{"filename": filename}]]
                self.assertTrue(self.outcome("blocked", 3)["human_approval_required"])
        # Documentation and ordinary commands are not human-gated.
        for filename in (
            "docs/board.md",
            "docs/worktrees.md",
            ".claude/commands/continue.md",
            "scripts/pre-pre-commit.sh",
            "scripts/task_pr.py",
        ):
            with self.subTest(filename=filename):
                self.state["files"] = [[{"filename": filename}]]
                data = self.outcome("ready", 0)
                self.assertFalse(data["human_approval_required"])
        self.state["files"] = [[{"filename": "safe.txt"}]]
        for owner in (self.pr, self.state["issue"]):
            owner["labels"] = [{"name": "needs-human"}]
            self.outcome("blocked", 3)
            owner["labels"] = []

    def test_all_file_pages_and_incomplete_files(self):
        self.pr["changedFiles"] = 2
        self.state["files"].append([{"filename": "CLAUDE.md"}])
        self.outcome("blocked", 3)
        self.pr["changedFiles"] = 3
        self.assertEqual(self.command()[0], 1)

    def test_codex_guard_scripts_require_human(self):
        self.pr["reviewDecision"] = "APPROVED"
        for filename in (".codex/guard.sh", ".codex/patch-guard.sh"):
            with self.subTest(filename=filename):
                self.state["files"] = [[{"filename": filename}]]
                self.assertTrue(self.outcome("blocked", 3)["human_approval_required"])

    def test_rename_from_protected_path_requires_human(self):
        for previous in ("CLAUDE.md", ".claude/hooks/guard.py", ".codex/guard.sh"):
            with self.subTest(previous=previous):
                self.state["files"] = [
                    [{"filename": "archived/old-file.md", "previous_filename": previous}]
                ]
                self.assertTrue(self.outcome("blocked", 3)["human_approval_required"])

    def test_rename_into_an_unprotected_path_from_docs_is_not_gated(self):
        self.state["files"] = [[{"filename": "docs/b.md", "previous_filename": "docs/board.md"}]]
        self.assertFalse(self.outcome("ready", 0)["human_approval_required"])

    def test_unknown_host_closed_issue_and_incomplete_response(self):
        self.env["GH_HOST"] = "other.example"
        self.assertEqual(self.command()[0], 1)
        del self.env["GH_HOST"]
        self.state["issue"]["state"] = "CLOSED"
        self.assertEqual(self.command()[0], 1)
        self.state["issue"]["state"] = "OPEN"
        del self.pr["reviewDecision"]
        self.assertEqual(self.command()[0], 1)

    def test_conflicting_pr_refused_before_publication(self):
        for field, value in (
            ("baseRefName", "other"),
            ("headRefName", "other"),
            ("body", "Fixes #7"),
            ("state", "CLOSED"),
            ("isCrossRepository", True),
        ):
            old = self.pr[field]
            self.pr[field] = value
            self.assertEqual(self.command("create-pr")[0], 1)
            self.pr[field] = old
        refs = self.call(["git", "ls-remote", "--heads", "origin", self.task]).stdout
        self.assertEqual(refs, "")

    def test_unpublished_branch_created_then_idempotent(self):
        self.state["new_pr"] = self.pr.copy()
        self.state["pr"] = None
        code, output, error = self.command("create-pr")
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output.splitlines()[-1])["status"], "created")
        self.assertIn(self.task, self.call(["git", "ls-remote", "--heads", "origin"]).stdout)
        code, output, error = self.command("create-pr")
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output.splitlines()[-1])["status"], "existing")
        self.assertEqual(self.state["creates"], 1)

    def test_mutation_failure_is_inspectable_and_private(self):
        self.state.update(pr=None, new_pr=self.pr, fail_create=True)
        code, _, error = self.command("create-pr")
        self.assertEqual(code, 1)
        # The cause is named (command and exit status; gh's first stderr line passes the
        # shared sanitizer), so the failure is inspectable.
        self.assertIn("command gh pr", error)
        self.assertIn("exit 1", error)
        self.assertIn(self.task, self.call(["git", "ls-remote", "--heads", "origin"]).stdout)

    def test_unsafe_context_dirty_and_wrong_origin(self):
        self.assertEqual(self.command(real_repository=True)[0], 1)
        (self.work / "uncommitted").touch()
        self.assertEqual(self.command("create-pr")[0], 1)
        self.outcome("pending", 2)
        self.metadata["task_id"] = "issue-9-wrong"
        self.write_metadata()
        self.assertEqual(self.command()[0], 1)

    def test_pr_telemetry_is_bounded(self):
        statement = task_telemetry.event_sql(
            self.task, "check-pr", 3, 42, {}, pr_number=123, pr_status="blocked", ci_state="passed"
        )
        self.assertIn('"pr_number": 123', statement)
        for kwargs in (
            {"pr_number": True},
            {"pr_status": "private review"},
            {"ci_state": "arbitrary API payload"},
        ):
            with self.assertRaises(ValueError):
                task_telemetry.event_sql(self.task, "check-pr", 1, 1, {}, **kwargs)

    def test_next_command_for_every_status(self):
        self.assertEqual(self.outcome("ready", 0)["next_command"], "make merge-task")
        self.pr["statusCheckRollup"] = [{"__typename": "CheckRun", "status": "IN_PROGRESS"}]
        self.assertEqual(self.outcome("pending", 2)["next_command"], "make check-pr WAIT=600")
        self.pr["statusCheckRollup"] = [
            {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}
        ]
        self.assertIn("make push", self.outcome("failed", 1)["next_command"])
        self.state["pr"] = None
        self.assertEqual(self.outcome("missing", 1)["next_command"], "make create-pr")

    def test_human_gate_prints_the_ready_to_copy_approval_form(self):
        self.pr["labels"] = [{"name": "needs-human"}]
        data = self.outcome("blocked", 3)
        self.assertEqual(
            data["next_command"],
            f"Human approval needed for PR 123 at {self.head}; after approval: "
            f"make merge-task HUMAN_APPROVAL=123:{self.head}",
        )
        self.env["HUMAN_APPROVAL"] = f"123:{self.head}"
        data = self.outcome("ready", 0)
        self.assertEqual(data["next_command"], f"make merge-task HUMAN_APPROVAL=123:{self.head}")

    def test_approval_is_requested_only_when_nothing_else_is_left(self):
        # #197: approval asked at a head that base-behind then changed (#395).
        ask = "HUMAN_APPROVAL"
        for reasons, expected in (
            (["base-behind"], "make sync-task, make push, then make check-pr WAIT=600"),
            (["ci-pending"], "make check-pr WAIT=600"),
            (["uncommitted-changes"], "make commit, make push, then make check-pr WAIT=600"),
            (["head-mismatch"], "make push, then make check-pr WAIT=600"),
            (["mergeability-unknown"], "make check-pr WAIT=600"),
            (["merge-conflict"], None),
            (
                ["base-behind", "ci-pending"],
                "make sync-task, make push, then make check-pr WAIT=600",
            ),
            (["draft-pr"], "resolve draft-pr, then make check-pr"),
        ):
            for approval in (
                ["human-approval-required"],
                ["human-approval-required", "human-approval-mismatched"],
            ):
                with self.subTest(reasons=reasons, approval=approval):
                    status = "failed" if reasons == ["merge-conflict"] else "pending"
                    command = task_pr.next_command(
                        status, approval + reasons, 123, self.head, True, "missing"
                    )
                    self.assertNotIn(ask, command)
                    if expected:
                        self.assertEqual(command, expected)
        for approval in (
            ["human-approval-required"],
            ["human-approval-required", "human-approval-mismatched"],
        ):
            self.assertEqual(
                task_pr.next_command("blocked", approval, 123, self.head, True, "mismatched"),
                f"Human approval needed for PR 123 at {self.head}; after approval: "
                f"make merge-task HUMAN_APPROVAL=123:{self.head}",
            )

    def test_a_human_gated_pr_with_a_fix_due_is_pending_without_an_approval_request(self):
        self.pr["labels"] = [{"name": "needs-human"}]
        self.state["behind"] = 2
        self.state["incoming"] = [{"filename": "scripts/task_pr.py"}]
        data = self.outcome("pending", 2)
        self.assertEqual(data["reasons"], ["human-approval-required", "base-behind"])
        self.assertNotIn("HUMAN_APPROVAL", data["next_command"])
        self.state["behind"] = 0
        self.pr["statusCheckRollup"] = [{"__typename": "CheckRun", "status": "IN_PROGRESS"}]
        self.assertNotIn("HUMAN_APPROVAL", self.outcome("pending", 2)["next_command"])
        self.pr["statusCheckRollup"][0].update(status="COMPLETED", conclusion="SUCCESS")
        (self.work / "uncommitted").touch()
        self.assertNotIn("HUMAN_APPROVAL", self.outcome("pending", 2)["next_command"])
        (self.work / "uncommitted").unlink()
        # A review the human still owes stays a block, and still asks for no approval.
        self.pr["reviewDecision"] = "REVIEW_REQUIRED"
        self.assertNotIn("HUMAN_APPROVAL", self.outcome("blocked", 3)["next_command"])

    def test_the_full_suite_is_reported_and_never_blocks(self):
        self.assertEqual(self.outcome("ready", 0)["full_suite"], "not-required")
        self.state["files"] = [[{"filename": "alembic/versions/0090_x.py"}]]
        self.assertEqual(self.outcome("ready", 0)["full_suite"], "passed")
        self.record.unlink()
        # #882: the nightly run is the gate; a PR without a full run is ready
        data = self.outcome("ready", 0)
        self.assertEqual((data["full_suite"], data["reasons"]), ("missing", []))
        self.assertEqual(data["next_command"], "make merge-task")
        self.record.write_text(json.dumps({"head": self.head, "tree": "0" * 40}))
        self.assertEqual(self.outcome("ready", 0)["full_suite"], "missing")

    def test_a_red_master_takes_only_the_pr_that_fixes_it(self):
        self.state["bugs"] = [{"number": 9, "title": "Bills: a wrong total"}]
        self.assertIsNone(self.outcome("ready", 0)["nightly_issue"])
        self.state["bugs"].append({"number": 814, "title": "Nightly CI failed: 2026-12-21"})
        data = self.outcome("pending", 2)
        self.assertEqual((data["reasons"], data["nightly_issue"]), (["master-red"], 814))
        self.assertIn("fix master first", data["next_command"])
        for body, ready in (("Repairs #8140.", False), ("Reverts the cause of #814.", True)):
            self.pr["body"] = f"{body}\n\nFixes #77\n"
            self.outcome(*(("ready", 0) if ready else ("pending", 2)))
        # the task of the nightly issue itself
        self.pr["body"] = "A focused change.\n\nFixes #77\n"
        self.state["bugs"][1]["number"] = 77
        self.outcome("ready", 0)

    def test_wait_does_not_poll_for_a_local_step(self):
        for reasons in (["base-behind"], ["uncommitted-changes"]):
            with self.subTest(reasons=reasons):
                self.assertEqual(
                    self.wait([("pending", 2)] * 3, reasons=reasons), ("pending", 2, 1, 0)
                )
        self.assertEqual(
            self.wait([("pending", 2), ("ready", 0)], reasons=["base-behind", "ci-pending"]),
            ("ready", 0, 2, 1),
        )

    def master_commit(self, path, text):
        """A commit on origin's master, as another task's merge makes it."""
        clone = self.base / "other"
        self.call(["git", "clone", "-q", str(self.remote), str(clone)])
        (clone / path).parent.mkdir(parents=True, exist_ok=True)
        (clone / path).write_text(text)
        for args in (["add", path], ["commit", "-q", "-m", "master change"], ["push", "-q"]):
            self.call(
                ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-C", str(clone)]
                + args
            )

    def test_check_pr_of_an_old_branch_runs_masters_harness(self):
        # Master's scripts/task.py stands in for a newer harness: it says it ran.
        self.master_commit(
            "scripts/task.py",
            "import os, sys\n"
            "print('master harness', sys.argv[1:], os.environ.get('BSS_SCRIPTS_REEXEC'))\n"
            "sys.exit(5)\n",
        )
        result = self.call(["python3", "-B", str(Path(task_pr.__file__)), "check-pr"], check=False)
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertIn("running master's check-pr", result.stdout)
        self.assertIn("master harness ['check-pr'] 1", result.stdout)
        # merge-task too, through the same hand-over.
        finish = Path(task_pr.__file__).with_name("task_finish.py")
        result = self.call(["python3", "-B", str(finish), "merge-task"], check=False)
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertIn("master harness ['merge-task'] 1", result.stdout)

    def test_a_branch_that_changes_the_harness_keeps_its_own(self):
        self.master_commit("scripts/task.py", "import sys\nsys.exit(5)\n")
        (self.work / "scripts/own.py").write_text("")
        self.call(["git", "add", "scripts/own.py"])
        self.call(["git", "commit", "-q", "--no-verify", "-m", "own harness change"])
        self.pr["headRefOid"] = self.call(["git", "rev-parse", "HEAD"]).stdout.strip()
        result, output, error = self.command()
        self.assertEqual(result, 0, error)
        self.assertIn("running the branch's own", error)
        self.assertNotIn("running master's", output)

    def test_a_master_change_outside_the_harness_needs_no_hand_over(self):
        self.master_commit("docs/other.md", "text\n")
        result, output, error = self.command()
        self.assertEqual(result, 0, error)
        self.assertNotIn("master", output + error)

    def test_create_pr_points_at_check_pr(self):
        self.state["pr"] = None
        self.state["new_pr"] = self.pr.copy()
        _, output, error = self.command("create-pr")
        self.assertEqual(
            json.loads(output.splitlines()[-1])["next_command"], "make check-pr WAIT=600"
        )

    def wait(self, sequence, wait="600", reasons=("ci-pending",)):
        replies = [
            ({"status": status, "reasons": list(reasons)}, code) for status, code in sequence
        ]
        ticks = iter(range(0, 10_000, 20))
        with (
            patch.dict(os.environ, {"WAIT": wait}),
            patch.object(task_pr, "readiness", side_effect=replies) as polled,
            patch.object(task_pr.time, "sleep") as slept,
            patch.object(task_pr.time, "monotonic", side_effect=lambda: next(ticks)),
        ):
            outcome, code = task_pr.await_readiness(None, "task", {})
        return outcome["status"], code, polled.call_count, slept.call_count

    def test_wait_polls_pending_until_ready(self):
        self.assertEqual(
            self.wait([("pending", 2), ("pending", 2), ("ready", 0)]), ("ready", 0, 3, 2)
        )

    def test_wait_stops_at_failed_and_blocked(self):
        self.assertEqual(self.wait([("pending", 2), ("failed", 1)]), ("failed", 1, 2, 1))
        self.assertEqual(self.wait([("blocked", 3)]), ("blocked", 3, 1, 0))

    def test_wait_times_out_with_pending_status_2(self):
        status, code, polls, _ = self.wait([("pending", 2)] * 20, wait="60")
        self.assertEqual((status, code), ("pending", 2))
        self.assertLess(polls, 6)

    def test_wait_is_off_by_default_validated_and_capped(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(task_pr.wait_seconds(), 0)
        with patch.dict(os.environ, {"WAIT": "99999"}):
            self.assertEqual(task_pr.wait_seconds(), 1800)
        for bad in ("abc", "-5", "1.5"):
            with patch.dict(os.environ, {"WAIT": bad}), self.assertRaises(InvalidRuntime):
                task_pr.wait_seconds()
        self.assertEqual(self.wait([("pending", 2)], wait="0")[:3], ("pending", 2, 1))


del GitTests

if __name__ == "__main__":
    unittest.main()
