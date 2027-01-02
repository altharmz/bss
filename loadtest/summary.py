"""Summaries of repeated benchmark runs for the Architecture and Performance Review (#791).

`make bench-summary NAME=<benchmark> RUNS="<run dir> ..."` runs this on the host (stdlib
only), docs/review/data/README.md. Each run directory holds a `report.json` of one
measured run (`make loadtest-bench-api` on Compose, `make lab-bench-api` on the lab) and
sits in the directory of its run manifest (K-17), whose `manifest.json` names the
platform, the dataset, the revision and the images. It

1. reads every run, keyed by platform and dataset; a run without a manifest is refused
   (K-17: a run without one is not used in the review);
2. reports, per platform and dataset, the median with the minimum and maximum over the
   runs of: p50, p95 and p99 per request group, the throughput (requests a second, per
   group and in total), the error rate, and the CPU (%, 100 = one CPU) and memory (MiB)
   per component. A steady run's groups come from k6's CSV over the steady window: from
   WARMUP seconds after the first paced request (the sign-ins come before it) to the
   last, as the lab's experiments measure their phases, so the cold start is left out on
   both platforms alike; its verdict is the window's (every group on #281's targets) and
   make reconcile's. The whole k6 run's verdict and errors stay beside it;
3. with `--by <field>` (a number each run's report records, such as the api's replicas),
   the scaling efficiency: throughput with N divided by N times the throughput with the
   smallest N, from the medians. The throughput there is the answered requests a second: an
   overloaded api refuses with an instant 503, which is no throughput (#862);
   A worker scaling run (`make lab-bench-scale`, #862) has no request groups: its
   throughput is the accounts a second of its `work`. A stress run adds a row per load
   step. One run per set has no measured spread, and the summary says so;
4. writes `summary.json` and `summary.md` to `--out`, and copies each run's manifest,
   report, k6 summary and reconciliations under `<out>/runs/` with the names of other
   containers on the host replaced by their count and k6's setup data (the operators'
   session cookies) left out (the runners check their other secrets before they end).
"""

import argparse
import csv
import gzip
import json
import shutil
import statistics
import sys
from pathlib import Path

METRICS = ("p50", "p95", "p99", "rps", "error_rate")
GROUPS = ("read", "list", "write", "auth", "ui", "mcp", "usage-post")  # loadtest/run.py
P95, P99, ERRORS = 1000.0, 1500.0, 0.001  # #281's targets per group
# The steady state: k6's requests from WARMUP seconds after its first measured request to
# its last, as the lab's experiments measure their phases (scripts/lab_experiment.py)
WARMUP = 60
WINDOWED = ("steady",)  # the scenarios measured over the steady window
STARTUP_ONLY = ("auth",)  # each VU signs in once, at the start: not in the window
COMPONENT_METRICS = ("cpu_avg", "cpu_max", "mem_avg_mb", "mem_max_mb")
COPIED = ("report.json", "report.md", "k6-summary.json", "reconcile-after.json")
MANIFEST_COPIED = ("manifest.json", "reconcile-start.json")


def spread(values):
    """The median, minimum and maximum of the values that were measured (None left out);
    None when there is none. The median of an even count is the mean of the middle two."""
    found = [v for v in values if v is not None]
    if not found:
        return None
    return {
        "median": round(statistics.median(found), 5),
        "min": min(found),
        "max": max(found),
        "runs": len(found),
    }


def efficiency(throughputs):
    """Scaling efficiency per N: throughput with N divided by N times the throughput with
    the smallest N (normally 1). With the smallest N above 1 the base is per unit of it:
    efficiency(N) = (t_N / N) / (t_base / base)."""
    if not throughputs:
        return {}
    base = min(throughputs)
    per_unit = throughputs[base] / base
    if not per_unit:
        raise ValueError(f"no throughput at the base N={base}")
    return {n: round((t / n) / per_unit, 3) for n, t in sorted(throughputs.items())}


def read_csv(path):
    """k6's CSV output: (time in s, group, duration in ms) of each request and (time in s,
    group, failed); setup()'s requests (no measured group) left out. Times in seconds or
    milliseconds (K6_CSV_TIME_FORMAT=unix_milli, the lab's) are both read as seconds."""
    durations, failures = [], []
    with gzip.open(path, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            name = row["metric_name"]
            if name not in ("http_req_duration", "http_req_failed"):
                continue
            tags = dict(
                p.split("=", 1) for p in (row.get("extra_tags") or "").split("&") if "=" in p
            )
            grp = tags.get("grp", "")
            if grp not in GROUPS:
                continue
            at = float(row["timestamp"])
            if at > 1e11:
                at /= 1000
            value = float(row["metric_value"])
            if name == "http_req_duration":
                durations.append((at, grp, value))
            else:
                failures.append((at, grp, value >= 1))
    return durations, failures


def nearest_rank(values, share):
    """The nearest-rank percentile of sorted `values` (lab_experiment.percentile)."""
    return values[int(share * (len(values) - 1))] if values else None


def window_groups(durations, failures, warmup=WARMUP):
    """Per group over the steady window, [first request + warmup, last request]: the
    requests, the requests a second, p50, p95, p99, the error rate and whether #281's
    targets are met; with the window itself."""
    # the load starts with the first request of a group the scenario paces; the sign-ins
    # (on the lab, setup's shared-address sign-ins every 3.2 s) come before it
    times = [at for at, grp, _ in durations if grp not in STARTUP_ONLY]
    if not times:
        return {}, None
    start, end = min(times) + warmup, max(times)
    seconds = max(end - start, 1e-9)
    groups = {}
    for grp in GROUPS:
        values = sorted(ms for at, g, ms in durations if g == grp and start <= at <= end)
        flags = [f for at, g, f in failures if g == grp and start <= at <= end]
        if not flags:
            continue
        row = {
            "count": len(flags),
            "rps": round(len(flags) / seconds, 2),
            "p50": round(nearest_rank(values, 0.50), 1) if values else None,
            "p95": round(nearest_rank(values, 0.95), 1) if values else None,
            "p99": round(nearest_rank(values, 0.99), 1) if values else None,
            "error_rate": round(sum(flags) / len(flags), 5),
        }
        row["pass"] = (
            row["p95"] is not None
            and row["p95"] < P95
            and row["p99"] < P99
            and sum(flags) < ERRORS * len(flags)
        )
        groups[grp] = row
    flags = [f for at, _, f in failures if start <= at <= end]
    window = {
        "warmup_seconds": warmup,
        "seconds": round(end - start),
        "requests": len(flags),
        "failed": sum(flags),
        "error_rate": round(sum(flags) / len(flags), 5) if flags else None,
    }
    return groups, window


def window_met(groups):
    """Whether the steady window holds every paced group, each on #281's targets."""
    return set(GROUPS) - set(STARTUP_ONLY) <= set(groups) and all(
        g["pass"] for g in groups.values()
    )


# What a run's checks say about the whole k6 run, its cold start included.
WHOLE_RUN = (
    "thresholds (k6 exit 0)",
    "all endpoint groups measured",
    "every group meets the targets",
    "no dropped iterations",
)


def judge(report, directory):
    """Set a run's `pass` from its checks. A steady run's verdict is the steady window's, as in
    the summary (K-17, #953): every simulated operator opens a screen at the same instant, and
    what is refused in those first seconds is no steady state. The whole run's verdict and
    errors stay beside it in `whole_run`, its figures in `groups`. Without k6's CSV the
    whole run decides."""
    checks = {k: v for k, v in report["checks"].items() if isinstance(v, bool)}
    report["pass"] = all(checks.values())
    k6_csv = Path(directory) / "k6.csv.gz"
    if report["scenario"] not in WINDOWED or not k6_csv.is_file():
        return
    groups, window = window_groups(*read_csv(k6_csv))
    report["whole_run"] = {
        "pass": report["pass"],
        "error_rate": report["checks"].get("error_rate"),
    }
    report["window"] = {**(window or {}), "groups": groups}
    report["pass"] = window_met(groups) and all(v for k, v in checks.items() if k not in WHOLE_RUN)


def window_markdown(report):
    """The steady window's table, under the verdict it decides; nothing for other runs."""
    window, whole = report.get("window"), report.get("whole_run")
    if window is None:
        return []
    if not window["groups"]:
        return [f"No request came after the first {WARMUP} s: no steady window to judge.", ""]
    lines = [
        f"The verdict is the steady window's: the first {WARMUP} s of load left out (K-17),"
        f" {window.get('seconds')} s, {window.get('failed')} of {window.get('requests')}"
        " requests failed.",
        "",
        "| Group, steady window | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |",
        "|---|---|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {g} | {r['count']} | {r['rps']} | {r['p50']} | {r['p95']} | {r['p99']} |"
        f" {r['error_rate']:.3%} | {'yes' if r['pass'] else 'no'} |"
        for g, r in window["groups"].items()
    ]
    return [
        *lines,
        "",
        f"The whole run, its start included: {'PASS' if whole['pass'] else 'FAIL'},"
        f" errors {whole['error_rate'] or 0:.3%}.",
        "",
    ]


def answered(groups):
    """Requests a second that were answered: each group's rate less its errors."""
    return round(
        sum((g.get("rps") or 0) * (1 - (g.get("error_rate") or 0)) for g in groups.values()), 2
    )


def step_rows(report):
    """A stress run's load steps, {step: row}: the answered requests a second, the error
    rate, the slowest group's p95 and p99 and the groups that missed #281's targets."""
    steps = report.get("steps") or {}
    seconds = (report.get("seconds") or 0) / len(steps) if steps else 0
    rows = {}
    for step, groups in steps.items():
        total = sum(g["count"] for g in groups.values())
        if not total or not seconds:
            continue
        failed = sum(g["count"] * (g.get("error_rate") or 0) for g in groups.values())
        rows[step] = {
            "answered": round((total - failed) / seconds, 2),
            "error_rate": round(failed / total, 5),
            "p95": max(g["p95"] for g in groups.values()),
            "p99": max(g["p99"] for g in groups.values()),
            "missed": sorted(name for name, g in groups.items() if not g["pass"]),
        }
    return rows


def load_run(directory):
    """One run: its report and its manifest's identity, in one flat document."""
    directory = Path(directory)
    report_path = directory / "report.json"
    manifest_path = directory.parent / "manifest.json"
    if not report_path.is_file():
        raise ValueError(f"{directory}: no report.json")
    if not manifest_path.is_file():
        raise ValueError(f"{directory}: no run manifest beside it (K-17)")
    report = json.loads(report_path.read_text())
    manifest = json.loads(manifest_path.read_text())
    groups = report.get("groups") or {}
    checks = report.get("checks") or {}
    reconciled = checks.get("reconciles")
    passed, error_rate, window = report.get("pass"), report.get("error_rate"), None
    if error_rate is None:
        error_rate = checks.get("error_rate")
    whole = {"pass": passed, "error_rate": error_rate, "groups": groups}
    whole |= report.get("whole_run") or {}  # a run judged by its window (judge)
    k6_csv = directory / "k6.csv.gz"
    if report.get("scenario") in WINDOWED and k6_csv.is_file():
        groups, window = window_groups(*read_csv(k6_csv))
        error_rate = window["error_rate"] if window else None
        passed = window_met(groups) and bool(reconciled)
    return {
        "run": directory.name,
        "manifest": directory.parent.name,
        "platform": manifest["platform"],
        "dataset": manifest["dataset"]["name"],
        "revision": manifest["revision"],
        "start_state": manifest["start"].get("sha256"),
        "business_date": manifest["business_date"]["date"],
        "scenario": report.get("scenario"),
        "seconds": report.get("seconds"),
        "pass": passed,
        "reconciled": reconciled,
        "groups": groups,
        "window": window,
        "whole_run": whole,
        "throughput": round(sum(g.get("rps") or 0 for g in groups.values()), 2)
        if groups
        else report.get("throughput"),
        "answered": answered(groups) if groups else report.get("throughput"),
        "steps": step_rows(report),
        "work": report.get("work"),
        "error_rate": error_rate,
        "components": report.get("containers") or {},
        "platform_total": report.get("platform_total"),
        "idle": report.get("idle"),
        "scale": report.get("scale") or {},
        "path": directory,
    }


def summarize(runs, by=None):
    """Per platform and dataset (and the `by` value): the spreads over its runs."""
    keyed = {}
    for run in runs:
        key = (run["platform"], run["dataset"])
        if by is not None:
            if by not in run["scale"]:
                raise ValueError(f"{run['run']}: its report records no {by}")
            key = (*key, run["scale"][by])
        keyed.setdefault(key, []).append(run)
    sets = []
    for key, members in sorted(keyed.items(), key=lambda kv: tuple(str(k) for k in kv[0])):
        names = sorted({g for r in members for g in r["groups"]})
        components = sorted({c for r in members for c in r["components"]})
        entry = {
            "platform": key[0],
            "dataset": key[1],
            "runs": [r["run"] for r in members],
            "manifests": [r["manifest"] for r in members],
            "revisions": sorted({r["revision"] for r in members}),
            "start_states": sorted({str(r["start_state"]) for r in members}),
            "passed": sum(1 for r in members if r["pass"]),
            "reconciled": sum(1 for r in members if r["reconciled"]),
            "throughput": spread([r["throughput"] for r in members]),
            "answered": spread([r["answered"] for r in members]),
            "error_rate": spread([r["error_rate"] for r in members]),
            "window": spread([(r["window"] or {}).get("seconds") for r in members]),
            "whole_run": {
                "passed": sum(1 for r in members if r["whole_run"]["pass"]),
                "error_rate": spread([r["whole_run"]["error_rate"] for r in members]),
            },
            "groups": {
                g: {
                    m: spread([(r["groups"].get(g) or {}).get(m) for r in members]) for m in METRICS
                }
                for g in names
            },
            "components": {
                c: {
                    m: spread([(r["components"].get(c) or {}).get(m) for r in members])
                    for m in COMPONENT_METRICS
                }
                for c in components
            },
        }
        totals = [r["platform_total"] for r in members if r["platform_total"]]
        if totals:
            entry["platform_total"] = {
                m: spread([t.get(m) for t in totals]) for m in COMPONENT_METRICS
            }
        idle = [r["idle"] for r in members if r["idle"]]
        if idle:
            entry["idle"] = {m: spread([i.get(m) for i in idle]) for m in ("cpu_avg", "mem_avg_mb")}
        steps = sorted({s for r in members for s in r["steps"]}, key=float)
        if steps:
            entry["steps"] = {
                step: {
                    **{
                        m: spread([(r["steps"].get(step) or {}).get(m) for r in members])
                        for m in ("answered", "error_rate", "p95", "p99")
                    },
                    "missed": sorted(
                        {g for r in members for g in (r["steps"].get(step) or {}).get("missed", [])}
                    ),
                }
                for step in steps
            }
        work = [r["work"] for r in members if r["work"]]
        if work:
            entry["work"] = {
                "what": work[0]["what"],
                "count": spread([w["count"] for w in work]),
                "seconds": spread([w["seconds"] for w in work]),
            }
        if by is not None:
            entry[by] = key[2]
        sets.append(entry)
    result = {"sets": sets}
    if by is not None and by != "sample":  # a share of traced requests (#938) scales nothing
        result["efficiency"] = {}
        for platform, dataset in sorted({(s["platform"], s["dataset"]) for s in sets}):
            tput = {
                s[by]: s["answered"]["median"]
                for s in sets
                if s["platform"] == platform and s["dataset"] == dataset and s["answered"]
            }
            result["efficiency"][f"{platform} {dataset}"] = {
                str(n): e for n, e in efficiency(tput).items()
            }
    return result


SINGLE_RUN = "**One run of each: no figure here has a measured spread** (#862)."


def cell(value, digits=1):
    """`median (min-max)`, or the median alone for one run; `-` when not measured."""
    if value is None:
        return "-"

    def fmt(v):
        return f"{v:.{digits}f}"

    if value["runs"] == 1 or value["min"] == value["max"]:
        return fmt(value["median"])
    return f"{fmt(value['median'])} ({fmt(value['min'])}-{fmt(value['max'])})"


def percent(value):
    if value is None:
        return "-"
    scaled = {k: (v * 100 if k in ("median", "min", "max") else v) for k, v in value.items()}
    return cell(scaled, 3) + " %"


def markdown(name, summary):
    lines = [
        f"# {name}",
        "",
        "Medians over the runs, with the minimum and maximum in brackets; latency in ms,",
        "throughput in requests a second, CPU in % of one CPU, memory in MiB.",
        "",
    ]
    if all(len(s["runs"]) == 1 for s in summary["sets"]):
        lines += [SINGLE_RUN, ""]
    for s in summary["sets"]:
        title = f"{s['platform']}, {s['dataset']}"
        for key in s:
            if key not in (
                "platform", "dataset", "runs", "manifests", "revisions", "start_states",
                "passed", "reconciled", "throughput", "error_rate", "groups", "components",
                "platform_total", "idle", "window", "whole_run", "answered", "steps", "work",
            ):  # fmt: skip
                title += f", {key} {s[key]}"
        lines += [
            f"## {title}",
            "",
            f"{len(s['runs'])} run{'s' if len(s['runs']) > 1 else ''} ({', '.join(s['runs'])});"
            f" passed {s['passed']}, reconciled {s['reconciled']};"
            f" revision {', '.join(r[:12] for r in s['revisions'])};"
            f" start state {', '.join(x[:8] for x in s['start_states'])}.",
        ]
        if "work" in s:
            lines.append(
                f"{s['work']['what']}: {cell(s['work']['count'], 0)} accounts in"
                f" {cell(s['work']['seconds'])} s, {cell(s['throughput'], 2)} accounts/s."
            )
        else:
            lines.append(
                f"Throughput {cell(s['throughput'], 2)} requests/s ({cell(s['answered'], 2)}"
                f" answered), errors {percent(s['error_rate'])}."
            )
        if s["window"]:
            lines.append(
                f"Measured over the steady window, the first {WARMUP} s of load left out"
                f" ({cell(s['window'], 0)} s); over the whole k6 run {s['whole_run']['passed']}"
                f" of {len(s['runs'])} runs passed, errors {percent(s['whole_run']['error_rate'])}."
            )
        if "steps" in s:
            lines += [
                "",
                "| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |",
                "|---|---|---|---|---|---|",
            ]
            lines += [
                f"| {step}x | {cell(row['answered'], 2)} | {percent(row['error_rate'])} |"
                f" {cell(row['p95'])} | {cell(row['p99'])} | {', '.join(row['missed']) or 'none'} |"
                for step, row in s["steps"].items()
            ]
        if s["groups"]:
            lines += [
                "",
                "| Group | p50 | p95 | p99 | Requests/s | Errors |",
                "|---|---|---|---|---|---|",
            ]
        for g, row in s["groups"].items():
            lines.append(
                f"| {g} | {cell(row['p50'])} | {cell(row['p95'])} | {cell(row['p99'])} |"
                f" {cell(row['rps'], 2)} | {percent(row['error_rate'])} |"
            )
        lines += [
            "",
            "| Component | CPU avg | CPU max | Memory avg | Memory max |",
            "|---|---|---|---|---|",
        ]
        rows = dict(s["components"])
        if "platform_total" in s:
            rows["(whole system)"] = s["platform_total"]
        for c, row in rows.items():
            lines.append(
                f"| {c} | {cell(row['cpu_avg'])} | {cell(row['cpu_max'])} |"
                f" {cell(row['mem_avg_mb'], 0)} | {cell(row['mem_max_mb'], 0)} |"
            )
        if "idle" in s:
            lines += [
                "",
                f"Idle before the load (whole system): CPU {cell(s['idle']['cpu_avg'])} %,"
                f" memory {cell(s['idle']['mem_avg_mb'], 0)} MiB.",
            ]
        lines.append("")
    for label, values in (summary.get("efficiency") or {}).items():
        lines += [f"## Scaling efficiency, {label}", "", "| N | Efficiency |", "|---|---|"]
        lines += [f"| {n} | {e:.2f} |" for n, e in values.items()]
        lines.append("")
    return "\n".join(lines)


def public_report(report):
    """The report with the host's other containers reduced to their count and summed CPU:
    their names belong to the workstation, not to the measurement."""
    context = report.get("context")
    if isinstance(context, dict) and isinstance(context.get("other_containers"), list):
        others = context["other_containers"]
        cpu = 0.0
        for other in others:
            try:
                cpu += float(str(other.get("cpu", "0")).rstrip("%"))
            except ValueError:
                pass
        context["other_containers"] = {"count": len(others), "cpu_percent": round(cpu, 1)}
    return report


def copy_runs(runs, out):
    for run in runs:
        source = run["path"]
        target = out / "runs" / run["manifest"] / run["run"]
        target.mkdir(parents=True, exist_ok=True)
        for name in COPIED:
            path = source / name
            if not path.is_file():
                continue
            if name == "report.json":
                report = public_report(json.loads(path.read_text()))
                (target / name).write_text(json.dumps(report, indent=1) + "\n")
            elif name == "k6-summary.json":
                # setup()'s data holds the operators' session cookies (lab_experiment.py)
                summary = json.loads(path.read_text())
                summary.pop("setup_data", None)
                (target / name).write_text(json.dumps(summary, indent=1) + "\n")
            elif name == "report.md":
                # the statements are cut at a fixed length, often after a space, which
                # `git diff --check` (make commit) refuses
                lines = [line.rstrip() for line in path.read_text().splitlines()]
                (target / name).write_text("\n".join(lines).rstrip("\n") + "\n")
            else:
                shutil.copyfile(path, target / name)
        for name in MANIFEST_COPIED:
            path = source.parent / name
            if path.is_file():
                shutil.copyfile(path, target.parent / name)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", required=True, help="the benchmark, the summary's title")
    parser.add_argument("--out", required=True, help="the directory for summary.json/.md")
    parser.add_argument("--by", help="a field of each report's scale: efficiency over it")
    parser.add_argument("--no-copy", action="store_true", help="summarize only")
    parser.add_argument("runs", nargs="+", help="run directories (report.json in each)")
    args = parser.parse_args(argv)
    try:
        runs = [load_run(d) for d in args.runs]
        summary = summarize(runs, args.by)
    except (ValueError, KeyError) as error:
        print(f"bench-summary: {error}", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    summary = {"benchmark": args.name, **summary}
    (out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    (out / "summary.md").write_text(markdown(args.name, summary))
    if not args.no_copy:
        copy_runs(runs, out)
    print(f"bench-summary: {out / 'summary.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
