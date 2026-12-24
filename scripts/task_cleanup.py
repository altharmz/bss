"""Remove what a finished task created, for `make finish-task` (remove_leftovers).

It removes only objects carrying the exact task identity: Compose volumes labelled project
`bss-<task>`, the images `bss-<task>-app:dev` / `-web:dev` / `-app:loadtest` and the local
branch whose tip is the merged PR's head. The telemetry project, base images, build cache
and other projects are never touched, and nothing here prunes globally.
"""

import json
import os
import re
import subprocess

from task_git import require

# A board task, or a local workspace (make local-workspace-remove, #829).
TASK = re.compile(r"(?:issue-[1-9][0-9]*|local)-[a-z0-9]+(?:-[a-z0-9]+)*")
PROJECT_LABEL = "com.docker.compose.project"
# The dev images and the load-test stack's lt-app image (compose.loadtest.yaml).
IMAGE_TAGS = ("app:dev", "web:dev", "app:loadtest")


def command(root, *args):
    return subprocess.run(  # noqa: S603
        list(args), cwd=root, capture_output=True, text=True, check=True, timeout=60
    ).stdout


def docker(root, *args):
    require(
        not {"DOCKER_HOST", "DOCKER_CONTEXT"} & os.environ.keys(),
        "unset inherited Docker selectors",
    )
    return command(root, "docker", "--context", "default", *args)


def project_of(task):
    require(TASK.fullmatch(task) is not None and len(task) <= 80, "invalid task identity")
    return "bss-" + task


def task_volumes(root, task):
    """(removable names, kept [(name, reason)]) for the task's exact Compose project."""
    project = project_of(task)
    removable, kept = [], []
    names = docker(root, "volume", "ls", "-q", "--filter", f"label={PROJECT_LABEL}={project}")
    for name in names.split():
        labels = json.loads(docker(root, "volume", "inspect", "--format", "{{json .Labels}}", name))
        if (labels or {}).get(PROJECT_LABEL) != project:
            kept.append((name, "project label mismatch"))
        elif docker(root, "ps", "-aq", "--filter", f"volume={name}").split():
            kept.append((name, "in use by a container"))
        else:
            removable.append(name)
    return removable, kept


def task_images(root, task):
    """(removable exact tags, kept [(tag, reason)])."""
    removable, kept = [], []
    for suffix in IMAGE_TAGS:
        tag = f"bss-{task}-{suffix}"
        shown = docker(root, "image", "ls", "--format", "{{.Repository}}:{{.Tag}}", tag)
        if tag not in shown.split():
            continue
        if docker(root, "ps", "-aq", "--filter", f"ancestor={tag}").split():
            kept.append((tag, "in use by a container"))
        else:
            removable.append(tag)
    return removable, kept


def branch_tip(primary, task):
    out = command(primary, "git", "for-each-ref", "--format=%(objectname)", f"refs/heads/{task}")
    return out.split()[0] if out.split() else None


def remove_leftovers(root, primary, task, head, removed=None):
    """Remove the task's volumes, images and branch. Idempotent: a retry finds nothing left.

    `removed` is a dict the caller keeps in its checkpoint; it gains the removals as they
    happen, so a partial failure is visible and a rerun continues. Returns (removed, kept).
    """
    removed = removed if removed is not None else {}
    kept = []
    volumes, held = task_volumes(root, task)
    kept += [{"item": f"volume {n}", "reason": r} for n, r in held]
    for name in volumes:
        docker(root, "volume", "rm", name)
        removed.setdefault("volumes", []).append(name)
    images, held = task_images(root, task)
    kept += [{"item": f"image {n}", "reason": r} for n, r in held]
    for tag in images:
        docker(root, "image", "rm", tag)
        removed.setdefault("images", []).append(tag)
    tip = branch_tip(primary, task)
    if tip is None:
        pass
    elif tip == head:
        # Delete exactly this ref at exactly this value; a moved branch is refused by Git.
        command(primary, "git", "update-ref", "-d", f"refs/heads/{task}", head)
        removed["branch"] = task
    else:
        kept.append({"item": f"branch {task}", "reason": "tip differs from the merged PR head"})
    return removed, kept
