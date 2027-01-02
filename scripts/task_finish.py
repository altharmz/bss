"""Policy-aware task merge and checkpointed, slot-scoped completion."""

# Executables come from the local development toolchain; all arguments are separate.
# ruff: noqa: S607

import contextlib
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import task_board
import task_pr
import task_repo
import task_runtime
import task_telemetry
import task_testmon
from task_cleanup import command, docker, remove_leftovers
from task_git import require, require_no_git_overrides, run
from task_quality import context, paths, query, review
from task_runtime import (
    InvalidRuntime,
    Reexec,
    diagnostic,
    reexec_if_scripts_changed,
    rerun,
    unique_fields,
)
from task_telemetry import record
from worker_slots import SlotError, slot_path


def merged_pr(root, task):
    data = task_pr.find_pr(root, task, allow_merged=True)
    require(data is not None, "task PR is missing")
    return data


def merge(root, task):
    data = merged_pr(root, task)
    if data["state"] == "MERGED":
        require(
            data["headRefOid"] == query(root, "rev-parse", "HEAD").decode().strip(),
            "merged PR head differs from local task",
        )
        return {
            "status": "merged",
            "pr_number": data["number"],
            "url": data["url"],
            "next_command": finish_command(root),
        }, 0
    issue = task_pr.issue_state(root, task)
    outcome, code = task_pr.readiness(root, task, issue)
    if code:
        return outcome, code
    # Repository policy is intentionally squash-only. Refuse changed/ambiguous policy;
    # GitHub still enforces branch rules, approvals and queues at the actual mutation.
    policy = task_pr.gh(root, "api", f"repos/{task_pr.REPOSITORY}")
    if not (
        policy["allow_squash_merge"] is True
        and policy["allow_merge_commit"] is False
        and policy["allow_rebase_merge"] is False
        and policy["archived"] is False
    ):
        return {**outcome, "status": "blocked", "reasons": ["repository-merge-policy"]}, 3
    command(
        root,
        "gh",
        "pr",
        "merge",
        str(outcome["pr_number"]),
        "--repo",
        task_pr.REPOSITORY,
        "--squash",
        "--match-head-commit",
        outcome["head_sha"],
    )
    confirmed = merged_pr(root, task)
    require(
        confirmed["state"] == "MERGED" and confirmed["headRefOid"] == outcome["head_sha"],
        "merge not confirmed; inspect GitHub before retrying (queue may still be pending)",
    )
    return {
        **outcome,
        "status": "merged",
        "reasons": [],
        "next_command": finish_command(root),
    }, 0


def finish_command(root):
    slot = root.parent.name if root.name == "repo" else "<slot>"
    return f"make finish-task SLOT={slot}"


def regular(path):
    for part in (path, *path.parents):
        require(not part.is_symlink(), "symlinked cleanup path")
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unexpected cleanup file")
    require(info.st_uid == os.getuid(), "cleanup file belongs to another user")
    return info


def load(path):
    regular(path)
    return json.loads(path.read_text(), object_pairs_hook=unique_fields)


def checkpoint(path, data):
    # Never follow or overwrite an unexpected temporary file left by another process.
    temporary = path.with_suffix(".tmp")
    with temporary.open("x") as output:
        json.dump(data, output)
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(path)


def board_done(root, number):
    issue = task_pr.gh(
        root, "issue", "view", str(number), "--repo", task_pr.REPOSITORY, "--json", "projectItems"
    )
    items = [i for i in issue["projectItems"] if i["title"] == "BSS"]
    return len(items) == 1 and items[0]["status"]["name"] == "Done"


def settle_done(root, task, number):
    """The merge and the issue closure are confirmed; the board's automation sets Done.

    Wait a bounded time for it (it usually acts within seconds). If it never does, for
    instance during a GitHub incident, set Done directly rather than block the cleanup.
    """
    wait = int(float(os.environ.get("BSS_BOARD_DONE_WAIT", "60")))
    for attempt in range(wait // 5 + 1):
        if board_done(root, number):
            return
        if attempt < wait // 5:
            time.sleep(5)
    try:
        items = [
            item
            for item in task_board.snapshot()
            if (item.get("content") or {}).get("number") == number
        ]
        require(len(items) == 1, "task project item not found; check the BSS board")
        print(
            f"finish-task: the board did not set #{number} to Done after {wait} s; setting it "
            "(merge and issue closure are confirmed)",
            file=sys.stderr,
        )
        task_board.set_status({"item_id": items[0]["id"]}, task_board.DONE)
    except task_repo.StartupError as error:
        raise InvalidRuntime(
            f"task project state is not Done and could not be set: {error}"
        ) from None
    require(board_done(root, number), "task project state is not Done after setting it")


def final_tail_command(task, results):
    """The follow-up for finish-task when a closed session's last counter has not arrived."""
    if any(
        r.get("status") == "partial" and r.get("reason") == "final_counter_pending"
        for r in results or ()
    ):
        return f"make telemetry-watch TASK={task}"
    return None


def without_pr(root, task, head):
    """A task closed without a PR (#670): nothing of it may exist only on its branch.

    Some tasks produce nothing for this repository (a promo film lives outside it). Their
    issue is closed with a comment, and the slot is finished only when the task head is
    already on master and no remote task branch holds anything else, so no work is lost.
    """
    ancestor = subprocess.run(  # noqa: S603 - fixed read-only Git command
        ["git", "-C", str(root), "merge-base", "--is-ancestor", head, "origin/master"],
        capture_output=True,
    )
    require(
        ancestor.returncode == 0,
        "task PR is missing and the task has commits master lacks; run make create-pr",
    )
    remote = query(root, "ls-remote", "origin", f"refs/heads/{task}").split()
    require(
        not remote or remote[0].decode() == head,
        "task PR is missing and the remote task branch differs from the task head",
    )
    return head


def completed(root, task, head):
    data = task_pr.find_pr(root, task, allow_merged=True)
    if data is not None:
        require(
            data["state"] == "MERGED" and data["headRefOid"] == head,
            "task PR completion/head not confirmed",
        )
    issue = task_pr.gh(
        root,
        "issue",
        "view",
        task.split("-")[1],
        "--repo",
        task_pr.REPOSITORY,
        "--json",
        "number,state,projectItems",
    )
    require(
        issue["number"] == int(task.split("-")[1]) and issue["state"] == "CLOSED",
        "task issue closure not confirmed; wait for GitHub"
        if data is not None
        else "task PR is missing; a task without a PR needs its issue closed with a comment",
    )
    # Refuse before the board changes: a task with unmerged work is not finished.
    commit = without_pr(root, task, head) if data is None else None
    items = [i for i in issue["projectItems"] if i["title"] == "BSS"]
    if not (len(items) == 1 and items[0]["status"]["name"] == "Done"):
        settle_done(root, task, int(task.split("-")[1]))
    if data is None:
        return commit
    commit = task_pr.gh(
        root,
        "pr",
        "view",
        str(data["number"]),
        "--repo",
        task_pr.REPOSITORY,
        "--json",
        "mergeCommit",
    )["mergeCommit"]["oid"]
    require(
        isinstance(commit, str) and re.fullmatch(r"[a-f0-9]{40}", commit), "missing merge commit"
    )
    return commit


def synchronize(primary):
    require(
        query(primary, "symbolic-ref", "--short", "HEAD").strip() == b"master",
        "primary must remain on master",
    )
    require(
        not query(primary, "status", "--porcelain=v1", "--untracked-files=all"),
        "primary checkout is dirty",
    )
    command(primary, "git", "fetch", "--prune", "--no-tags", "origin")
    task_repo.no_tracked_secrets(primary, "origin/master")
    command(primary, "git", "merge-base", "--is-ancestor", "HEAD", "origin/master")
    command(primary, "git", "merge", "--ff-only", "origin/master")
    require(
        query(primary, "rev-parse", "HEAD") == query(primary, "rev-parse", "origin/master"),
        "primary master is not synchronized",
    )
    require(
        not query(primary, "status", "--porcelain=v1", "--untracked-files=all"),
        "primary checkout changed during synchronization",
    )


# The dev services (compose.yaml, compose.override.yaml) and the load-test services, which
# only `scripts/task-compose --loadtest` creates (compose.loadtest.yaml, docs/loadtest.md).
SERVICES = {
    "app",
    "db",
    "mcp",
    "tools",
    "oneoff",
    "web",
    "web-offline",
    "web-preview",
    "e2e",
    "e2e-worker",
    "e2e-care",
}
LOADTEST_SERVICES = {"lt-db", "lt-app", "lt-worker", "lt-mcp", "lt-tools", "lt-k6", "lt-scrape"}


def owned(labels, root, project):
    """A container of this task's own stack: its project, worktree and compose files."""
    files = [f"{root}/compose.yaml", f"{root}/compose.override.yaml"]
    service = labels.get("com.docker.compose.service")
    if service in LOADTEST_SERVICES:
        files.append(f"{root}/compose.loadtest.yaml")
    elif service not in SERVICES:
        return False
    return (
        labels.get("com.docker.compose.project") == project
        and labels.get("com.docker.compose.project.working_dir") == str(root)
        and labels.get("com.docker.compose.project.config_files") == ",".join(files)
    )


def runtime_inventory(root, task):
    """Inspect only bounded ownership fields, never container environment/secrets.

    Returns the task's containers, its networks and whether any container belongs to the
    load-test stack (removed through `scripts/task-compose --loadtest`).
    """
    project = "bss-" + task
    containers = docker(
        root, "ps", "-aq", "--no-trunc", "--filter", f"label=com.docker.compose.project={project}"
    ).split()
    loadtest = False
    for identity in containers:
        labels = json.loads(
            docker(root, "inspect", "--format", "{{json .Config.Labels}}", identity)
        )
        require(owned(labels, root, project), "container ownership mismatch; preserved runtime")
        loadtest = loadtest or labels["com.docker.compose.service"] in LOADTEST_SERVICES
    networks = docker(
        root,
        "network",
        "ls",
        "-q",
        "--no-trunc",
        "--filter",
        f"label=com.docker.compose.project={project}",
    ).split()
    for identity in networks:
        labels = json.loads(
            docker(root, "network", "inspect", "--format", "{{json .Labels}}", identity)
        )
        require(
            labels["com.docker.compose.project"] == project
            and labels["com.docker.compose.network"] == "lab",
            "network ownership mismatch",
        )
        attached = json.loads(
            docker(root, "network", "inspect", "--format", "{{json .Containers}}", identity)
        )
        require(
            set(attached or {}) <= set(containers), "unknown container attached to task network"
        )
    return containers, networks, loadtest


# Ignored build and test output of Make targets (web-build, web-shots, web-types, web-e2e,
# loadtest-*: reports and profiles; datasets live outside the worktree, docs/loadtest.md;
# coverage: its reports, docs/coverage.md).
DISPOSABLE = (
    ".testmon/",
    ".coverage-report/",
    "frontend/.coverage/",
    "loadtest/out/",
    ".docs/",
    ".progress/",
    "frontend/dist/",
    "frontend/.shots/",
    "frontend/.e2e/",
    "frontend/src/api/generated/",
)


# A benchmark or experiment run in loadtest/out/, with the file that says it ran: minutes to
# hours of work that git does not hold, so these leave the worktree before it is removed (#954).
REPORTS = {"bench-": ("manifest.json",), "lab-": ("report.json", "suite.json")}


def report_directory(task):
    """Where the datasets are too, outside every worktree (docs/loadtest.md)."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "bss/loadtest" / f"reports-{task.split('-')[1]}"


def files_of(directory):
    return {
        str(path.relative_to(directory)): path.lstat().st_size
        for path in directory.rglob("*")
        if not path.is_dir() or path.is_symlink()
    }


def keep_reports(root, task):
    """Move the task's runs out of the worktree; None when it has none. A run that is there
    already is not touched: another one of the same name gets a number."""
    out = root / "loadtest/out"
    runs = [
        path
        for path in (sorted(out.iterdir()) if out.is_dir() and not out.is_symlink() else ())
        if path.is_dir()
        and not path.is_symlink()
        and any(
            path.name.startswith(prefix) and any((path / name).is_file() for name in names)
            for prefix, names in REPORTS.items()
        )
    ]
    if not runs:
        return None
    target = report_directory(task)
    target.mkdir(parents=True, exist_ok=True)
    size = 0
    for run_directory in runs:
        files = files_of(run_directory)
        size += sum(files.values())
        place, number = target / run_directory.name, 1
        while place.exists() or place.is_symlink():
            number += 1
            place = target / f"{run_directory.name}-{number}"
        try:
            run_directory.rename(place)
        except OSError:  # another filesystem, or files a container wrote
            partial = target / f".{place.name}.partial"
            shutil.rmtree(partial, ignore_errors=True)
            shutil.copytree(run_directory, partial, symlinks=True)
            require(files_of(partial) == files, f"copy of {run_directory.name} is incomplete")
            partial.rename(place)
        require(files_of(place) == files, f"{place} is incomplete")
    kept = {"path": str(target), "runs": len(runs), "megabytes": round(size / 1e6, 1)}
    print(
        f"finish-task: {len(runs)} benchmark run(s), {kept['megabytes']} MB, kept in {target}",
        file=sys.stderr,
    )
    return kept


def clean_task(root):
    require(
        not query(root, "status", "--porcelain=v1", "--untracked-files=all"),
        "task worktree is modified; preserved for inspection",
    )
    # Git remove permits ignored files; explicitly refuse unknown ignored material.
    ignored = paths(root, "ls-files", "--others", "--ignored", "--exclude-standard", "-z")
    for name in ignored:
        require(
            name == ".task/runtime.json"
            or name.startswith(DISPOSABLE)
            or any(p in {"__pycache__", ".pytest_cache", ".ruff_cache"} for p in Path(name).parts),
            "unknown ignored task files; preserved for inspection",
        )


def finish(primary, common, slot):
    reservation = load(slot / "active.json")
    task = reservation.get("task_id")
    require(
        reservation == {"version": 1, "task_id": task}
        and type(reservation["version"]) is int
        and isinstance(task, str)
        and len(task) <= 80
        and re.fullmatch(r"issue-[1-9][0-9]*-[a-z0-9]+(?:-[a-z0-9]+)*", task),
        "invalid slot reservation",
    )
    # A bootstrap invocation can load these sources from the task being removed.
    # Telemetry must use the surviving primary checkout for its final result.
    telemetry_root = task_telemetry.ROOT
    task_telemetry.ROOT = primary
    record(task, "finish-task-attempt", 0, 0, slot=slot.name)
    started, result = time.monotonic(), 1
    handed_over = False
    try:
        outcome = finish_steps(primary, common, slot)
        result = 0
        return outcome
    except Reexec:
        handed_over = True
        raise
    finally:
        if not handed_over:
            record(
                task,
                "finish-task",
                result,
                int((time.monotonic() - started) * 1000),
                slot=slot.name,
            )
        task_telemetry.ROOT = telemetry_root


def finish_steps(primary, common, slot):
    root, active = slot / "repo", slot / "active.json"
    reservation = load(active)
    task = reservation.get("task_id")
    require(
        reservation == {"version": 1, "task_id": task}
        and type(reservation["version"]) is int
        and isinstance(task, str)
        and len(task) <= 80
        and re.fullmatch(r"issue-[1-9][0-9]*-[a-z0-9]+(?:-[a-z0-9]+)*", task),
        "invalid slot reservation",
    )
    journal = slot / f"finish-{task}.json"
    state = load(journal) if journal.exists() or journal.is_symlink() else None
    if state is not None:
        require(
            {"version", "task", "head", "runtime_stopped", "secret"}
            <= set(state)
            <= {"version", "task", "head", "runtime_stopped", "secret", "removed"}
            and type(state["version"]) is int
            and state["version"] == 1
            and state["task"] == task
            and re.fullmatch(r"[a-f0-9]{40}", state["head"])
            and type(state["runtime_stopped"]) is bool
            and isinstance(state["secret"], list)
            and len(state["secret"]) == 4
            and all(type(value) is int and value >= 0 for value in state["secret"]),
            "invalid finish checkpoint",
        )
    task_pr.repository(primary)
    trees = task_repo.worktrees(primary)
    secret = task_repo.secret_file(task, trees, root)
    if state is None:
        require(root.exists() and not root.is_symlink(), "missing task worktree")
        # The preflight below applies finish-task's own rules (review, DISPOSABLE), so it
        # runs with the merged scripts: a task that changes them finishes under them (#491).
        # The fast-forward brings in only what master already holds, and the hand-over is
        # the same single re-exec the cleanup below allows; the marker stops a second one.
        before = query(primary, "rev-parse", "HEAD").decode().strip()
        synchronize(primary)
        reexec_if_scripts_changed(primary, before)
        previous = Path.cwd()
        try:
            os.chdir(root)
            actual, owner, identity, name, metadata = context()
            require(
                (actual, owner, identity, name) == (root, primary, task, slot.name),
                "task worktree identity mismatch",
            )
            review(root, primary, task, name, metadata)
        finally:
            os.chdir(previous)
        clean_task(root)
        head = query(root, "rev-parse", "HEAD").decode().strip()
        info = regular(secret)
        state = {
            "version": 1,
            "task": task,
            "head": head,
            "runtime_stopped": False,
            "secret": [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns],
        }
        completed(primary, task, head)
        checkpoint(journal, state)
    record(task, "cleanup-task-attempt", 0, 0, slot=slot.name)
    started = time.monotonic()
    result = 1
    handed_over = False
    try:
        commit = completed(primary, task, state["head"])
        before = query(primary, "rev-parse", "HEAD").decode().strip()
        synchronize(primary)
        # A resumed checkpoint, or a merge since the preflight's fast-forward, ran older
        # scripts this far; a fix merged on master applies from here on.
        reexec_if_scripts_changed(primary, before)
        run(primary, "merge-base", "--is-ancestor", commit, "HEAD")
        # Record task outcome and end timestamps before any disposable resources vanish.
        collections = record(task, "task-completed", 0, 0, slot=slot.name)
        reports = None
        if root.exists():
            require(
                not root.is_symlink() and dict(task_repo.worktrees(primary)).get(root) == task,
                "worktree registration mismatch",
            )
            require(
                query(root, "rev-parse", "HEAD").decode().strip() == state["head"],
                "task head changed during cleanup",
            )
            clean_task(root)
            # The merged task's test-selection record seeds the next worktree.
            saved = task_testmon.save(root, common)
            if saved.startswith("not saved"):
                print(f"finish-task: test-selection record {saved}", file=sys.stderr)
            loadtest = runtime_inventory(root, task)[2]
            # Plain `down` leaves the load-test containers as orphans; with --loadtest it
            # removes both stacks (one-off containers included) and keeps the volumes.
            command(
                root,
                str(root / "scripts/task-compose"),
                *(["--loadtest"] if loadtest else []),
                "--profile",
                "*",
                "down",
            )
            require(
                runtime_inventory(root, task) == ([], [], False), "task runtime removal incomplete"
            )
            state["runtime_stopped"] = True
            checkpoint(journal, state)
            clean_task(root)
            reports = keep_reports(root, task)
            run(primary, "worktree", "remove", "--", str(root))
        require(
            state["runtime_stopped"]
            and not root.is_symlink()
            and root not in dict(task_repo.worktrees(primary)),
            "runtime/worktree cleanup not confirmed",
        )
        if secret.exists() or secret.is_symlink():
            info = regular(secret)
            require(
                [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns] == state["secret"],
                "task credentials changed; preserved for inspection",
            )
            secret.unlink()
            # An unexpected sibling file keeps the directory in place.
            if not any(secret.parent.iterdir()):
                secret.parent.rmdir()
        # Volumes, images and the branch are disposable development data. The removals are
        # recorded as they happen, so a partial failure resumes from the checkpoint.
        removed = state.setdefault("removed", {})
        try:
            removed, kept = remove_leftovers(primary, primary, task, state["head"], removed)
        finally:
            checkpoint(journal, state)
        completed(primary, task, state["head"])
        synchronize(primary)
        require(load(active) == reservation, "slot reservation changed during cleanup")
        # Retain the task-specific checkpoint for diagnosis, even across slot reuse.
        active.unlink()
        result = 0
        outcome = {
            "status": "finished",
            "task": task,
            "slot": slot.name,
            "removed": removed,
            "kept": kept,
            "next_command": "make start-task BSS_TASK_OWNER="
            + os.environ.get("BSS_TASK_OWNER", "<client>"),
        }
        if reports:
            outcome["reports"] = reports
        # A closed session's last counter arrives after this response; say how to finish it.
        tail = final_tail_command(task, collections)
        if tail:
            outcome["telemetry_next_command"] = tail
        return outcome
    except Reexec:
        handed_over = True
        raise
    finally:
        if not handed_over:
            record(
                task,
                "cleanup-task",
                result,
                int((time.monotonic() - started) * 1000),
                slot=slot.name,
            )


def main():
    operation = sys.argv[1]
    task = slot = None
    outcome = {}
    result = 1
    started = time.monotonic()
    try:
        require(operation in {"merge-task", "finish-task"}, "unknown operation")
        require_no_git_overrides()
        require(os.environ.get("GH_HOST", "github.com") == "github.com", "unexpected GitHub host")
        if operation == "merge-task":
            # A branch older than a harness fix gets master's gates (#395).
            handed = task_runtime.master_harness(Path.cwd(), operation)
            if handed is not None:
                return handed
            root, primary, task, slot, metadata = context()
            record(task, operation + "-attempt", 0, 0, slot=slot)
            review(root, primary, task, slot, metadata)
            require(
                not query(root, "status", "--porcelain=v1", "--untracked-files=all"),
                "task worktree is modified",
            )
            task_pr.repository(root)
            outcome, result = merge(root, task)
        else:
            primary, common = task_repo.primary()
            location = slot_path(primary, os.environ.get("BSS_SLOT", ""))
            with contextlib.ExitStack() as stack:
                for path in (common / "start-task.lock", location / "slot.lock"):
                    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
                    lock = stack.enter_context(os.fdopen(descriptor, "a"))
                    require(os.fstat(lock.fileno()).st_nlink == 1, "unexpected lifecycle lock")
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                outcome = finish(primary, common, location)
                result = 0
        print(json.dumps(outcome))
    except Reexec as handover:
        # The locks are released by now; the updated script takes them again.
        result = rerun(handover.root, "task_finish.py", operation)
    except (InvalidRuntime, SlotError, task_repo.StartupError) as error:
        print(f"task lifecycle: {error}", file=sys.stderr)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        subprocess.SubprocessError,
    ) as error:
        print(
            f"task lifecycle: operation failed ({diagnostic(error)}); "
            "state preserved for inspection/retry",
            file=sys.stderr,
        )
    finally:
        if task:
            record(
                task,
                operation,
                result,
                int((time.monotonic() - started) * 1000),
                slot=slot,
                pr_number=outcome.get("pr_number"),
                pr_status=outcome.get("status"),
                ci_state=outcome.get("ci"),
            )
    return result


if __name__ == "__main__":
    sys.exit(main())
