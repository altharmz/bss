#!/usr/bin/env python3
"""scripts/task_testmon.py: the test-selection record saved by finish and seeded by start."""

import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from unittest.mock import patch

import task_testmon


def git(*args):
    # Never with inherited GIT_* selectors: the commit hook runs this suite with GIT_DIR
    # set, and `git init <dir>` then re-initialises the hook's repository as bare instead
    # of creating <dir>. That happened to the real repository once (2026-11-11).
    return subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
        env=task_testmon.git_environment(),
    ).stdout.strip()


def record(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE node (name TEXT)")
        connection.executemany("INSERT INTO node VALUES (?)", [(row,) for row in rows])
    connection.close()


def rows(path):
    connection = sqlite3.connect(path)
    try:
        return [row[0] for row in connection.execute("SELECT name FROM node ORDER BY 1")]
    finally:
        connection.close()


SCHEMA = """
    CREATE TABLE environment (id INTEGER PRIMARY KEY ASC, environment_name TEXT,
        system_packages TEXT, python_version TEXT);
    CREATE TABLE test_execution (id INTEGER PRIMARY KEY ASC, environment_id INTEGER,
        test_name TEXT, duration FLOAT, failed BIT, forced BIT);
    CREATE TABLE file_fp (id INTEGER PRIMARY KEY, filename TEXT, method_checksums BLOB,
        mtime FLOAT, fsha TEXT, UNIQUE (filename, fsha, method_checksums));
    CREATE TABLE test_execution_file_fp (test_execution_id INTEGER, fingerprint_id INTEGER,
        PRIMARY KEY (test_execution_id, fingerprint_id)) WITHOUT ROWID;
"""


def results(path, tests, packages="a 1", failed=()):
    """A record with testmon's tables: `tests` maps a test to {file: the version it ran}."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(SCHEMA)
        connection.execute("INSERT INTO environment VALUES (1, 'default', ?, '3.12')", (packages,))
        for test, files in tests.items():
            run = connection.execute(
                "INSERT INTO test_execution (environment_id, test_name, failed) VALUES (1, ?, ?)",
                (test, test in failed),
            ).lastrowid
            for name, version in files.items():
                key = (name, version, version.encode())
                connection.execute(
                    "INSERT OR IGNORE INTO file_fp (filename, fsha, method_checksums)"
                    " VALUES (?, ?, ?)",
                    key,
                )
                connection.execute(
                    "INSERT INTO test_execution_file_fp SELECT ?, id FROM file_fp"
                    " WHERE filename = ? AND fsha = ? AND method_checksums = ?",
                    (run, *key),
                )
    connection.close()


def ran(path):
    """The record as `results` takes it."""
    found = {}
    connection = sqlite3.connect(path)
    for test, name, version in connection.execute(
        "SELECT t.test_name, f.filename, f.fsha FROM test_execution t"
        " JOIN test_execution_file_fp l ON l.test_execution_id = t.id"
        " JOIN file_fp f ON f.id = l.fingerprint_id"
    ):
        found.setdefault(test, {})[name] = version
    connection.close()
    return found


class KeptResultsTests(unittest.TestCase):
    """A sync keeps the task's own results that no incoming file can change (#959)."""

    # the task changed app/auth.py (v2); master changed app/bill.py (v2)
    OWN = {
        "test_auth": {"app/auth.py": "v2", "app/db.py": "v1"},
        "test_bill": {"app/auth.py": "v2", "app/bill.py": "v1"},
        "test_new": {"app/auth.py": "v2"},
    }
    SAVED = {
        "test_auth": {"app/auth.py": "v1", "app/db.py": "v1"},
        "test_bill": {"app/auth.py": "v1", "app/bill.py": "v2"},
        "test_master": {"app/bill.py": "v2"},
    }

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root, self.common = Path(directory.name) / "task", Path(directory.name) / "git"
        git("init", "-q", str(self.root))
        (self.root / ".gitignore").write_text(".testmon/\n")
        self.record = self.root / task_testmon.DATA

    def adopted(self, incoming, **own):
        results(task_testmon.store(self.common), self.SAVED)
        results(self.record, self.OWN, **own)
        said = task_testmon.adopt(self.root, self.common, incoming)
        self.assertEqual(
            sorted(p.name for p in self.record.parent.iterdir()), [".testmondata", "seeded"]
        )
        return said, ran(self.record)

    def test_a_test_of_no_incoming_file_keeps_its_own_result(self):
        said, found = self.adopted(["app/bill.py", "docs/a.md"])
        self.assertEqual(said, "adopted, 2 own results kept")
        self.assertEqual(
            found,
            {
                "test_auth": self.OWN["test_auth"],
                "test_new": self.OWN["test_new"],
                # depends on both sides: neither result is of the merged code, so it runs
                "test_bill": self.SAVED["test_bill"],
                "test_master": self.SAVED["test_master"],
            },
        )

    def test_nothing_is_kept_when_testmon_cannot_follow_what_comes_in(self):
        self.assertEqual(self.adopted(None), ("adopted", self.SAVED))

    def test_a_failed_result_is_not_kept(self):
        said, found = self.adopted(["app/bill.py"], failed=["test_auth"])
        self.assertEqual(said, "adopted, 1 own results kept")
        self.assertEqual(found["test_auth"], self.SAVED["test_auth"])

    def test_results_of_another_environment_are_not_kept(self):
        self.assertEqual(self.adopted(["app/bill.py"], packages="a 2"), ("adopted", self.SAVED))

    def test_a_test_that_reads_an_incoming_data_file_is_not_kept(self):
        import hook_selection

        ((data, readers), *_) = hook_selection.DATA.items()
        path = data + "x.ts" if data.endswith("/") else data
        self.assertEqual(hook_selection.followed([path]), sorted([path, *readers]))

    def test_what_testmon_cannot_follow(self):
        import hook_selection

        for path in (
            "alembic/versions/0001_initial.py",
            "app/worker/main.py",
            "spec/README.md",
            "requirements.txt",
            "app/templates/bill.html",
            hook_selection.SELF,
        ):
            self.assertIsNone(hook_selection.followed(["app/main.py", path]), path)
        self.assertEqual(
            hook_selection.followed(["app/main.py", "docs/a.md", "scripts/tool.sh"]),
            ["app/main.py", "docs/a.md", "scripts/tool.sh"],
        )


class TestSelectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.common = self.base / "primary/.git"
        self.common.mkdir(parents=True)
        self.old, self.new = self.base / "old", self.base / "new"
        for tree in (self.old, self.new):
            tree.mkdir()
            git("init", "-q", str(tree))
            (tree / ".gitignore").write_text(".testmon/\n")

    def test_a_saved_record_seeds_the_next_worktree(self):
        record(self.old / task_testmon.DATA, ["test_a", "test_b"])
        self.assertEqual(task_testmon.save(self.old, self.common), "saved")
        self.assertEqual(task_testmon.seed(self.new, self.common), "seeded")
        self.assertEqual(rows(self.new / task_testmon.DATA), ["test_a", "test_b"])
        # only the record: no temporary file is left in either place
        self.assertEqual(
            sorted(p.name for p in (self.new / ".testmon").iterdir()), [".testmondata", "seeded"]
        )
        self.assertEqual(
            [p.name for p in task_testmon.store(self.common).parent.iterdir()], ["testmondata"]
        )

    def test_a_later_task_replaces_the_saved_record(self):
        record(self.old / task_testmon.DATA, ["test_a"])
        task_testmon.save(self.old, self.common)
        record(self.new / task_testmon.DATA, ["test_c"])
        self.assertEqual(task_testmon.save(self.new, self.common), "saved")
        self.assertEqual(rows(task_testmon.store(self.common)), ["test_c"])

    def test_a_task_that_ran_no_test_keeps_the_saved_record(self):
        """Its record is the one it was given: nothing newer to offer (#369)."""
        record(self.old / task_testmon.DATA, ["test_a"])
        task_testmon.save(self.old, self.common)
        task_testmon.seed(self.new, self.common)
        other = self.base / "other"
        record(other / task_testmon.DATA, ["test_newer"])
        self.assertEqual(task_testmon.save(other, self.common), "saved")
        self.assertEqual(task_testmon.save(self.new, self.common), "unchanged")
        self.assertEqual(rows(task_testmon.store(self.common)), ["test_newer"])
        # a run changed the record: it is saved again
        with sqlite3.connect(self.new / task_testmon.DATA) as connection:
            connection.execute("INSERT INTO node VALUES ('test_run')")
        connection.close()
        self.assertEqual(task_testmon.save(self.new, self.common), "saved")
        self.assertEqual(rows(task_testmon.store(self.common)), ["test_a", "test_run"])

    def test_adopting_replaces_the_worktrees_record(self):
        record(self.old / task_testmon.DATA, ["test_master"])
        task_testmon.save(self.old, self.common)
        self.assertEqual(task_testmon.adopt(self.new, self.common), "adopted")
        record_path = self.new / task_testmon.DATA
        self.assertEqual(rows(record_path), ["test_master"])
        with sqlite3.connect(record_path) as connection:
            connection.execute("INSERT INTO node VALUES ('test_own')")
        connection.close()
        record(self.base / "later" / task_testmon.DATA, ["test_later"])
        task_testmon.save(self.base / "later", self.common)
        self.assertEqual(task_testmon.adopt(self.new, self.common), "adopted")
        self.assertEqual(rows(record_path), ["test_later"])
        self.assertEqual(task_testmon.save(self.new, self.common), "unchanged")

    def test_adopting_is_best_effort(self):
        self.assertEqual(task_testmon.adopt(self.new, self.common), "none")
        record(self.old / task_testmon.DATA, ["test_a"])
        task_testmon.save(self.old, self.common)
        (self.new / ".gitignore").write_text("")
        self.assertEqual(task_testmon.adopt(self.new, self.common), "not adopted (not ignored)")
        self.assertFalse((self.new / ".testmon").exists())

    def test_a_sync_adopts_the_record_only_when_backend_code_comes_in(self):
        import task_git

        record(self.old / task_testmon.DATA, ["test_master"])
        task_testmon.save(self.old, self.common)
        identity = ("-c", "user.name=t", "-c", "user.email=t@t")
        git("-C", str(self.new), "add", "-A")
        git("-C", str(self.new), *identity, "commit", "-qm", "base")
        git("-C", str(self.new), "branch", "task")
        common = self.new / ".git"
        shutil.copytree(task_testmon.store(self.common).parent, common / "bss-testmon")
        record(self.new / task_testmon.DATA, ["test_own"])

        def incoming(path):
            git("-C", str(self.new), "checkout", "-q", "-B", "incoming", "task")
            (self.new / path).parent.mkdir(parents=True, exist_ok=True)
            (self.new / path).write_text("x\n")
            git("-C", str(self.new), "add", "-A")
            git("-C", str(self.new), *identity, "commit", "-qm", path)
            git("-C", str(self.new), "checkout", "-q", "task")
            return git("-C", str(self.new), "rev-parse", "incoming")

        with patch("builtins.print") as shown:
            task_git.adopt_test_record(self.new, incoming("scripts/tool.py"))
        shown.assert_not_called()
        self.assertEqual(rows(self.new / task_testmon.DATA), ["test_own"])
        with patch("builtins.print") as shown:
            task_git.adopt_test_record(self.new, incoming("app/main.py"))
        self.assertEqual(shown.call_args.args[0], "sync-task: test-selection record adopted")
        self.assertEqual(rows(self.new / task_testmon.DATA), ["test_master"])

    def test_nothing_saved_means_nothing_seeded(self):
        self.assertEqual(task_testmon.save(self.old, self.common), "none")
        self.assertEqual(task_testmon.seed(self.new, self.common), "none")
        self.assertFalse((self.new / ".testmon").exists())

    def test_a_worktree_that_has_a_record_keeps_it(self):
        record(self.old / task_testmon.DATA, ["test_a"])
        task_testmon.save(self.old, self.common)
        record(self.new / task_testmon.DATA, ["own"])
        self.assertEqual(task_testmon.seed(self.new, self.common), "kept")
        self.assertEqual(rows(self.new / task_testmon.DATA), ["own"])

    def test_a_damaged_record_is_not_saved_and_the_good_one_stays(self):
        record(self.old / task_testmon.DATA, ["test_a"])
        task_testmon.save(self.old, self.common)
        damaged = self.new / task_testmon.DATA
        damaged.parent.mkdir()
        damaged.write_bytes(b"not an sqlite file, long enough to be read as a header" * 4)
        self.assertEqual(task_testmon.save(self.new, self.common), "not saved (DatabaseError)")
        self.assertEqual(rows(task_testmon.store(self.common)), ["test_a"])

    def test_a_damaged_saved_record_seeds_nothing(self):
        saved = task_testmon.store(self.common)
        saved.parent.mkdir()
        saved.write_bytes(b"not an sqlite file, long enough to be read as a header" * 4)
        self.assertEqual(task_testmon.seed(self.new, self.common), "not seeded (DatabaseError)")
        self.assertFalse((self.new / task_testmon.DATA).exists())

    def test_a_worktree_that_does_not_ignore_the_record_is_not_seeded(self):
        record(self.old / task_testmon.DATA, ["test_a"])
        task_testmon.save(self.old, self.common)
        (self.new / ".gitignore").write_text("")
        self.assertEqual(task_testmon.seed(self.new, self.common), "not seeded (not ignored)")
        self.assertFalse((self.new / ".testmon").exists())

    def test_git_selectors_of_a_hook_are_not_inherited(self):
        # as inside the commit hook: GIT_DIR names another repository
        victim = self.base / "victim"
        git("init", "-q", str(victim))
        selectors = {"GIT_DIR": str(victim / ".git"), "GIT_INDEX_FILE": str(victim / ".git/index")}
        record(self.old / task_testmon.DATA, ["test_a"])
        task_testmon.save(self.old, self.common)
        fresh = self.base / "fresh"
        with unittest.mock.patch.dict(os.environ, selectors):
            git("init", "-q", str(fresh))
            (fresh / ".gitignore").write_text(".testmon/\n")
            self.assertEqual(task_testmon.seed(fresh, self.common), "seeded")
            # the victim ignores nothing: with its GIT_DIR inherited the answer would be no
            (self.new / ".gitignore").write_text("")
            self.assertEqual(task_testmon.seed(self.new, self.common), "not seeded (not ignored)")
        self.assertTrue((fresh / ".git").is_dir())
        self.assertEqual(git("-C", str(victim), "config", "--local", "core.bare"), "false")

    def test_symlinks_are_never_followed(self):
        record(self.old / "real/.testmondata", ["test_a"])
        (self.old / ".testmon").symlink_to(self.old / "real")
        self.assertEqual(task_testmon.save(self.old, self.common), "none")
        record(self.base / "other" / task_testmon.DATA, ["test_a"])
        task_testmon.save(self.base / "other", self.common)
        outside = self.base / "outside"
        outside.mkdir()
        (self.new / ".testmon").symlink_to(outside)
        self.assertEqual(task_testmon.seed(self.new, self.common), "kept")
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
