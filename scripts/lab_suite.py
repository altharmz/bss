"""lab_suite.py: `make lab-experiments`, the nine reliability and scaling experiments in
one unattended run, each from the controlled start state (#790; K-17).

    make lab-experiments DATASET=100k DATE=YYYY-MM-DD [DUMP=<dump>] [REVISION=<commit>]
                         [ONLY="<name> ..."] [EXPECT=<reconcile report>] [PHASE_SECONDS=300]

For each experiment of SUITE (or ONLY) in order: make lab-bench-prepare SETTLED=1
(scripts/lab_bench.py: Argo CD pinned and paused, the database copied from the dataset's
template settled on the business date, the date, a run manifest), then the experiment
(scripts/lab_experiment.py; billing-autoscale without its own restore). worker-failover
and billing-autoscale compare their digest with an uninterrupted run of the same date from
the same start: unless EXPECT= names one, the suite runs worker-baseline first, the
reference, whose reconciliation after is their EXPECT.

The settled template (#824): a copy of the dataset's template on which the workers ran on
the business date until a wake-up found nothing to do, frozen once per date and bss image.
On the day after the dump the first wake-up renews every prepaid account, about two hours
at 100k with the date's clock standing still, and the next one reviews the accounts it
changed; from the plain template every copy repeated that, and a catch-up waited behind
it. From the settled one the copy's first wake-up takes seconds, so the billing
experiments start at once and the nine run in one sitting.

An experiment that fails or ends in an error does not stop the suite; each experiment's
undo leaves the lab as it found it, and the next one starts from a fresh copy anyway.
Afterwards make lab-bench-release gives the lab back to the revision Argo CD followed.

The suite's report, loadtest/out/lab-experiments-<time>/ (suite.json, suite.md), has a
row per experiment: the verdict, its summary, its report directory, its run manifest and
start state, and links to the Grafana dashboards over its window.
"""

import json
import os
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

import lab
import lab_bench
import lab_experiment as ex
import lab_monitoring as monitoring

SUITE = (
    "pod-kill",
    "drain",
    "node-stop",
    "rollout",
    "rollback",
    "db-failover",
    "db-outage",
    "worker-failover",
    "billing-autoscale",
)
REFERENCE = "worker-baseline"  # the uninterrupted run the digests are compared with
NEEDS_REFERENCE = ("worker-failover", "billing-autoscale")
# The Grafana dashboards of an experiment's window (deploy/k8s/monitoring/dashboards)
DASHBOARDS = {
    "api": "bss-lab-api",
    "postgresql": "bss-lab-postgresql",
    "billing": "bss-lab-billing",
}


def plan(only, expect):
    """The experiments to run, in order: SUITE or the names of `only` (in SUITE's order),
    with the reference run before the first that needs it unless `expect` names one."""
    names = list(SUITE)
    if only:
        wanted = only.split()
        unknown = [n for n in wanted if n not in SUITE]
        if unknown or not wanted:
            raise lab.LabError(f"ONLY= names of {', '.join(SUITE)}; not {', '.join(unknown)}")
        names = [n for n in SUITE if n in wanted]
    if not expect:
        for i, name in enumerate(names):
            if name in NEEDS_REFERENCE:
                names.insert(i, REFERENCE)
                break
    return names


def grafana_links(name, start, end):
    """The dashboards of one experiment's window."""
    keys = ["api"]
    if name.startswith("db-") or name.startswith("worker-") or name == "billing-autoscale":
        keys.append("postgresql")
    if name.startswith("worker-") or name == "billing-autoscale":
        keys.append("billing")
    query = urllib.parse.urlencode({"from": int(start * 1000), "to": int(end * 1000)})
    return {key: f"{monitoring.GRAFANA_URL}/d/{DASHBOARDS[key]}?{query}" for key in keys}


def new_report(name, known):
    """The report directory the experiment wrote: the newest lab-<name>-* not in `known`."""
    found = sorted(set(ex.OUT.glob(f"lab-{name}-*")) - known)
    return found[-1] if found else None


def row_of(name, code, error, directory, manifest, start, end):
    report = {}
    if directory and (directory / "report.json").exists():
        report = json.loads((directory / "report.json").read_text())
    start_state = None
    if manifest and manifest.is_file():
        start_state = (json.loads(manifest.read_text()).get("start") or {}).get("sha256")
    return {
        "experiment": name,
        "reference": name == REFERENCE,
        "pass": code == 0 and error is None,
        "summary": error or report.get("summary") or f"exit {code}",
        "report": str(directory.relative_to(lab.ROOT)) if directory else None,
        "manifest": str(manifest.relative_to(lab.ROOT))
        if manifest and manifest.is_relative_to(lab.ROOT)
        else (str(manifest) if manifest else None),
        "start_state": start_state[:16] if start_state else None,
        "started": ex.iso(start),
        "ended": ex.iso(end),
        "minutes": round((end - start) / 60, 1),
        "grafana": grafana_links(name, start, end),
    }


def suite_markdown(suite):
    rows = [r for r in suite["rows"] if not r["reference"]]
    passed = sum(r["pass"] for r in rows)
    lines = [
        f"# lab experiments ({suite['started']})",
        "",
        f"Verdict: **{'PASS' if suite['pass'] else 'FAIL'}**: {passed} of {len(rows)}"
        f" experiments passed. Dataset {suite['dataset']}, business date {suite['date']}.",
        "",
        "| Experiment | Verdict | Minutes | Start state | Report | Summary |",
        "|---|---|---|---|---|---|",
    ]
    for r in suite["rows"]:
        name = f"{r['experiment']} (reference)" if r["reference"] else r["experiment"]
        lines.append(
            f"| {name} | {'pass' if r['pass'] else 'FAIL'} | {r['minutes']} |"
            f" {r['start_state']} | {r['report']} | {r['summary']} |"
        )
    lines += ["", "## Grafana", ""]
    for r in suite["rows"]:
        links = ", ".join(f"[{k}]({v})" for k, v in r["grafana"].items())
        lines.append(f"- {r['experiment']}: {links}")
    return "\n".join(lines) + "\n"


def run_one(name, restore_free=True):
    """One experiment as make lab-experiment runs it; its exit code."""
    if name == ex.AUTOSCALE:
        import lab_billing_autoscale  # noqa: PLC0415 - it imports lab_experiment

        return lab_billing_autoscale.cmd_billing_autoscale(restore=not restore_free)
    return ex.cmd_experiment(name)


def cmd_suite():
    environ = os.environ
    for key in ("DATASET", "DATE"):
        if not (environ.get(key) or "").strip():
            raise lab.LabError(
                "make lab-experiments DATASET=10k|100k DATE=YYYY-MM-DD: each experiment starts"
                " from make lab-bench-prepare's controlled state"
            )
    expect = (environ.get("EXPECT") or "").strip() or None
    names = plan(environ.get("ONLY") or "", expect)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    directory = ex.OUT / f"lab-experiments-{stamp}"
    directory.mkdir(parents=True)
    suite = {
        "started": ex.iso(time.time()),
        "dataset": environ["DATASET"],
        "date": environ["DATE"],
        "plan": names,
        "rows": [],
    }
    print(f"lab-experiments: {', '.join(names)}", flush=True)
    environ["SETTLED"] = "1"  # every copy from the template settled on DATE (#824)
    reference = expect
    try:
        for name in names:
            start = time.time()
            known = set(ex.OUT.glob(f"lab-{name}-*"))
            code, error, manifest = 1, None, None
            try:
                print(f"lab-experiments: {name}: the controlled start state", flush=True)
                lab_bench.cmd_prepare()
                saved = (lab_bench.saved_state() or {}).get("manifest")
                manifest = Path(saved) if saved else None
                environ.pop("EXPECT", None)
                if name in NEEDS_REFERENCE and reference:
                    environ["EXPECT"] = str(reference)
                print(f"lab-experiments: {name}: started", flush=True)
                code = run_one(name)
            except lab.LabError as failure:
                error = f"error: {failure}"
            except Exception as failure:  # noqa: BLE001 - recorded, the suite goes on
                error = f"error: {type(failure).__name__}: {failure}"
            finally:
                environ.pop("EXPECT", None)
            found = new_report(name, known)
            row = row_of(name, code, error, found, manifest, start, time.time())
            suite["rows"].append(row)
            if name == REFERENCE and found and (found / "reconcile-after.json").exists():
                reference = found / "reconcile-after.json"
            print(
                f"lab-experiments: {name}: {'pass' if row['pass'] else 'FAIL'} ({row['summary']})",
                flush=True,
            )
            (directory / "suite.json").write_text(json.dumps(suite, indent=1))
    finally:
        try:
            lab_bench.cmd_release()
        except lab.LabError as failure:
            print(f"lab-experiments: make lab-bench-release failed: {failure}", flush=True)
    suite["ended"] = ex.iso(time.time())
    suite["pass"] = all(r["pass"] for r in suite["rows"] if not r["reference"]) and {
        r["experiment"] for r in suite["rows"]
    } >= set(n for n in names if n != REFERENCE)
    (directory / "suite.json").write_text(json.dumps(suite, indent=1))
    (directory / "suite.md").write_text(suite_markdown(suite))
    print(suite_markdown(suite))
    print(f"lab-experiments: report {directory / 'suite.md'}")
    return 0 if suite["pass"] else 1
