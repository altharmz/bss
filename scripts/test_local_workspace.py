#!/usr/bin/env python3
"""make local-workspace (#829): a plain clone's workspace without GitHub or the board.

Disposable repositories under a temporary HOME; `gh` and `docker` are stubs that record
their calls, so the real ~/.config/bss, Docker and the board are never touched."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import worker_slots
from task_runtime import InvalidRuntime, validate_metadata

SCRIPTS = Path(__file__).resolve().parent
PORTS = {"app_port": 21000, "mcp_port": 21001, "web_port": 21002}


class LocalWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="bss-local-workspace-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.primary = self.base / "clone"
        self.calls = self.base / "calls.jsonl"
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        for tool in ("gh", "docker"):
            stub = bin_dir / tool
            stub.write_text(
                f"#!{sys.executable}\nimport json, os, sys\n"
                "with open(os.environ['BSS_TEST_CALLS'], 'a') as out:\n"
                f" out.write(json.dumps([{tool!r}, *sys.argv[1:]]) + '\\n')\n"
                f"sys.exit({1 if tool == 'gh' else 0})\n"
            )
            stub.chmod(0o755)
        self.env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GIT_", "BSS_", "XDG_", "COMPOSE_", "DOCKER_"))
        }
        self.env.update(
            HOME=str(self.home),
            PATH=f"{bin_dir}:{os.environ['PATH']}",
            GIT_CONFIG_GLOBAL="/dev/null",
            GIT_CONFIG_NOSYSTEM="1",
            PYTHONDONTWRITEBYTECODE="1",
            BSS_TEST_CALLS=str(self.calls),
            BSS_TELEMETRY_DISABLED="1",
        )
        self.call(["git", "init", "-q", "-b", "master", str(self.primary)], cwd=self.base)
        self.git("config", "user.name", "Local test")
        self.git("config", "user.email", "local@example.test")
        shutil.copytree(
            SCRIPTS, self.primary / "scripts", ignore=shutil.ignore_patterns("__pycache__")
        )
        shutil.copy2(SCRIPTS.parent / "Makefile", self.primary / "Makefile")
        (self.primary / ".gitignore").write_text(".task/\n.env\n__pycache__/\n")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")

    def call(self, args, cwd, check=True):
        return subprocess.run(  # noqa: S603 - fixed test commands
            args, cwd=cwd, env=self.env, capture_output=True, text=True, check=check
        )

    def git(self, *args, cwd=None):
        return self.call(["git", *args], cwd=cwd or self.primary).stdout.strip()

    def make(self, *args, cwd=None):
        return self.call(["make", "--no-print-directory", *args], cwd or self.primary, False)

    def tool_calls(self, tool):
        if not self.calls.exists():
            return []
        return [c for c in map(json.loads, self.calls.read_text().splitlines()) if c[0] == tool]

    def create(self, name="demo"):
        result = self.make("local-workspace", f"NAME={name}", "JSON=1")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.splitlines()[-1])

    def test_creates_worktree_metadata_and_external_secret_without_gh(self):
        result = self.create()
        slot = self.base / "clone-agents/local-demo"
        repo = slot / "repo"
        self.assertEqual(Path(result["worktree"]), repo)
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", cwd=repo), "local-demo")
        metadata = json.loads((repo / ".task/runtime.json").read_text())
        ports = [result["app_port"], result["mcp_port"], result["web_port"]]
        self.assertEqual(
            metadata,
            {
                "version": 1,
                "task_id": "local-demo",
                "app_port": ports[0],
                "mcp_port": ports[1],
                "web_port": ports[2],
                "local": True,
            },
        )
        self.assertTrue(all(21000 <= port <= 21998 for port in ports))
        self.assertEqual(
            json.loads((slot / "active.json").read_text()),
            {"version": 1, "task_id": "local-demo"},
        )
        secret = self.home / ".config/bss/tasks/local-demo/.env"
        self.assertEqual(Path(result["secret_file"]), secret)
        self.assertTrue(result["secret_created"])
        self.assertEqual(stat.S_IMODE(secret.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(secret.parent.stat().st_mode), 0o700)
        self.assertFalse(secret.is_relative_to(self.primary))
        self.assertFalse(secret.is_relative_to(repo))
        keys = [line.split("=", 1)[0] for line in secret.read_text().splitlines()]
        self.assertEqual(keys, ["POSTGRES_PASSWORD", "BSS_SERVICE_SECRET"])
        self.assertEqual(self.tool_calls("gh"), [])
        # task-compose accepts the workspace: the Compose targets run there.
        url = self.call(["./scripts/task-compose", "--url", "app"], repo)
        self.assertEqual(url.stdout.strip(), f"http://localhost:{ports[0]}")
        # A board task's start never picks or recovers the local slot.
        self.assertNotIn("local-demo", worker_slots.candidates(self.primary))
        second = self.create("other")
        self.assertTrue(set(ports).isdisjoint({second["app_port"], second["mcp_port"]}))

    def test_board_lifecycle_refuses_in_a_local_workspace(self):
        repo = Path(self.create()["worktree"])
        for target, extra in (
            ("commit", ["MESSAGE=x", "FILES=README"]),
            ("create-pr", []),
            ("check-pr", []),
            ("merge-task", []),
        ):
            result = self.make(target, *extra, cwd=repo)
            self.assertNotEqual(result.returncode, 0, target)
            self.assertIn("local workspace", result.stderr, target)
        for target in ("finish-task", "release-slot", "start-task"):
            result = self.make(target, "SLOT=local-demo")
            self.assertNotEqual(result.returncode, 0, target)
            self.assertIn("make local-workspace-remove NAME=demo", result.stderr, target)
        self.assertEqual(self.tool_calls("gh"), [])

    def test_invalid_names_and_duplicates_are_refused(self):
        for name in ("", "Demo", "a_b", "-a", "x" * 27):
            result = self.make("local-workspace", f"NAME={name}")
            self.assertNotEqual(result.returncode, 0, name)
            self.assertIn("NAME", result.stderr, name)
        self.create()
        again = self.make("local-workspace", "NAME=demo")
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("already exists", again.stderr)

    def test_remove_cleans_up_and_the_name_can_be_reused(self):
        repo = Path(self.create()["worktree"])
        secret = self.home / ".config/bss/tasks/local-demo/.env"
        result = self.make("local-workspace-remove", "NAME=demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(repo.exists())
        self.assertFalse(secret.exists())
        self.assertFalse((repo.parent / "active.json").exists())
        self.assertEqual(self.git("branch", "--list", "local-demo"), "")
        compose = [c for c in self.tool_calls("docker") if "compose" in c]
        self.assertEqual(compose, [])  # nothing was running
        self.create()

    def test_remove_keeps_a_modified_workspace_and_unmerged_commits(self):
        repo = Path(self.create()["worktree"])
        (repo / "notes.txt").write_text("work\n")
        result = self.make("local-workspace-remove", "NAME=demo")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("modified", result.stderr)
        self.assertTrue(repo.exists())
        self.git("add", "notes.txt", cwd=repo)
        self.git("commit", "-qm", "local work", cwd=repo)
        result = self.make("local-workspace-remove", "NAME=demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("kept: branch local-demo", result.stdout)
        self.assertNotEqual(self.git("branch", "--list", "local-demo"), "")

    def test_remove_keeps_load_test_reports(self):
        repo = Path(self.create()["worktree"])
        (repo / "loadtest/out").mkdir(parents=True)
        (repo / "loadtest/out/report.json").write_text("{}\n")
        (repo / ".gitignore").write_text(".task/\n.env\n__pycache__/\nloadtest/out/\n")
        self.git("commit", "-qam", "ignore reports", cwd=repo)
        result = self.make("local-workspace-remove", "NAME=demo")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reports", result.stderr)
        self.assertTrue((repo / "loadtest/out/report.json").exists())


class LocalMetadataTests(unittest.TestCase):
    def test_local_marker_and_identity_go_together(self):
        local = {"version": 1, "task_id": "local-demo", **PORTS, "local": True}
        self.assertEqual(validate_metadata(local, "local-demo")[0], "local-demo")
        board = {"version": 1, "task_id": "issue-7-x", **PORTS}
        self.assertEqual(validate_metadata(board, "issue-7-x")[0], "issue-7-x")
        for data in (
            {**board, "local": True},  # a board identity never becomes local
            {**local, "local": False},
            {**local, "local": 1},
            {k: v for k, v in local.items() if k != "local"},  # local id needs the marker
            {**local, "task_id": "local-" + "x" * 27},
            {**local, "task_id": "local-Demo"},
        ):
            with self.subTest(data=data), self.assertRaises(InvalidRuntime):
                validate_metadata(data)
        with self.assertRaises(InvalidRuntime):
            validate_metadata(local, "local-other")


if __name__ == "__main__":
    unittest.main()
