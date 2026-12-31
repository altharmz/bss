"""Controlled measurement runs (K-17, #786, docs/loadtest.md "Controlled runs").

A controlled run starts from a copy of a frozen template database of a dataset, on a pinned
business date, with its revision, images and configuration recorded in a run manifest
(JSON) that is stored with every result. Two runs are comparable when everything but the
variable under test is equal; `compare` refuses the rest.

- `python3 -B loadtest/bench.py prepare --dataset 10k|100k --date YYYY-MM-DD [--dump NAME]
  [--fresh] [--at HH:MM]` (`make loadtest-bench-prepare`) prepares the Compose load-test stack: the
  template `bench_<dataset>` restored once from the dataset's dump (or again with
  --fresh), the stack's database dropped and copied from it (CREATE DATABASE ... TEMPLATE,
  timed), the start state measured (the rows of every table, make reconcile's checks and
  billing digest), then lt-app, lt-worker and lt-mcp started with the worker's clock on
  the business date (LOADTEST_WORKER_FAKE_NOW) and the manifest written.
- `python3 -B loadtest/bench.py compare A B [--vary FIELD]` (`make loadtest-bench-compare`)
  compares two run manifests (of Compose, of the lab's `make lab-bench-prepare`, or one of
  each) and refuses, with a non-zero exit, runs that differ in anything but FIELD and
  what FIELD implies.

The pure parts (the business clock, the start state, the manifest, the comparison) are
shared with scripts/lab_bench.py. A host tool: the standard library only, fixed docker and
make commands. Decisions: docs/decisions/platform.md (K-17).
"""

# SQL built only from validated dataset names and a parsed date.
# ruff: noqa: S603, S607, S608

import argparse
import hashlib
import json
import os
import platform as platform_module
import re
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "loadtest" / "out"
STATE_SQL = Path(__file__).with_name("bench-state.sql")
DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
DUMPS = DATA_HOME / "bss" / "loadtest"  # make loadtest-dump's and lab-dump's directory
SCHEMA = 1  # the run manifest's format
# The datasets and the dump each is restored from (DUMP= overrides). The 100k one is the
# settled lab dump of 19 December (docs/lab-experiments.md); the 10k one was seeded with
# the 100k shape for #786 (make loadtest-seed N=10000 DAYS=35 USAGE_DAYS=7, stopped after
# day 31 as the 100k one was; last daily run 16 December).
DATASETS = {
    "10k": "seed10k-20261221",
    "100k": "seed100k-lab-settled-20261219",
}
TZ = "Europe/Istanbul"  # BILLING_TZ (app/config.py)
RUN_AT = dtime(0, 30)  # BILLING_RUN_AT (app/config.py)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# Environment variables whose values never enter a manifest or a hash: only whether set.
SECRET = re.compile(r"PASSWORD|SECRET|TOKEN|DATABASE_URL", re.IGNORECASE)
# What the business date sets; recorded as the business date, not as configuration, so two
# runs of one configuration on different dates compare on the date alone.
CLOCK = "WORKER_FAKE_NOW"
# The fields a comparison looks at, and what a field under test may also change: a new
# revision brings its own images and manifests, another platform its own configuration
# and image references, another dataset its own start state.
FIELDS = ("platform", "revision", "images", "configuration", "dataset", "business_date", "start")
IMPLIES = {
    "revision": ("images", "configuration"),
    "platform": ("configuration",),
    "dataset": ("start",),
}


# --- the business date ----------------------------------------------------------------


def business_date(text):
    try:
        return date.fromisoformat(text or "")
    except ValueError:
        raise ValueError(f"DATE={text!r} is not a date (YYYY-MM-DD)") from None


def clock_time(text):
    """AT=HH:MM, the worker's clock on the business date."""
    try:
        return dtime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"AT={text!r} is not a time of day (HH:MM)") from None


def worker_fake_now(day, tz=TZ, run_at=RUN_AT, at=None):
    """The worker's pinned clock for the business date `day`: one minute after the daily
    run's time on that date, in the billing time zone, as make loadtest-billing-run pins it
    (loadtest/billing_run.py); with `at`, that time of the date instead (a run that must
    start after the dataset's recorded history, as the usage feed's, #789)."""
    if at is not None:
        return datetime.combine(day, at, tzinfo=ZoneInfo(tz)).isoformat()
    pinned = datetime.combine(day, run_at, tzinfo=ZoneInfo(tz)) + timedelta(minutes=1)
    return pinned.isoformat()


# --- the dataset and its template ---------------------------------------------------------


def dataset_dump(dataset, dump=None):
    """The dump name a dataset is restored from."""
    if dataset not in DATASETS:
        raise ValueError(f"DATASET={dataset!r}: one of {', '.join(DATASETS)}")
    name = dump or DATASETS[dataset]
    if not NAME.fullmatch(name):
        raise ValueError(f"DUMP={name!r} is not a dump name (letters, digits, . _ -)")
    return name


def template_name(dataset):
    """The frozen template database of a dataset."""
    return "bench_" + re.sub(r"[^a-z0-9]", "_", dataset.lower())


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def template_identity(dataset, dump, dump_sha256, frozen_at, restore_seconds):
    """What the template database's comment records: where it came from and when."""
    return {
        "dataset": dataset,
        "dump": dump,
        "dump_sha256": dump_sha256,
        "frozen_at": frozen_at,
        "restore_seconds": restore_seconds,
    }


def parse_comment(text):
    """A template's comment as written by template_identity, or None."""
    try:
        found = json.loads(text or "")
    except ValueError:
        return None
    return found if isinstance(found, dict) and "dump_sha256" in found else None


def template_usable(comment, dump, dump_sha256):
    """Whether an existing template was frozen from this very dump."""
    found = parse_comment(comment)
    return bool(found) and found["dump"] == dump and found["dump_sha256"] == dump_sha256


def copy_sql(database, template, owner=None):
    """The copy: the run database dropped (its sessions ended) and created from the template.
    FILE_COPY copies the files after a checkpoint instead of writing every page to the WAL
    (PostgreSQL 15's default, WAL_LOG): faster for a database of gigabytes, and the WAL of
    the primary does not grow by the database's size."""
    owner_clause = f' OWNER "{owner}"' if owner else ""
    return (
        f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE);\n'
        "SELECT 'copy-start', extract(epoch FROM clock_timestamp());\n"
        f'CREATE DATABASE "{database}"{owner_clause} TEMPLATE "{template}" STRATEGY FILE_COPY;\n'
        "SELECT 'copy-end', extract(epoch FROM clock_timestamp());\n"
    )


def freeze_sql(database, template, comment):
    """The restored run database renamed to the template, which no session may then open."""
    quoted = comment.replace("'", "''")
    return (
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
        f" WHERE datname = '{database}' AND pid <> pg_backend_pid();\n"
        f'ALTER DATABASE "{database}" RENAME TO "{template}";\n'
        f'ALTER DATABASE "{template}" WITH IS_TEMPLATE true ALLOW_CONNECTIONS false;\n'
        f"COMMENT ON DATABASE \"{template}\" IS '{quoted}';\n"
    )


def drop_template_sql(template):
    return f'ALTER DATABASE "{template}" WITH IS_TEMPLATE false;\nDROP DATABASE "{template}";\n'


TEMPLATE_SQL = (
    "SELECT coalesce(shobj_description(oid, 'pg_database'), '')"
    " FROM pg_database WHERE datname = '{name}';"
)


def copy_seconds(rows):
    """The copy's seconds from copy_sql's two clock readings."""
    marks = {row[0]: float(row[1]) for row in rows if row and row[0] in ("copy-start", "copy-end")}
    return round(marks["copy-end"] - marks["copy-start"], 2)


# --- the start state ----------------------------------------------------------------------


def canonical_sha256(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


# The daily run whose billing digest the start state records: the latest one that billed
# any account. An empty run (a worker that ran on the empty database before a seed, as in
# the 10k dump) would give a digest of nothing.
DIGEST_DAY_SQL = (
    "SELECT coalesce(max(r.run_date)::text, '') FROM billing_run r WHERE r.kind = 'daily'"
    " AND EXISTS (SELECT FROM billing_run_account a WHERE a.run_id = r.id);"
)


def digest_day(rows):
    """DIGEST_DAY_SQL's answer as a date, or None (no daily run billed anything)."""
    text = rows[0][0] if rows and rows[0] else ""
    return date.fromisoformat(text) if text else None


def table_rows(rows):
    """bench-state.sql's lines as {table: rows}."""
    return {name: int(count) for name, count in rows}


def start_state(tables, reconcile):
    """The start state of a run: the rows of every table, make reconcile's checks (status
    and violations) and its billing digest, and one SHA-256 over all three. The report's
    times and samples are left out: they differ between equal states."""
    state = {
        "tables": tables,
        "checks": {
            c["name"]: {"status": c["status"], "violations": c["violations"]}
            for c in reconcile.get("checks", [])
        },
        "digest": reconcile.get("digest"),
    }
    return {**state, "sha256": canonical_sha256(state)}


# --- the configuration -------------------------------------------------------------------


def redacted_env(entries):
    """A container's `NAME=value` environment as a dict, secret values replaced by whether
    they are set, the business date left out."""
    found = {}
    for entry in entries or []:
        name, _, value = entry.partition("=")
        if name == CLOCK:
            continue
        found[name] = ("<set>" if value else "<empty>") if SECRET.search(name) else value
    return dict(sorted(found.items()))


def container_configuration(inspect):
    """What a running container's `docker inspect` says about its configuration: command,
    environment (redacted), cpuset, CPU and memory limits, read-only root and tmpfs. Names,
    ids and the image are left out (the image is recorded by itself)."""
    config, host = inspect.get("Config", {}), inspect.get("HostConfig", {})
    return {
        "command": [*(config.get("Entrypoint") or []), *(config.get("Cmd") or [])],
        "environment": redacted_env(config.get("Env")),
        "cpuset": host.get("CpusetCpus", ""),
        "nano_cpus": host.get("NanoCpus", 0),
        "memory": host.get("Memory", 0),
        "memory_swap": host.get("MemorySwap", 0),
        "shm_size": host.get("ShmSize", 0),
        "read_only": host.get("ReadonlyRootfs", False),
        "tmpfs": sorted((host.get("Tmpfs") or {}).keys()),
    }


# --- the image --------------------------------------------------------------------------------


def content_of(inspect):
    """One image's content from its `docker image inspect`: a SHA-256 of its layers and its
    configuration, the labels Compose adds left out. With Docker's containerd image store an
    image's id is the digest of its index, which every build changes (its attestations), so
    the lab's pushed image and the load-test stack's never share an id; one build's layers
    and configuration are the same wherever it runs."""
    config = dict(inspect.get("Config") or {})
    labels = {
        k: v
        for k, v in (config.get("Labels") or {}).items()
        if not k.startswith("com.docker.compose.")
    }
    config["Labels"] = labels or None
    return canonical_sha256({"layers": inspect.get("RootFS", {}).get("Layers"), "config": config})


def image_content(reference):
    """content_of the local image `reference`, or None when Docker does not have it."""
    found = run(["docker", "image", "inspect", reference], check=False)
    if found.returncode or not found.stdout.strip():
        return None
    return content_of(json.loads(found.stdout)[0])


# --- the host -----------------------------------------------------------------------------


def cpu_model(cpuinfo):
    for line in cpuinfo.splitlines():
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip()
    return None


def mem_total(meminfo):
    for line in meminfo.splitlines():
        if line.startswith("MemTotal:"):
            return int(line.split()[1]) * 1024
    return None


def host_facts():
    """The machine the run ran on: CPU model and count, memory, kernel, Docker's share."""
    read = lambda path: Path(path).read_text() if Path(path).exists() else ""  # noqa: E731
    docker = run(["docker", "info", "--format", "{{json .}}"], check=False)
    info = json.loads(docker.stdout) if docker.returncode == 0 and docker.stdout.strip() else {}
    return {
        "cpu_model": cpu_model(read("/proc/cpuinfo")),
        "logical_cpus": os.cpu_count(),
        "memory_bytes": mem_total(read("/proc/meminfo")),
        "kernel": platform_module.release(),
        "docker": {
            "version": info.get("ServerVersion"),
            "cpus": info.get("NCPU"),
            "memory_bytes": info.get("MemTotal"),
        },
    }


# --- the manifest -------------------------------------------------------------------------


def manifest(
    *,
    platform,
    revision,
    images,
    configuration,
    dataset,
    business,
    copy,
    start,
    host,
    resources,
    tools,
    prepared_at=None,
):
    """The run manifest (K-17): everything a result depends on, in one JSON document."""
    return {
        "schema": SCHEMA,
        "platform": platform,
        "prepared_at": prepared_at or datetime.now(UTC).isoformat(timespec="seconds"),
        "revision": revision,
        "images": images,
        "configuration": configuration,
        "dataset": dataset,
        "business_date": business,
        "template_copy": copy,
        "start": start,
        "host": host,
        "resources": resources,
        "tools": tools,
    }


def business(day, at=None):
    return {"date": day.isoformat(), CLOCK: worker_fake_now(day, at=at), "tz": TZ}


# --- the comparison -------------------------------------------------------------------------


def compared(doc, field, across):
    """The value of `field` a comparison looks at. Across platforms the images are compared
    by the bss image's content (content_of: the same for one build wherever it runs),
    within one platform by every reference, digest and id recorded."""
    if field == "images":
        images = doc.get("images", {})
        if across:
            return (images.get("bss") or {}).get("content")
        return dict(sorted(images.items()))
    if field == "configuration":
        return (doc.get("configuration") or {}).get("sha256")
    if field == "dataset":
        found = doc.get("dataset") or {}
        return {k: found.get(k) for k in ("name", "dump", "dump_sha256", "template")}
    if field == "business_date":
        return (doc.get("business_date") or {}).get(CLOCK)
    if field == "start":
        return (doc.get("start") or {}).get("sha256")
    return doc.get(field)


def compare(a, b, vary=None):
    """Each field of two run manifests: (field, a's value, b's value, verdict). A verdict is
    `equal`, `under test` (the field named by vary), `implied by <vary>`, or `DIFFERS`;
    the comparison is refused when any field DIFFERS (and when vary is not a field)."""
    if vary is not None and vary not in FIELDS:
        raise ValueError(f"VARY={vary!r}: one of {', '.join(FIELDS)}")
    if a.get("schema") != SCHEMA or b.get("schema") != SCHEMA:
        raise ValueError(f"not run manifests of schema {SCHEMA}")
    across = a.get("platform") != b.get("platform")
    rows = []
    for field in FIELDS:
        left, right = compared(a, field, across), compared(b, field, across)
        if left == right:
            verdict = "equal"
        elif field == vary:
            verdict = "under test"
        elif field in IMPLIES.get(vary, ()):
            verdict = f"implied by {vary}"
        else:
            verdict = "DIFFERS"
        rows.append((field, left, right, verdict))
    return rows


def refused(rows):
    return [field for field, _, _, verdict in rows if verdict == "DIFFERS"]


def short(value, width=44):
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True)
    if text and len(text) > width:
        text = text[: width - 3] + "..."
    return text


def compare_report(rows, a_name, b_name):
    lines = [f"| field | {a_name} | {b_name} | verdict |", "|---|---|---|---|"]
    lines += [f"| {f} | {short(left)} | {short(right)} | {v} |" for f, left, right, v in rows]
    return "\n".join(lines)


def table_differences(a, b):
    """The tables whose rows differ between two manifests' start states."""
    left = (a.get("start") or {}).get("tables", {})
    right = (b.get("start") or {}).get("tables", {})
    return {
        t: (left.get(t), right.get(t))
        for t in sorted(set(left) | set(right))
        if left.get(t) != right.get(t)
    }


def start_differences(a, b):
    """The parts of two start states that differ: the tables' rows, the reconciliation's
    checks, the billing digest."""
    left, right = a.get("start") or {}, b.get("start") or {}
    return [part for part in ("tables", "checks", "digest") if left.get(part) != right.get(part)]


def cmd_compare(args):
    a, b = (json.loads(Path(p).read_text()) for p in (args.a, args.b))
    try:
        rows = compare(a, b, args.vary)
    except ValueError as error:
        print(f"bench-compare: {error}", file=sys.stderr)
        return 2
    print(compare_report(rows, "A", "B"))
    print(f"A: {args.a}\nB: {args.b}")
    parts = start_differences(a, b)
    if parts:
        print(f"start state, parts that differ: {', '.join(parts)}")
    tables = table_differences(a, b)
    if tables:
        print("start state, tables that differ (A, B):")
        for name, (left, right) in tables.items():
            print(f"  {name}: {left}, {right}")
    found = refused(rows)
    if found:
        print(
            f"bench-compare: REFUSED - {', '.join(found)} differ"
            + (f" beyond the variable under test ({args.vary})" if args.vary else "")
            + ": a difference between these runs would have more than one cause",
            file=sys.stderr,
        )
        return 1
    under = [f for f, _, _, v in rows if v == "under test"]
    print(
        "bench-compare: comparable - "
        + (f"they differ only in {args.vary}" if under else "identical in every field")
    )
    return 0


# --- the Compose load-test stack ---------------------------------------------------------------

LT = ["./scripts/task-compose", "--loadtest"]
APPS = ("lt-app", "lt-worker", "lt-mcp")
K6_CPUS = os.environ.get("LOADTEST_K6_CPUS", "8-9")
K6_IMAGE_SERVICE = "lt-k6"


def run(args, check=True, input_text=None, env=None):
    return subprocess.run(
        args, cwd=ROOT, capture_output=True, text=True, check=check, input=input_text, env=env
    )


def lt_psql(sql, database=None):
    """psql in lt-db as the stack's superuser, on `database` (default the stack's own):
    rows split on tabs."""
    target = f'"{database}"' if database else '"$POSTGRES_DB"'
    out = run(
        [*LT, "exec", "-T", "lt-db", "sh", "-c",
         f'exec psql -X -q -At -F "\t" -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d {target} -f -'],
        input_text=sql,
    ).stdout  # fmt: skip
    return [line.split("\t") for line in out.splitlines() if line]


def lt_env(name):
    return run([*LT, "exec", "-T", "lt-db", "printenv", name]).stdout.strip()


def make(*args, env=None):
    result = subprocess.run(["make", "--no-print-directory", *args], cwd=ROOT, env=env, check=False)
    if result.returncode:
        raise RuntimeError(f"make {args[0]} failed (exit {result.returncode})")


def compose_reconcile(directory, day):
    """make reconcile on lt-db, its digest of the daily run of `day`; the report, also
    copied to `directory`."""
    known = set(OUT.glob("reconcile-*.json"))
    env = {k: v for k, v in os.environ.items() if k not in ("EXPECT", "DATE", "STACK")}
    subprocess.run(
        ["make", "--no-print-directory", "reconcile", "EXPECT=", f"DATE={day or ''}", "STACK="],
        cwd=ROOT, env=env, check=False,
    )  # fmt: skip
    new = sorted(set(OUT.glob("reconcile-*.json")) - known)
    if not new:
        raise RuntimeError("make reconcile wrote no report")
    target = directory / "reconcile-start.json"
    new[-1].replace(target)
    return json.loads(target.read_text())


def reconcile_holds(start, after):
    """make reconcile after a measured run against the run's start state: every check that
    passed at the start passes after it, and a check that failed at the start (a known
    finding, #797) has no more violations; the billing digest is the start state's, not a
    check of the run. Each failed condition as a line; none when it holds."""
    if not after or not after.get("checks"):
        return ["make reconcile wrote no checks after the run"]
    earlier = {c["name"]: c for c in (start or {}).get("checks", [])}
    failed = []
    for check in after["checks"]:
        name, old = check["name"], earlier.get(check["name"])
        if name == "billing_digest":
            continue
        if old is None or old["status"] == "pass":
            if check["status"] != "pass":
                failed.append(f"{name}: {check['violations']} violations")
        elif check["violations"] > old["violations"]:
            failed.append(f"{name}: {check['violations']} violations, {old['violations']} before")
    return failed


def containers(services):
    ids = {}
    for service in services:
        found = run([*LT, "ps", "-q", service]).stdout.strip()
        if found:
            ids[service] = found
    return ids


def inspect(ids):
    if not ids:
        return {}
    listed = json.loads(run(["docker", "inspect", *ids.values()]).stdout)
    by_id = {item["Id"]: item for item in listed}
    return {s: next(v for k, v in by_id.items() if k.startswith(i)) for s, i in ids.items()}


def compose_tools(found):
    version = run(["docker", "compose", "version", "--short"], check=False).stdout.strip()
    server = lt_psql("SHOW server_version;")[0][0]
    k6 = re.search(
        rf"{K6_IMAGE_SERVICE}:\s*\n\s*image:\s*(\S+)", (ROOT / "compose.loadtest.yaml").read_text()
    )
    return {
        "docker_compose": version,
        "postgresql": server,
        "lt-db image": found.get("lt-db", {}).get("Config", {}).get("Image"),
        "k6": k6.group(1) if k6 else None,
    }


def git(*args):
    return run(["git", *args]).stdout.strip()


def ensure_compose_template(dataset, dump, dump_path, dump_sha, database, fresh):
    """The template of the dataset in lt-db, frozen from this dump (restored first when it
    is missing, from another dump, or --fresh)."""
    template = template_name(dataset)
    rows = lt_psql(TEMPLATE_SQL.format(name=template), database="postgres")
    if rows and not fresh and template_usable(rows[0][0] if rows[0] else "", dump, dump_sha):
        print(f"bench-prepare: template {template} (frozen from {dump}) kept")
        return parse_comment(rows[0][0])
    if rows:
        print(f"bench-prepare: template {template} dropped (another dump, or --fresh)")
        lt_psql(drop_template_sql(template), database="postgres")
    print(f"bench-prepare: restoring {dump_path.name} into {database} for the template")
    started = time.monotonic()
    make("loadtest-restore", f"NAME={dump}")
    restore = round(time.monotonic() - started, 1)
    identity = template_identity(
        dataset, dump, dump_sha, datetime.now(UTC).isoformat(timespec="seconds"), restore
    )
    lt_psql(freeze_sql(database, template, json.dumps(identity)), database="postgres")
    print(f"bench-prepare: {database} frozen as template {template} (restored in {restore} s)")
    return identity


def cmd_prepare(args):
    day = business_date(args.date)
    # DUMP= of make loadtest-bench-api and loadtest-ingest arrives in the environment (#862)
    dump = dataset_dump(args.dataset, args.dump or os.environ.get("DUMP"))
    dump_path = DUMPS / f"{dump}.dump"
    if not dump_path.is_file():
        raise RuntimeError(f"no {dump_path} (make loadtest-dump or lab-dump writes one)")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    directory = OUT / f"bench-compose-{args.dataset}-{stamp}"
    directory.mkdir(parents=True)
    dump_sha = file_sha256(dump_path)
    clock = business(day, clock_time(args.at) if args.at else None)
    run([*LT, "rm", "--stop", "--force", *APPS])
    run([*LT, "up", "-d", "--wait", "lt-db"])
    database = lt_env("POSTGRES_DB")
    identity = ensure_compose_template(
        args.dataset, dump, dump_path, dump_sha, database, args.fresh
    )
    template = template_name(args.dataset)
    started = time.monotonic()
    seconds = copy_seconds(lt_psql(copy_sql(database, template), database="postgres"))
    total = round(time.monotonic() - started, 2)
    print(
        f"bench-prepare: {database} copied from {template} in {seconds} s ({total} s with the drop)"
    )
    make("loadtest-migrate")
    tables = table_rows(lt_psql(STATE_SQL.read_text()))
    reconcile = compose_reconcile(directory, digest_day(lt_psql(DIGEST_DAY_SQL)))
    start = start_state(tables, reconcile)
    env = {**os.environ, "LOADTEST_WORKER_FAKE_NOW": clock[CLOCK]}
    subprocess.run([*LT, "up", "-d", "--wait", *APPS], cwd=ROOT, env=env, check=True)
    found = inspect(containers(("lt-db", *APPS)))
    worker_env = dict(e.partition("=")[::2] for e in found["lt-worker"]["Config"]["Env"])
    if worker_env.get(CLOCK) != clock[CLOCK]:
        raise RuntimeError(f"lt-worker runs with {CLOCK}={worker_env.get(CLOCK)!r}")
    configuration = {s: container_configuration(found[s]) for s in sorted(found)}
    revision = git("rev-parse", "HEAD")
    dirty = bool(git("status", "--porcelain", "--untracked-files=no"))
    doc = manifest(
        platform="compose",
        revision=revision + ("-dirty" if dirty else ""),
        images={
            "bss": {
                "reference": found["lt-app"]["Config"]["Image"],
                "id": found["lt-app"]["Image"],
                "content": image_content(found["lt-app"]["Image"]),
            }
        },
        configuration={"sha256": canonical_sha256(configuration), "services": configuration},
        dataset={
            "name": args.dataset,
            "dump": dump,
            "dump_sha256": dump_sha,
            "template": template,
            "frozen": identity,
        },
        business=clock,
        copy={"seconds": seconds, "with_drop_seconds": total, "strategy": "FILE_COPY"},
        start=start,
        host=host_facts(),
        resources={
            "sut": {
                s: {k: configuration[s][k] for k in ("cpuset", "nano_cpus", "memory")}
                for s in configuration
            },
            "k6_cpuset": K6_CPUS,
        },
        tools=compose_tools(found),
    )
    path = directory / "manifest.json"
    path.write_text(json.dumps(doc, indent=2) + "\n")
    print(
        f"bench-prepare: start state {start['sha256'][:16]}"
        f" ({sum(tables.values())} rows in {len(tables)} tables)"
    )
    print(f"bench-prepare: business date {day} (the worker's clock {clock[CLOCK]})")
    print(f"bench-prepare: run manifest {path.relative_to(ROOT)}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("--dataset", required=True)
    prepare.add_argument("--date", required=True)
    prepare.add_argument("--dump")
    prepare.add_argument("--fresh", action="store_true")
    prepare.add_argument("--at")
    comparison = commands.add_parser("compare")
    comparison.add_argument("a")
    comparison.add_argument("b")
    comparison.add_argument("--vary")
    args = parser.parse_args(argv)
    try:
        if args.command == "compare":
            return cmd_compare(args)
        return cmd_prepare(args)
    except (ValueError, RuntimeError) as error:
        print(f"bench-{args.command}: {error}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as error:
        print(
            f"bench-{args.command}: {error.cmd[0]} failed (exit {error.returncode})",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
