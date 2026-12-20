"""Soak the worker alone, one process per allocator variant, side by side (#683).

`make loadtest-worker-soak NAME=<dump> HOURS=8 [VARIANTS=default,arena2,trim,arena2-trim]`
runs this on the host (stdlib only); the app, worker and mcp of the load-test stack are
stopped.

1. restores the dump ~/.local/share/bss/loadtest/<NAME>.dump into one database per variant
   (`soak_<variant>`, next to the load-test database in lt-db) and migrates and analyses
   each, so every worker starts from the same data and none sees another's. Not `CREATE
   DATABASE ... TEMPLATE`: copying the 100k dataset in one statement stalled lt-db past
   its 3 s healthcheck and a backend crashed with it, every time it was tried;
2. starts one worker container per variant (`compose run` of lt-worker: its image, limits
   and cpuset), its DATABASE_URL pointed at its clone inside the container (the password
   never leaves it), the stub network's usage feed on at the soak's rate (23 records/s
   daily average, pinned to the peak hour: 70 a second), plus the variant's environment;
3. every SAMPLE seconds records each worker's resident set from its own report
   (worker_memory, app/worker/memory.py) and its container's memory (`docker stats`) to
   samples.jsonl;
4. after HOURS, saves each worker's log, removes the containers and the clones (unless
   --keep) and writes report.json and report.md: RSS per hour, the slope over the last
   hours, the peak, and the wake-up durations (from the wake-up log lines), the catch-up
   wake-ups (a billing run or a full review) apart from the steady ones.

`--report DIR` rebuilds the report of an earlier run from its saved files. The variants run
at the same time on the same CPUs, so they share every disturbance and compare fairly; their
absolute wake-up times are slower than a worker alone.
"""

# A host tool: fixed docker commands, and SQL built only from the variant names below.
# ruff: noqa: S603, S607, S608

import argparse
import ast
import json
import re
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

LT = ["./scripts/task-compose", "--loadtest"]
OUT = Path("loadtest/out")
MIB = 1 << 20
FEED_RATE = 23.0  # records/s, daily average: loadtest/run.py's soak
PEAK_HOUR = 20
# glibc as built, without the worker's trim (on by default since #683), and the three
# mitigations the issue named
VARIANTS = {
    "default": {"WORKER_MALLOC_TRIM": "false"},
    "arena2": {"MALLOC_ARENA_MAX": "2", "WORKER_MALLOC_TRIM": "false"},
    "trim": {"WORKER_MALLOC_TRIM": "true"},
    "arena2-trim": {"MALLOC_ARENA_MAX": "2", "WORKER_MALLOC_TRIM": "true"},
}
SLOPE_HOURS = 3.0  # the slope is fitted over the run's last hours
WAKE_LINE = re.compile(r"wake-up: Tick\(")
DURATIONS = re.compile(r"durations=(\{[^{}]*\})\)\s*$")
BILLED = re.compile(r"\bbilled=\[([^\]]*)\]")
REVIEWED = re.compile(r"\breviewed=(None|\d+)")


def log(message: str) -> None:
    print(f"worker-soak: {message}", flush=True)


def psql(sql: str, database: str | None = None) -> list[list[str]]:
    target = f'"{database}"' if database else '"$POSTGRES_DB"'
    out = subprocess.run(
        [
            *LT,
            "exec",
            "-T",
            "lt-db",
            "sh",
            "-c",
            f'exec psql -X -q -At -F "\t" -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d {target} -f -',
        ],
        input=sql,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line.split("\t") for line in out.splitlines() if line]


def clone(variant: str) -> str:
    return "soak_" + variant.replace("-", "_")


def worker_command(database: str) -> list[str]:
    """The worker on its clone: the URL's database replaced inside the container."""
    return [
        "sh",
        "-c",
        f'export DATABASE_URL="${{DATABASE_URL%/*}}/{database}"; exec python -m app.worker',
    ]


def environment(variant: str) -> dict[str, str]:
    return {
        "BSS_STUB_USAGE_RATE": str(FEED_RATE),
        "BSS_STUB_USAGE_HOUR": str(PEAK_HOUR),
        "WORKER_FAKE_NOW": "",
        **VARIANTS[variant],
    }


def restore(variant: str, dump: Path) -> None:
    """The dump into the variant's own database, migrated and analysed (as loadtest-restore)."""
    database = clone(variant)
    with dump.open("rb") as data:
        subprocess.run(
            [
                *LT,
                "exec",
                "-T",
                "lt-db",
                "sh",
                "-c",
                f'dropdb -U "$POSTGRES_USER" --force --if-exists {database}'
                f' && createdb -U "$POSTGRES_USER" {database}'
                f' && exec pg_restore -U "$POSTGRES_USER" -d {database} --no-owner -j 1',
            ],
            stdin=data,
            check=True,
        )
    subprocess.run(
        [
            *LT,
            "run",
            "--rm",
            "--no-deps",
            "lt-tools",
            "sh",
            "-c",
            f'export DATABASE_URL="${{DATABASE_URL%/*}}/{database}"; exec alembic upgrade head',
        ],
        check=True,
    )
    psql("ANALYZE", database)


def start(variant: str) -> str:
    args = [*LT, "run", "-d", "--no-deps", "--label", f"bss.soak={variant}"]
    for key, value in environment(variant).items():
        args += ["-e", f"{key}={value}"]
    out = subprocess.run(
        [*args, "lt-worker", *worker_command(clone(variant))],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return out.strip().splitlines()[-1]


def container_memory(containers: dict[str, str]) -> dict[str, float]:
    """Each variant's container memory in MiB (`docker stats`, by container ID)."""
    out = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{.ID}}\t{{.MemUsage}}"]
        + list(containers.values()),
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return memory_by_variant(out, containers)


def memory_by_variant(stats: str, containers: dict[str, str]) -> dict[str, float]:
    """docker stats prints the short ID; `containers` holds what `compose run -d` printed,
    the full one."""
    by_id = {}
    for line in stats.splitlines():
        short, usage = line.split("\t")
        by_id[short] = mib(usage.split("/")[0].strip())
    found = {}
    for variant, cid in containers.items():
        for short, value in by_id.items():
            if cid.startswith(short):
                found[variant] = value
    return found


def mib(text: str) -> float:
    """docker stats' `123.4MiB` / `1.2GiB` / `512KiB` in MiB."""
    units = {"KiB": 1 / 1024, "MiB": 1.0, "GiB": 1024.0, "B": 1 / MIB}
    for unit, factor in units.items():
        if text.endswith(unit):
            return float(text[: -len(unit)]) * factor
    raise ValueError(f"unknown size {text!r}")


def reported_rss(variant: str) -> int | None:
    rows = psql(
        "SELECT rss_bytes FROM worker_memory WHERE role = 'coordinator'"
        " ORDER BY reported_at DESC LIMIT 1",
        clone(variant),
    )
    return int(rows[0][0]) if rows else None


def wake_ups(log_text: str) -> list[dict]:
    """Each wake-up line of a worker's JSON log: its time, total seconds (the sum of its
    steps) and whether it was a catch-up (billed a date or reviewed every account)."""
    found = []
    for line in log_text.splitlines():
        try:
            record = json.loads(line[line.index("{") :])
        except ValueError:
            continue
        message = record.get("msg", "")
        if not WAKE_LINE.match(message):
            continue
        durations = DURATIONS.search(message)
        if durations is None:
            continue
        steps = ast.literal_eval(durations.group(1))
        billed = BILLED.search(message)
        reviewed = REVIEWED.search(message)
        found.append(
            {
                "ts": record["ts"],
                "seconds": round(sum(steps.values()), 3),
                "catch_up": bool(billed and billed.group(1).strip())
                or bool(reviewed and reviewed.group(1) == "None"),
                "steps": steps,
            }
        )
    return found


def slope(points: list[tuple[float, float]]) -> float | None:
    """Least-squares MiB per hour of (hours, MiB) points."""
    if len(points) < 2:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    spread = sum((x - mean_x) ** 2 for x in xs)
    if spread == 0:
        return None
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / spread


def summarise(samples: list[dict], logs: dict[str, str], hours: float) -> dict:
    """Per variant: RSS by hour (mean of the hour's samples), first and last hour, peak,
    the slope over the last SLOPE_HOURS, and the wake-up durations."""
    if not samples:
        return {"variants": {}}
    start = min(s["t"] for s in samples)
    result = {}
    for variant in sorted({s["variant"] for s in samples}, key=list(VARIANTS).index):
        points = [
            ((s["t"] - start) / 3600, s["rss"] / MIB)
            for s in samples
            if s["variant"] == variant and s.get("rss") is not None
        ]
        by_hour: dict[int, list[float]] = {}
        for hour, value in points:
            by_hour.setdefault(int(hour), []).append(value)
        end = max((h for h, _ in points), default=0)
        tail = [(h, v) for h, v in points if h >= end - SLOPE_HOURS]
        wakes = wake_ups(logs.get(variant, ""))
        steady = [w["seconds"] for w in wakes if not w["catch_up"]]
        result[variant] = {
            "environment": VARIANTS[variant],
            "samples": len(points),
            "rss_mib_by_hour": {h: round(statistics.fmean(v), 1) for h, v in by_hour.items()},
            "rss_mib_peak": round(max((v for _, v in points), default=0), 1),
            "rss_mib_last": round(points[-1][1], 1) if points else None,
            "slope_mib_per_hour_last": (round(s, 2) if (s := slope(tail)) is not None else None),
            "container_mib_peak": round(
                max(
                    (
                        x["container"]
                        for x in samples
                        if x["variant"] == variant and x.get("container")
                    ),
                    default=0,
                ),
                1,
            ),
            "wake_ups": len(wakes),
            "steady_wake_ups": len(steady),
            "steady_seconds_median": round(statistics.median(steady), 3) if steady else None,
            "steady_seconds_p95": (
                round(statistics.quantiles(steady, n=20)[18], 3) if len(steady) >= 20 else None
            ),
            "catch_ups": [{"ts": w["ts"], "seconds": w["seconds"]} for w in wakes if w["catch_up"]],
        }
    return {"hours": hours, "slope_hours": SLOPE_HOURS, "variants": result}


def markdown(name: str, summary: dict) -> str:
    variants = summary["variants"]
    hours = sorted({int(h) for v in variants.values() for h in v["rss_mib_by_hour"]})
    lines = [
        f"# {name}",
        "",
        "Worker resident set, MiB (mean of each hour's samples, the worker's own report):",
        "",
        "| Hour | " + " | ".join(variants) + " |",
        "|---|" + "---|" * len(variants),
    ]
    for hour in hours:
        cells = [
            str(v["rss_mib_by_hour"].get(hour, v["rss_mib_by_hour"].get(str(hour), "")))
            for v in variants.values()
        ]
        lines.append(f"| {hour} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "| Variant | Peak MiB | Last MiB | MiB/h, last "
        f"{summary.get('slope_hours', SLOPE_HOURS):g} h | Container peak MiB | Steady wake-ups"
        " | Median s | p95 s | Catch-up wake-ups (s) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for variant, v in variants.items():
        catch = ", ".join(f"{c['seconds']:.0f}" for c in v["catch_ups"]) or "none"
        lines.append(
            f"| {variant} | {v['rss_mib_peak']} | {v['rss_mib_last']} |"
            f" {v['slope_mib_per_hour_last']} | {v['container_mib_peak']} |"
            f" {v['steady_wake_ups']} | {v['steady_seconds_median']} |"
            f" {v['steady_seconds_p95']} | {catch} |"
        )
    return "\n".join(lines) + "\n"


def report(rundir: Path) -> int:
    meta = json.loads((rundir / "run.json").read_text())
    samples = [json.loads(line) for line in (rundir / "samples.jsonl").read_text().splitlines()]
    logs = {
        v: (rundir / f"worker-{v}.log").read_text()
        for v in meta["variants"]
        if (rundir / f"worker-{v}.log").exists()
    }
    summary = summarise(samples, logs, meta["hours"])
    (rundir / "report.json").write_text(json.dumps(summary, indent=2) + "\n")
    (rundir / "report.md").write_text(markdown(rundir.name, summary))
    print((rundir / "report.md").read_text())
    return 0


def stop(containers: dict[str, str], rundir: Path, keep: bool) -> None:
    for variant, name in containers.items():
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True, check=False)
        (rundir / f"worker-{variant}.log").write_text(logs.stdout + logs.stderr)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
        if not keep:
            psql(f'DROP DATABASE IF EXISTS "{clone(variant)}" WITH (FORCE)')


def main() -> int:
    parser = argparse.ArgumentParser(prog="worker_soak.py")
    parser.add_argument("--dump", type=Path, help="the dataset's dump")
    parser.add_argument("--hours", type=float, default=8.0)
    parser.add_argument("--variants", default=",".join(VARIANTS))
    parser.add_argument("--sample", type=float, default=30.0, help="seconds between samples")
    parser.add_argument("--keep", action="store_true", help="keep the clone databases")
    parser.add_argument("--report", type=Path, help="rebuild the report of an earlier run")
    args = parser.parse_args()
    if args.report:
        return report(args.report)
    variants = [v for v in args.variants.split(",") if v]
    unknown = [v for v in variants if v not in VARIANTS]
    if unknown or not variants:
        print(f"worker-soak: unknown variants {unknown}; known: {list(VARIANTS)}", file=sys.stderr)
        return 2
    if args.dump is None or not args.dump.is_file():
        print(f"worker-soak: no dump {args.dump}", file=sys.stderr)
        return 2
    name = f"worker-soak-{datetime.now().strftime('%Y%m%dT%H%M%S')}"
    rundir = OUT / name
    rundir.mkdir(parents=True)
    (rundir / "run.json").write_text(
        json.dumps(
            {
                "hours": args.hours,
                "variants": variants,
                "feed": [FEED_RATE, PEAK_HOUR],
                "dump": args.dump.name,
            },
            indent=2,
        )
        + "\n"
    )
    log(f"{name}: stopping lt-app, lt-worker and lt-mcp; restoring {args.dump.name} per variant")
    subprocess.run([*LT, "rm", "--stop", "--force", "lt-app", "lt-worker", "lt-mcp"], check=True)
    for variant in variants:
        restore(variant, args.dump)
    containers: dict[str, str] = {}
    try:
        for variant in variants:
            containers[variant] = start(variant)
            log(f"{variant}: {containers[variant]} {environment(variant)}")
        deadline = time.monotonic() + args.hours * 3600
        with (rundir / "samples.jsonl").open("a") as out:
            while time.monotonic() < deadline:
                now = datetime.now(UTC).timestamp()
                memory = container_memory(containers)
                for variant in variants:
                    try:
                        rss = reported_rss(variant)
                    except subprocess.CalledProcessError:
                        rss = None
                    out.write(
                        json.dumps(
                            {
                                "t": now,
                                "variant": variant,
                                "rss": rss,
                                "container": memory.get(variant),
                            }
                        )
                        + "\n"
                    )
                out.flush()
                time.sleep(args.sample)
    finally:
        stop(containers, rundir, args.keep)
    return report(rundir)


if __name__ == "__main__":
    sys.exit(main())
