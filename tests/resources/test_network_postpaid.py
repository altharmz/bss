"""Postpaid lines on the network (#733, docs/decisions/network.md "Postpaid lines"): their
orders send the commands prepaid orders send, take effect when the network confirms and are
undone when it refuses; billing, dunning and lines from before stay right."""
# ruff: noqa: F811

from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.worker.prepaid import process_commands
from tests import apidata, timeline
from tests.apidata import ORDER
from tests.builders.billing import dunning
from tests.builders.billing.billing_completion import run, worker  # noqa: F401 - fixtures
from tests.builders.billing.billing_db import at
from tests.builders.billing.dunning import DEC1, OVERDUE, billed, product_row
from tests.builders.orders.api_order_cancel import CANCEL, cancel_body
from tests.builders.prepaid.prepaid_renewal_producer import tick
from tests.builders.resources.api_resource_inventory import number
from tests.builders.resources.network_provisioning import (  # noqa: F401 - fixtures
    commands_of,
    make_line,
    state,
    stub,
)
from tests.builders.resources.number_orders import refs
from tests.builders.resources.sim_inventory import (
    activate_line,
    by_imsi,
    live_product,
    sim,
    sim_row,
    stock,
    swap_order,
)
from tests.timeline import NOW, TZ


def later(api, **delta):
    api.clock.set(api.clock.now() + timedelta(**delta))


def numbered(api, offering):
    response = api.patch(
        offering["productSpecification"]["href"],
        {"resourceSpecification": [{"id": "msisdn", "@type": "ResourceSpecificationRef"}]},
    )
    assert response.status_code == 200, response.text


@pytest.fixture
def world(api):
    off, cheaper = apidata.sellable_offering(api, value=30), apidata.sellable_offering(api, value=5)
    for offering in (off, cheaper):
        numbered(api, offering)
    make_line(api, off)
    make_line(api, cheaper, dataAllowanceMb=1000)
    acc = apidata.account(api)
    api.clock.set(timeline.START + timedelta(hours=9))  # the catalog is valid from here
    return SimpleNamespace(off=off, cheaper=cheaper, acc=acc)


def place(api, world, *items, start=None):
    body = apidata.order_body(world.acc, *items)
    if start is not None:
        body["requestedStartDate"] = f"{start}T00:00:00Z"
    response = api.post(ORDER, body)
    assert response.status_code == 201, response.text
    return response.json()


def buy(api, world, value="79991230001", **kwargs):
    item = apidata.add_item(world.off, "1")
    item["product"] = {
        "@type": "ProductRefOrValue",
        "realizingResource": refs(number(api, value=value)["id"]),
    }
    return place(api, world, item, **kwargs)


def of(order):
    return order["productOrderItem"][0]["product"]["id"]


def modify(product_id, **product):
    return {
        "@type": "ProductOrderItem",
        "id": "1",
        "action": "modify",
        "product": {"@type": "ProductRefOrValue", "id": product_id, **product},
    }


def offering_ref(offering):
    return {"@type": "ProductOfferingRef", "id": offering["id"]}


def delete(product_id):
    return modify(product_id) | {"action": "delete"}


def status_of(db_conn, product_id):
    row = db_conn.execute(
        "SELECT status, termination_date, dunning_suspended FROM product WHERE id = %s",
        (product_id,),
    ).fetchone()
    db_conn.commit()
    return row


def codes(api, order):
    body = api.get(order["href"]).json()
    found = list(body.get("productOrderErrorMessage") or [])
    for item in body["productOrderItem"]:
        found += item.get("productOrderItemErrorMessage") or []
    return [e["code"] for e in found]


def line(api, db_conn, world, value="79991230005"):
    order = buy(api, world, value)
    tick(db_conn, api.clock.now())
    assert state(api, order) == "completed"
    return of(order)


def answer(worker, api):
    """The worker's network pass on the connection that owns billing (`tick` would back off)."""
    process_commands(worker, clock=api.clock, tz=TZ)
    worker.commit()


def refusing(stub, monkeypatch, kind):
    monkeypatch.setattr(stub, "refuse_kinds", {kind})


def test_a_new_line_waits_for_its_activation(api, db_conn, world, stub):
    order = buy(api, world, "79991230005")
    assert order["state"] == "inProgress"
    assert status_of(db_conn, of(order))[0] == "pendingActive"
    assert commands_of(db_conn, order) == [("activate", "pending", 0)]
    tick(db_conn, api.clock.now())
    ((kind, request),) = stub.received.values()
    assert (kind, request["msisdn"], request["profile"]["dataAllowanceMb"]) == (
        "activate",
        "79991230005",
        5000,
    )
    assert state(api, order) == "completed"
    assert status_of(db_conn, of(order))[0] == "active"


def test_a_refused_activation_aborts_the_line_and_frees_its_number(api, db_conn, world, stub):
    order = buy(api, world, "79991230000")  # the stub refuses numbers ending 0000
    tick(db_conn, api.clock.now())
    assert state(api, order) == "failed"
    assert codes(api, order) == ["networkRefused"]
    assert status_of(db_conn, of(order))[0] == "aborted"
    live = db_conn.execute(
        "SELECT count(*) FROM number_assignment WHERE cancelled_at IS NULL"
    ).fetchone()[0]
    assert live == 0


def test_an_offering_that_is_no_network_line_completes_at_once(api, db_conn, stub):
    offering = apidata.sellable_offering(api, value=10)
    acc = apidata.account(api)
    api.clock.set(timeline.START + timedelta(hours=9))
    order = api.post(ORDER, apidata.order_body(acc, apidata.add_item(offering, "1"))).json()
    assert order["state"] == "completed"
    assert commands_of(db_conn, order) == []


def test_suspend_and_resume_take_effect_when_the_network_confirms(api, db_conn, world, stub):
    product = line(api, db_conn, world)
    order = place(api, world, modify(product, status="suspended"))
    assert (order["state"], status_of(db_conn, product)[0]) == ("inProgress", "active")
    tick(db_conn, api.clock.now())
    assert (state(api, order), status_of(db_conn, product)[0]) == ("completed", "suspended")
    assert commands_of(db_conn, order) == [("suspend", "confirmed", 1)]

    later(api, days=1)
    back = place(api, world, modify(product, status="active"))
    tick(db_conn, api.clock.now())
    assert (state(api, back), status_of(db_conn, product)[0]) == ("completed", "active")
    assert commands_of(db_conn, back) == [("restore", "confirmed", 1)]


@pytest.mark.parametrize("kind", ["suspend", "deactivate", "change_profile"])
def test_a_refusal_leaves_the_line_as_it_was(api, db_conn, world, stub, monkeypatch, kind):
    product = line(api, db_conn, world)
    before = api.get(f"/tmf-api/productInventory/v5/product/{product}").json()
    refusing(stub, monkeypatch, kind)
    item = {
        "suspend": modify(product, status="suspended"),
        "deactivate": delete(product),
        "change_profile": modify(product) | {"productOffering": offering_ref(world.cheaper)},
    }[kind]
    order = place(api, world, item)
    tick(db_conn, api.clock.now())
    assert (state(api, order), codes(api, order)) == ("failed", ["networkRefused"])
    assert api.get(f"/tmf-api/productInventory/v5/product/{product}").json() == before
    assert status_of(db_conn, product) == ("active", None, False)


def test_an_offering_change_sends_the_new_profile(api, db_conn, world, stub):
    product = line(api, db_conn, world)
    order = place(api, world, modify(product) | {"productOffering": offering_ref(world.cheaper)})
    tick(db_conn, api.clock.now())
    assert state(api, order) == "completed"
    sent = [r for k, r in stub.received.values() if k == "change_profile"]
    assert [r["profile"]["dataAllowanceMb"] for r in sent] == [1000]


def test_a_termination_is_sent_and_ends_the_line(api, db_conn, world, stub):
    product = line(api, db_conn, world)
    order = place(api, world, delete(product))
    assert order["state"] == "inProgress"
    tick(db_conn, api.clock.now())
    assert (state(api, order), status_of(db_conn, product)[0]) == ("completed", "terminated")
    assert commands_of(db_conn, order) == [("deactivate", "confirmed", 1)]


def open_product(api, world, product):
    rows = api.get(f"/internal/v1/billingAccount/{world.acc['id']}/products").json()
    return next(p for p in rows if p["id"] == product)


def test_the_product_list_shows_what_waits_and_what_the_network_knows(api, db_conn, world, stub):
    product = line(api, db_conn, world)
    assert open_product(api, world, product)["onNetwork"] is True
    order = place(api, world, modify(product, status="suspended"))
    (pending,) = open_product(api, world, product)["pendingChanges"]
    assert (pending["kind"], pending["productOrder"]["id"]) == ("status", order["id"])
    tick(db_conn, api.clock.now())
    assert open_product(api, world, product)["pendingChanges"] == []
    db_conn.execute("DELETE FROM network_command WHERE product_id = %s", (product,))
    db_conn.commit()
    assert open_product(api, world, product)["onNetwork"] is False


def test_a_temporary_error_keeps_the_order_waiting_and_a_second_order_out(
    api, db_conn, world, stub
):
    order = buy(api, world, "79991230001")  # ending 0001: a temporary error until recover()
    tick(db_conn, api.clock.now())
    assert state(api, order) == "inProgress"
    second = place(api, world, delete(of(order)))
    assert (second["state"], codes(api, second)) == ("rejected", ["networkOrderOpen"])
    stub.recover("79991230001")
    later(api, minutes=2)
    tick(db_conn, api.clock.now())
    assert state(api, order) == "completed"


def test_a_dated_line_waits_for_its_date_and_can_be_cancelled_until_it_is_sent(
    api, db_conn, world, stub
):
    start = api.clock.today() + timedelta(days=3)
    order = buy(api, world, "79991230005", start=start)
    tick(db_conn, api.clock.now())
    assert (state(api, order), stub.received) == ("inProgress", {})
    answer = api.post(CANCEL, cancel_body(order))
    assert answer.status_code == 201, answer.text
    assert state(api, order) == "cancelled"
    assert status_of(db_conn, of(order))[0] == "cancelled"
    assert commands_of(db_conn, order) == [("activate", "cancelled", 0)]


def test_a_confirmed_order_cannot_be_cancelled(api, db_conn, world, stub):
    product = line(api, db_conn, world)
    order = place(api, world, modify(product, status="suspended"))
    tick(db_conn, api.clock.now())
    answer = api.post(CANCEL, cancel_body(order))
    assert answer.status_code == 409 and "network already confirmed" in answer.text
    assert status_of(db_conn, product)[0] == "suspended"


def test_a_line_from_before_gets_no_command(api, db_conn, world, stub):
    """Never activated on the network: suspended and ended at once, as before #733."""
    product = line(api, db_conn, world)
    db_conn.execute("DELETE FROM network_command WHERE product_id = %s", (product,))
    db_conn.commit()
    stub.reset()
    order = place(api, world, modify(product, status="suspended"))
    assert (order["state"], status_of(db_conn, product)[0]) == ("completed", "suspended")
    assert (commands_of(db_conn, order), stub.received) == ([], {})


def test_a_late_answer_settles_the_order_when_it_comes(api, db_conn, world, stub):
    """Ending 0003: the network accepts the command and confirms it on a later question."""
    order = buy(api, world, "79991230003")
    tick(db_conn, api.clock.now())
    assert (state(api, order), commands_of(db_conn, order)[0][1]) == ("inProgress", "acknowledged")
    answer = api.post(CANCEL, cancel_body(order))
    assert answer.status_code == 409, answer.text  # the network already took it
    for _ in range(4):
        later(api, minutes=30)
        tick(db_conn, api.clock.now())
    assert (state(api, order), status_of(db_conn, of(order))[0]) == ("completed", "active")


@pytest.mark.parametrize(
    ("outcome", "sims"),
    [("completed", ("retired", "active")), ("failed", ("active", "in_stock"))],
)
def test_a_sim_swap_moves_the_sim_only_when_confirmed(
    api, db_conn, world, stub, monkeypatch, outcome, sims
):
    old, new = swap_line(api, db_conn, world)
    if outcome == "failed":
        refusing(stub, monkeypatch, "swap_sim")
    order = swap_order(api, db_conn, world, live_product(db_conn), by_imsi(api, new)["id"]).json()
    assert order["state"] == "inProgress"
    assert (sim_row(db_conn, old)[0], sim_row(db_conn, new)[0]) == ("active", "reserved")
    db_conn.commit()
    tick(db_conn, api.clock.now())
    assert state(api, order) == outcome
    assert (sim_row(db_conn, old)[0], sim_row(db_conn, new)[0]) == sims


def test_cancelling_a_waiting_sim_swap_frees_the_new_sim(api, db_conn, world, stub):
    old, new = swap_line(api, db_conn, world)
    order = swap_order(api, db_conn, world, live_product(db_conn), by_imsi(api, new)["id"]).json()
    answer = api.post(CANCEL, cancel_body(order))
    assert answer.status_code == 201, answer.text
    assert (sim_row(db_conn, old)[0], sim_row(db_conn, new)[0]) == ("active", "in_stock")


def swap_line(api, db_conn, world):
    """An active line whose offering takes a SIM: its IMSI and a free one."""
    specs = [{"id": k, "@type": "ResourceSpecificationRef"} for k in ("msisdn", "imsi")]
    response = api.patch(
        world.off["productSpecification"]["href"], {"resourceSpecification": specs}
    )
    assert response.status_code == 200, response.text
    stock(api, "B1", "physical", 2)
    activate_line(api, db_conn, world, "79991230005")
    return sim(1)["imsi"], sim(2)["imsi"]


def test_wifi_calling_is_off_on_a_postpaid_line(api, db_conn, world, stub):
    """It needs an E911 address, which only prepaid lines record."""
    make_line(api, world.off, wifiCalling=1)
    buy(api, world, "79991230005")
    tick(db_conn, api.clock.now())
    ((_, request),) = stub.received.values()
    assert request["profile"]["wifiCalling"] == 0


# --- billing: nothing before the confirmation, then from the ordered date ---


def charges(db_conn, product):
    rows = db_conn.execute(
        "SELECT charge_type::text, amount::text, lower(period) FROM applied_customer_billing_rate"
        " WHERE product_id = %s ORDER BY lower(period)",
        (product,),
    ).fetchall()
    db_conn.commit()
    return rows


def test_a_line_is_billed_from_its_ordered_date_once_confirmed(api, worker, db_conn, world, stub):
    order = buy(api, world, "79991230001")
    ordered = api.clock.today()
    product = of(order)
    answer(worker, api)
    run(worker, api, ordered + timedelta(days=1))
    assert charges(db_conn, product) == []  # the network has not answered
    stub.recover("79991230001")
    api.clock.set(at(ordered + timedelta(days=1), 9))
    answer(worker, api)
    assert state(api, order) == "completed"
    run(worker, api, ordered + timedelta(days=2))
    ((kind, amount, first),) = charges(db_conn, product)
    assert (kind, first) == ("recurring", ordered) and amount != "0.00"


def test_a_refused_line_is_never_billed(api, worker, db_conn, world, stub):
    order = buy(api, world, "79991230000")
    ordered = api.clock.today()
    answer(worker, api)
    assert state(api, order) == "failed"
    for days in (1, 2):
        run(worker, api, ordered + timedelta(days=days))
    assert charges(db_conn, of(order)) == []


# --- dunning ---


@pytest.fixture
def owing(api, worker, db_conn, stub):
    """A postpaid account with one overdue bill, its product a line the network activated."""
    account, product = billed(api, worker, db_conn)
    offering = api.get(
        api.get(f"/tmf-api/productInventory/v5/product/{product['id']}").json()["productOffering"][
            "href"
        ]
    ).json()
    make_line(api, offering)
    db_conn.execute(
        "INSERT INTO network_command (id, product_order_id, product_order_item_id, product_id,"
        " kind, state, due_date, profile, attempts, created_at, attempted_at, confirmed_at)"
        " SELECT gen_random_uuid(), i.product_order_id, i.id, p.id, 'activate', 'confirmed',"
        " %s, '{}', 1, %s, %s, %s FROM product p JOIN product_order_item i"
        " ON i.id = p.created_by_item_id WHERE p.id = %s",
        (DEC1, NOW, NOW, NOW, product["id"]),
    )
    db_conn.commit()
    return account, product


SUSPEND = OVERDUE + timedelta(days=14)


def test_dunning_suspends_the_line_on_the_network(api, worker, db_conn, owing, stub):
    account, product = owing
    assert dunning.day(api, worker, SUSPEND)[-1] == (account["id"], "suspend")
    assert product_row(db_conn, product) == ("active", False)  # not confirmed yet
    dunning.day(api, worker, SUSPEND, hour=10)  # a second pass places no second order
    answer(worker, api)
    assert product_row(db_conn, product) == ("suspended", True)
    assert [k for k, _ in stub.received.values()] == ["suspend"]


def test_a_refused_restore_is_tried_once_a_day(api, worker, db_conn, owing, stub, monkeypatch):
    account, product = owing
    dunning.day(api, worker, SUSPEND)
    answer(worker, api)
    db_conn.execute("UPDATE dunning_setting SET minimum_overdue = 100000")  # no longer in dunning
    db_conn.commit()
    refusing(stub, monkeypatch, "restore")

    def restores(when, hour):
        dunning.day(api, worker, when, full=False, hour=hour)
        answer(worker, api)
        return [k for k, _ in stub.received.values()].count("restore"), db_conn.execute(
            "SELECT count(*) FROM product_order WHERE state = 'failed'"
        ).fetchone()[0]

    next_day = SUSPEND + timedelta(days=1)
    assert [restores(next_day, h)[1] for h in (9, 10, 11)] == [1, 1, 1]
    assert product_row(db_conn, product) == ("suspended", True)
    monkeypatch.setattr(stub, "refuse_kinds", set())
    restores(next_day + timedelta(days=1), 9)
    assert product_row(db_conn, product) == ("active", False)
