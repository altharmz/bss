"""Usage ingestion capacity: the worker's feed at a set rate on a controlled run (#789).

`make loadtest-ingest RATE=<records/s> [MINUTES=60] [BACKLOG=<seconds>] [DATASET=100k]
[DATE=2026-12-19] [AT=19:00]` runs this on the host (stdlib only), docs/loadtest.md "Usage
ingestion":

1. prepares a controlled run (`loadtest/bench.py prepare`, K-17): the database copied from
   the dataset's frozen template, the start state measured, the worker started on the
   business date with its clock running from DATE AT (`WORKER_FAKE_CLOCK=running`; after
   the dataset's recorded history, on its last billed date, so nothing is billed) and
   the stub network's feed on: RATE records/s (the shape's peak hour pinned, so the rate
   holds for the whole run) and, with BACKLOG, that many seconds of the feed made at once on
   the first call (an intake outage to drain). The feed settings are part of the run's
   configuration hash;
2. resets pg_stat_statements and snapshots the database's and the usage partitions' block
   counters, then for MINUTES samples `docker stats` of lt-worker and lt-db every 15 s;
3. saves the worker's log, the top statements and the counters again, stops lt-app,
   lt-worker and lt-mcp, counts the run's records in usage_record (by the generator's id
   prefix: all of them, each once, numbered without a gap) and runs `make reconcile`;
4. writes report.json and report.md beside the run manifest: the throughput (records
   stored per second, per 5 minutes), the feed lag (from the worker's `stub usage load:`
   lines), the backlog's drain time, the wake-ups, the CPU of the worker and the database,
   the block reads per stored record and the top statements.

`--report DIR` rebuilds the report of an earlier run from its saved files.
"""

# A host tool: fixed docker and make commands; SQL from a validated id prefix and date only.
# ruff: noqa: S603, S607, S608

import argparse
import ast
import json
import os
import re
import statistics
import subprocess
import sys
import threading
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "loadtest" / "out"
LT = ["./scripts/task-compose", "--loadtest"]
APPS = ("lt-app", "lt-worker", "lt-mcp")
SAMPLED = ("lt-worker", "lt-db")
PEAK_HOUR = 20
PEAK_FACTOR = 3.04  # app/integrations/network/usage_load.py SHAPE[20]; the shape's mean is 1
BATCH = 500  # app/worker/usage.py
SAMPLE_SECONDS = 15
WINDOW = timedelta(minutes=5)
FEED_LINE = re.compile(
    r'"ts": "([^"]+)".*stub usage load: queued=(\d+) made=(\d+) dropped=(\d+)'
    r" lag_seconds=([\d.]+)"
)
PREFIX_LINE = re.compile(r"stub usage load: prefix=(lt-gen-\d{8}T\d{6})\b")
WAKE_LINE = re.compile(r'"ts": "([^"]+)".*wake-up: Tick\(.*durations=(\{[^{}]*\})\)')
MANIFEST_LINE = re.compile(r"bench-prepare: run manifest (\S+)")
COUNTERS_SQL = """
SELECT 'db', blks_read, blks_hit, tup_inserted, xact_commit
  FROM pg_stat_database WHERE datname = current_database()
UNION ALL
SELECT 'idx:' || s.indexrelname, s.idx_blks_read, s.idx_blks_hit, 0, 0
  FROM pg_statio_user_indexes s WHERE s.relname LIKE 'usage_record%'
UNION ALL
SELECT 'size:' || c.relname, pg_relation_size(c.oid), pg_indexes_size(c.oid), 0, 0
  FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
 WHERE i.inhparent = 'usage_record'::regclass;
"""
TOP_SQL = """
SELECT calls, round(total_exec_time::numeric, 1), round(mean_exec_time::numeric, 2), rows,
       shared_blks_read, left(regexp_replace(query, '\\s+', ' ', 'g'), 140)
  FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 10;
"""


def log(message):
    print(f"ingest: {message}", flush=True)


# --- the pure parts (tests/ops/test_ingest.py) ------------------------------------------


def daily_rate(rate):
    """BSS_STUB_USAGE_RATE (the daily average) that gives `rate` records/s at the pinned
    peak hour."""
    if rate <= 0:
        raise ValueError(f"RATE={rate}: records/s, positive")
    return round(rate / PEAK_FACTOR, 6)


def feed_environment(rate, backlog):
    if backlog < 0:
        raise ValueError(f"BACKLOG={backlog}: seconds, not negative")
    return {
        "LOADTEST_STUB_USAGE_RATE": str(daily_rate(rate)),
        "LOADTEST_STUB_USAGE_HOUR": str(PEAK_HOUR),
        "LOADTEST_STUB_USAGE_BACKLOG": str(int(backlog)),
        "LOADTEST_WORKER_FAKE_CLOCK": "running",
    }


def ts(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def feed_lines(worker_log):
    """The worker's `stub usage load:` lines: (time, queued, made, dropped, lag)."""
    return [
        (ts(t), int(q), int(m), int(d), float(lag))
        for t, q, m, d, lag in FEED_LINE.findall(worker_log)
    ]


def run_prefix(worker_log):
    found = PREFIX_LINE.findall(worker_log)
    if len(set(found)) != 1:
        raise ValueError(f"expected one generator prefix in the worker log, found {found}")
    return found[0]


def percentile(values, share):
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[min(len(ordered) - 1, round(share * (len(ordered) - 1)))]


def feed_summary(lines, start, end, rate, backlog):
    """Throughput, lag and drain time from the feed lines within [start, end].

    A line is logged when the worker asks the feed for a batch, before storing it:
    `made - queued` is what the worker had stored by then. The backlog is drained at the
    first line after the first one that finds less than a batch waiting. The backlog is
    made by the worker's first feed call, which may come before `start` (the worker starts
    with the prepare): its size and drain come from all the lines, from that first one."""
    every = lines
    lines = [line for line in lines if start <= line[0] <= end]
    if not lines:
        return {"samples": 0}
    first, last = lines[0], lines[-1]
    stored = [(t, made - queued) for t, queued, made, _, _ in lines]
    seconds = (last[0] - first[0]).total_seconds()
    windows = []
    at = first[0]
    while at < last[0]:
        # from the last line at the window's start to the last line inside it
        prev = [x for x in stored if x[0] <= at][-1]
        cur = [x for x in stored if x[0] < at + WINDOW][-1]
        span = (cur[0] - prev[0]).total_seconds()
        inside = [line[4] for line in lines if at <= line[0] < at + WINDOW]
        windows.append(
            {
                "from_minute": round((at - first[0]).total_seconds() / 60, 1),
                "stored_per_second": round((cur[1] - prev[1]) / span, 1) if span else None,
                "max_lag_seconds": max(inside) if inside else None,
            }
        )
        at += WINDOW
    lags = [line[4] for line in lines]
    made = every[0] if backlog else None
    drained = next((line for line in every[1:] if line[1] < BATCH), None) if backlog else None
    return {
        "samples": len(lines),
        "offered_per_second": rate,
        "seconds": round(seconds, 1),
        "stored": stored[-1][1] - stored[0][1],
        "stored_per_second": round((stored[-1][1] - stored[0][1]) / seconds, 1)
        if seconds
        else None,
        "made": last[2],
        "dropped": last[3],
        "max_queued": max(line[1] for line in lines),
        "last_queued": last[1],
        "lag_seconds": {
            "p50": percentile(lags, 0.5),
            "p95": percentile(lags, 0.95),
            "max": max(lags),
            "last": lags[-1],
        },
        "backlog_seconds": backlog,
        "backlog_records": made[1] if backlog else 0,
        "drained_after_seconds": round((drained[0] - made[0]).total_seconds(), 1)
        if drained
        else None,
        "windows": windows,
    }


def wakeups(worker_log, start, end):
    """The wake-ups that ended within [start, end]: their count and the durations'
    median and p95, whole and of the feed's step (prepaid_commands holds it)."""
    rows = []
    for t, durations in WAKE_LINE.findall(worker_log):
        if start <= ts(t) <= end:
            parsed = ast.literal_eval(durations)
            rows.append((sum(parsed.values()), parsed.get("prepaid_commands", 0.0)))
    if not rows:
        return {"count": 0}
    whole, feed = [r[0] for r in rows], [r[1] for r in rows]
    return {
        "count": len(rows),
        "median_seconds": round(statistics.median(whole), 1),
        "p95_seconds": round(percentile(whole, 0.95), 1),
        "prepaid_commands_median_seconds": round(statistics.median(feed), 1),
        "prepaid_commands_share": round(sum(feed) / sum(whole), 3) if sum(whole) else None,
    }


def counters(rows):
    return {r[0]: [int(v) for v in r[1:]] for r in rows}


def database_load(before, after, stored):
    """Block reads and hits of the database and of the usage_record indexes between two
    counter snapshots, per stored record."""
    db0, db1 = before["db"], after["db"]
    read, hit = db1[0] - db0[0], db1[1] - db0[1]
    indexes = {}
    for key, value in after.items():
        if key.startswith("idx:") and key in before:
            delta = value[0] - before[key][0]
            if delta:
                indexes[key[4:]] = delta
    sizes = {
        key[5:]: {"heap_mb": round(v[0] / 2**20, 1), "indexes_mb": round(v[1] / 2**20, 1)}
        for key, v in after.items()
        if key.startswith("size:") and v[0]
    }
    return {
        "blocks_read": read,
        "blocks_hit": hit,
        "hit_ratio": round(hit / (read + hit), 4) if read + hit else None,
        "tuples_inserted": db1[2] - db0[2],
        "commits": db1[3] - db0[3],
        "blocks_read_per_record": round(read / stored, 2) if stored else None,
        "usage_index_reads": dict(sorted(indexes.items(), key=lambda kv: -kv[1])[:8]),
        "usage_partitions_after": sizes,
    }


def container_summary(samples):
    out = {}
    for service in SAMPLED:
        cpu = [s[service]["cpu"] for s in samples if service in s]
        mem = [s[service]["mem_mb"] for s in samples if service in s]
        if cpu:
            out[service] = {
                "cpu_avg": round(sum(cpu) / len(cpu), 1),
                "cpu_p95": round(percentile(cpu, 0.95), 1),
                "mem_max_mb": round(max(mem), 1),
            }
    return out


def integrity(row, seen_stored):
    """The run's records in usage_record: (count, distinct ids, highest sequence number).
    Every record the worker stored is there once and none is missing: the generator numbers
    its records from 0 and the feed takes them in order."""
    count, distinct, highest = (int(v) if v not in ("", None) else -1 for v in row)
    ok = count == distinct == highest + 1 and count >= seen_stored
    return {
        "records": count,
        "distinct_ids": distinct,
        "highest_sequence": highest,
        "stored_per_worker_log": seen_stored,
        "pass": ok,
    }


def reconcile_verdict(start, end):
    """Every check that passed at the start passes at the end; a check that failed on the
    start's data (legacy findings) has no more violations than then."""
    before = {c["name"]: c for c in start["checks"]}
    rows = []
    for check in end["checks"]:
        was = before.get(check["name"], {})
        ok = check["status"] == "pass" or (
            was.get("status") == "fail" and check["violations"] <= was.get("violations", 0)
        )
        rows.append(
            {
                "name": check["name"],
                "start": was.get("status"),
                "end": check["status"],
                "violations": check["violations"],
                "pass": ok,
            }
        )
    return {"pass": all(r["pass"] for r in rows), "checks": rows}


def write_markdown(path, report):
    feed, run = report["feed"], report["run"]
    lines = [
        f"# Usage ingestion at {run['rate']} records/s"
        + (f" with a {run['backlog_seconds']} s backlog" if run["backlog_seconds"] else ""),
        "",
        f"Run manifest: `{run['manifest']}`; {run['minutes']} min from {run['started']}.",
        "",
        "| | |",
        "|---|---|",
        f"| Offered | {feed.get('offered_per_second')} records/s |",
        f"| Stored | {feed.get('stored')} records, {feed.get('stored_per_second')} records/s |",
        f"| Made / dropped by the stub | {feed.get('made')} / {feed.get('dropped')} |",
        f"| Queued at most / at the end | {feed.get('max_queued')} / {feed.get('last_queued')} |",
        f"| Lag p50 / p95 / max / last (s) | {feed.get('lag_seconds')} |",
        f"| Backlog records / drained after (s) | {feed.get('backlog_records')} /"
        f" {feed.get('drained_after_seconds')} |",
        f"| Wake-ups | {report['wakeups']} |",
        f"| Containers | {report['containers']} |",
        f"| Integrity | {report['integrity']} |",
        f"| Reconcile | {'pass' if report['reconcile']['pass'] else 'FAIL'} |",
        "",
        "## Database",
        "",
        "```",
        json.dumps(report["database"], indent=2),
        "```",
        "",
        "## Per 5 minutes",
        "",
        "| From minute | Stored/s | Max lag s |",
        "|---|---|---|",
        *(
            f"| {w['from_minute']} | {w['stored_per_second']} | {w['max_lag_seconds']} |"
            for w in feed.get("windows", [])
        ),
        "",
        "## Top statements",
        "",
        "| Calls | Total ms | Mean ms | Rows | Blocks read | Query |",
        "|---|---|---|---|---|---|",
        *(
            "| " + " | ".join(r[:5]) + f" | `{r[5].replace('|', '/')}` |"
            for r in report["top_statements"]
        ),
        "",
    ]
    path.write_text("\n".join(lines))


# --- the stack -------------------------------------------------------------------------------


def run(args, check=True, input_text=None, env=None):
    return subprocess.run(
        args, cwd=ROOT, capture_output=True, text=True, check=check, input=input_text, env=env
    )


PSQL = 'exec psql -X -q -At -F "\t" -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f -'


def psql(sql):
    out = run([*LT, "exec", "-T", "lt-db", "sh", "-c", PSQL], input_text=sql).stdout
    return [line.split("\t") for line in out.splitlines() if line]


def parse_mem(text):
    value = text.split("/")[0].strip()
    number = re.match(r"[\d.]+", value).group()
    unit = value[len(number) :].strip()
    return float(number) * {"B": 1 / 2**20, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024}.get(unit, 1)


class Stats(threading.Thread):
    def __init__(self, path, ids):
        super().__init__(daemon=True)
        self.path, self.ids, self.stop = path, ids, threading.Event()

    def run(self):
        names = {cid[:12]: s for s, cid in self.ids.items()}
        with self.path.open("a") as f:
            while not self.stop.is_set():
                started = time.monotonic()
                out = run(
                    ["docker", "stats", "--no-stream", "--format",
                     "{{.ID}}\t{{.CPUPerc}}\t{{.MemUsage}}", *self.ids.values()],
                    check=False,
                ).stdout  # fmt: skip
                row = {"t": datetime.now(UTC).isoformat(timespec="seconds")}
                for line in out.splitlines():
                    cid, cpu, mem = line.split("\t")
                    row[names.get(cid, cid)] = {
                        "cpu": float(cpu.rstrip("%")),
                        "mem_mb": round(parse_mem(mem), 1),
                    }
                f.write(json.dumps(row) + "\n")
                f.flush()
                self.stop.wait(max(0.0, SAMPLE_SECONDS - (time.monotonic() - started)))


def prepare(args):
    env = {**os.environ, **feed_environment(args.rate, args.backlog)}
    cmd = ["python3", "-B", "-u", "loadtest/bench.py", "prepare", "--dataset", args.dataset,
           "--date", args.date, "--at", args.at]  # fmt: skip
    result = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    found = MANIFEST_LINE.search(result.stdout)
    if result.returncode or not found:
        raise RuntimeError(f"bench prepare failed (exit {result.returncode})")
    return ROOT / found.group(1)


def report(directory):
    meta = json.loads((directory / "run.json").read_text())
    start, end = ts(meta["started"]), ts(meta["ended"])
    worker_log = (directory / "worker.log").read_text()
    lines = feed_lines(worker_log)
    feed = feed_summary(lines, start, end, meta["rate"], meta["backlog_seconds"])
    stored_seen = max((m - q for _, q, m, _, _ in lines), default=0)
    samples = [
        json.loads(line)
        for line in (directory / "stats.jsonl").read_text().splitlines()
        if line.strip()
    ]
    doc = {
        "run": meta,
        "feed": feed,
        "wakeups": wakeups(worker_log, start, end),
        "containers": container_summary(samples),
        "database": database_load(
            meta["counters_before"], meta["counters_after"], feed.get("stored")
        ),
        "top_statements": meta["top_statements"],
        "integrity": integrity(meta["integrity_row"], stored_seen),
        "reconcile": reconcile_verdict(
            json.loads((directory / "reconcile-start.json").read_text()),
            json.loads((directory / "reconcile-end.json").read_text()),
        ),
    }
    (directory / "report.json").write_text(json.dumps(doc, indent=2) + "\n")
    write_markdown(directory / "report.md", doc)
    log(f"report {directory.relative_to(ROOT) / 'report.md'}")
    return 0 if doc["integrity"]["pass"] and doc["reconcile"]["pass"] else 1


def measure(args):
    manifest = prepare(args)
    directory = manifest.parent
    run([*LT, "exec", "-T", "lt-db", "sh", "-c",
         'exec psql -X -q -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f -'],
        input_text=(ROOT / "loadtest" / "pg-stats-reset.sql").read_text())  # fmt: skip
    before = counters(psql(COUNTERS_SQL))
    started = datetime.now(UTC)
    ids = {s: run([*LT, "ps", "-q", s]).stdout.strip() for s in SAMPLED}
    stats = Stats(directory / "stats.jsonl", ids)
    stats.start()
    log(f"measuring {args.rate} records/s for {args.minutes} min (backlog {args.backlog} s)")
    deadline = time.monotonic() + args.minutes * 60
    while time.monotonic() < deadline:
        time.sleep(min(60, max(0.0, deadline - time.monotonic())))
    ended = datetime.now(UTC)
    stats.stop.set()
    stats.join()
    top = psql(TOP_SQL)
    after = counters(psql(COUNTERS_SQL))
    run([*LT, "stop", *APPS])
    worker_log = run([*LT, "logs", "--no-log-prefix", "lt-worker"]).stdout
    (directory / "worker.log").write_text(worker_log)
    prefix = run_prefix(worker_log)
    day = date.fromisoformat(args.date)
    row = psql(
        "SELECT count(*), count(DISTINCT network_record_id),"
        " max(split_part(network_record_id, '-', 4)::bigint) FROM usage_record"
        f" WHERE network_record_id LIKE '{prefix}-%'"
        f" AND event_date BETWEEN '{day - timedelta(days=1)}' AND '{day + timedelta(days=1)}';"
    )[0]
    known = set(OUT.glob("reconcile-*.json"))
    subprocess.run(["make", "--no-print-directory", "reconcile", "EXPECT=", "DATE=", "STACK="],
                   cwd=ROOT, check=False)  # fmt: skip
    new = sorted(set(OUT.glob("reconcile-*.json")) - known)
    if not new:
        raise RuntimeError("make reconcile wrote no report")
    new[-1].replace(directory / "reconcile-end.json")
    meta = {
        "manifest": str(manifest.relative_to(ROOT)),
        "rate": args.rate,
        "backlog_seconds": args.backlog,
        "minutes": args.minutes,
        "feed_environment": feed_environment(args.rate, args.backlog),
        "started": started.isoformat(timespec="seconds"),
        "ended": ended.isoformat(timespec="seconds"),
        "prefix": prefix,
        "counters_before": before,
        "counters_after": after,
        "top_statements": top,
        "integrity_row": row,
    }
    (directory / "run.json").write_text(json.dumps(meta, indent=2) + "\n")
    return report(directory)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--rate", type=float)
    parser.add_argument("--minutes", type=float, default=60)
    parser.add_argument("--backlog", type=int, default=0)
    parser.add_argument("--dataset", default="100k")
    parser.add_argument("--date", default="2026-12-19")
    parser.add_argument("--at", default="19:00")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.report:
            return report(args.report.resolve())
        if not args.rate:
            raise ValueError("RATE=<records/s> is required")
        feed_environment(args.rate, args.backlog)
        return measure(args)
    except (ValueError, RuntimeError) as error:
        print(f"ingest: {error}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as error:
        print(f"ingest: {error.cmd[0]} failed (exit {error.returncode})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
