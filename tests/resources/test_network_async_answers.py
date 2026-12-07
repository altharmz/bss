"""Asynchronous network answers (#660): a command the network accepts (`acknowledged`) and
completes or fails later is polled, never sent again, and gates its order until the final
answer (docs/decisions/network.md, "Answers")."""
# ruff: noqa: F811

from datetime import timedelta
from uuid import UUID

import pytest

from app.config import settings
from app.integrations.network import CommandStatus, NetworkTemporary
from app.repository import funding
from tests import apidata
from tests.builders.orders.api_order_cancel import CANCEL, cancel_body
from tests.builders.prepaid.prepaid_renewal_producer import tick
from tests.builders.prepaid.prepaid_status_orders import errors
from tests.builders.resources.network_provisioning import (  # noqa: F401 - fixtures
    buy,
    commands_of,
    state,
    stub,
    world,
)

NET = "/internal/v1/network/command"
DELAYED = "79991230003"
DELAYED_FAILURE = "79991230004"


def product_status(api, order):
    product = order["productOrderItem"][0]["product"]
    return api.get(f"{apidata.PRODUCT}/{product['id']}").json()["status"]


def command(api, order):
    (listed,) = api.get(f"{NET}?productOrder.id={order['id']}").json()
    return listed


def funded(db_conn):
    return db_conn.execute("SELECT count(*) FROM funded_interval").fetchone()[0]


@pytest.mark.capability("worker.networkAsyncAnswers")
def test_a_delayed_activation_waits_pending_active_until_the_poll_completes_it(
    api, db_conn, world, stub
):
    order = buy(api, world, DELAYED)
    now = api.clock.now()
    tick(db_conn, now)
    accepted = command(api, order)
    assert (accepted["state"], accepted["providerState"]) == ("acknowledged", "acknowledged")
    assert accepted["providerReference"] == f"SO-{accepted['id']}"
    assert accepted["acknowledgedAt"] is not None and accepted["confirmedAt"] is None
    assert (product_status(api, order), state(api, order)) == ("pendingActive", "inProgress")
    assert funded(db_conn) == 0  # nothing is posted before the final answer

    tick(db_conn, now + timedelta(minutes=1))  # inProgress: recorded, nothing else
    assert command(api, order)["providerState"] == "inProgress"
    assert (product_status(api, order), state(api, order)) == ("pendingActive", "inProgress")

    tick(db_conn, now + timedelta(minutes=2))
    done = command(api, order)
    assert (done["state"], done["providerState"], done["attempts"]) == (
        "confirmed",
        "completed",
        1,
    )
    assert (product_status(api, order), state(api, order)) == ("active", "completed")
    assert funded(db_conn) == 1
    assert stub.attempts == [done["id"]]  # sent once, never again while acknowledged


def test_a_delayed_failure_refuses_the_order_and_aborts_the_product(api, db_conn, world, stub):
    before = funding.load(db_conn, UUID(world.acc["id"])).spendable
    db_conn.commit()
    order = buy(api, world, DELAYED_FAILURE)
    now = api.clock.now()
    for minutes in range(3):
        tick(db_conn, now + timedelta(minutes=minutes))
    final = api.get(order["href"]).json()
    assert final["state"] == "failed" and errors(final) == ["networkRefused"]
    assert final["productOrderErrorMessage"][0]["message"] == "stubFailed"
    assert product_status(api, order) == "aborted"
    refused = command(api, order)
    assert (refused["state"], refused["providerState"], refused["refusalCode"]) == (
        "refused",
        "failed",
        "stubFailed",
    )
    assert funding.load(db_conn, UUID(world.acc["id"])).spendable == before  # hold released
    db_conn.commit()
    assert len(stub.attempts) == 1


def test_a_temporary_error_while_polling_backs_off_and_never_resends(
    api, db_conn, world, stub, monkeypatch
):
    order = buy(api, world, DELAYED)
    now = api.clock.now()
    tick(db_conn, now)
    asked = []

    def down(key, reference):
        asked.append(key)
        raise NetworkTemporary("status unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(stub, "command_status", down)
        tick(db_conn, now + timedelta(minutes=1))
        waiting = command(api, order)
        assert (waiting["state"], waiting["attempts"], waiting["lastError"]) == (
            "acknowledged",
            2,
            "status unavailable",
        )
        assert waiting["nextAttemptAt"] is not None
        tick(db_conn, now + timedelta(minutes=5))  # backing off (5 minutes after the error)
        assert len(asked) == 1
    tick(db_conn, now + timedelta(minutes=6))
    assert command(api, order)["providerState"] == "inProgress"
    tick(db_conn, now + timedelta(minutes=7))
    assert state(api, order) == "completed"
    assert len(stub.attempts) == 1


def test_an_unknown_answer_is_an_unknown_outcome_retried_later(
    api, db_conn, world, stub, monkeypatch
):
    order = buy(api, world, DELAYED)
    now = api.clock.now()
    tick(db_conn, now)
    with monkeypatch.context() as patch:
        patch.setattr(stub, "command_status", lambda key, ref: CommandStatus("weird", ref))
        tick(db_conn, now + timedelta(minutes=1))
    waiting = command(api, order)
    assert waiting["state"] == "acknowledged"
    assert waiting["lastError"] == "the network answered an unknown state 'weird'"

    second = buy(api, world, "79991234500", item_id="2")
    with monkeypatch.context() as patch:  # accepted without a reference: unknown, sent again
        patch.setattr(stub, "send", lambda key, kind, request: CommandStatus("acknowledged"))
        tick(db_conn, now + timedelta(minutes=2))
    assert commands_of(db_conn, second) == [("activate", "pending", 1)]
    tick(db_conn, now + timedelta(minutes=10))
    assert state(api, second) == "completed"


def test_no_final_answer_in_time_exhausts_and_the_operator_retry_polls_again(
    api, db_conn, world, stub, monkeypatch
):
    monkeypatch.setattr(settings, "network_answer_timeout_hours", 1)
    order = buy(api, world, DELAYED)
    now = api.clock.now()
    tick(db_conn, now)
    tick(db_conn, now + timedelta(hours=1))  # still inProgress an hour after acceptance
    given_up = command(api, order)
    assert (given_up["state"], given_up["providerState"]) == ("exhausted", "inProgress")
    assert given_up["lastError"] == "no final answer from the network after 1:00:00"
    assert state(api, order) == "inProgress"
    tick(db_conn, now + timedelta(days=1))  # not asked again on its own
    assert command(api, order)["providerState"] == "inProgress"
    # the network accepted it: the order cannot be cancelled, the command is not dropped
    assert api.post(CANCEL, cancel_body(order)).status_code == 409
    assert command(api, order)["state"] == "exhausted"

    api.clock.set(now + timedelta(days=1))
    retried = api.post(f"{NET}/{given_up['id']}/retry", None)
    assert retried.status_code == 202
    assert retried.json()["state"] == "acknowledged"  # asked again, not sent again
    assert retried.json()["acknowledgedAt"] > given_up["acknowledgedAt"]
    tick(db_conn, now + timedelta(days=1, minutes=1))
    assert state(api, order) == "completed"
    assert stub.attempts == [given_up["id"]]


def test_an_order_whose_command_the_network_accepted_cannot_be_cancelled(api, db_conn, world, stub):
    order = buy(api, world, DELAYED)
    tick(db_conn, api.clock.now())
    response = api.post(CANCEL, cancel_body(order))
    assert response.status_code == 409
    assert "accepted this order" in response.text
    assert commands_of(db_conn, order) == [("activate", "acknowledged", 1)]
    assert state(api, order) == "inProgress"


def test_the_acknowledged_state_filters_the_command_list(api, db_conn, world, stub):
    order = buy(api, world, DELAYED)
    buy(api, world, "79991234500", item_id="2")
    tick(db_conn, api.clock.now())
    listed = api.get(f"{NET}?state=acknowledged").json()
    assert [c["productOrder"]["id"] for c in listed] == [order["id"]]


def test_the_stub_answers_a_repeated_delayed_key_with_its_first_answer(stub):
    request = {"msisdn": DELAYED}
    first = stub.send("k", "activate", request)
    assert first == CommandStatus("acknowledged", "SO-k")
    assert stub.send("k", "activate", request) == first
    assert [stub.command_status("k", "SO-k").state for _ in range(3)] == [
        "inProgress",
        "completed",
        "completed",
    ]
    assert stub.send("other", "activate", {"msisdn": "79991234500"}).state == "completed"
    with pytest.raises(KeyError):
        stub.command_status("other", "SO-other")
