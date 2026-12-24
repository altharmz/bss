"""Attribution (#731): every TMF change event records who made it and in which request, a
request's change is recorded even when no hub wants it, and GET /internal/v1/changes
lists a resource's changes. docs/decisions/events.md "Attribution"."""

from datetime import date

import pytest

from app import logsetup
from app.worker import db as worker_db
from app.worker.process import bill_date
from tests import apidata
from tests.builders.billing.billing_db import add, at
from tests.builders.tmf.events import subscribe
from tests.conftest import _test_password_hash
from tests.timeline import NOW, TZ

CHANGES = "/internal/v1/changes"


def sign_in(api, username: str) -> None:
    response = api.post(
        "/internal/v1/session", {"username": username, "password": "test-password-123"}
    )
    assert response.status_code == 200, response.text


def rows(conn, resource_id: str) -> list[tuple]:
    return conn.execute(
        "SELECT event_type, operator, request_id FROM event WHERE resource_id = %s ORDER BY seq",
        (resource_id,),
    ).fetchall()


@pytest.fixture
def alice(db_conn):
    db_conn.execute(
        "INSERT INTO app_user (username, role, password_hash, must_change_password,"
        " created_at, updated_at) VALUES ('alice', 'user', %s, false, %s, %s)",
        (_test_password_hash(), NOW, NOW),
    )
    db_conn.commit()


def test_a_patch_by_alice_records_alice_and_the_request_id(api, db_conn, alice):
    customer = apidata.customer(api)  # by the admin, i.petrova; no hub anywhere
    sign_in(api, "alice")
    response = api.patch(
        customer["href"], {"name": "Renamed"}, headers={"X-Request-Id": "req-alice-1"}
    )
    assert response.status_code == 200, response.text
    assert response.headers["X-Request-Id"] == "req-alice-1"
    (created, created_by, created_in), changed = rows(db_conn, customer["id"])
    assert (created, created_by) == ("CustomerCreateEvent", "i.petrova")
    assert created_in is not None and created_in != "req-alice-1"
    assert changed == ("CustomerAttributeValueChangeEvent", "alice", "req-alice-1")
    assert db_conn.execute("SELECT count(*) FROM event_delivery").fetchone() == (0,)


def test_changes_lists_a_resource_newest_first_with_who(api, db_conn, alice):
    customer = apidata.customer(api)
    other = apidata.customer(api)
    sign_in(api, "alice")
    api.patch(customer["href"], {"name": "Renamed"}, headers={"X-Request-Id": "req-1"})
    api.patch(customer["href"], {"status": "Active"}, headers={"X-Request-Id": "req-2"})
    assert api.get(f"{CHANGES}?resource=customer&id={customer['id']}").status_code == 403
    sign_in(api, "i.petrova")
    listed = api.get(f"{CHANGES}?resource=customer&id={customer['id']}")
    assert listed.status_code == 200, listed.text
    who = [(c["eventType"], c["operator"], c["requestId"]) for c in listed.json()]
    assert who[0] == ("CustomerStateChangeEvent", "alice", "req-2")
    assert who[1] == ("CustomerAttributeValueChangeEvent", "alice", "req-1")
    assert who[-1][:2] == ("CustomerCreateEvent", "i.petrova")
    first = listed.json()[0]
    assert first["resource"] == "customer" and first["resourceId"] == customer["id"]
    assert first["api"] == "TMF629" and first["occurredAt"]
    assert other["id"] not in {c["resourceId"] for c in listed.json()}
    page = api.get(f"{CHANGES}?resource=customer&id={customer['id']}&limit=1")
    assert len(page.json()) == 1 and 'rel="next"' in page.headers["Link"]
    for query, message in (
        ("resource=customer", "id is required"),
        (f"id={customer['id']}", "resource is required"),
        (f"resource=Customer&id={customer['id']}", "resource must be"),
        (f"resource=customer&id={'x' * 129}", "id must be at most 128"),
        ("resource=customer&id=1&id=2", "id given more than once"),
        ("resource=customer&id=1&operator=alice", "unknown query parameter operator"),
    ):
        response = api.get(f"{CHANGES}?{query}")
        assert response.status_code == 400 and message in response.text, (query, response.text)


@pytest.fixture
def worker(migrated_db_url):
    conn = worker_db.connect(migrated_db_url)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def as_worker():
    """What python -m app.worker sets: its actor for the process, an id for the wake-up."""
    actor = logsetup.actor.set(logsetup.WORKER)
    wake = logsetup.request_id.set("wake-test0001")
    try:
        yield
    finally:
        logsetup.request_id.reset(wake)
        logsetup.actor.reset(actor)


def flip(api, worker) -> dict:
    """A product the worker activates on its start date."""
    offering = apidata.sellable_offering(api, value=300)
    acc = apidata.account(api)
    product = add(api, acc, offering, date(2026, 11, 1), on=at(date(2026, 10, 20)))
    api.clock.set(at(date(2026, 11, 1), 0))
    bill_date(worker, date(2026, 11, 1), clock=api.clock, tz=TZ, trigger="scheduled")
    return product


def test_worker_events_carry_worker_and_the_wake_id(api, db_conn, worker, as_worker):
    subscribe(api, "TMF637", "ProductStateChangeEvent")
    product = flip(api, worker)
    flips = [r for r in rows(db_conn, product["id"]) if r[0] == "ProductStateChangeEvent"]
    assert flips == [("ProductStateChangeEvent", "worker", "wake-test0001")]


def test_a_worker_change_no_hub_wants_is_not_stored(api, db_conn, worker, as_worker):
    product = flip(api, worker)
    assert [r[0] for r in rows(db_conn, product["id"])] == ["ProductCreateEvent"]  # the order's


def test_the_worker_process_names_itself(monkeypatch):
    """python -m app.worker sets the actor before anything else runs."""
    from app.worker import __main__ as main

    seen = {}

    def stop(*_args, **_kwargs):
        seen["actor"] = logsetup.actor.get()
        raise SystemExit(0)

    monkeypatch.setattr(main, "check_run_at", stop)
    monkeypatch.setattr(main.logsetup, "configure", lambda *_: None)
    token = logsetup.actor.set(None)
    try:
        with pytest.raises(SystemExit):
            main.main([])
    finally:
        logsetup.actor.reset(token)
    assert seen == {"actor": "worker"}
