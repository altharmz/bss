"""The nightly full run on `master`: what it last passed on, and who broke it (#882).

A pull request merges without a full run, so the nightly CI run is where the whole suite
meets the merged code. GitHub's run list is the record of it; nothing is stored here.

`status` prints the last commit of `master` a full run passed on, the commits after it that
no full run has passed on yet, and the open `Nightly CI failed:` issue, if any
(`make check-pr` refuses other merges while one is open: scripts/task_pr.py, master-red).

`culprit LOG` runs in the failed nightly job only (.github/workflows/ci.yml): it takes the
failed tests from the run's log, and runs just those on the commits merged since the last
passing run, halving the range each time. It prints one line of Markdown for the issue. The
tests run once more on the red commit first (a test that then passes is flaky, or depends
on order or load) and on the last passing commit (one that fails there broke with the
environment or the date, not with a merge). It resets the checkout it runs in, so it
refuses to run outside GitHub Actions.
"""

# Git, make and the GitHub CLI are resolved from the environment, as in task_git.
# ruff: noqa: S607

import os
import re
import subprocess
import sys
from pathlib import Path

import task_pr

FAILED = re.compile(r"^(?:FAILED|ERROR) (tests/[\w/.-]+\.py(?:::\w+)*)", re.M)
MOST = 20  # tests to search with: a run broken everywhere needs no more to find its commit


def git(root, *args):
    return subprocess.run(  # noqa: S603 - fixed program, argv
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def last_passed(root):
    """The newest full run on master that passed, or None. Only full runs (nightly and
    manual) have the branch master: a pull request's run has its own branch."""
    runs = task_pr.gh(
        root,
        *("run", "list", "--repo", task_pr.REPOSITORY, "--workflow", "ci.yml"),
        *("--branch", task_pr.BASE, "--status", "success", "--limit", "1"),
        *("--json", "headSha,createdAt,url"),
    )
    return runs[0] if runs else None


def status(root):
    git(root, "fetch", "-q", "origin", task_pr.BASE)
    passed = last_passed(root)
    if passed is None:
        print("nightly: no passing full run found")
    else:
        sha = passed["headSha"]
        print(f"nightly: the full suite last passed on {sha[:8]} ({passed['createdAt']})")
        print(f"  {passed['url']}")
        since = git(
            root, "log", "--first-parent", "--format=%h %<(90,trunc)%s", f"{sha}..FETCH_HEAD"
        )
        commits = since.splitlines()
        print(f"nightly: {len(commits)} commits on master not covered by a full run yet")
        for commit in commits:
            print(f"  {commit}")
    issue = task_pr.nightly_issue(root)
    print(f"nightly: master is red, see #{issue}" if issue else "nightly: no open failure issue")


def failing(log):
    return sorted(set(FAILED.findall(log)))


def present(root, tests):
    """The tests that exist in the checkout: an older commit may not have one yet."""
    found = []
    for test in tests:
        path, *names = test.split("::")
        file = Path(root) / path
        if file.is_file() and (
            not names or re.search(rf"\bdef {names[-1]}\(", file.read_text(errors="replace"))
        ):
            found.append(test)
    return found


def run_tests(root, commit, tests):
    """`failed`, `passed`, or `unknown` when no test got to a result."""
    git(root, "reset", "-q", "--hard", commit)
    tests = present(root, tests)
    if not tests:
        return "passed"
    result = subprocess.run(  # noqa: S603 - fixed program; the names match FAILED
        ["make", "test-files", "TESTS=" + ",".join(tests)],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    print(result.stdout, file=sys.stderr)
    if result.returncode == 0:
        return "passed"
    return "failed" if failing(result.stdout) else "unknown"


def culprit(tests, base, commits, outcome):
    """One line on which of `commits` (oldest first, all after the passing `base`) broke
    `tests`. `outcome(commit)` runs them."""
    if not tests:
        return "No backend test failed: see the run's log."
    names = ", ".join(f"`{test}`" for test in tests[:MOST])
    if len(tests) > MOST:
        names += f" and {len(tests) - MOST} more"
    if not commits:
        return f"Failed: {names}. No commit was merged since the last passing run."
    head = outcome(commits[-1])
    if head == "passed":
        return (
            f"Failed: {names}. Run again by themselves on the same commit they passed:"
            " flaky, or dependent on the order or the load."
        )
    first = outcome(base) if head == "failed" else head
    if first == "failed":
        return (
            f"Failed: {names}. They also fail on {base}, where the last full run passed:"
            " the environment or the date changed, not the code."
        )
    low, high = 0, len(commits) - 1  # the first failing commit is in commits[low..high]
    found = first
    while low < high and found != "unknown":
        middle = (low + high) // 2
        found = outcome(commits[middle])
        if found == "failed":
            high = middle
        else:
            low = middle + 1
    if "unknown" in (first, found):
        return f"Failed: {names}. The search stopped: a run of these tests gave no result."
    return f"Failed: {names}. First failing commit: {commits[high]}."


def search(root, log):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        print("nightly.py culprit resets its checkout: only in GitHub Actions", file=sys.stderr)
        return 2
    tests = failing(Path(log).read_text(errors="replace"))
    passed = last_passed(root)
    if passed is None:
        print("No passing full run to compare with.")
        return 0
    base = passed["headSha"]
    commits = git(root, "rev-list", "--reverse", "--first-parent", f"{base}..HEAD").split()
    print(culprit(tests, base, commits, lambda commit: run_tests(root, commit, tests[:MOST])))
    return 0


def main(argv):
    root = git(Path.cwd(), "rev-parse", "--show-toplevel")
    if argv == ["status"]:
        status(root)
        return 0
    if len(argv) == 2 and argv[0] == "culprit":
        return search(root, argv[1])
    print("usage: nightly.py status|culprit LOG", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
