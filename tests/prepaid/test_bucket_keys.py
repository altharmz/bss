"""Derived allowance buckets are found by their key, never by deriving every funded line
(#714; docs/decisions/usage.md "Allowance buckets"): an unknown v5 id is a 404 after a
constant number of statements, the list reads the accounts in pages, and every id a funded
interval makes current has its key (lines, add-on allowances, a pool period that starts
inside a member's interval)."""
# ruff: noqa: F811

from datetime import date, datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

import psycopg
import pytest
from alembic.config import Config

from alembic import command
from app.api import allowance_buckets
from app.api.balance import BASE
from app.billing import bucket_keys
from app.config import settings
from app.repository import buckets as repo
from app.repository import prepaid_commands as commands
from app.repository._sql import fetch_all, jsonb
from tests import apidata, factories, timeline
from tests.apidata import ORDER
from tests.builders.billing.settlement_db import make_payment
from tests.builders.prepaid.prepaid_commands import enqueue
from tests.builders.prepaid.prepaid_renewal_producer import tick
from tests.builders.prepaid.usage import line_on
from tests.builders.resources.api_resource_inventory import number
from tests.builders.resources.network_provisioning import (  # noqa: F401 - fixtures
    make_line,
    state,
    stub,
    world,
)
from tests.builders.resources.number_orders import refs
from tests.factories import NOW, charge, days
from tests.perf.guard import counting, statements

BUCKET = f"{BASE}/bucket"
UNKNOWN = uuid5(NAMESPACE_URL, "not a bucket")


def funded_lines(api, db_conn, offering, first, count):
    """`count` funded lines, each on a prepaid account of its own, completed by the worker."""
    orders = []
    for i in range(first, first + count):
        acc = apidata.account(api, name=f"Line {i}")
        db_conn.execute(
            "UPDATE billing_account SET rating_type = 'prepaid' WHERE id = %s", (acc["id"],)
        )
        make_payment(db_conn, dict(acc, currency="USD"), "100")
        db_conn.commit()
        item = apidata.add_item(offering, "1")
        item["product"] = {
            "@type": "ProductRefOrValue",
            "realizingResource": refs(number(api, value=f"79981{i:04d}55")["id"]),
        }
        response = api.post(ORDER, apidata.order_body(acc, item))
        assert response.status_code == 201, response.text
        orders.append(response.json())
    for _ in range(5):
        tick(db_conn, api.clock.now())
        if all(state(api, order) == "completed" for order in orders):
            return
    pytest.fail(f"the orders did not complete: {[api.get(o['href']).json() for o in orders][:1]}")


def miss(api, monkeypatch, uid=UNKNOWN) -> int:
    with counting(monkeypatch) as seen:
        response = api.client.get(f"{BUCKET}/{uid}")
    assert response.status_code == 404, response.text
    return len(seen)


def funded_count(db_conn, day) -> int:
    count = db_conn.execute(
        "SELECT count(DISTINCT product_id) FROM funded_interval WHERE period @> %s::date",
        (day,),
    ).fetchone()[0]
    db_conn.commit()
    return count


def current_ids(db_conn, day) -> dict[str, UUID]:
    """The id and account of every bucket current on `day`."""
    ids = {
        body["id"]: UUID(body["partyAccount"]["id"])
        for body in allowance_buckets.current(db_conn, day, BASE)
    }
    db_conn.commit()
    return ids


def assert_keyed(db_conn, day) -> dict[str, UUID]:
    ids = current_ids(db_conn, day)
    assert ids
    for uid, account in ids.items():
        assert repo.key_account(db_conn, UUID(uid), day) == account, uid
    db_conn.commit()
    return ids


def test_an_unknown_v5_id_is_a_404_whatever_the_number_of_funded_lines(
    api, db_conn, monkeypatch, world
):
    funded_lines(api, db_conn, world.off, 0, 1)
    one = miss(api, monkeypatch)
    funded_lines(api, db_conn, world.off, 1, 49)
    assert funded_count(db_conn, api.clock.today()) == 50
    # was about 19 statements per funded line; now the stored-bucket read and one key
    # lookup, on top of what every request costs (a v4 id, which is never derived)
    assert miss(api, monkeypatch) == one == miss(api, monkeypatch, uuid4()) + 1
    # a known derived bucket is still read by its id, and by the list's id filter
    (bucket, *_) = api.get(f"{BUCKET}?usageType=voice").json()
    assert api.get(bucket["href"]).json() == bucket
    assert api.get(f"{BUCKET}?id={bucket['id']}").json() == [bucket]
    account = bucket["partyAccount"]["id"]
    assert api.get(f"{BUCKET}?id={bucket['id']}&partyAccount.id={account}").json() == [bucket]
    assert api.get(f"{BUCKET}?id={bucket['id']}&partyAccount.id={world.acc['id']}").json() == []
    assert api.get(f"{BUCKET}?id={UNKNOWN}").json() == []


def test_a_list_page_reads_the_accounts_in_pages(api, db_conn, monkeypatch, world):
    make_line(api, world.off, roamingDataMb=500)  # two data buckets a line: a page of one
    funded_lines(api, db_conn, world.off, 0, 1)  # (and the next) comes from the first account
    one = statements(api, monkeypatch, f"{BUCKET}?usageType=data&limit=1")
    funded_lines(api, db_conn, world.off, 1, 49)
    assert statements(api, monkeypatch, f"{BUCKET}?usageType=data&limit=1") == one
    everything = api.get(f"{BUCKET}?usageType=voice&limit=100").json()
    assert len(everything) == 50
    monkeypatch.setattr(allowance_buckets, "ACCOUNT_PAGE", 5)
    assert api.get(f"{BUCKET}?usageType=voice&limit=100").json() == everything  # ten pages
    assert api.get(f"{BUCKET}?usageType=voice&offset=7&limit=3").json() == everything[7:10]
    read = []
    real = allowance_buckets.fetch_all

    def recording(conn, query, params=None):
        rows = real(conn, query, params)
        read.extend(rows)
        return rows

    monkeypatch.setattr(allowance_buckets, "fetch_all", recording)
    assert len(api.get(f"{BUCKET}?usageType=data&limit=1").json()) == 1
    assert len(read) <= 2 * 5  # one page of accounts and their products, not all 50 lines


def test_every_current_bucket_has_its_key(api, db_conn, world):
    """Lines and a pool: the pool period that starts inside a member's funded interval is
    keyed when the interval is funded, so its bucket is found on the first day."""
    make_line(api, world.off, dataPool=1, dataAllowanceMb=1000)
    cycle_day = db_conn.execute(
        "SELECT bill_cycle_day FROM billing_account WHERE id = %s", (world.acc["id"],)
    ).fetchone()[0]
    db_conn.commit()
    today = api.clock.today()
    cycle = today.replace(day=cycle_day)
    if cycle <= today:  # the next cycle start, then five days in
        cycle = date(cycle.year + cycle.month // 12, cycle.month % 12 + 1, cycle_day)
    api.clock.set(timeline.midnight(cycle + timedelta(days=5)) + timedelta(hours=9))
    line = line_on(api, db_conn, world.off, world.acc)
    first = assert_keyed(db_conn, api.clock.today())
    (pooled,) = [b for b in api.get(f"{BUCKET}?usageType=data").json() if b["isShared"]]
    assert [p["id"] for p in pooled["product"]] == [line["id"]]

    # the next pool period starts while the line's interval still runs
    following = date(cycle.year + cycle.month // 12, cycle.month % 12 + 1, cycle_day)
    api.clock.set(timeline.midnight(following) + timedelta(hours=1))
    second = assert_keyed(db_conn, following)
    (shared,) = [b for b in api.get(f"{BUCKET}?usageType=data").json() if b["isShared"]]
    assert shared["id"] not in first and shared["id"] in second
    assert shared["validFor"]["startDateTime"].startswith(following.isoformat())
    assert api.get(shared["href"]).json() == shared
    lines = [b for b in api.get(BUCKET).json() if b["usageType"] == "voice"]
    assert lines and all(b["id"] in first for b in lines)  # the line's period is unchanged


def test_a_derived_id_past_its_period_is_a_404(api, db_conn, world):
    line_on(api, db_conn, world.off, world.acc)
    (bucket, *_) = api.get(f"{BUCKET}?usageType=voice").json()
    keys = fetch_all(
        db_conn,
        "SELECT period_end FROM allowance_bucket_key WHERE bucket_id = %s",
        (bucket["id"],),
    )
    db_conn.commit()
    api.clock.set(timeline.midnight(keys[0]["period_end"]) + timedelta(hours=1))
    assert api.get(bucket["href"]).status_code == 404


def _grant(conn, w, start, end):
    abr = charge(conn, w, days(start, end), "12.34")
    conn.execute(
        "INSERT INTO funded_interval (product_id, billing_account_id, currency, command_id,"
        " command_kind, billing_run_id, applied_rate_id, authorized_at, period, anchor_date,"
        " interval_index, amount, tax_amount, quote)"
        " VALUES (%s, %s, 'USD', %s, 'order', %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (w.product["id"], w.account["id"], w.run["command_id"], w.run["id"], abr["id"], NOW,
         abr["period"], start, 0,
         abr["amount"], abr["tax_amount"], jsonb({"price": "12.34", "tax": []})),
    )  # fmt: skip


@pytest.mark.migration_history
def test_the_migration_keys_the_intervals_that_have_not_ended(temp_db_url):
    """0112 backfills, with its frozen copy of the derivation, the keys the funding of the
    interval writes today; an interval that ended before yesterday gets none."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0111")
    today = datetime.now(ZoneInfo(settings.billing_tz)).date()
    old_start, start = today - timedelta(days=100), today - timedelta(days=5)
    with psycopg.connect(temp_db_url) as conn:
        acc = factories.account(conn)
        conn.execute("UPDATE billing_account SET rating_type = 'prepaid' WHERE id = %s",
                     (acc["id"],))  # fmt: skip
        off = factories.offering(conn)
        prod = factories.product(conn, acc["id"], off["id"], old_start)
        for begin in (old_start, start):
            cmd = enqueue(conn, acc)
            run = commands.ensure_run(conn, cmd["id"], run_date=begin, now=NOW)
            _grant(conn, factories.World(off, acc, prod, run), begin, begin + timedelta(days=30))
        cycle_day = acc["bill_cycle_day"]
    command.upgrade(cfg, "0112")
    with psycopg.connect(temp_db_url) as conn:
        stored = conn.execute(
            "SELECT bucket_id::text, billing_account_id, product_id, period_start, period_end"
            " FROM allowance_bucket_key ORDER BY 1"
        ).fetchall()
    expected = bucket_keys.interval_keys(
        prod["id"], acc["id"], cycle_day, start, start + timedelta(days=30)
    )
    assert stored == sorted(expected)
    command.downgrade(cfg, "0111")
