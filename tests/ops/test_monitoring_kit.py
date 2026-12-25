"""ops/monitoring: the files parse and name only series the registries export (issue #240); the
Grafana Cloud rules survive missing data without resolving (issue #444)."""

import json
import re
from pathlib import Path

import yaml

from app import metrics as app_metrics
from bss_mcp import metrics as mcp_metrics
from tests import factories
from tests.builders.worker import usage_feed

KIT = Path(__file__).resolve().parents[2] / "ops" / "monitoring"
# what the exposition adds to a family's name
SUFFIXES = ("_total", "_bucket", "_count", "_sum", "_created")


def exported() -> set[str]:
    """Every family the two registries produce, collected live (the database series need a
    database with a billing run and a usage record, or the age series are omitted). The
    app's own families are taken from APP_METRICS too: a labelled counter such as
    bss_http_statement_timeout has no family until its first increment."""
    names = set(app_metrics.APP_METRICS)
    names.update(name + suffix for name in app_metrics.APP_METRICS for suffix in SUFFIXES)
    for registry in (app_metrics.REGISTRY, mcp_metrics.REGISTRY):
        for family in registry.collect():
            names.add(family.name)
            names.update(family.name + suffix for suffix in SUFFIXES)
    return names


def used(text: str) -> set[str]:
    return set(re.findall(r"\bbss_[a-z0-9_]+", text))


def test_the_files_parse():
    yaml.safe_load((KIT / "alerts.yml").read_text())
    yaml.safe_load((KIT / "prometheus-scrape.example.yml").read_text())
    yaml.safe_load((KIT / "grafana-cloud-rules.yaml").read_text())
    json.loads((KIT / "grafana-dashboard.json").read_text())


def test_alerts_and_dashboard_use_only_exported_series(api, db_conn):
    factories.run(db_conn)
    usage_feed.arrived(db_conn, factories.NOW)  # the feed age needs a record
    db_conn.commit()
    app_metrics.DB_COLLECTOR._at = None
    unknown = set()
    for name in ("alerts.yml", "grafana-dashboard.json", "grafana-cloud-rules.yaml"):
        unknown |= used((KIT / name).read_text())
    known = exported()
    assert not unknown - known, sorted(unknown - known)


def test_every_alert_has_a_severity_and_a_summary():
    rules = yaml.safe_load((KIT / "alerts.yml").read_text())["groups"][0]["rules"]
    assert len(rules) > 0
    for rule in rules:
        assert rule["labels"]["severity"], rule["alert"]
        assert rule["annotations"]["summary"], rule["alert"]


def grafana_rules() -> list[dict]:
    return yaml.safe_load((KIT / "grafana-cloud-rules.yaml").read_text())["rules"]


def test_grafana_rules_and_prometheus_rules_are_the_same_set():
    prometheus = yaml.safe_load((KIT / "alerts.yml").read_text())["groups"][0]["rules"]
    assert {r["alert"]: r["labels"]["severity"] for r in prometheus} == {
        r["title"]: r["severity"] for r in grafana_rules()
    }
    uids = [r["uid"] for r in grafana_rules()]
    assert len(uids) == len(set(uids))


# a comparison that filters series (`x > 3600`); `x > bool 3600` yields 0 or 1 instead
FILTER = re.compile(r"(==|!=|[<>]=?)(?!=)(?!\s*bool\b)")


def test_grafana_rules_never_read_missing_data_as_recovery():
    """No data keeps the last state, except for absence rules, whose healthy result is empty.
    For that to hold, a healthy value must be a sample, not an empty result: the query
    returns the raw value and the threshold expression compares it."""
    for rule in grafana_rules():
        title, expr = rule["title"], rule["expr"]
        absence = expr.strip().startswith("absent")
        assert rule["no_data"] == ("OK" if absence else "KeepLast"), title
        assert not FILTER.search(expr), (title, expr)
        assert set(rule["threshold"]) <= {"gt", "lt"}, title
        assert rule["summary"], title


def test_overload_rejections_and_statement_timeouts_alert_in_both_files():
    """Issue #694: a steady trickle of 503 `overloaded`, or one route whose statements keep
    timing out, stays under BssHigh5xxRate's 5% rate; each counter has its own rule."""
    prometheus = {
        r["alert"]: r
        for r in yaml.safe_load((KIT / "alerts.yml").read_text())["groups"][0]["rules"]
    }
    grafana = {r["title"]: r for r in grafana_rules()}

    overload = prometheus["BssOverloadRejections"]
    assert " ".join(overload["expr"].split()) == (
        "sum(increase(bss_http_rejected_overload_total[10m])) > 0"
    )
    assert (overload["for"], overload["labels"]["severity"]) == ("10m", "warning")
    rule = grafana["BssOverloadRejections"]
    assert rule["expr"].strip() == "sum(increase(bss_http_rejected_overload_total[10m]))"
    assert (rule["threshold"], rule["for"], rule["severity"]) == ({"gt": 0}, "10m", "warning")

    timeouts = prometheus["BssStatementTimeouts"]
    assert " ".join(timeouts["expr"].split()) == (
        "sum by (route) (increase(bss_http_statement_timeout_total[15m])) > 0"
    )
    assert timeouts["labels"]["severity"] == "warning"
    assert "{{ $labels.route }}" in timeouts["annotations"]["summary"]
    rule = grafana["BssStatementTimeouts"]
    first = rule["expr"].strip().splitlines()[0]
    assert first == "sum by (route) (increase(bss_http_statement_timeout_total[15m]))"
    assert (rule["threshold"], rule["for"], rule["severity"]) == (
        {"gt": 0},
        timeouts["for"],
        "warning",
    )
    assert "{{ $labels.route }}" in rule["summary"]


def test_a_stalled_usage_feed_alerts_in_both_files_while_products_are_active():
    """Issue #721: the worker only logs an unreachable feed, so usage stops being rated
    silently; with no active product no usage is expected."""
    prometheus = {
        r["alert"]: r
        for r in yaml.safe_load((KIT / "alerts.yml").read_text())["groups"][0]["rules"]
    }
    stalled = prometheus["BssUsageFeedStalled"]
    assert " ".join(stalled["expr"].split()) == (
        'bss_usage_last_record_age_seconds > 10800 and on() sum(bss_products{status="active"}) > 0'
    )
    assert (stalled["for"], stalled["labels"]["severity"]) == ("5m", "warning")
    rule = {r["title"]: r for r in grafana_rules()}["BssUsageFeedStalled"]
    assert " ".join(rule["expr"].split()) == (
        "bss_usage_last_record_age_seconds * on() group_left()"
        ' (sum(bss_products{status="active"}) > bool 0)'
    )
    assert (rule["threshold"], rule["for"], rule["severity"]) == ({"gt": 10800}, "5m", "warning")


def test_worker_memory_alerts_in_both_files_at_80_percent_of_the_limit():
    """Issue #683: the worker is killed at its container's limit (256m in production) with no
    signal before; the rule fires per worker process at 80 % of that limit."""
    prometheus = {
        r["alert"]: r
        for r in yaml.safe_load((KIT / "alerts.yml").read_text())["groups"][0]["rules"]
    }
    high = prometheus["BssWorkerMemoryHigh"]
    assert high["expr"] == "bss_worker_memory_rss_bytes / bss_worker_memory_limit_bytes > 0.8"
    assert (high["for"], high["labels"]["severity"]) == ("5m", "warning")
    assert "{{ $labels.host }}" in high["annotations"]["summary"]
    rule = {r["title"]: r for r in grafana_rules()}["BssWorkerMemoryHigh"]
    assert rule["expr"] == "bss_worker_memory_rss_bytes / bss_worker_memory_limit_bytes"
    assert (rule["threshold"], rule["for"], rule["severity"]) == ({"gt": 0.8}, "5m", "warning")
    dashboard = (KIT / "grafana-dashboard.json").read_text()
    assert '"expr": "bss_worker_memory_rss_bytes"' in dashboard


def test_what_a_billing_run_left_unbilled_alerts_in_both_files():
    """Issue #877: a failed run still finishes every night, so BssBillingRunStale never saw
    one account unbilled for six nights."""
    prometheus = {
        r["alert"]: r
        for r in yaml.safe_load((KIT / "alerts.yml").read_text())["groups"][0]["rules"]
    }
    grafana = {r["title"]: r for r in grafana_rules()}
    failed = 'bss_billing_accounts_unbilled{reason="failed"}'
    oldest = "bss_billing_oldest_unbilled_age_seconds"
    whole = 'bss_billing_runs_failed{kind="run"}'
    for name, series, limit, threshold, wait, severity in [
        ("BssAccountsUnbilled", failed, "0", 0, "15m", "warning"),
        ("BssAccountsUnbilledTooLong", oldest, "3 * 86400", 3 * 86400, "15m", "critical"),
        ("BssBillingRunFailed", whole, "0", 0, "10m", "critical"),
    ]:
        alert, rule = prometheus[name], grafana[name]
        assert alert["expr"] == f"{series} > {limit}"
        assert (alert["for"], alert["labels"]["severity"]) == (wait, severity)
        assert (rule["expr"], rule["threshold"]) == (series, {"gt": threshold})
        assert (rule["for"], rule["severity"]) == (wait, severity)
    dashboard = (KIT / "grafana-dashboard.json").read_text()
    assert "bss_billing_accounts_unbilled" in dashboard and oldest in dashboard


RUNBOOKS = KIT.parents[1] / "docs" / "runbooks.md"
RUNBOOK_BASE = "https://github.com/altharmz/bss/blob/master/docs/runbooks.md#"


def runbook_anchors() -> set[str]:
    """The anchors GitHub gives the runbook's headings (code spans and punctuation dropped)."""
    found = set()
    for line in RUNBOOKS.read_text().splitlines():
        match = re.match(r"^#{1,6}\s+(.*?)\s*$", line)
        if match:
            text = re.sub(r"`([^`]*)`", r"\1", match[1]).lower()
            found.add(re.sub(r"[^\w\- ]", "", text).replace(" ", "-"))
    return found


def test_every_alert_has_a_runbook_section_and_a_description_in_both_files():
    """Issue #723: each rule's runbook_url points at the section named after the alert in
    docs/runbooks.md, and each section names a current alert, so a new rule needs its
    runbook and a removed one takes its section along."""
    prometheus = yaml.safe_load((KIT / "alerts.yml").read_text())["groups"][0]["rules"]
    anchors = runbook_anchors()
    for name, url, description in [
        (r["alert"], r["annotations"].get("runbook_url"), r["annotations"].get("description"))
        for r in prometheus
    ] + [(r["title"], r.get("runbook_url"), r.get("description")) for r in grafana_rules()]:
        assert url == RUNBOOK_BASE + name.lower(), (name, url)
        assert name.lower() in anchors, name
        assert description and description.strip(), name
    sections = {m[1].lower() for m in re.finditer(r"^## (Bss\w+)\s*$", RUNBOOKS.read_text(), re.M)}
    assert sections == {r["alert"].lower() for r in prometheus}
