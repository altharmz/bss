"""Delivering events: the worker POSTs each due delivery to its hub's callback.

A local listener (an HTTP server on a thread, reachable because tests run with APP_ENV
dev) stands in for a subscriber. 2xx = delivered; anything else is retried after 1 min,
5 min, 30 min, 2 h and 12 h, then failed. Outside dev the callback is checked again
right before the POST and the connection goes to the checked address.
"""

import json
import socket
from datetime import datetime, time, timedelta
from uuid import uuid4

import pytest

from app.clock import FixedClock
from app.config import settings
from app.events import callbacks, deliver
from app.events.types import BASES
from app.repository import events as events_repo
from app.worker import db as worker_db
from app.worker.housekeeping import housekeep
from tests import apidata
from tests.builders.tmf.listener import Listener
from tests.timeline import TZ


@pytest.fixture
def listener():
    created = []

    def make(statuses=(204,)):
        server = Listener(statuses)
        created.append(server)
        return server

    yield make
    for server in created:
        server.close()


def hub(api, callback: str, name: str = "TMF632") -> dict:
    response = api.post(f"{BASES[name]}/hub", {"callback": callback})
    assert response.status_code == 201, response.text
    return response.json()


def delivery_rows(db_conn):
    return db_conn.execute(
        "SELECT state::text, attempts, next_attempt_at, last_error FROM event_delivery"
        " ORDER BY created_at"
    ).fetchall()


@pytest.mark.capability("worker.eventDelivery")
def test_an_event_reaches_its_callback_exactly_as_stored(api, db_conn, listener):
    server = listener()
    hub(api, server.url)
    person = apidata.individual(api)
    sent = deliver.process(db_conn, clock=api.clock)
    assert len(sent.delivered) == 1
    ((headers, body),) = server.received
    assert headers["Content-Type"] == "application/json"
    stored = db_conn.execute("SELECT payload::text FROM event").fetchone()[0]
    assert json.loads(body) == json.loads(stored)
    event = json.loads(body)
    assert event["eventType"] == "IndividualCreateEvent"
    assert event["event"]["individual"]["id"] == person["id"]
    (row,) = delivery_rows(db_conn)
    assert row[:2] == ("delivered", 1) and row[2] is None
    assert deliver.process(db_conn, clock=api.clock).delivered == []  # nothing due


def test_money_goes_out_as_an_exact_number(api, db_conn, listener):
    server = listener()
    hub(api, server.url, "TMF676")
    acc = apidata.account(api)
    api.post_raw(
        apidata.PAYMENT,
        f'{{"account":{{"id":"{acc["id"]}"}},"totalAmount":{{"unit":"USD","value":19.90}},'
        '"paymentMethod":{"name":"bankTransfer","@type":"BankAccountTransfer"}}',
    )
    deliver.process(db_conn, clock=api.clock)
    ((_, body),) = server.received
    assert b'"value": 19.90' in body


def test_a_failing_callback_is_retried_with_backoff_then_given_up(api, db_conn, listener):
    server = listener(statuses=(500,))
    hub(api, server.url)
    apidata.organization(api)
    waits = [timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30)]
    waits += [timedelta(hours=2), timedelta(hours=12)]
    for attempt, wait in enumerate(waits, start=1):
        start = api.clock.now()
        assert deliver.process(db_conn, clock=api.clock).retrying
        state, attempts, due, error = delivery_rows(db_conn)[0]
        assert (state, attempts, error) == ("pending", attempt, "HTTP 500 Internal Server Error")
        assert due == start + wait
        assert deliver.process(db_conn, clock=api.clock).retrying == []  # not due yet
        api.clock.set(due)
    assert deliver.process(db_conn, clock=api.clock).failed
    state, attempts, due, _ = delivery_rows(db_conn)[0]
    assert (state, attempts, due) == ("failed", 6, None)
    assert len(server.received) == 6


def test_a_callback_that_recovers_gets_the_event(api, db_conn, listener):
    server = listener(statuses=(503, 200))
    hub(api, server.url)
    apidata.organization(api)
    deliver.process(db_conn, clock=api.clock)
    api.clock.set(api.clock.now() + timedelta(minutes=1))
    assert len(deliver.process(db_conn, clock=api.clock).delivered) == 1
    assert delivery_rows(db_conn)[0][:2] == ("delivered", 2)


def test_an_unreachable_callback_is_an_error_not_a_crash(api, db_conn):
    with socket.socket() as probe:  # a port nothing listens on
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    hub(api, f"http://127.0.0.1:{port}/x")
    apidata.organization(api)
    assert deliver.process(db_conn, clock=api.clock).retrying
    assert "ConnectionRefusedError" in delivery_rows(db_conn)[0][3]


def test_a_deleted_hub_receives_nothing_more(api, db_conn, listener):
    server = listener()
    subscription = hub(api, server.url)
    apidata.organization(api)
    assert api.delete(subscription["href"]).status_code == 204
    assert deliver.process(db_conn, clock=api.clock).delivered == []
    assert server.received == []
    assert delivery_rows(db_conn)[0][0] == "dropped"


def test_outside_dev_the_address_is_checked_again_before_sending(api, db_conn, monkeypatch):
    """The hub was accepted while its host resolved to a public address; by the time of
    the POST it resolves to the shared Docker network - refused, nothing is sent."""
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(callbacks, "resolve", lambda host, port: ["93.184.216.34"])
    hub(api, "https://listener.example/events")
    apidata.organization(api)
    monkeypatch.setattr(callbacks, "resolve", lambda host, port: ["172.18.0.3"])
    connected = []
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: connected.append(a))
    assert deliver.process(db_conn, clock=api.clock).retrying
    assert connected == []
    assert "not a public address" in delivery_rows(db_conn)[0][3]


def test_outside_dev_the_connection_goes_to_the_checked_address(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(callbacks, "resolve", lambda host, port: ["93.184.216.34"])
    connected = []

    def refuse(address, timeout=None, *args):
        connected.append(address)
        raise ConnectionRefusedError("test")

    monkeypatch.setattr(socket, "create_connection", refuse)
    error = deliver.post("https://listener.example:8443/events", b"{}")
    assert connected == [("93.184.216.34", 8443)]
    assert error is not None and "ConnectionRefusedError" in error


def test_deliveries_go_30_days_after_they_finish_and_events_after_13_months(
    api, db_conn, migrated_db_url, listener
):
    """The worker's housekeeping (#282) replaced the 30-day purge: a finished delivery goes
    30 days after it finished, its event once it is 13 months old (#731; 90 days before).
    A pending delivery is never touched, nor its event."""
    server = listener()
    hub(api, server.url)
    apidata.organization(api)
    deliver.process(db_conn, clock=api.clock)
    apidata.organization(api, "Pending")  # not delivered yet
    db_conn.commit()

    def housekeeping_after(days):
        day = (api.clock.now() + timedelta(days=days)).astimezone(TZ).date()
        conn = worker_db.connect(migrated_db_url)
        try:
            result = housekeep(
                conn,
                clock=FixedClock(datetime.combine(day, time(4, 10), tzinfo=TZ)),
                tz=TZ,
                pause=lambda _seconds: None,
            )
        finally:
            conn.close()
        # the test client's own session expires too; only the event tables matter here
        return {k: v for k, v in result.deleted.items() if k.startswith("event")}

    assert housekeeping_after(29) == {}
    assert housekeeping_after(32) == {"event_delivery": 1}  # its event is too young
    remaining = db_conn.execute("SELECT state::text FROM event_delivery").fetchall()
    assert remaining == [("pending",)]
    assert db_conn.execute("SELECT count(*) FROM event").fetchone() == (2,)
    assert housekeeping_after(92) == {}  # kept 13 months now: who made the change
    assert housekeeping_after(400) == {"event": 1}
    assert db_conn.execute("SELECT count(*) FROM event").fetchone() == (1,)  # the pending one


def test_a_callback_host_resolves_to_its_distinct_addresses_or_is_refused(monkeypatch):
    def lookup(host, port, type=0):
        if host == "gone.example":
            raise socket.gaierror(-2, "Name or service not known")
        stream = (socket.AF_INET, socket.SOCK_STREAM, 6, "")
        return [(*stream, ("93.184.216.35", port)), (*stream, ("93.184.216.34", port)),
                (*stream, ("93.184.216.35", port))]  # fmt: skip

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    assert callbacks.resolve("listener.example", 443) == ["93.184.216.34", "93.184.216.35"]
    with pytest.raises(callbacks.CallbackRefused) as refused:
        callbacks.resolve("gone.example", 443)
    assert str(refused.value) == (
        "callback host gone.example does not resolve ([Errno -2] Name or service not known)"
    )


def test_the_heartbeat_beats_after_each_delivery(api, db_conn, listener):
    server = listener()
    hub(api, server.url)
    apidata.organization(api)
    apidata.organization(api)
    beats = []
    done = deliver.process(db_conn, clock=api.clock, heartbeat=lambda: beats.append(1))
    assert len(done.delivered) == 2 and len(server.received) == 2
    assert beats == [1, 1]


def test_https_wraps_the_pinned_connection_in_tls_for_the_host(monkeypatch):
    """The peer answers in plain HTTP: the TLS handshake on the checked address fails."""
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(callbacks, "resolve", lambda host, port: ["93.184.216.34"])
    ours, peer = socket.socketpair()
    peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
    connected = []

    def connect(address, timeout=None, *args):
        connected.append(address)
        return ours

    monkeypatch.setattr(socket, "create_connection", connect)
    try:
        error = deliver.post("https://listener.example/events", b"{}")
    finally:
        peer.close()
    assert connected == [("93.184.216.34", 443)]
    assert error is not None and error.startswith("SSLError: "), error


def queue(db_conn, clock, count: int, api_name: str = "TMF632") -> None:
    """`count` stored events, each with a due delivery to every live hub of `api_name`."""
    for n in range(count):
        events_repo.store(
            db_conn,
            event_id=uuid4(),
            api=api_name,
            event_type="IndividualCreateEvent",
            resource="individual",
            resource_id=str(n),
            occurred_at=clock.now(),
            payload={"eventType": "IndividualCreateEvent", "n": n},
        )


def ticking(clock, sender, seconds: float):
    """A sender after which `seconds` have passed (the clock the budget is measured on)."""

    def send(url: str, body: bytes) -> str | None:
        error = sender(url, body)
        clock.set(clock.now() + timedelta(seconds=seconds))
        return error

    return send


def test_a_burst_is_drained_in_one_wake_up(api, db_conn, listener):
    """#603: 300 due deliveries to a fast listener (50 ms each) all go in one wake-up,
    within the 20 s budget - not 50 a minute."""
    server = listener()
    hub(api, server.url)
    queue(db_conn, api.clock, 300)
    sent = deliver.process(db_conn, clock=api.clock, sender=ticking(api.clock, deliver.post, 0.05))
    assert len(sent.delivered) == 300 and len(server.received) == 300
    assert {row[0] for row in delivery_rows(db_conn)} == {"delivered"}


def test_one_hubs_backlog_does_not_delay_another_hubs_event(api, db_conn):
    """#603: hub A holds 200 older due deliveries; hub B's one newer event still goes in
    the same wake-up, though the budget allows only 20 sends (round-robin across hubs)."""
    busy = hub(api, "http://127.0.0.1:9/busy")
    quiet = hub(api, "http://127.0.0.1:9/quiet", "TMF620")
    queue(db_conn, api.clock, 200)
    api.clock.set(api.clock.now() + timedelta(seconds=1))
    queue(db_conn, api.clock, 1, "TMF620")
    calls = []

    def accept(url: str, body: bytes) -> None:
        calls.append(url)

    sent = deliver.process(db_conn, clock=api.clock, sender=ticking(api.clock, accept, 1))
    assert len(sent.delivered) == 20
    assert calls.count(quiet["callback"]) == 1
    assert calls.count(busy["callback"]) == 19
    assert calls[1] == quiet["callback"]  # its turn comes right after the oldest


def test_a_slow_listener_stops_the_wake_up_at_the_budget(api, db_conn):
    """#603: each send times out after 5 s; the 20 s budget allows 4, the rest stay due
    and untried."""
    hub(api, "http://127.0.0.1:9/slow")
    queue(db_conn, api.clock, 10)
    due_at = api.clock.now()

    def time_out(url: str, body: bytes) -> str:
        return "TimeoutError: timed out"

    sent = deliver.process(db_conn, clock=api.clock, sender=ticking(api.clock, time_out, 5))
    assert len(sent.retrying) == 4 and sent.delivered == []
    rows = delivery_rows(db_conn)
    untried = [row for row in rows if row[1] == 0]
    assert len(untried) == 6
    assert all(row[0] == "pending" and row[2] == due_at for row in untried)
