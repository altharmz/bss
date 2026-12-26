"""Run manifests of controlled measurements (loadtest/bench.py, K-17, #786): the business
clock, the template and the copy, the start state, the configuration, the manifest and the
comparison that refuses runs differing in more than the variable under test."""

import copy
import json
from datetime import date
from types import SimpleNamespace

import pytest

from loadtest import bench

STATE_TABLES = {"billing_account": 10000, "customer_bill": 31250, "usage_record": 680000}


def reconcile_report(digest_md5="aa", duration=1.5, violations=0):
    return {
        "passed": violations == 0,
        "seconds": duration,
        "started_at": f"2026-12-21T10:00:{int(duration):02d}+00:00",
        "checks": [
            {"name": "usage_charges", "status": "pass", "violations": 0, "seconds": duration},
            {
                "name": "line_tax",
                "status": "fail" if violations else "pass",
                "violations": violations,
                "samples": [["abr 1", "x"]] * violations,
                "seconds": duration,
            },
            {"name": "billing_digest", "status": "pass", "violations": 0, "seconds": 0.1},
        ],
        "digest": {
            "date": "2026-12-20",
            "parts": {"abrs": {"count": 3, "md5": digest_md5}, "bills": {"count": 1, "md5": "bb"}},
        },
    }


def run_manifest(**changes):
    doc = bench.manifest(
        platform="lab",
        revision="a" * 40,
        images={
            "bss": {
                "reference": "r/bss@sha256:" + "1" * 64,
                "digest": "sha256:" + "1" * 64,
                "id": "sha256:" + "1" * 64,
                "content": "9" * 64,
            },
            "web": {
                "reference": "r/web@sha256:" + "2" * 64,
                "digest": "sha256:" + "2" * 64,
                "id": None,
            },
        },
        configuration={"sha256": "c" * 64, "overlay": "local", "components": ["loadtest"]},
        dataset={
            "name": "10k",
            "dump": "seed10k",
            "dump_sha256": "d" * 64,
            "template": "bench_10k",
        },
        business=bench.business(date(2026, 12, 21)),
        copy={"seconds": 1.2, "with_drop_seconds": 1.5, "strategy": "FILE_COPY"},
        start=bench.start_state(STATE_TABLES, reconcile_report()),
        host={"cpu_model": "x"},
        resources={},
        tools={},
        prepared_at="2026-12-21T10:00:00+00:00",
    )
    for key, value in changes.items():
        doc[key] = value
    return doc


# --- the business date ------------------------------------------------------------------


def test_the_business_date_pins_the_clock_a_minute_after_the_daily_run_in_the_billing_zone():
    assert bench.worker_fake_now(date(2026, 12, 21)) == "2026-12-21T00:31:00+03:00"
    # AT= starts the clock at that time of the date instead (#789)
    assert (
        bench.worker_fake_now(date(2026, 12, 19), at=bench.clock_time("19:00"))
        == "2026-12-19T19:00:00+03:00"
    )
    with pytest.raises(ValueError, match="HH:MM"):
        bench.clock_time("7pm")
    assert bench.business(date(2026, 12, 21)) == {
        "date": "2026-12-21",
        "WORKER_FAKE_NOW": "2026-12-21T00:31:00+03:00",
        "tz": "Europe/Istanbul",
    }
    with pytest.raises(ValueError, match="not a date"):
        bench.business_date("21.12.2026")
    with pytest.raises(ValueError, match="not a date"):
        bench.business_date("")


# --- the dataset, the template and the copy ------------------------------------------------


def test_a_dataset_names_its_dump_and_template():
    assert bench.dataset_dump("100k") == bench.DATASETS["100k"]
    assert bench.dataset_dump("10k", "seed10k-other") == "seed10k-other"
    assert bench.template_name("100k") == "bench_100k"
    with pytest.raises(ValueError, match="one of 10k, 100k"):
        bench.dataset_dump("1m")
    with pytest.raises(ValueError, match="not a dump name"):
        bench.dataset_dump("10k", "../etc/passwd")


def test_prepare_takes_the_dump_of_the_make_target(monkeypatch, tmp_path):
    """#862: DUMP= of make loadtest-bench-api and make loadtest-ingest reaches the prepare
    they start through the environment."""
    monkeypatch.setenv("DUMP", "seed100k-settled-other")
    monkeypatch.setattr(bench, "DUMPS", tmp_path)
    args = SimpleNamespace(dataset="100k", date="2026-12-20", dump=None, fresh=False, at=None)
    with pytest.raises(RuntimeError, match="seed100k-settled-other"):
        bench.cmd_prepare(args)


def test_a_template_is_reused_only_when_frozen_from_the_same_dump():
    identity = bench.template_identity(
        "10k", "seed10k", "d" * 64, "2026-12-21T10:00:00+00:00", 30.0
    )
    comment = json.dumps(identity)
    assert bench.template_usable(comment, "seed10k", "d" * 64)
    assert not bench.template_usable(comment, "seed10k", "e" * 64)  # the dump changed
    assert not bench.template_usable(comment, "seed10k-other", "d" * 64)
    assert not bench.template_usable("", "seed10k", "d" * 64)
    assert not bench.template_usable("a template someone made", "seed10k", "d" * 64)
    assert bench.parse_comment(comment) == identity


def test_the_copy_drops_the_run_database_and_copies_the_template_file_by_file():
    sql = bench.copy_sql("bss", "bench_100k", owner="bss")
    assert sql.index('DROP DATABASE IF EXISTS "bss" WITH (FORCE)') < sql.index("CREATE DATABASE")
    assert 'CREATE DATABASE "bss" OWNER "bss" TEMPLATE "bench_100k" STRATEGY FILE_COPY;' in sql
    assert "OWNER" not in bench.copy_sql("app", "bench_10k")
    rows = [["copy-start", "1734775200.250"], ["copy-end", "1734775231.000"]]
    assert bench.copy_seconds(rows) == 30.75


def test_the_frozen_template_takes_no_session_and_records_where_it_came_from():
    sql = bench.freeze_sql("bss", "bench_10k", json.dumps({"dump": "it's"}))
    assert 'ALTER DATABASE "bss" RENAME TO "bench_10k";' in sql
    assert "IS_TEMPLATE true ALLOW_CONNECTIONS false" in sql
    assert """COMMENT ON DATABASE "bench_10k" IS '{"dump": "it''s"}';""" in sql
    assert sql.index("pg_terminate_backend") < sql.index("RENAME")
    assert bench.drop_template_sql("bench_10k").startswith(
        'ALTER DATABASE "bench_10k" WITH IS_TEMPLATE false;'
    )


# --- the start state ------------------------------------------------------------------------


def test_equal_states_have_one_hash_whatever_the_reconciliation_took():
    first = bench.start_state(STATE_TABLES, reconcile_report(duration=1.5))
    second = bench.start_state(dict(reversed(STATE_TABLES.items())), reconcile_report(duration=9.0))
    assert first == second
    assert first["checks"]["line_tax"] == {"status": "pass", "violations": 0}
    assert first["digest"]["parts"]["abrs"]["md5"] == "aa"


def test_the_digest_is_of_the_latest_daily_run_that_billed_an_account():
    assert "EXISTS (SELECT FROM billing_run_account" in bench.DIGEST_DAY_SQL
    assert bench.digest_day([["2026-12-16"]]) == date(2026, 12, 16)
    assert bench.digest_day([[""]]) is None
    assert bench.digest_day([]) is None


def test_a_row_a_finding_or_a_digest_changes_the_state():
    base = bench.start_state(STATE_TABLES, reconcile_report())["sha256"]
    more = {**STATE_TABLES, "usage_record": 680001}
    assert bench.start_state(more, reconcile_report())["sha256"] != base
    assert bench.start_state(STATE_TABLES, reconcile_report(violations=2))["sha256"] != base
    assert bench.start_state(STATE_TABLES, reconcile_report(digest_md5="ab"))["sha256"] != base
    assert bench.table_rows([["a", "1"], ["b", "20"]]) == {"a": 1, "b": 20}


# --- the configuration -------------------------------------------------------------------------


def test_the_configuration_keeps_no_secret_and_leaves_the_date_to_the_business_date():
    env = [
        "APP_ENV=test",
        "POSTGRES_PASSWORD=hunter2-hunter2",
        "DATABASE_URL=postgresql://app:hunter2@lt-db/app",
        "BSS_SERVICE_SECRET=",
        "BSS_METRICS_TOKEN=abc",
        "WORKER_FAKE_NOW=2026-12-21T00:31:00+03:00",
    ]
    assert bench.redacted_env(env) == {
        "APP_ENV": "test",
        "BSS_METRICS_TOKEN": "<set>",
        "BSS_SERVICE_SECRET": "<empty>",
        "DATABASE_URL": "<set>",
        "POSTGRES_PASSWORD": "<set>",
    }
    inspect = {
        "Name": "/bss-issue-786-lt-worker-1",
        "Image": "sha256:" + "9" * 64,
        "Config": {"Env": env, "Cmd": ["python", "-m", "app.worker"], "Entrypoint": None},
        "HostConfig": {
            "CpusetCpus": "4-7",
            "NanoCpus": 3_000_000_000,
            "Memory": 1 << 30,
            "Tmpfs": {"/run/app": ""},
        },
    }
    found = bench.container_configuration(inspect)
    assert found["command"] == ["python", "-m", "app.worker"]
    assert found["cpuset"] == "4-7" and found["nano_cpus"] == 3_000_000_000
    assert found["tmpfs"] == ["/run/app"]
    assert "hunter2" not in json.dumps(found)
    assert "bss-issue-786" not in json.dumps(found)  # the task's names stay out of the hash
    other_date = copy.deepcopy(inspect)
    other_date["Config"]["Env"][-1] = "WORKER_FAKE_NOW=2026-12-22T00:31:00+03:00"
    assert bench.canonical_sha256(
        bench.container_configuration(other_date)
    ) == bench.canonical_sha256(found)


def test_one_build_has_one_content_whatever_compose_labels_it():
    inspect = {
        "Id": "sha256:" + "1" * 64,
        "RootFS": {"Layers": ["sha256:" + "a" * 64, "sha256:" + "b" * 64]},
        "Config": {"Env": ["PATH=/opt/venv/bin"], "User": "appuser", "Labels": None},
    }
    labelled = copy.deepcopy(inspect)
    labelled["Id"] = "sha256:" + "2" * 64
    labelled["Config"]["Labels"] = {
        "com.docker.compose.project": "bss-issue-786",
        "com.docker.compose.service": "lt-app",
    }
    assert bench.content_of(labelled) == bench.content_of(inspect)
    other = copy.deepcopy(inspect)
    other["RootFS"]["Layers"][1] = "sha256:" + "c" * 64
    assert bench.content_of(other) != bench.content_of(inspect)
    other = copy.deepcopy(inspect)
    other["Config"]["Labels"] = {"org.opencontainers.image.revision": "abc"}
    assert bench.content_of(other) != bench.content_of(inspect)


def test_the_host_facts_parse_cpuinfo_and_meminfo():
    assert (
        bench.cpu_model("processor : 0\nmodel name\t: AMD Ryzen 9 7950X\n") == "AMD Ryzen 9 7950X"
    )
    assert bench.mem_total("MemTotal:       32768000 kB\n") == 32768000 * 1024
    assert bench.cpu_model("") is None


# --- the manifest ---------------------------------------------------------------------------------


def test_the_manifest_records_what_k17_names():
    doc = run_manifest()
    for key in (
        "revision",
        "images",
        "configuration",
        "dataset",
        "business_date",
        "template_copy",
        "start",
        "host",
        "resources",
        "tools",
    ):
        assert key in doc, key
    assert doc["schema"] == bench.SCHEMA
    assert doc["business_date"]["WORKER_FAKE_NOW"] == "2026-12-21T00:31:00+03:00"
    assert doc["start"]["sha256"] == bench.start_state(STATE_TABLES, reconcile_report())["sha256"]
    json.dumps(doc)  # one JSON document


# --- the comparison ------------------------------------------------------------------------------


def verdicts(rows):
    return {field: verdict for field, _, _, verdict in rows}


def test_two_prepared_runs_of_one_state_compare_equal():
    rows = bench.compare(run_manifest(), run_manifest(prepared_at="2026-12-21T11:00:00+00:00"))
    assert set(verdicts(rows).values()) == {"equal"}
    assert bench.refused(rows) == []


@pytest.mark.parametrize(
    ("field", "change"),
    [
        ("revision", {"revision": "b" * 40}),
        (
            "images",
            {
                "images": {
                    "bss": {"reference": "r/bss@sha256:" + "3" * 64, "digest": "x", "id": "y"}
                }
            },
        ),
        ("configuration", {"configuration": {"sha256": "e" * 64}}),
        ("business_date", {"business_date": bench.business(date(2026, 12, 22))}),
        ("dataset", {"dataset": {"name": "100k", "dump": "seed100k", "dump_sha256": "f" * 64}}),
    ],
)
def test_a_revision_digest_configuration_date_or_dataset_difference_is_refused(field, change):
    rows = bench.compare(run_manifest(), run_manifest(**change))
    assert field in bench.refused(rows)


def test_the_variable_under_test_and_what_it_implies_are_allowed_and_nothing_else():
    newer = run_manifest(
        revision="b" * 40,
        images={"bss": {"reference": "r/bss@sha256:" + "3" * 64, "digest": "x", "id": "y"}},
        configuration={"sha256": "e" * 64},
    )
    rows = bench.compare(run_manifest(), newer, vary="revision")
    assert verdicts(rows)["revision"] == "under test"
    assert verdicts(rows)["images"] == "implied by revision"
    assert verdicts(rows)["configuration"] == "implied by revision"
    assert bench.refused(rows) == []
    # a configuration change is not explained by another business date
    rows = bench.compare(
        run_manifest(),
        run_manifest(
            business_date=bench.business(date(2026, 12, 22)), configuration={"sha256": "e" * 64}
        ),
        vary="business_date",
    )
    assert bench.refused(rows) == ["configuration"]
    with pytest.raises(ValueError, match="VARY='workers'"):
        bench.compare(run_manifest(), run_manifest(), vary="workers")


def test_compose_against_the_lab_compares_the_image_id_and_lets_the_configuration_differ():
    lab = run_manifest()
    compose = run_manifest(
        platform="compose",
        images={
            "bss": {
                "reference": "bss-issue-786:loadtest",
                "id": "sha256:" + "7" * 64,
                "content": "9" * 64,
            }
        },
        configuration={"sha256": "e" * 64},
    )
    rows = bench.compare(lab, compose)
    assert bench.refused(rows) == ["platform", "configuration"]
    rows = bench.compare(lab, compose, vary="platform")
    assert verdicts(rows) == {
        "platform": "under test",
        "revision": "equal",
        "images": "equal",  # the same build: the same content, whatever the ids
        "configuration": "implied by platform",
        "dataset": "equal",
        "business_date": "equal",
        "start": "equal",
    }
    other_build = copy.deepcopy(compose)
    other_build["images"]["bss"]["content"] = "8" * 64
    assert bench.refused(bench.compare(lab, other_build, vary="platform")) == ["images"]


def test_another_start_state_is_refused_unless_the_dataset_is_under_test():
    other = run_manifest(
        start=bench.start_state({**STATE_TABLES, "usage_record": 1}, reconcile_report())
    )
    assert bench.refused(bench.compare(run_manifest(), other)) == ["start"]
    other["dataset"] = {
        "name": "100k",
        "dump": "seed100k",
        "dump_sha256": "f" * 64,
        "template": "bench_100k",
    }
    assert bench.refused(bench.compare(run_manifest(), other, vary="dataset")) == []


def test_the_parts_of_a_start_state_that_differ_are_named():
    other = run_manifest(start=bench.start_state(STATE_TABLES, reconcile_report(digest_md5="ab")))
    assert bench.start_differences(run_manifest(), other) == ["digest"]
    assert bench.start_differences(run_manifest(), run_manifest()) == []


def test_only_run_manifests_of_this_schema_are_compared():
    with pytest.raises(ValueError, match="schema"):
        bench.compare(run_manifest(), {"revision": "a" * 40})


def test_the_command_exits_non_zero_and_names_what_differs(tmp_path, capsys):
    a, b, c = tmp_path / "a.json", tmp_path / "b.json", tmp_path / "c.json"
    a.write_text(json.dumps(run_manifest()))
    b.write_text(json.dumps(run_manifest(prepared_at="2026-12-21T12:00:00+00:00")))
    c.write_text(
        json.dumps(
            run_manifest(
                start=bench.start_state({**STATE_TABLES, "usage_record": 1}, reconcile_report())
            )
        )
    )
    assert bench.main(["compare", str(a), str(b)]) == 0
    assert "identical in every field" in capsys.readouterr().out
    assert bench.main(["compare", str(a), str(c)]) == 1
    captured = capsys.readouterr()
    assert "REFUSED - start differ" in captured.err
    assert "usage_record: 680000, 1" in captured.out
    assert "parts that differ: tables" in captured.out
    assert bench.main(["compare", str(a), str(c), "--vary", "nonsense"]) == 2


def test_reconcile_holds_against_the_start_state():
    """A controlled run reconciles (#791) when every check that passed at the start still
    passes and a known finding (#797) has not grown; the digest is not judged."""
    start = reconcile_report(violations=2)
    assert bench.reconcile_holds(start, reconcile_report(violations=2)) == []
    assert bench.reconcile_holds(start, reconcile_report(violations=1)) == []
    assert bench.reconcile_holds(start, reconcile_report(violations=3)) == [
        "line_tax: 3 violations, 2 before"
    ]
    broken = reconcile_report()
    broken["checks"][0].update(status="fail", violations=4)
    assert bench.reconcile_holds(start, broken) == ["usage_charges: 4 violations"]
    digest = reconcile_report(violations=2)
    digest["checks"][2].update(status="fail", violations=1)
    assert bench.reconcile_holds(start, digest) == []
    assert bench.reconcile_holds(start, None) == ["make reconcile wrote no checks after the run"]
