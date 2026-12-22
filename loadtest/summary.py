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
   per component;
3. with `--by <field>` (a number each run's report records, such as the api's replicas),
   the scaling efficiency: throughput with N divided by N times the throughput with the
   smallest N, from the medians;
4. writes `summary.json` and `summary.md` to `--out`, and copies each run's manifest,
   report, k6 summary and reconciliations under `<out>/runs/` with the names of other
   containers on the host replaced by their count (no secret or personal data is in a
   run's files: the runners check for their secrets before they end).
"""

import argparse
import json
import shutil
import statistics
import sys
from pathlib import Path

METRICS = ("p50", "p95", "p99", "rps", "error_rate")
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
        "pass": report.get("pass"),
        "reconciled": (report.get("checks") or {}).get("reconciles"),
        "groups": groups,
        "throughput": round(sum(g.get("rps") or 0 for g in groups.values()), 2),
        "error_rate": report.get("error_rate", (report.get("checks") or {}).get("error_rate")),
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
            "error_rate": spread([r["error_rate"] for r in members]),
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
        if by is not None:
            entry[by] = key[2]
        sets.append(entry)
    result = {"sets": sets}
    if by is not None:
        result["efficiency"] = {}
        for platform, dataset in sorted({(s["platform"], s["dataset"]) for s in sets}):
            tput = {
                s[by]: s["throughput"]["median"]
                for s in sets
                if s["platform"] == platform and s["dataset"] == dataset and s["throughput"]
            }
            result["efficiency"][f"{platform} {dataset}"] = {
                str(n): e for n, e in efficiency(tput).items()
            }
    return result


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
    for s in summary["sets"]:
        title = f"{s['platform']}, {s['dataset']}"
        for key in s:
            if key not in (
                "platform", "dataset", "runs", "manifests", "revisions", "start_states",
                "passed", "reconciled", "throughput", "error_rate", "groups", "components",
                "platform_total", "idle",
            ):  # fmt: skip
                title += f", {key} {s[key]}"
        lines += [
            f"## {title}",
            "",
            f"{len(s['runs'])} runs ({', '.join(s['runs'])}); passed {s['passed']},"
            f" reconciled {s['reconciled']}; revision {', '.join(r[:12] for r in s['revisions'])};"
            f" start state {', '.join(x[:8] for x in s['start_states'])}.",
            f"Throughput {cell(s['throughput'], 2)} requests/s, errors {percent(s['error_rate'])}.",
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
            rows["(all nodes)"] = s["platform_total"]
        for c, row in rows.items():
            lines.append(
                f"| {c} | {cell(row['cpu_avg'])} | {cell(row['cpu_max'])} |"
                f" {cell(row['mem_avg_mb'], 0)} | {cell(row['mem_max_mb'], 0)} |"
            )
        if "idle" in s:
            lines += [
                "",
                f"Idle before the load (every node): CPU {cell(s['idle']['cpu_avg'])} %,"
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
            elif name == "report.md":
                text = path.read_text()
                (target / name).write_text(text if text.endswith("\n") else text + "\n")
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
