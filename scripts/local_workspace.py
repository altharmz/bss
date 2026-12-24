#!/usr/bin/env python3
"""A local workspace for a plain clone, without GitHub or the board (#829).

`make local-workspace NAME=<name>` gives a clone what `make start-task` gives a board task,
minus the issue: a linked worktree on the local branch local-<name> in the worker slot
local-<name>, its `.task/runtime.json` (marked `"local": true`, ports by the same rules)
and generated development secrets in ~/.config/bss/tasks/local-<name>/.env (0600, outside
every worktree). The Compose, load-test, reconcile, experiment and benchmark targets then
run in it. `make local-workspace-remove NAME=<name>` stops its stacks and removes it.
The board lifecycle (commit, create-pr, check-pr, merge-task, finish-task) refuses there.
"""

import argparse
import contextlib
import fcntl
import json
import os
import shlex
import stat
import sys

import start_task
from task_cleanup import task_images, task_volumes
from task_finish import clean_task, runtime_inventory
from task_git import require
from task_repo import StartupError, git, primary, run, secret_file, worktrees
from task_runtime import (
    LOCAL_TASK_MAX,
    InvalidRuntime,
    diagnostic,
    is_local,
    unique_fields,
    validate_metadata,
)
from worker_slots import SlotError, claim, reserve, slot_path, undo


def task_id(name):
    task = f"local-{name}"
    if not isinstance(name, str) or not is_local(task):
        raise StartupError(
            "NAME= must be lowercase letters, digits and single hyphens, at most "
            f"{LOCAL_TASK_MAX - len('local-')} characters"
        )
    return task


def branch_exists(root, branch):
    ref = f"refs/heads/{branch}"
    return run("git", "show-ref", "--verify", "--quiet", ref, cwd=root, check=False).returncode == 0


@contextlib.contextmanager
def locked(common):
    """The start-task lock: port and slot allocation never race a board task's start."""
    descriptor = os.open(common / "start-task.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a") as lock:
        info = os.fstat(lock.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise StartupError("unexpected startup lock")
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def create(name):
    task = task_id(name)
    root, common = primary(tools=("git",))
    with locked(common), contextlib.ExitStack() as stack:
        base = git("rev-parse", "HEAD", cwd=root)
        trees = worktrees(root)
        existing = slot_path(root, task)
        if any(p.exists() or p.is_symlink() for p in (existing / "repo", existing / "active.json")):
            raise StartupError(f"local workspace {task} already exists: {existing / 'repo'}")
        slot = stack.enter_context(reserve(root, task, trees))
        destination = slot / "repo"
        if branch_exists(root, task):
            raise StartupError(f"branch {task} already exists; remove it or pick another NAME")
        secret = secret_file(task, trees, destination)
        used, _ = start_task.reservations(trees)
        with start_task.allocate(used) as ports:
            result = dict(
                name=name,
                slot=task,
                branch=task,
                worktree=str(destination),
                app_port=ports[0],
                mcp_port=ports[1],
                web_port=ports[2],
                secret_file=str(secret),
            )
            owned = claim(slot, task)
            try:

                def ready():
                    result["secret_created"] = start_task.provision_secret(secret)
                    run(
                        sys.executable,
                        "-B",
                        str(destination / "scripts/task_runtime.py"),
                        "--check",
                        cwd=destination,
                    )

                start_task.create(root, task, destination, base, ports, ready, local=True)
            except BaseException:
                if not undo(slot, owned):
                    print(f"local-workspace: preserved slot reservation: {slot}", file=sys.stderr)
                raise
    return result


def workspace(root, task):
    """The local workspace's slot and worktree, checked against its metadata and reservation."""
    slot = slot_path(root, task)
    repo, active = slot / "repo", slot / "active.json"
    require(not active.is_symlink() and active.is_file(), f"no local workspace {task}")
    reservation = json.loads(active.read_text(), object_pairs_hook=unique_fields)
    require(reservation == {"version": 1, "task_id": task}, "slot reservation does not match")
    metadata = repo / ".task/runtime.json"
    if repo.exists():
        require(not repo.is_symlink() and not metadata.is_symlink(), "symlinked workspace")
        require(dict(worktrees(root)).get(repo.resolve()) == task, "worktree is not registered")
        data = json.loads(metadata.read_text(), object_pairs_hook=unique_fields)
        validate_metadata(data, task)
        require(data.get("local") is True, "not a local workspace")
    return slot, repo, active, reservation


def remove(name):
    """Never forced: a modified worktree, reports in loadtest/out or unmerged commits stay."""
    task = task_id(name)
    root, common = primary(tools=("git",))
    removed, kept = [], []
    with locked(common):
        _slot, repo, active, reservation = workspace(root, task)
        secret = secret_file(task, worktrees(root), repo)
        if repo.exists():
            clean_task(repo)
            reports = repo / "loadtest/out"
            require(
                not reports.is_dir() or not any(p.is_file() for p in reports.rglob("*")),
                f"{reports} holds reports; move them out of the worktree first",
            )
            containers, networks, loadtest = runtime_inventory(repo, task)
            if containers or networks:
                run(
                    str(repo / "scripts/task-compose"),
                    *(["--loadtest"] if loadtest else []),
                    "--profile",
                    "*",
                    "down",
                    cwd=repo,
                )
                require(runtime_inventory(repo, task) == ([], [], False), "stack still running")
                removed.append("containers")
            git("worktree", "remove", "--", str(repo), cwd=root)
            removed.append(f"worktree {repo}")
        for volume in task_volumes(root, task)[0]:
            run("docker", "--context", "default", "volume", "rm", volume, cwd=root)
            removed.append(f"volume {volume}")
        for image in task_images(root, task)[0]:
            run("docker", "--context", "default", "image", "rm", image, cwd=root)
            removed.append(f"image {image}")
        branch = run("git", "branch", "-d", "--", task, cwd=root, check=False)
        if branch.returncode == 0:
            removed.append(f"branch {task}")
        elif branch_exists(root, task):
            kept.append(f"branch {task} (commits not on master; git branch -D {task} drops it)")
        if secret.exists() or secret.is_symlink():
            require(
                not secret.is_symlink() and secret.is_file() and secret.stat().st_nlink == 1,
                "development secret is not a regular file; preserved",
            )
            secret.unlink()
            if not any(secret.parent.iterdir()):
                secret.parent.rmdir()
            removed.append(f"development secrets {secret}")
        require(json.loads(active.read_text()) == reservation, "slot reservation changed")
        # The slot directory and its lock stay (as a board slot's do); NAME can be reused.
        active.unlink()
    return {"status": "removed", "workspace": task, "removed": removed, "kept": kept}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("create", "remove"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    name = os.environ.get("BSS_LOCAL_NAME", "")
    target = "local-workspace" + ("-remove" if args.action == "remove" else "")
    try:
        if not name:
            raise StartupError("NAME=<name> is required")
        result = create(name) if args.action == "create" else remove(name)
    except (StartupError, SlotError, InvalidRuntime, OSError, ValueError, KeyError) as error:
        known = isinstance(error, StartupError | SlotError | InvalidRuntime)
        print(f"{target}: {error if known else diagnostic(error)}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result), flush=True)
    elif args.action == "create":
        print(
            f"Workspace: {result['worktree']}\nBranch: {result['branch']}"
            f"\nApp port: {result['app_port']}\nMCP port: {result['mcp_port']}"
            f"\nWeb port: {result['web_port']}\nSecret file: {result['secret_file']}"
            f"\nNext: cd {shlex.quote(result['worktree'])} && make up"
            f"\nRemove: make local-workspace-remove NAME={name} (from this checkout)",
            flush=True,
        )
    else:
        for item in result["removed"]:
            print(f"removed: {item}")
        for item in result["kept"]:
            print(f"kept: {item}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
