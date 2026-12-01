"""P4i: TMF654 balanceActionHistory, the events of the four actions, and refunds around holds.

Every response is checked against the vendored schema by the `api` client (the history's
receiverLogicalResource is waived for non-transfers, tests/contract.py)."""

from decimal import Decimal as D
from uuid import uuid4

import pytest
from psycopg.rows import dict_row

from app.events.types import EVENT_TYPES
from app.repository import balance_actions
from tests import apidata
from tests.apiclient import total
from tests.builders.prepaid.api_adjust import ADJUST
from tests.builders.prepaid.api_adjust import post as adjust
from tests.builders.prepaid.api_reserve import RESERVE
from tests.builders.prepaid.api_reserve import post as reserve
from tests.builders.prepaid.api_topup import BASE, TOPUP, prepaid, remaining
from tests.builders.prepaid.api_topup import post as topup
from tests.builders.prepaid.api_transfer import TRANSFER, pair
from tests.builders.prepaid.api_transfer import post as transfer
from tests.builders.resources.number_persistence import number as unassigned_number
from tests.builders.tmf.events import subscribe, types

HISTORY = f"{BASE}/balanceActionHistory"
REFUND = "/tmf-api/payment/v4/refund"


def test_history_lists_every_action_once_with_its_id(api, db_conn):
    _, acc = prepaid(api, db_conn)
    first = topup(api, acc, 40).json()
    cancelled = topup(api, acc, 7).json()
    assert api.patch(f"{TOPUP}/{cancelled['id']}", {"status": "cancelled"}).status_code == 200
    credit = adjust(api, acc, 5).json()
    hold = reserve(api, acc, 3).json()
    failed = reserve(api, acc, 999).json()
    assert failed["status"] == "failed"
    # a direct payment on a prepaid account is a top-up too
    paid = apidata.payment(api, acc, 11)
    assert paid["status"] == "done"

    listed = api.get(HISTORY, params={"limit": 100})
    assert listed.status_code == 200, listed.text
    entries = listed.json()
    ids = [e["id"] for e in entries]
    assert len(ids) == len(set(ids)) == 6
    rows = db_conn.execute("SELECT id::text FROM balance_action").fetchall()
    assert sorted(ids) == sorted(r[0] for r in rows)
    assert total(listed, api) == "6"
    by_id = {e["id"]: e for e in entries}
    for action, kind in (
        (first, "TopupBalance"),
        (cancelled, "TopupBalance"),
        (credit, "AdjustBalance"),
        (hold, "ReserveBalance"),
        (failed, "ReserveBalance"),
    ):
        entry = by_id[action["id"]]
        assert entry["@type"] == kind and entry["@baseType"] == "BalanceActionHistory"
        assert entry["href"] == f"{HISTORY}/{action['id']}"
        assert entry["amount"] == action["amount"] and entry["bucket"]["id"] == acc.bucket
        assert "receiverLogicalResource" not in entry
    assert by_id[cancelled["id"]]["status"] == "cancelled"
    assert by_id[failed["id"]]["status"] == "failed"
    assert api.get(f"{HISTORY}/{first['id']}").json() == by_id[first["id"]]
    assert api.get(f"{HISTORY}/{apidata.NIL}").status_code == 404
    assert api.get(f"{HISTORY}/not-a-uuid").status_code in (400, 404)


def test_history_filters_pages_and_selects_fields(api, db_conn):
    _, acc = prepaid(api, db_conn)
    topup(api, acc, 40)
    adjust(api, acc, 5)
    reserve(api, acc, 3)
    page = api.get(HISTORY, params={"limit": 2})
    assert len(page.json()) == 2 and total(page, api) == "3"
    rest = api.get(HISTORY, params={"limit": 2, "offset": 2})
    assert len(rest.json()) == 1
    assert {e["id"] for e in page.json() + rest.json()} == {
        r[0] for r in db_conn.execute("SELECT id::text FROM balance_action").fetchall()
    }
    assert len(api.get(HISTORY, params={"status": "completed"}).json()) == 2
    assert len(api.get(HISTORY, params={"status": "created"}).json()) == 1
    assert len(api.get(HISTORY, params={"partyAccount.id": acc.id}).json()) == 3
    assert api.get(HISTORY, params={"partyAccount.id": apidata.NIL}).json() == []
    slim = api.get(f"{HISTORY}?fields=amount").json()[0]
    assert set(slim) == {"id", "href", "@type", "amount"}
    assert api.get(HISTORY, params={"bogus": "1"}).status_code == 400


def test_a_transfer_is_listed_with_its_receiver_and_both_sides_filter(api, db_conn):
    tx, rx = pair(api, db_conn)
    assert api.patch(rx.href, {"name": "Receiver account"}).status_code == 200
    assert (
        api.patch(
            f"/tmf-api/resourceInventory/v5/resource/{rx.number}", {"name": "Receiver number"}
        ).status_code
        == 200
    )
    channel = {"id": "store", "name": "Store", "href": "https://example.com/channels/store"}
    moved = transfer(
        api,
        tx,
        rx,
        10,
        transferCost={"unit": "USD", "value": 1},
        logicalResource=[{"id": tx.number, "name": "Stored sender label"}],
        channel=channel,
    ).json()
    entry = api.get(f"{HISTORY}/{moved['id']}").json()
    assert entry["@type"] == "TransferBalance" and entry["status"] == "created"
    assert entry["channel"] == channel
    for account, bucket, number in (
        (tx, entry["bucket"], entry["logicalResource"][0]),
        (rx, entry["receiverBucket"], entry["receiverLogicalResource"]),
    ):
        assert bucket["id"] == account.bucket
        assert bucket["name"] == api.get(bucket["href"]).json()["name"]
        assert number["id"] == account.number
        assert number["name"] == api.get(number["href"]).json()["name"]
    assert entry["transferCost"] == {"unit": "USD", "value": 1}
    found = api.get(HISTORY, params={"receiverBucket.id": rx.bucket}).json()
    assert found == [entry]
    assert api.get(HISTORY, params={"id": entry["id"], "partyAccount.id": rx.id}).json() == []
    assert entry in api.get(HISTORY, params={"partyAccount.id": tx.id}).json()
    db_conn.execute("UPDATE subscriber_number SET name = NULL WHERE id = %s", (tx.number,))
    db_conn.commit()
    (sender,) = api.get(entry["href"]).json()["logicalResource"]
    assert sender["name"] == "Stored sender label"
    assert sender["href"] == entry["logicalResource"][0]["href"]


def test_each_action_projects_the_owning_customer(api, db_conn):
    tx, rx = pair(api, db_conn)
    owner = api.get(f"{BASE}/bucket/{tx.bucket}").json()["relatedParty"]
    receiver = api.get(f"{BASE}/bucket/{rx.bucket}").json()["relatedParty"]
    assert owner != receiver
    for path, response in (
        (ADJUST, adjust(api, tx, 1)),
        (RESERVE, reserve(api, tx, 1)),
        (TOPUP, topup(api, tx, 1)),
        (TRANSFER, transfer(api, tx, rx, 1)),
    ):
        assert response.status_code == 201, response.text
        action = response.json()
        assert action["relatedParty"] == owner
        assert api.get(f"{path}/{action['id']}?fields=relatedParty").json()["relatedParty"] == owner
        assert api.get(f"{HISTORY}/{action['id']}").json()["relatedParty"] == owner


def test_history_enriches_legacy_references_only_for_the_recorded_side(api, db_conn):
    tx, rx = pair(api, db_conn)
    # Older stored requests can carry a singleton sender, a one-element receiver list,
    # or snake-case keys with bare IDs. The receiver below belongs to the sender.
    with db_conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute("SELECT * FROM prepaid_bucket WHERE id IN (%s, %s)", (tx.bucket, rx.bucket))
        buckets = {str(row["id"]): row for row in cursor.fetchall()}
    for sender_ref in ({"id": tx.number}, tx.number):
        stored_receiver = {"id": tx.number, "name": "Stored number name"}
        legacy = balance_actions.insert_transfer(
            db_conn,
            buckets[tx.bucket],
            buckets[rx.bucket],
            action_id=uuid4(),
            request={
                "logical_resource": sender_ref,
                "receiverLogicalResource": [stored_receiver],
                "channel": "legacy-store",
            },
            amount=D(1),
            cost=D(0),
            cost_owner="originator",
            operator="test",
            now=api.clock.now(),
            reason="Legacy transfer",
            description=None,
            failure="receiver number belongs to sender",
        )
        db_conn.commit()
        entry = api.get(f"{HISTORY}/{legacy['id']}").json()
        (sender,) = entry["logicalResource"]
        assert sender["id"] == tx.number
        assert sender["name"] == api.get(sender["href"]).json()["name"]
        assert entry["receiverLogicalResource"] == stored_receiver
        assert entry["channel"] == {"id": "legacy-store"}


def test_the_twelve_event_names_are_registered_and_eleven_are_sent(api, db_conn):
    expected = {
        f"{a}Balance{k}Event"
        for a in ("Topup", "Adjust", "Reserve", "Transfer")
        for k in ("Create", "Failure", "Cancel")
    }
    assert EVENT_TYPES["TMF654"] == expected and len(expected) == 12
    tx, rx = pair(api, db_conn)
    subscribe(api, "TMF654")
    # top-up: create, cancel, failure (a number that is not the account's)
    made = topup(api, tx, 5).json()
    assert api.patch(f"{TOPUP}/{made['id']}", {"status": "cancelled"}).status_code == 200
    stranger = unassigned_number(db_conn, "12025550188")
    db_conn.commit()
    assert topup(api, tx, 5, logicalResource=[{"id": str(stranger)}]).json()["status"] == "failed"
    # adjustment: create, cancel, failure (a debit above the spendable funds)
    credit = adjust(api, tx, 2).json()
    assert api.patch(f"{ADJUST}/{credit['id']}", {"status": "cancelled"}).status_code == 200
    assert adjust(api, tx, -9999).json()["status"] == "failed"
    # reservation: create, cancel, failure
    hold = reserve(api, tx, 2).json()
    released = api.patch(f"{RESERVE}/{hold['id']}", {"status": "cancelled", "reason": "Released"})
    assert released.status_code == 200
    assert reserve(api, tx, 9999).json()["status"] == "failed"
    # transfer: create, failure (sender and receiver bucket are one)
    assert transfer(api, tx, rx, 1).json()["status"] == "created"
    assert transfer(api, tx, tx, 1, receiverBucket={"id": tx.bucket}).json()["status"] == "failed"
    sent = set(types(db_conn, "TMF654"))  # every stored payload is checked against its listener
    assert sent == expected - {"TransferBalanceCancelEvent"}


@pytest.mark.parametrize("hold_amount, refund, status", [(30, 21, 409), (30, 20, 201)])
def test_a_refund_of_prepaid_cash_is_limited_to_funds_left_after_holds(
    api, db_conn, hold_amount, refund, status
):
    _, acc = prepaid(api, db_conn)
    topup(api, acc, 50)
    assert reserve(api, acc, hold_amount).status_code == 201
    response = api.post(
        REFUND,
        {
            "@type": "Refund",
            "account": {"id": acc.id},
            "totalAmount": {"unit": "USD", "value": refund},
            "paymentMethod": {"@type": "PaymentMethodRef", "name": "Cash"},
        },
    )
    assert response.status_code == status, response.text
    assert remaining(api, acc) == (D(20) - refund if status == 201 else D(20))


def test_history_repository_with_no_status_choices_returns_no_results(api, db_conn):
    _, account = prepaid(api, db_conn)
    action = topup(api, account, 40).json()
    rows, more = balance_actions.page(db_conn, {}, 0, 1, kind=None)
    assert [str(row["id"]) for row in rows] == [action["id"]]
    assert more is False
    assert balance_actions.page(db_conn, {"status": ()}, 0, 1, kind=None) == ([], False)
