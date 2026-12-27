#!/usr/bin/env python3
"""scripts/hook_selection.py: the test runs the commit hook plans for the staged files."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import hook_selection

SCRIPT = Path(__file__).with_name("hook_selection.py")
UI_TESTS = (
    "tests/internal/test_ui_mcp_parity.py,tests/internal/test_ui_requests.py,"
    "tests/orders/test_order_error_codes.py,tests/orders/test_qualification.py"
)
USUAL = ["test-changed"]
WORKER_TESTS = ",".join(sorted(hook_selection.AREAS["app/worker/"]))
SPEC_TESTS = ",".join(sorted(hook_selection.AREAS["spec/"]))
RECORDED_HISTORY = "test-recorded MARKS=migration_history"
SCRIPT_SUITES = ("runtime-check", "deploy-check")
# A CI runner has no git identity, and a merge needs one even with --no-commit. The merge
# cases run without the developer's own, so a missing one fails here and not only in CI.
IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@t")
NO_IDENTITY = {
    "PATH": os.environ["PATH"],
    "HOME": "/nonexistent",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
}


def run(directory, *args):
    # Never with inherited GIT_* selectors: the commit hook runs this suite with GIT_DIR
    # set, which would select the hook's repository instead of the fixture's.
    selectors = subprocess.run(  # noqa: S603
        ["git", "rev-parse", "--local-env-vars"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    environment = {key: value for key, value in os.environ.items() if key not in selectors}
    return subprocess.run(  # noqa: S603
        list(args), cwd=directory, check=True, capture_output=True, text=True, env=environment
    ).stdout.strip()


class PlanTests(unittest.TestCase):
    def plan(self, *staged, digest="d1", stamp=None):
        return hook_selection.plan(list(staged), digest, stamp)

    def test_python_and_docs_get_the_affected_tests(self):
        self.assertEqual(self.plan("app/api/bills.py", "tests/test_x.py", "docs/ui.md"), USUAL)

    def test_ui_sources_get_only_the_tests_that_read_them(self):
        self.assertEqual(
            self.plan("frontend/src/screens/Bills.tsx", "frontend/src/api/bss.ts"),
            [f"test-files TESTS={UI_TESTS}"],
        )
        self.assertEqual(
            self.plan("frontend/src/api/bss.ts", "app/api/bills.py"),
            [*USUAL, f"test-files TESTS={UI_TESTS}"],
        )

    def test_the_scope_file_and_the_parity_script_get_only_their_readers(self):
        self.assertEqual(
            self.plan("docs/progress/scope.yaml", "scripts/ui_mcp_parity.py"),
            ["test-files TESTS=tests/internal/test_ui_mcp_parity.py,tests/mcp/test_mcp_tools.py"],
        )

    def test_what_no_backend_test_depends_on_plans_no_backend_test(self):
        for path in (
            "scripts/task_git.py",
            "scripts/pre-commit.sh",
            "docs/decisions/harness.yaml",
            "frontend/package.json",
            "frontend/srcs/x.ts",
            ".claude/hooks/guard.py",
            ".codex/hooks.json",
            ".github/workflows/ci.yml",
            "design-ref/a.png",
            "Makefile",
            "mk/lab.mk",
            "deploy/k3d/cluster.yaml",
            "deploy/k8s/base/api.yaml",
            "docker/web/nginx.conf",
            "README.md",
        ):
            with self.subTest(path):
                self.assertEqual(self.plan(path), [])
        self.assertEqual(self.plan(), [])

    def test_everything_else_is_backend(self):
        for path in (
            "app/api/bills.py",
            "bss_mcp/server.py",
            "tests/conftest.py",
            "tests/ops/test_seed.py",
            "alembic.ini",
            ".env.example",
            "app/README.md",
            "docs.py",
            "an/unknown/path",
        ):
            with self.subTest(path):
                self.assertEqual(self.plan(path, "scripts/task_git.py"), USUAL)

    def test_a_change_to_the_map_runs_every_mapped_test(self):
        every = sorted({test for tests in hook_selection.DATA.values() for test in tests})
        self.assertEqual(
            self.plan("scripts/hook_selection.py"), [*USUAL, "test-files TESTS=" + ",".join(every)]
        )

    def test_what_any_test_may_depend_on_gets_the_whole_suite(self):
        self.assertEqual(self.plan("pyproject.toml", "frontend/src/a.ts"), ["test-recorded"])

    def test_the_worker_and_the_specs_get_their_own_tests_not_the_whole_suite(self):
        # #882: testmon sees neither a worker subprocess nor a spec read as data
        self.assertEqual(
            self.plan("app/worker/run.py"), [*USUAL, f"test-files TESTS={WORKER_TESTS}"]
        )
        self.assertEqual(self.plan("spec/TMF620.json"), [*USUAL, f"test-files TESTS={SPEC_TESTS}"])
        for path in ("app/workers.py", "app/billing/worker/x.py", "specs/x.yaml"):
            with self.subTest(path):
                self.assertEqual(self.plan(path), USUAL)

    def test_a_file_whose_folder_runs_is_not_named_twice(self):
        # tests/internal and tests/mcp hold readers of the UI sources and the scope file
        self.assertEqual(
            self.plan("spec/TMF620.json", "frontend/src/a.ts"),
            [
                *USUAL,
                "test-files TESTS=tests/internal,tests/mcp,tests/orders/test_order_error_codes.py,"
                "tests/orders/test_order_states.py,tests/orders/test_qualification.py,"
                "tests/schema/test_enum_lock.py,tests/tmf",
            ],
        )

    def test_every_area_test_exists_and_every_worker_process_test_is_in_its_area(self):
        root = SCRIPT.parent.parent
        for tests in hook_selection.AREAS.values():
            for test in tests:
                self.assertTrue((root / test).exists(), test)
        # tests/builders/worker/worker_signals.py starts `python -m app.worker`
        starts = {
            path.relative_to(root).as_posix()
            for path in (root / "tests").rglob("test_*.py")
            if "worker_signals" in path.read_text()
        }
        self.assertTrue(starts)
        mapped = hook_selection.AREAS["app/worker/"]
        for test in starts:
            self.assertTrue(test.startswith("tests/worker/") or test in mapped, test)

    def test_the_migrations_pins_and_image_bring_the_migration_history_into_the_suite(self):
        for path in (
            "alembic/versions/0001.py",
            "alembic/env.py",
            "requirements-dev.txt",
            "constraints.txt",
            "Dockerfile",
            "compose.override.yaml",
        ):
            with self.subTest(path):
                self.assertEqual(
                    self.plan(path, "frontend/src/a.ts"),
                    ["test-recorded MARKS=migration_history"],
                )

    def test_the_seed_load_test_and_gap_probe_paths_run_the_slow_tests(self):
        for path in (
            "tests/seed.py",
            "tests/tmf_gaps.py",
            "tests/tmf-gaps.txt",
            "loadtest/seed.py",
            "app/integrations/network/usage_load.py",
        ):
            with self.subTest(path):
                self.assertEqual(self.plan(path), ["test-marked MARKS=slow", "test-changed"])

    def test_the_whole_suite_takes_every_mark_the_change_brings_back(self):
        self.assertEqual(
            self.plan("alembic/versions/0001.py", "tests/seed.py"),
            ["test-recorded MARKS=migration_history,slow"],
        )
        self.assertEqual(
            self.plan("pyproject.toml", "loadtest/seed.py"), ["test-recorded MARKS=slow"]
        )

    def test_other_paths_bring_no_marked_test_back(self):
        for path in (
            "app/billing.py",
            "tests/ops/test_seed.py",
            "tests/conftest.py",
            "alembic.ini",
        ):
            with self.subTest(path):
                self.assertNotIn("MARKS", " ".join(self.plan(path)))

    def test_every_migration_history_path_calls_for_the_whole_suite(self):
        # so a retry on content the whole suite ran on (the stamp) owes it no second run
        for path in ("alembic/a.py", "requirements.txt", "constraints-x.txt", "Dockerfile"):
            with self.subTest(path):
                self.assertTrue(hook_selection.MARKED["migration_history"].search(path))
                self.assertTrue(hook_selection.FULL.search(path))

    def test_a_retry_on_the_content_the_suite_ran_on_is_incremental(self):
        self.assertEqual(self.plan("alembic/versions/0001.py", stamp="d1"), USUAL)
        self.assertEqual(
            self.plan("alembic/versions/0001.py", "tests/seed.py", stamp="d1"),
            ["test-marked MARKS=slow", "test-changed"],
        )
        self.assertEqual(
            self.plan("alembic/versions/0001.py", "frontend/src/a.ts", stamp="d1"),
            [*USUAL, f"test-files TESTS={UI_TESTS}"],
        )

    def test_another_content_or_no_stamp_is_the_whole_suite_again(self):
        self.assertEqual(self.plan("alembic/versions/0001.py", stamp="d0"), [RECORDED_HISTORY])
        self.assertEqual(self.plan("alembic/versions/0001.py", stamp=None), [RECORDED_HISTORY])

    def test_a_full_run_on_the_staged_tree_leaves_only_the_marks_it_left_out(self):
        # #476: `make test` (or the hook's own whole-suite run) passed on exactly this
        # content, so no affected, data-reader or whole-suite run is planned.
        def covered(*staged, stamp=None):
            return hook_selection.plan(list(staged), "d1", stamp, covered=True)

        for staged in (
            ("app/api/bills.py", "tests/test_x.py"),
            ("frontend/src/a.ts", "scripts/hook_selection.py"),
            ("spec/TMF620.json", "app/worker/loop.py"),
        ):
            with self.subTest(staged=staged):
                self.assertEqual(covered(*staged), [])
        self.assertEqual(
            covered("alembic/versions/0001.py", "tests/seed.py", stamp="d1"),
            ["test-marked MARKS=migration_history,slow"],
        )

    def test_the_import_check_follows_the_code_and_what_any_import_may_depend_on(self):
        for path in ("app/auth.py", "bss_mcp/main.py", "spec/TMF620.json", "requirements.txt"):
            with self.subTest(path=path):
                self.assertTrue(hook_selection.imports(["docs/a.md", path]))
        for path in ("tests/test_x.py", "docs/a.md", "scripts/task.py", "frontend/src/a.ts"):
            with self.subTest(path=path):
                self.assertFalse(hook_selection.imports([path]))

    def test_data_key(self):
        self.assertEqual(hook_selection.data_key("frontend/src/a/b.ts"), "frontend/src/")
        self.assertEqual(hook_selection.data_key("frontend/src"), "frontend/src/")
        self.assertEqual(
            hook_selection.data_key("docs/progress/scope.yaml"), "docs/progress/scope.yaml"
        )
        self.assertIsNone(hook_selection.data_key("docs/progress/scope.yaml.bak"))
        self.assertIsNone(hook_selection.data_key("frontend/e2e/a.ts"))


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        run(self.repo, "git", "init", "-q")
        self.write("alembic/versions/0001.py", "one\n")
        self.write("app/main.py", "app\n")
        self.write("frontend/src/a.ts", "a\n")
        self.write(".gitignore", ".testmon/\n")
        run(self.repo, "git", "add", "-A")

    def write(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def script(self, *command):
        return run(self.repo, sys.executable, "-B", str(SCRIPT), *command)

    def test_the_digest_follows_only_the_full_suite_files_in_the_index(self):
        first = self.script("digest")
        self.write("app/main.py", "changed\n")
        self.write("frontend/src/a.ts", "changed\n")
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.script("digest"), first)
        self.write("alembic/versions/0001.py", "two\n")
        self.assertEqual(self.script("digest"), first)  # not staged: not in the index
        run(self.repo, "git", "add", "-A")
        self.assertNotEqual(self.script("digest"), first)
        self.write("alembic/versions/0001.py", "one\n")
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.script("digest"), first)

    def test_the_plan_reads_the_staged_files_and_the_stamp(self):
        self.assertEqual(self.script("plan"), RECORDED_HISTORY)
        self.write(".testmon/full-suite", "")  # a suite that did not run to its end
        self.assertEqual(self.script("plan"), RECORDED_HISTORY)
        self.write(".testmon/full-suite", self.script("digest") + "\n")
        self.assertEqual(self.script("plan"), f"test-changed\ntest-files TESTS={UI_TESTS}")
        self.write("alembic/versions/0001.py", "fixed\n")
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.script("plan"), RECORDED_HISTORY)
        self.assertEqual(self.script("plan", "covered"), "test-marked MARKS=migration_history")

    def test_imports_reads_the_staged_files(self):
        self.assertEqual(self.script("imports"), "run")
        run(self.repo, "git", *IDENTITY, "commit", "-q", "-m", "base")
        self.assertEqual(self.script("imports"), "none")
        self.write("frontend/src/a.ts", "b\n")
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.script("imports"), "none")
        self.write("app/main.py", "changed\n")
        self.assertEqual(self.script("imports"), "none")  # not staged
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.script("imports"), "run")


class MergeTests(unittest.TestCase):
    """A merge commit: the choices follow the task's own side, not what comes in (#366)."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        run(self.repo, "git", "init", "-q", "-b", "master")
        self.write("app/main.py", "one\ntwo\nthree\n")
        self.write("docs/x.md", "docs\n")
        self.write(".gitignore", ".testmon/\n")
        self.commit("base")
        run(self.repo, "git", "checkout", "-q", "-b", "task")

    write = RepositoryTests.write
    script = RepositoryTests.script

    def commit(self, message):
        run(self.repo, "git", "add", "-A")
        run(self.repo, "git", *IDENTITY, "commit", "-qm", message)

    def incoming(self, **files):
        """`master` moves on with a migration and the given files."""
        run(self.repo, "git", "checkout", "-q", "master")
        self.write("alembic/versions/0002.py", "two\n")
        for path, text in files.items():
            self.write(path, text)
        self.commit("incoming")
        run(self.repo, "git", "checkout", "-q", "task")

    def merge(self):
        return subprocess.run(  # noqa: S603
            ["git", *IDENTITY, "merge", "-q", "--no-ff", "--no-commit", "master"],  # noqa: S607
            cwd=self.repo,
            capture_output=True,
            check=False,
            env=NO_IDENTITY,
        ).returncode

    def test_what_only_comes_in_is_left_out(self):
        self.incoming()
        self.write("docs/x.md", "the task's docs\n")
        self.commit("task")
        self.assertEqual(self.merge(), 0)
        staged = run(self.repo, "git", "diff", "--cached", "--name-only")
        self.assertEqual(staged, "alembic/versions/0002.py")
        self.assertEqual(self.script("paths"), "docs/x.md")
        self.assertEqual(self.script("plan"), "")  # no backend test for the incoming code

    def test_a_backend_change_of_the_task_runs_the_usual_plan_on_a_merge(self):
        self.incoming()
        self.write("app/main.py", "one\ntwo\nthree\nfour\n")
        self.commit("task")
        self.assertEqual(self.merge(), 0)
        self.assertEqual(self.script("plan"), "test-changed")

    def test_the_tasks_own_side_still_calls_for_the_whole_suite(self):
        self.incoming()
        self.write("alembic/versions/0009.py", "worker\n")
        self.commit("task")
        self.assertEqual(self.merge(), 0)
        self.assertEqual(self.script("paths"), "alembic/versions/0009.py")
        self.assertEqual(self.script("plan"), RECORDED_HISTORY)

    def stamp(self):
        """The whole suite ran to its end on the index as it is (make test-recorded)."""
        self.write(".testmon/full-suite", self.script("digest") + "\n")

    def test_a_merge_does_not_repeat_the_whole_suite_for_the_tasks_own_full_files(self):
        self.write("alembic/versions/0009.py", "worker\n")
        self.commit("task")
        self.stamp()  # the task commit's own whole-suite run
        self.incoming()  # a migration comes in: the FULL digest changes
        self.assertEqual(self.merge(), 0)
        self.assertEqual(self.script("paths"), "alembic/versions/0009.py")
        self.assertEqual(self.script("plan"), "test-changed")

    def test_a_full_file_both_sides_changed_runs_the_whole_suite(self):
        self.write("alembic/x.py", "a\nb\nc\nd\ne\n")
        self.commit("task: the migration")
        run(self.repo, "git", "checkout", "-q", "master")
        run(self.repo, "git", *IDENTITY, "merge", "-q", "task")
        run(self.repo, "git", "checkout", "-q", "task")
        self.write("alembic/x.py", "task\nb\nc\nd\ne\n")
        self.commit("task: line one")
        self.stamp()
        self.incoming(**{"alembic/x.py": "a\nb\nc\nd\nmaster\n"})  # merges cleanly
        self.assertEqual(self.merge(), 0)
        self.assertEqual(self.script("paths"), "alembic/x.py")
        self.assertEqual(self.script("plan"), RECORDED_HISTORY)

    def test_without_a_stamp_for_the_task_side_a_merge_runs_the_whole_suite(self):
        self.write("alembic/versions/0009.py", "worker\n")
        self.commit("task")
        self.write(".testmon/full-suite", "an older content\n")
        self.incoming()
        self.assertEqual(self.merge(), 0)
        self.assertEqual(self.script("plan"), RECORDED_HISTORY)

    def test_a_conflict_resolved_by_hand_is_included(self):
        self.incoming(**{"app/main.py": "one\nmaster\nthree\n"})
        self.write("app/main.py", "one\ntask\nthree\n")
        self.commit("task")
        self.assertEqual(self.merge(), 1)
        self.write("app/main.py", "one\nboth\nthree\n")
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.script("paths"), "app/main.py")

    def test_without_a_merge_the_staged_paths_are_the_selection(self):
        self.incoming()
        self.write("docs/x.md", "the task's docs\n")
        self.commit("task")
        self.assertEqual(self.script("paths"), "")
        self.write("alembic/versions/0003.py", "three\n")
        self.write("docs/y.md", "more\n")
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.script("paths"), "alembic/versions/0003.py\ndocs/y.md")
        self.assertEqual(self.script("plan"), RECORDED_HISTORY)


class SuiteStampTests(unittest.TestCase):
    """A script suite the hook runs by path, and the stamp of a run that passed (#366)."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        run(self.repo, "git", "init", "-q")
        self.write("scripts/task.py", "one\n")
        self.write("scripts/deploy.sh", "one\n")
        self.write("app/main.py", "app\n")
        self.write(".gitignore", ".testmon/\n")
        run(self.repo, "git", "add", "-A")

    write = RepositoryTests.write

    def script(self, *command):
        return run(self.repo, sys.executable, "-B", str(SCRIPT), *command)

    def states(self, *targets):
        return [self.script("suite", target) for target in targets or SCRIPT_SUITES]

    def test_a_suite_runs_until_it_passed_on_exactly_this_content(self):
        self.assertEqual(self.states(), ["run", "run"])
        self.script("stamp", "runtime-check")
        self.assertEqual(self.states(), ["passed", "run"])
        self.script("stamp", "deploy-check")
        self.assertEqual(self.states(), ["passed", "passed"])
        self.write("scripts/task.py", "two\n")
        self.assertEqual(self.states(), ["passed", "passed"])  # not staged: not in the index
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.states(), ["run", "passed"])  # not a path of the deploy suite
        self.write("scripts/task.py", "one\n")
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.states(), ["passed", "passed"])

    def test_no_trigger_path_selected_is_no_suite(self):
        run(self.repo, "git", "rm", "-q", "--cached", "-r", "scripts")
        self.assertEqual(self.states(*hook_selection.FOLLOWS), ["none", "none", "none", "none"])

    def test_the_hook_cases_follow_every_script(self):
        self.assertEqual(self.states("hook-cases"), ["run"])
        self.script("stamp", "hook-cases")
        self.assertEqual(self.states("hook-cases"), ["passed"])
        self.write("scripts/deploy.sh", "two\n")
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.states("hook-cases"), ["run"])

    def test_of_the_makefile_only_the_deploy_recipe_runs_the_deploy_suite(self):
        commit = ("git", *IDENTITY, "commit", "-qm", "x")
        self.write("Makefile", "deployed:\n\techo one\n\nother:\n\techo a\n")
        run(self.repo, "git", "add", "-A")
        run(self.repo, *commit)
        self.script("stamp", "deploy-check")
        self.write("Makefile", "deployed:\n\techo one\n\nother:\n\techo b\n")
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.states(), ["run", "none"])
        self.write("Makefile", "deployed:\n\techo two\n\nother:\n\techo b\n")
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.states(), ["run", "run"])
        self.script("stamp", "deploy-check")
        self.assertEqual(self.states(), ["run", "passed"])
        run(self.repo, *commit)
        self.write("scripts/deploy.sh", "two\n")
        run(self.repo, "git", "add", "-A")
        self.assertEqual(self.states(), ["run", "run"])

    def test_the_trigger_paths(self):
        cases = {
            "scripts/task.py": ["runtime-check"],
            ".claude/hooks/guard.py": ["runtime-check"],
            ".codex/config.toml": ["runtime-check"],
            "Makefile": ["runtime-check"],
            "mk/lab.mk": ["runtime-check"],
            "deploy/k3d/cluster.yaml": ["runtime-check"],
            "deploy/k8s/overlays/local/kustomization.yaml": ["runtime-check"],
            "docker/web/Dockerfile": ["runtime-check"],
            # the web image and the ingress Middleware repeat it (test_web_image.py,
            # test_lab_manifests.py)
            "frontend/security-headers.json": ["runtime-check"],
            ".github/workflows/ci.yml": ["runtime-check"],
            "scripts/deploy.sh": ["runtime-check", "deploy-check"],
            "scripts/mcp-smoke.sh": ["runtime-check", "deploy-check"],
            "compose.prod.yaml": ["runtime-check", "deploy-check"],
            "compose.yaml": ["deploy-check"],
            # read by a few harness suites (HARNESS_DATA, #897)
            "compose.loadtest.yaml": ["runtime-check", "deploy-check"],
            "requirements.txt": ["runtime-check"],
            "frontend/package.json": ["runtime-check"],
            "app/metrics.py": ["runtime-check"],
            "docs/decisions/infra.md": ["runtime-check"],
            "docs/requirements.txt": [],
            # read by test_grafana_rules.py and test_lab_monitoring.py (#886)
            "ops/monitoring/grafana-cloud-rules.yaml": ["runtime-check"],
            "ops/monitoring/alerts.yml": ["runtime-check"],
            "ops/monitoring/grafana-dashboard.json": ["runtime-check"],
            "ops/monitoring/prometheus-scrape.example.yml": ["runtime-check"],
            "ops/monitoring/README.md": [],
            "app/main.py": [],
            "docs/Makefile": [],
        }
        for path, expected in cases.items():
            with self.subTest(path):
                found = [target for target in SCRIPT_SUITES if hook_selection.FOLLOWS[target](path)]
                self.assertEqual(found, expected)

    def test_the_lab_check_trigger_paths(self):
        cases = {
            "deploy/k8s/base/api.yaml": True,
            "deploy/k3d/cluster.yaml": True,
            "deploy/kube-linter.yaml": True,
            "compose.prod.yaml": True,
            "compose.yaml": True,
            "compose.loadtest.yaml": True,
            "mk/lab.mk": True,
            "scripts/lab.py": True,
            "scripts/lab_checks.py": True,
            "scripts/lab_manifests.py": True,
            "scripts/lab_monitoring.py": True,
            "ops/monitoring/alerts.yml": True,
            "ops/monitoring/grafana-dashboard.json": True,
            "ops/monitoring/README.md": False,
            "scripts/make_help.py": False,
            "scripts/task.py": False,
            "Makefile": False,
            "docs/lab.md": False,
            "app/main.py": False,
            "frontend/src/a.ts": False,
        }
        for path, expected in cases.items():
            with self.subTest(path):
                self.assertEqual(bool(hook_selection.FOLLOWS["lab-check"](path)), expected)

    def test_an_unknown_target_is_refused(self):
        refused = subprocess.run(  # noqa: S603
            [sys.executable, "-B", str(SCRIPT), "stamp", "test-recorded"],
            cwd=self.repo,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(refused.returncode, 2)
        self.assertFalse((self.repo / ".testmon").exists())


class HarnessSuiteTests(unittest.TestCase):
    """The harness suites that depend on the selected paths (#369)."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        for name, text in {
            "tool.py": "import helper\n",
            "helper.py": "x = 1\n",
            "lonely.py": "x = 1\n",
            "other.py": "x = 1\n",
            "test_tool.py": "from tool import run\nHOOK = 'guard-cases.txt'\n",
            "test_copy.py": "for name in ('other', 'x'):\n    copy(f'{name}.py')\n",
            "test_shell.py": "SCRIPT = ROOT / 'scripts' / 'run-it.sh'\nCI = 'ci.yml'\n",
            "test_base.py": "from test_tool import Base\n",
            "test_deploy_rollback.py": "DEPLOY = 'deploy.sh'\n",
        }.items():
            (self.repo / "scripts").mkdir(exist_ok=True)
            (self.repo / "scripts" / name).write_text(text)

    def suites(self, *selected):
        found = hook_selection.harness_suites(list(selected), self.repo)
        return found if found is None else [name.removeprefix("scripts/") for name in found]

    def test_a_script_runs_the_suites_that_name_it(self):
        self.assertEqual(self.suites("scripts/tool.py"), ["test_base.py", "test_tool.py"])
        self.assertEqual(self.suites("scripts/other.py"), ["test_copy.py"])
        self.assertEqual(self.suites("scripts/run-it.sh"), ["test_shell.py"])

    def test_a_script_reached_through_another_counts(self):
        self.assertEqual(self.suites("scripts/helper.py"), ["test_base.py", "test_tool.py"])

    def test_a_suite_runs_itself_and_the_suites_that_use_it(self):
        self.assertEqual(self.suites("scripts/test_copy.py"), ["test_copy.py"])
        self.assertEqual(self.suites("scripts/test_tool.py"), ["test_base.py", "test_tool.py"])

    def test_files_outside_scripts_are_found_by_name(self):
        self.assertEqual(self.suites(".github/workflows/ci.yml"), ["test_shell.py"])
        self.assertEqual(
            self.suites(".claude/hooks/guard-cases.txt"), ["test_base.py", "test_tool.py"]
        )

    def test_several_paths_add_up_and_other_paths_do_not_count(self):
        self.assertEqual(
            self.suites("scripts/other.py", "scripts/run-it.sh", "app/main.py", "docs/x.md"),
            ["test_copy.py", "test_shell.py"],
        )
        self.assertEqual(self.suites("app/main.py"), [])

    def test_a_path_no_suite_names_runs_every_suite(self):
        for path in ("scripts/lonely.py", "scripts/new.sh", ".claude/settings.json", ".codex/zz"):
            with self.subTest(path):
                self.assertIsNone(self.suites(path, "scripts/other.py"))

    def test_what_any_suite_may_depend_on_runs_every_suite(self):
        for path in hook_selection.WHOLE_RUN:
            with self.subTest(path):
                self.assertIsNone(self.suites("scripts/other.py", path))

    def test_the_suites_runtime_check_leaves_out_are_never_chosen(self):
        self.assertEqual(self.suites("scripts/deploy.sh"), [])
        self.assertEqual(self.suites("scripts/test_deploy_rollback.py"), [])

    def test_in_this_repository_every_suite_names_what_it_runs(self):
        """A suite always runs for its own file, and a script some suite names for it."""
        root = SCRIPT.parent.parent
        every = sorted(path.name for path in SCRIPT.parent.glob("test_*.py"))
        for suite in every:
            chosen = hook_selection.harness_suites([f"scripts/{suite}"], root)
            if f"scripts/{suite}" in hook_selection.NOT_RUNTIME:
                self.assertNotIn(f"scripts/{suite}", chosen)
            else:
                self.assertIn(f"scripts/{suite}", chosen)
        for script, suite in (
            ("task_git.py", "test_task_git.py"),
            ("task_finish.py", "test_task_finish.py"),
            ("start_task.py", "test_start_task.py"),
            ("pre-commit.sh", "test_task_git.py"),
            ("docs_links.py", "test_docs_links.py"),
        ):
            with self.subTest(script):
                chosen = hook_selection.harness_suites([f"scripts/{script}"], root)
                self.assertIn(f"scripts/{suite}", chosen)
        chosen = hook_selection.harness_suites([".github/workflows/ci.yml"], root)
        self.assertIn("scripts/test_ci_workflow.py", chosen)
        chosen = hook_selection.harness_suites(["compose.prod.yaml"], root)
        self.assertIn("scripts/test_compose_prod.py", chosen)
        self.assertLess(len(hook_selection.harness_suites(["scripts/make_help.py"], root)), 5)
        chosen = hook_selection.harness_suites(["deploy/k3d/cluster.yaml"], root)
        self.assertIn("scripts/test_lab.py", chosen)
        self.assertIsNone(hook_selection.harness_suites(["mk/lab.mk"], root))

    def test_in_this_repository_every_monitoring_file_runs_the_suite_that_reads_it(self):
        """#886: the Grafana Cloud rules changed and their suite ran nowhere before the
        nightly run. A new data file here needs its reader in this list."""
        root = SCRIPT.parent.parent
        readers = {
            "alerts.yml": "test_lab_monitoring.py",
            "grafana-cloud-rules.yaml": "test_grafana_rules.py",
            "grafana-dashboard.json": "test_lab_monitoring.py",
            "prometheus-scrape.example.yml": "test_lab_monitoring.py",
        }
        kit = {path.name for path in (root / "ops/monitoring").iterdir() if path.suffix != ".md"}
        self.assertEqual(kit, set(readers))
        for name, suite in readers.items():
            with self.subTest(name):
                chosen = hook_selection.harness_suites([f"ops/monitoring/{name}"], root)
                self.assertIsNotNone(chosen, "every suite")
                self.assertIn(f"scripts/{suite}", chosen)
        chosen = hook_selection.harness_suites(["ops/monitoring/grafana-cloud-rules.yaml"], root)
        self.assertLess(len(chosen), 5)

    def test_a_file_outside_the_harness_runs_exactly_the_suites_that_read_it(self):
        """#897: a change to only one of these ran its suites nowhere before the nightly run."""
        root = SCRIPT.parent.parent
        pins, order = "test_dependency_pins.py", "test_test_order.py"
        readers = {
            "requirements.txt": [pins],
            "requirements-dev.txt": [pins, order],
            "requirements-security.txt": [pins],
            "constraints.txt": [pins],
            "constraints-dev.txt": [pins, order],
            "frontend/package.json": [pins],
            "Dockerfile": ["test_base_image_report.py"],
            "compose.override.yaml": ["test_lab_workloads.py"],
            "compose.loadtest.yaml": ["test_lab_experiment.py", "test_lab_manifests.py"],
            "compose.telemetry.yaml": ["test_workflow_lifecycle.py"],
            "loadtest/bench.py": [
                "test_lab_bench.py",
                "test_lab_bench_api.py",
                "test_lab_experiment.py",
                "test_lab_suite.py",
            ],
            "loadtest/run.py": ["test_lab_bench_api.py"],
            "loadtest/summary.py": ["test_lab_bench_api.py"],
            "loadtest/worker_soak.py": ["test_lab_worker_memory.py"],
            "app/logsetup.py": ["test_lab_logs.py"],
            "app/metrics.py": ["test_lab_autoscaling.py", "test_lab_monitoring.py"],
            "app/worker/db.py": ["test_lab_autoscaling.py"],
            "bss_mcp/metrics.py": ["test_lab_monitoring.py"],
            "bss_mcp/tokens.py": ["test_mcp_oauth_smoke.py"],
            "docs/decisions/infra.md": ["test_web_smoke.py"],
        }
        for path, suites in readers.items():
            with self.subTest(path):
                expected = [f"scripts/{suite}" for suite in suites]
                self.assertTrue((root / path).is_file())
                self.assertEqual(hook_selection.harness_suites([path], root), expected)
                self.assertEqual(hook_selection.ci_suites([path]), " ".join(expected))
        for pattern, suites in hook_selection.HARNESS_DATA.items():
            with self.subTest(pattern):
                self.assertTrue(list(root.glob(pattern)), "the pattern matches no file")
                for suite in suites:
                    self.assertTrue((SCRIPT.parent / suite).is_file(), suite)
                    self.assertNotIn(f"scripts/{suite}", hook_selection.NOT_RUNTIME)


class CiSuitesTests(unittest.TestCase):
    """What the CI harness job runs for a pull request's paths (#897)."""

    def answer(self, *changed):
        return subprocess.run(  # noqa: S603
            [sys.executable, "-B", str(SCRIPT), "ci-suites"],
            input="".join(path + "\n" for path in changed),
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def test_a_harness_change_runs_every_suite_and_another_only_its_readers(self):
        self.assertEqual(self.answer(), "suites=")
        self.assertEqual(self.answer("app/main.py", "docs/lab.md"), "suites=")
        self.assertEqual(
            self.answer("app/main.py", "requirements.txt", "bss_mcp/metrics.py"),
            "suites=scripts/test_dependency_pins.py scripts/test_lab_monitoring.py",
        )
        for path in ("scripts/make_help.py", "Makefile", "compose.prod.yaml", "deploy/a.yaml"):
            with self.subTest(path):
                self.assertEqual(self.answer("requirements.txt", path), "suites=all")


class CiCheckTests(unittest.TestCase):
    """Whether a pull request's paths call for the Docker job of CI (#369)."""

    def answer(self, *changed):
        return subprocess.run(  # noqa: S603
            [sys.executable, "-B", str(SCRIPT), "ci-check"],
            input="".join(path + "\n" for path in changed),
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def test_only_a_pull_request_that_can_affect_the_job_runs_it(self):
        self.assertEqual(self.answer("scripts/task_git.py", "docs/x.md", "Makefile"), "run=false")
        self.assertEqual(self.answer(), "run=false")
        for path in (
            "app/main.py",
            "tests/test_x.py",
            "Dockerfile",
            "frontend/src/a.ts",
            "docs/progress/scope.yaml",
            "scripts/hook_selection.py",
            "scripts/docs/generate.py",
            ".github/workflows/ci.yml",
        ):
            with self.subTest(path):
                self.assertEqual(self.answer("docs/x.md", path), "run=true")


if __name__ == "__main__":
    unittest.main()
