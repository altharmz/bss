"""Test-selection data (pytest-testmon) carried from a finished task to the next worktree.

`make test-changed` runs the tests whose code changed since their last recorded run. A new
worktree has no record, so its first commit ran the whole suite, even for a change that
touches no application code. `make finish-task` saves the merged task's record in the
common Git directory and `make start-task` copies it into the new worktree.

The record is keyed on the content of the code each test ran, not on a commit: a copy that
is older than `master`, or comes from another branch, makes testmon run more tests, never
fewer. Both operations are best effort: any problem leaves the worktree without a record
(the whole suite runs, as before) and is reported in one line, never raised.

`make sync-task` adopts the saved record when the merge brings backend code in (#369): the
worktree's own record does not know that code, so the merge commit's `make test-changed`
reran every test it affects (2,737 tests, 12 minutes, for one `tests/conftest.py` change
that had passed on `master`). Against the saved record, which the last merged task left,
what differs is the task's own change: the tests to run on the merged tree.

That alone repeats every test of a task that changed widely used code, whatever comes in:
3,632 of 4,503 tests, 24 minutes, for an incoming change only 30 tests depend on (#959). So
the worktree keeps its own results of the tests that do not depend on an incoming file
(`keep`): they ran on this code, and the merge changes none of it. testmon still compares
each result with the merged files. Where testmon cannot follow what comes in (migrations,
specs, the worker's processes, pins), nothing is kept and the tests run as before.

A worktree notes the record it was given (SEEN); `save` keeps the stored record when the
worktree's is still that one - a task that ran no backend test has nothing newer to offer
and must not put an older record over one another task saved meanwhile.
"""

import contextlib
import hashlib
import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path

DATA = ".testmon/.testmondata"
SEEN = ".testmon/seeded"
STORE = "bss-testmon/testmondata"


def store(common):
    return Path(common) / STORE


def plain(path):
    return path.is_file() and not path.is_symlink()


def replace_into(target, write):
    """Write through a temporary file in the target's directory; never a partial file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=target.parent, prefix=".incoming-")
    os.close(descriptor)
    temporary = Path(name)
    try:
        write(temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def backup(source, target):
    """A consistent copy of an SQLite file that passes its own integrity check."""
    with (
        contextlib.closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as original,
        contextlib.closing(sqlite3.connect(target)) as copy,
    ):
        original.backup(copy)
        if copy.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise sqlite3.DatabaseError("integrity check failed")


def git_environment():
    """The environment without Git's repository selectors. Inside a hook Git exports
    GIT_DIR and its relatives, and every git command that inherits them acts on the
    hook's repository, whatever directory it names."""
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def ignored(root):
    """Whether Git ignores the record in this worktree: a seed must never make it dirty."""
    return (
        subprocess.run(  # noqa: S603
            ["git", "-C", str(root), "check-ignore", "-q", DATA],  # noqa: S607 - fixed query
            capture_output=True,
            check=False,
            env=git_environment(),
        ).returncode
        == 0
    )


def content(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def given(root):
    """The content of the record this worktree was last given, or None."""
    try:
        return (Path(root) / SEEN).read_text().strip() or None
    except OSError:
        return None


def install(saved, target):
    """Put the saved record in the worktree and note which one it was."""
    replace_into(target, lambda temporary: backup(saved, temporary))
    target.chmod(0o644)
    target.with_name(Path(SEEN).name).write_text(content(target) + "\n")


def save(root, common):
    """Keep the finished task's record for the next worktree; returns what happened."""
    source = Path(root) / DATA
    try:
        if not plain(source) or source.parent.is_symlink():
            return "none"
        if plain(store(common)) and content(source) == given(root):
            return "unchanged"
        replace_into(store(common), lambda temporary: backup(source, temporary))
    except (OSError, sqlite3.Error) as error:
        return f"not saved ({type(error).__name__})"
    return "saved"


def seed(root, common):
    """Give a new worktree the last saved record; returns what happened."""
    saved, target = store(common), Path(root) / DATA
    try:
        if not plain(saved):
            return "none"
        if target.parent.is_symlink() or os.path.lexists(target):
            return "kept"
        if not ignored(root):
            return "not seeded (not ignored)"
        install(saved, target)
    except (OSError, sqlite3.Error) as error:
        return f"not seeded ({type(error).__name__})"
    return "seeded"


KEY = "filename IS {0}.filename AND fsha IS {0}.fsha AND method_checksums IS {0}.method_checksums"
# The results of the own record to keep: passed, and depending on no incoming file.
KEPT = """
    CREATE TEMP TABLE kept AS
    SELECT t.id AS own_id, t.test_name FROM own.test_execution t
    WHERE t.failed = 0
      AND EXISTS (SELECT 1 FROM own.test_execution_file_fp l WHERE l.test_execution_id = t.id)
      AND NOT EXISTS (
        SELECT 1 FROM own.test_execution_file_fp l
        JOIN own.file_fp f ON f.id = l.fingerprint_id
        JOIN incoming i ON i.filename = f.filename
        WHERE l.test_execution_id = t.id)
"""


def keep(target, own, incoming):
    """Put into the record `target` the results of the record `own` whose tests depend on
    none of the `incoming` files; returns how many. Nothing when the two were not made by
    the same tool and environment."""
    with contextlib.closing(sqlite3.connect(target)) as connection, connection:
        connection.execute("ATTACH ? AS own", (str(own),))

        def both(query):
            return [
                sorted(connection.execute(query.format(schema)), key=repr)
                for schema in ("main", "own")
            ]

        environment = "SELECT environment_name, system_packages, python_version FROM {}.environment"
        for query in ("PRAGMA {}.user_version", "SELECT sql FROM {}.sqlite_master", environment):
            mine, theirs = both(query)
            if mine != theirs:
                return 0
        if len(mine) != 1:
            return 0
        connection.execute("CREATE TEMP TABLE incoming (filename TEXT PRIMARY KEY)")
        connection.executemany("INSERT INTO incoming VALUES (?)", [(n,) for n in set(incoming)])
        connection.execute(KEPT)
        (kept,) = connection.execute("SELECT count(*) FROM kept").fetchone()
        connection.execute(
            "DELETE FROM main.test_execution_file_fp WHERE test_execution_id IN (SELECT t.id"
            " FROM main.test_execution t JOIN kept USING (test_name))"
        )
        connection.execute(
            "DELETE FROM main.test_execution WHERE test_name IN (SELECT test_name FROM kept)"
        )
        connection.execute(
            "INSERT INTO main.test_execution (environment_id, test_name, duration, failed, forced)"
            " SELECT (SELECT id FROM main.environment), t.test_name, t.duration, t.failed, t.forced"
            " FROM own.test_execution t JOIN kept ON kept.own_id = t.id"
        )
        connection.execute(
            "CREATE TEMP TABLE prints AS SELECT DISTINCT f.* FROM own.file_fp f"
            " JOIN own.test_execution_file_fp l ON l.fingerprint_id = f.id"
            " JOIN kept ON kept.own_id = l.test_execution_id"
        )
        connection.execute(
            "INSERT INTO main.file_fp (filename, method_checksums, mtime, fsha)"  # noqa: S608
            " SELECT filename, method_checksums, mtime, fsha FROM prints p WHERE NOT EXISTS ("
            f" SELECT 1 FROM main.file_fp WHERE {KEY.format('p')})"
        )
        connection.execute(
            "CREATE TEMP TABLE renumbered AS SELECT p.id AS own_id, ("  # noqa: S608
            f" SELECT min(id) FROM main.file_fp WHERE {KEY.format('p')}) AS id FROM prints p"
        )
        connection.execute("CREATE INDEX temp.renumbered_own ON renumbered (own_id)")
        connection.execute(
            "INSERT OR IGNORE INTO main.test_execution_file_fp"
            " SELECT t.id, r.id FROM kept JOIN main.test_execution t USING (test_name)"
            " JOIN own.test_execution_file_fp l ON l.test_execution_id = kept.own_id"
            " JOIN renumbered r ON r.own_id = l.fingerprint_id"
        )
        return kept


def adopt(root, common, incoming=None):
    """Replace the worktree's record with the saved one, but for the own results `keep`
    takes when `incoming` names the files the merge changes (None: testmon cannot follow
    them all); returns what happened."""
    saved, target = store(common), Path(root) / DATA
    try:
        if not plain(saved):
            return "none"
        if target.parent.is_symlink() or target.is_symlink():
            return "kept"
        if not ignored(root):
            return "not adopted (not ignored)"
        if incoming is None or not plain(target):
            install(saved, target)
            return "adopted"
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".own-") as directory:
            own, joined = Path(directory) / "own", Path(directory) / "joined"
            backup(target, own)
            backup(saved, joined)
            try:
                kept = keep(joined, own, incoming)
            except sqlite3.Error:  # an unknown layout: the saved record alone, as before
                kept = 0
            install(joined if kept else saved, target)
    except (OSError, sqlite3.Error) as error:
        return f"not adopted ({type(error).__name__})"
    return f"adopted, {kept} own results kept" if kept else "adopted"
