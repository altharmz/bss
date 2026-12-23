from datetime import date
from decimal import Decimal

import psycopg
import pytest
from alembic.config import Config
from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy.exc import IntegrityError

from alembic import command


@pytest.mark.smoke
def test_alembic_upgrade_head_on_clean_database(temp_db_url):
    command.upgrade(Config("alembic.ini"), "head")


@pytest.mark.migration_history
def test_0030_preserves_monthly_data_and_refuses_lossy_downgrade(temp_db_url):
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0029")
    with psycopg.connect(temp_db_url) as conn:
        price_id = conn.execute("""
            INSERT INTO product_offering_price
                (name, lifecycle_status, price_type, recurring_period, amount, currency, valid_for)
            VALUES ('P', 'Active', 'recurring', 'monthly', 10, 'USD', tstzrange(now(), NULL))
            RETURNING id
        """).fetchone()[0]
    command.upgrade(cfg, "0030")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT recurring_period, recurring_period_length FROM product_offering_price"
            " WHERE id = %s",
            (price_id,),
        ).fetchone() == ("monthly", 1)
        conn.execute(
            "UPDATE product_offering_price SET recurring_period = 'weekly',"
            " recurring_period_length = 2 WHERE id = %s",
            (price_id,),
        )
    with pytest.raises(Exception, match="non-monthly prices"):
        command.downgrade(cfg, "0029")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == ("0030",)
        conn.execute(
            "UPDATE product_offering_price SET recurring_period = 'monthly',"
            " recurring_period_length = 1 WHERE id = %s",
            (price_id,),
        )
    command.downgrade(cfg, "0029")
    command.upgrade(cfg, "0030")


def test_alembic_downgrade_then_upgrade_roundtrip(temp_db_url):
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


PREEXISTING_ROWS = {
    "customer.name": [
        "INSERT INTO party (party_type, family_name) VALUES ('Individual', 'Ivanov')",
        "INSERT INTO customer (party_id, status) SELECT id, 'Created' FROM party",
    ],
    "product_offering_price.lifecycle_status": [
        "INSERT INTO product_specification (name, lifecycle_status) VALUES ('s', 'Active')",
        """INSERT INTO product_offering
               (product_specification_id, name, lifecycle_status, valid_for)
           SELECT id, 'o', 'Active', tstzrange(now(), NULL) FROM product_specification""",
        """INSERT INTO product_offering_price
               (product_offering_id, price_type, amount, currency, valid_for)
           SELECT id, 'oneTime', 1, 'USD', tstzrange(now(), NULL) FROM product_offering""",
    ],
}


@pytest.mark.migration_history
@pytest.mark.parametrize("column", sorted(PREEXISTING_ROWS))
def test_0002_fails_loudly_if_the_tables_are_not_empty(temp_db_url, column):
    """0002 adds NOT NULL columns without a default on purpose: rows that predate the API
    would need a backfill decided by hand, so the migration must stop, not guess.

    payment.payment_method follows the same pattern but cannot be isolated: a payment
    needs a billing account, which needs a customer, and customer.name fails first.
    """
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0001")
    with psycopg.connect(temp_db_url) as conn:
        for statement in PREEXISTING_ROWS[column]:
            conn.execute(statement)
    table, name = column.split(".")
    with pytest.raises(IntegrityError, match=f'column "{name}" of relation "{table}"'):
        command.upgrade(cfg, "head")


@pytest.mark.migration_history
def test_0004_on_existing_runs_and_accounts(temp_db_url):
    """0004 on a database that already has runs (local seeds) and accounts: a completed run
    stays valid, a failed one gets failure_kind 'run' (the CHECK needs one), the trigger
    default describes old rows and is then dropped, opened_at is backfilled from
    created_at. Downgrading back to 0003 works with the data in place."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0003")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute(
            """
            INSERT INTO billing_run (run_date, status, started_at, finished_at, error) VALUES
                ('2026-02-01', 'completed', now(), now(), NULL),
                ('2026-02-02', 'failed', now(), now(), 'db down')
            """
        )
        conn.execute(
            "INSERT INTO party (party_type, given_name, family_name)"
            " VALUES ('Individual', 'Ivan', 'Ivanov')"
        )
        conn.execute(
            "INSERT INTO customer (party_id, name, status) SELECT id, 'I', 'Active' FROM party"
        )
        conn.execute(
            """
            INSERT INTO billing_account (customer_id, name, state, currency, bill_cycle_day)
            SELECT id, 'I main', 'Active', 'USD', 1 FROM customer
            """
        )
    command.upgrade(cfg, "0004")
    with psycopg.connect(temp_db_url) as conn:
        runs = conn.execute(
            "SELECT status, trigger, attempt, failure_kind FROM billing_run ORDER BY run_date"
        ).fetchall()
        assert runs == [("completed", "scheduled", 1, None), ("failed", "scheduled", 1, "run")]
        default = conn.execute(
            "SELECT column_default FROM information_schema.columns"
            " WHERE table_name = 'billing_run' AND column_name = 'trigger'"
        ).fetchone()
        assert default == (None,)
        opened, created = conn.execute(
            "SELECT opened_at, created_at FROM billing_account"
        ).fetchone()
        assert opened == created
    command.downgrade(cfg, "0003")
    with psycopg.connect(temp_db_url) as conn:
        columns = {
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name IN ('billing_run', 'billing_account')"
            )
        }
        assert columns.isdisjoint({"trigger", "attempt", "failure_kind", "opened_at"})
        assert conn.execute("SELECT count(*) FROM billing_run").fetchone() == (2,)


@pytest.mark.migration_history
def test_0005_comments_every_table_and_downgrade_removes_them(temp_db_url):
    """0005 is documentation only: every domain table has a COMMENT (docs/db/ is generated
    from them), and downgrading to 0004 removes every comment it wrote."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0005")
    count_tables = """
        SELECT count(*) FILTER (WHERE obj_description(c.oid, 'pg_class') IS NULL),
               count(*) FILTER (WHERE obj_description(c.oid, 'pg_class') IS NOT NULL)
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname <> 'alembic_version'
    """
    count_columns = """
        SELECT count(*) FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attnum > 0
          AND col_description(c.oid, a.attnum) IS NOT NULL
    """
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(count_tables).fetchone() == (0, 16)
        assert conn.execute(count_columns).fetchone()[0] > 100
    command.downgrade(cfg, "0004")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(count_tables).fetchone() == (16, 0)
        assert conn.execute(count_columns).fetchone() == (0,)


@pytest.mark.migration_history
def test_0006_on_existing_bills(temp_db_url):
    """0006 on a database with bills (production has them since 2026-10-05): due date =
    bill_date + 30, category from the sign, one issue row per bill dated by its run's
    start, no state changed; every new table and column is commented. Downgrading to 0005
    works with the data in place and restores 0005's comment on customer_bill.state."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0005")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute(
            "INSERT INTO party (party_type, given_name, family_name)"
            " VALUES ('Individual', 'Ivan', 'Ivanov')"
        )
        conn.execute(
            "INSERT INTO customer (party_id, name, status) SELECT id, 'I', 'Active' FROM party"
        )
        conn.execute(
            """
            INSERT INTO billing_account
                (customer_id, name, state, currency, bill_cycle_day, opened_at)
            SELECT id, 'I main', 'Active', 'USD', 1, now() FROM customer
            """
        )
        conn.execute(
            """
            INSERT INTO billing_run (run_date, status, started_at, finished_at, trigger)
            VALUES ('2026-10-01', 'completed', '2026-10-01 00:30+03', '2026-10-01 00:31+03',
                    'scheduled'),
                   ('2026-11-01', 'completed', '2026-11-01 00:30+03', '2026-11-01 00:31+03',
                    'scheduled')
            """
        )
        conn.execute(
            """
            INSERT INTO customer_bill (billing_account_id, currency, bill_period, bill_date,
                state, amount_due, billing_run_id)
            SELECT a.id, 'USD', daterange(r.run_date, (r.run_date + interval '1 month')::date),
                   r.run_date, 'new',
                   CASE WHEN r.run_date = '2026-10-01' THEN 300.00 ELSE -116.13 END, r.id
            FROM billing_account a CROSS JOIN billing_run r
            """
        )
        conn.execute(
            "INSERT INTO payment (billing_account_id, currency, amount, received_at,"
            " status, payment_method) SELECT id, 'USD', 10, now(), 'done', 'cash'"
            " FROM billing_account"
        )
    command.upgrade(cfg, "0006")
    with psycopg.connect(temp_db_url) as conn:
        bills = conn.execute(
            "SELECT bill_date, payment_due_date, category, state FROM customer_bill"
            " ORDER BY bill_date"
        ).fetchall()
        assert [(b[0].isoformat(), b[1].isoformat(), b[2], b[3]) for b in bills] == [
            ("2026-10-01", "2026-10-31", "normal", "new"),
            ("2026-11-01", "2026-12-01", "creditNote", "new"),
        ]
        issues = conn.execute(
            """
            SELECT b.bill_date, h.from_state, h.to_state, h.cause, h.changed_at = r.started_at
            FROM customer_bill_state_change h JOIN customer_bill b ON b.id = h.customer_bill_id
            JOIN billing_run r ON r.id = b.billing_run_id ORDER BY b.bill_date
            """
        ).fetchall()
        assert [i[1:] for i in issues] == [(None, "new", "run", True)] * 2
        uncommented = conn.execute(
            """
            SELECT c.relname || coalesce('.' || a.attname, '') FROM pg_class c
            LEFT JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0
            WHERE c.relname IN ('bill_allocation', 'customer_bill_state_change')
              AND c.relkind = 'r'
              AND ((a.attname IS NULL AND obj_description(c.oid, 'pg_class') IS NULL)
                OR (a.attname IS NOT NULL AND col_description(c.oid, a.attnum) IS NULL))
            """
        ).fetchall()
        assert uncommented == []
    command.downgrade(cfg, "0005")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT count(*) FROM customer_bill").fetchone() == (2,)
        assert conn.execute(
            "SELECT count(*) FROM pg_tables WHERE tablename IN"
            " ('bill_allocation', 'customer_bill_state_change')"
        ).fetchone() == (0,)
        comment = conn.execute(
            "SELECT col_description('customer_bill'::regclass, attnum) FROM pg_attribute"
            " WHERE attrelid = 'customer_bill'::regclass AND attname = 'state'"
        ).fetchone()
        assert comment == ("TMF678 state; bills are written as new.",)


@pytest.mark.migration_history
def test_0007_on_existing_abrs(temp_db_url):
    """0007 on a database with ABRs (production has them since 2026-10-05): applied_at =
    the started_at of the run that wrote each one, NOT NULL and commented. Downgrading to
    0006 drops the column with the data in place."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0006")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute(
            "INSERT INTO party (party_type, given_name, family_name)"
            " VALUES ('Individual', 'Ivan', 'Ivanov')"
        )
        conn.execute(
            "INSERT INTO customer (party_id, name, status) SELECT id, 'I', 'Active' FROM party"
        )
        conn.execute(
            """
            INSERT INTO billing_account
                (customer_id, name, state, currency, bill_cycle_day, opened_at)
            SELECT id, 'I main', 'Active', 'USD', 1, now() FROM customer
            """
        )
        conn.execute(
            "INSERT INTO product_specification (name, lifecycle_status) VALUES ('S', 'Active')"
        )
        conn.execute(
            """
            INSERT INTO product_offering (name, lifecycle_status, product_specification_id,
                valid_for)
            SELECT 'O', 'Active', id, tstzrange('2026-09-01', NULL) FROM product_specification
            """
        )
        conn.execute(
            """
            INSERT INTO product_order (billing_account_id, state, order_date,
                requested_start_date)
            SELECT id, 'completed', '2026-09-20 10:00+03', '2026-09-20 10:00+03'
            FROM billing_account
            """
        )
        conn.execute(
            """
            INSERT INTO product_order_item (product_order_id, item_id, action, state,
                product_offering_id)
            SELECT o.id, '1', 'add', 'completed', p.id FROM product_order o, product_offering p
            """
        )
        conn.execute(
            """
            INSERT INTO product (billing_account_id, product_offering_id, status, start_date,
                created_by_item_id)
            SELECT o.billing_account_id, i.product_offering_id, 'active', '2026-10-01', i.id
            FROM product_order_item i JOIN product_order o ON o.id = i.product_order_id
            """
        )
        conn.execute(
            """
            INSERT INTO billing_run (run_date, status, started_at, finished_at, trigger)
            VALUES ('2026-10-01', 'completed', '2026-10-01 00:30+03', '2026-10-01 00:31+03',
                    'scheduled'),
                   ('2026-10-02', 'completed', '2026-10-02 00:30+03', '2026-10-02 00:31+03',
                    'scheduled')
            """
        )
        conn.execute(
            """
            INSERT INTO applied_customer_billing_rate (product_id, billing_account_id,
                charge_type, amount, currency, period, billing_run_id)
            SELECT p.id, p.billing_account_id, 'recurring', 10.00, 'USD',
                   daterange(r.run_date, r.run_date + 1), r.id
            FROM product p CROSS JOIN billing_run r
            """
        )
    command.upgrade(cfg, "0007")
    with psycopg.connect(temp_db_url) as conn:
        rows = conn.execute(
            """
            SELECT r.run_date, a.applied_at = r.started_at, a.applied_at <> a.created_at
            FROM applied_customer_billing_rate a JOIN billing_run r ON r.id = a.billing_run_id
            ORDER BY r.run_date
            """
        ).fetchall()
        assert [(d.isoformat(), same, other) for d, same, other in rows] == [
            ("2026-10-01", True, True),
            ("2026-10-02", True, True),
        ]
        column = conn.execute(
            """
            SELECT a.attnotnull, col_description(a.attrelid, a.attnum) FROM pg_attribute a
            WHERE a.attrelid = 'applied_customer_billing_rate'::regclass
              AND a.attname = 'applied_at'
            """
        ).fetchone()
        assert column is not None and column[0] is True
        assert column[1].startswith("TMF678 date: ")
    command.downgrade(cfg, "0006")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT count(*) FROM applied_customer_billing_rate").fetchone() == (2,)
        assert conn.execute(
            "SELECT count(*) FROM pg_attribute WHERE attname = 'applied_at'"
            " AND attrelid = 'applied_customer_billing_rate'::regclass"
        ).fetchone() == (0,)


@pytest.mark.smoke
def test_cloned_test_databases_are_at_the_current_head(db_conn):
    """Most tests get their database from a template migrated once per session
    (conftest.template_db). It must be at the head of the migration scripts."""
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    assert db_conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(head,)]
    tables = db_conn.execute(  # partitions are not domain tables (usage_record, #282)
        "SELECT count(*) FROM pg_tables t JOIN pg_class c ON c.oid = format('%I.%I',"
        " t.schemaname, t.tablename)::regclass WHERE t.schemaname = 'public'"
        " AND NOT c.relispartition"
    ).fetchone()[0]
    assert tables == 112  # 111 domain tables + alembic_version


@pytest.mark.migration_history
def test_0027_offering_changes(temp_db_url):
    """Existing ABRs bill their product's offering; afterwards an ABR without one gets the
    offering on its first day, ranges may overlap but first days are unique, and a modify
    item may be quoted. Downgrading to 0026 refuses while a change exists."""
    from tests import factories

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0026")
    with psycopg.connect(temp_db_url) as conn:
        w = factories.world(conn)
        old = factories.charge(conn, w, factories.days(date(2026, 1, 1), date(2026, 2, 1)))
        other = factories.offering(conn)
    command.upgrade(cfg, "0027")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT product_offering_id FROM applied_customer_billing_rate WHERE id = %s",
            (old["id"],),
        ).fetchone() == (w.offering["id"],)
        item = factories.add_order(conn, w.account["id"], other["id"])["items"][0]
        conn.execute(
            "INSERT INTO product_offering_change"
            " (product_id, change_date, product_offering_id, changed_by_item_id)"
            " VALUES (%s, '2026-01-10', %s, %s)",
            (w.product["id"], other["id"], item["id"]),
        )
        for day, offering in (("2026-01-09", w.offering), ("2026-01-10", other)):
            assert conn.execute(
                "SELECT product_offering_on(%s, %s)", (w.product["id"], day)
            ).fetchone() == (offering["id"],)
        new = factories.charge(conn, w, factories.days(date(2026, 1, 10), date(2026, 2, 1)))
        assert new["product_offering_id"] == other["id"]  # overlapping, another first day
        with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
            factories.charge(conn, w, factories.days(date(2026, 1, 10), date(2026, 1, 20)))
    with pytest.raises(Exception, match="offering changes exist"):
        command.downgrade(cfg, "0026")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute("DELETE FROM product_offering_change")
        conn.execute("DELETE FROM applied_customer_billing_rate WHERE id = %s", (new["id"],))
    command.downgrade(cfg, "0026")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT count(*) FROM applied_customer_billing_rate").fetchone() == (1,)
    command.upgrade(cfg, "head")


@pytest.mark.migration_history
def test_0028_last_gaps(temp_db_url):
    """Existing products are named after their offering; a product inserted without a
    name gets its offering's; a modify item carries an offering or a status, not both.
    Downgrading to 0027 refuses while a status item or an alteration price exists."""
    from tests import factories

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0027")
    with psycopg.connect(temp_db_url) as conn:
        w = factories.world(conn)
    command.upgrade(cfg, "0028")
    with psycopg.connect(temp_db_url) as conn:
        name = "SELECT name, details FROM product WHERE id = %s"
        assert conn.execute(name, (w.product["id"],)).fetchone() == ("Fiber 100", {})
        later = factories.product(conn, w.account["id"], w.offering["id"], date(2026, 2, 1))
        assert later["name"] == "Fiber 100"
        item = factories.add_order(conn, w.account["id"], w.offering["id"])["items"][0]
        modify = (
            "UPDATE product_order_item SET action = 'modify', product_id = %s,"
            " product_offering_id = %s, product_status = %s WHERE id = %s"
        )
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute(modify, (w.product["id"], w.offering["id"], "suspended", item["id"]))
        conn.execute(modify, (w.product["id"], None, "suspended", item["id"]))
    with pytest.raises(Exception, match="status items exist"):
        command.downgrade(cfg, "0027")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute(
            "UPDATE product_order_item SET action = 'add', product_id = NULL,"
            " product_offering_id = %s, product_status = NULL WHERE id = %s",
            (w.offering["id"], item["id"]),
        )
        conn.execute(
            "INSERT INTO product_offering_price (product_offering_id, name, price_type, amount,"
            " currency, valid_for, lifecycle_status) VALUES (%s, 'Loyalty', 'discount', 10,"
            " 'USD', tstzrange(now(), NULL), 'Active')",
            (w.offering["id"],),
        )
    with pytest.raises(Exception, match="discount, allowance or penalty"):
        command.downgrade(cfg, "0027")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute("DELETE FROM product_offering_price WHERE price_type = 'discount'")
    command.downgrade(cfg, "0027")
    command.upgrade(cfg, "head")


@pytest.mark.migration_history
def test_0016_order_cancellation_round_trip(temp_db_url):
    """Existing orders stay as they are (no cancellation date); a cancelled order needs
    one; downgrading to 0015 works with a cancellation stored and keeps the orders."""
    from tests import factories

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0015")
    with psycopg.connect(temp_db_url) as conn:
        account = factories.account(conn)
        order_id = conn.execute(
            "INSERT INTO product_order (billing_account_id, state, order_date)"
            " VALUES (%s, 'completed', %s) RETURNING id",
            (account["id"], factories.NOW),
        ).fetchone()[0]
    command.upgrade(cfg, "0016")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT state, cancellation_date FROM product_order").fetchone() == (
            "completed",
            None,
        )
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE product_order SET state = 'cancelled'")
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE product_order SET cancellation_reason = 'x'")
        conn.execute(
            "UPDATE product_order SET state = 'cancelled', cancellation_date = %s",
            (factories.NOW,),
        )
        conn.execute(
            "INSERT INTO cancel_product_order (product_order_id, creation_date) VALUES (%s, %s)",
            (order_id, factories.NOW),
        )
        with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
            conn.execute(
                "INSERT INTO cancel_product_order (product_order_id, creation_date)"
                " VALUES (%s, %s)",
                (order_id, factories.NOW),
            )
    command.downgrade(cfg, "0015")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT to_regclass('cancel_product_order')").fetchone() == (None,)
        assert conn.execute("SELECT count(*) FROM product_order").fetchone() == (1,)
    # upgrading again: the order cancelled before the downgrade gets a date back
    command.upgrade(cfg, "0016")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT state, cancellation_date IS NOT NULL FROM product_order"
        ).fetchone() == ("cancelled", True)


@pytest.mark.migration_history
def test_0017_0018_events_round_trip(temp_db_url):
    """Hubs, events and deliveries; downgrading to 0016 drops them all and no other data."""
    from tests import factories

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0018")
    with psycopg.connect(temp_db_url) as conn:
        factories.account(conn)
        hub = conn.execute(
            "INSERT INTO event_subscription (api, callback, subscribed_at)"
            " VALUES ('TMF629', 'https://x.example/e', now()) RETURNING id"
        ).fetchone()[0]
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute(
                "INSERT INTO event_subscription (api, callback, query, subscribed_at)"
                " VALUES ('TMF629', 'https://x.example/e', 'eventType=X', now())"
            )  # a query needs its parsed event types
        event = conn.execute(
            "INSERT INTO event (api, event_type, resource, resource_id, occurred_at, payload)"
            " VALUES ('TMF629', 'CustomerCreateEvent', 'customer', 'c1', now(), '{}')"
            " RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO event_delivery (event_id, subscription_id, next_attempt_at)"
            " VALUES (%s, %s, now())",
            (event, hub),
        )
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE event_delivery SET state = 'delivered'")  # needs finished_at
    command.downgrade(cfg, "0016")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT to_regclass('event_subscription'), to_regclass('event'),"
            " to_regclass('event_delivery'), to_regtype('event_delivery_state')"
        ).fetchone() == (None, None, None, None)
        assert conn.execute("SELECT count(*) FROM billing_account").fetchone() == (1,)
    command.upgrade(cfg, "0018")


@pytest.mark.migration_history
def test_0019_0020_round_trip(temp_db_url):
    """Cycle specifications and the order's descriptive attributes: both CHECK what billing
    and TMF allow; downgrading to 0018 drops them and keeps accounts and orders."""
    from tests import factories

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0020")
    with psycopg.connect(temp_db_url) as conn:
        account = factories.account(conn)
        spec = conn.execute(
            "INSERT INTO billing_cycle_specification (name) VALUES ('Business') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "UPDATE billing_account SET cycle_specification_id = %s WHERE id = %s",
            (spec, account["id"]),
        )
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute(
                "INSERT INTO billing_cycle_specification (name, frequency) VALUES ('W', 'weekly')"
            )
        order = conn.execute(
            "INSERT INTO product_order (billing_account_id, state, order_date, priority)"
            " VALUES (%s, 'rejected', %s, '1') RETURNING id",
            (account["id"], factories.NOW),
        ).fetchone()[0]
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE product_order SET priority = '9' WHERE id = %s", (order,))
    command.downgrade(cfg, "0018")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT to_regclass('billing_cycle_specification')").fetchone() == (
            None,
        )
        assert conn.execute("SELECT count(*) FROM product_order").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM billing_account").fetchone() == (1,)
    command.upgrade(cfg, "0020")


@pytest.mark.migration_history
def test_0009_catalog_round_trip(temp_db_url):
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0008")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute(
            "INSERT INTO product_specification (name, lifecycle_status) VALUES ('Legacy', 'Active')"
        )
    command.upgrade(cfg, "0009")
    with psycopg.connect(temp_db_url) as conn:
        root = conn.execute("INSERT INTO category (name) VALUES ('Root') RETURNING id").fetchone()[
            0
        ]
        catalog = conn.execute(
            "INSERT INTO product_catalog (name) VALUES ('Catalog') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO catalog_category (catalog_id, category_id) VALUES (%s, %s)",
            (catalog, root),
        )
        assert conn.execute("SELECT name FROM product_specification").fetchall() == [("Legacy",)]
    command.downgrade(cfg, "0008")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT to_regclass('category'), to_regclass('product_catalog')"
        ).fetchone() == (None, None)
        assert conn.execute("SELECT name FROM product_specification").fetchall() == [("Legacy",)]
    command.upgrade(cfg, "0009")


@pytest.mark.migration_history
def test_0013_financial_accounts_round_trip(temp_db_url):
    """Existing billing accounts stay unlinked; a link survives only while 0013 does, and
    downgrading to 0012 keeps the accounts."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0012")
    with psycopg.connect(temp_db_url) as conn:
        party = conn.execute(
            "INSERT INTO party (party_type, organization_name)"
            " VALUES ('Organization', 'Romashka') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO customer (party_id, name, status) VALUES (%s, 'R', 'Active')", (party,)
        )
        conn.execute(
            "INSERT INTO billing_account"
            " (customer_id, name, state, currency, bill_cycle_day, opened_at)"
            " SELECT id, 'Main', 'Active', 'USD', 1, now() FROM customer"
        )
    command.upgrade(cfg, "0013")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT financial_account_id FROM billing_account").fetchall() == [
            (None,)
        ]
        financial = conn.execute(
            "INSERT INTO financial_account (party_id, name) VALUES (%s, 'Group') RETURNING id",
            (party,),
        ).fetchone()[0]
        conn.execute("UPDATE billing_account SET financial_account_id = %s", (financial,))
    command.downgrade(cfg, "0012")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT to_regclass('financial_account')").fetchone() == (None,)
        assert conn.execute("SELECT name FROM billing_account").fetchall() == [("Main",)]
    command.upgrade(cfg, "head")


@pytest.mark.migration_history
def test_0014_party_accounts_round_trip(temp_db_url):
    """A party account may only join a financial account of its own party (composite FK);
    downgrading to 0013 drops party accounts and their enum, keeping financial accounts."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0014")
    with psycopg.connect(temp_db_url) as conn:
        owner, other = (
            conn.execute(
                "INSERT INTO party (party_type, organization_name) VALUES ('Organization', %s)"
                " RETURNING id",
                (name,),
            ).fetchone()[0]
            for name in ("Romashka", "Other")
        )
        financial = conn.execute(
            "INSERT INTO financial_account (party_id, name) VALUES (%s, 'Group') RETURNING id",
            (owner,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO party_account (kind, party_id, name, financial_account_id)"
            " VALUES ('SettlementAccount', %s, 'Payouts', %s)",
            (owner, financial),
        )
    with psycopg.connect(temp_db_url) as conn, pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute(
            "INSERT INTO party_account (kind, party_id, name, financial_account_id)"
            " VALUES ('PartyAccount', %s, 'Foreign', %s)",
            (other, financial),
        )
    command.downgrade(cfg, "0013")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT to_regclass('party_account'), to_regtype('party_account_kind')"
        ).fetchone() == (None, None)
        assert conn.execute("SELECT name FROM financial_account").fetchall() == [("Group",)]
    command.upgrade(cfg, "head")


@pytest.mark.migration_history
def test_0015_catalog_jobs_round_trip(temp_db_url):
    """A stored job is finished: a failed one has its errorLog and only an export has a
    query; downgrading to 0014 drops the table and both enums."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0015")
    insert = (
        "INSERT INTO catalog_job (kind, status, content_type, path, query, error_log,"
        " creation_date, completion_date) VALUES (%s, %s, 'application/json', '/x', %s, %s,"
        " now(), now())"
    )
    with psycopg.connect(temp_db_url) as conn:
        conn.execute(insert, ("ExportJob", "Succeeded", "productCatalog.id=1", None))
        conn.execute(insert, ("ImportJob", "Failed", None, "why"))
    for values in (
        ("ImportJob", "Failed", None, None),  # failed without a log
        ("ImportJob", "Succeeded", None, "log"),  # a log on success
        ("ImportJob", "Succeeded", "q", None),  # a query on an import
    ):
        with psycopg.connect(temp_db_url) as conn, pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(insert, values)
    command.downgrade(cfg, "0014")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT to_regclass('catalog_job'), to_regtype('catalog_job_kind'),"
            " to_regtype('catalog_job_status')"
        ).fetchone() == (None, None, None)
    command.upgrade(cfg, "head")


@pytest.mark.migration_history
def test_0008_preserves_legacy_orders_without_inventing_quotes(temp_db_url):
    from tests import factories

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0007")
    with psycopg.connect(temp_db_url) as conn:
        account = factories.account(conn)
        offering = factories.offering(conn)
        order_id = conn.execute(
            "INSERT INTO product_order (billing_account_id, state, order_date)"
            " VALUES (%s, 'completed', %s) RETURNING id",
            (account["id"], factories.NOW),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO product_order_item (product_order_id, item_id, action, state,"
            " product_offering_id) VALUES (%s, '1', 'add', 'completed', %s)",
            (order_id, offering["id"]),
        )
    command.upgrade(cfg, "0008")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT quoted_price_id, quoted_price_name, quoted_amount, quoted_currency"
            " FROM product_order_item"
        ).fetchone() == (None, None, None, None)
        comments = conn.execute(
            "SELECT col_description(attrelid, attnum) FROM pg_attribute"
            " WHERE attrelid = 'product_order_item'::regclass AND attname LIKE 'quoted_%'"
        ).fetchall()
        assert len(comments) == 4 and all(row[0] for row in comments)
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE product_order_item SET quoted_amount = 1")
    command.downgrade(cfg, "0007")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT count(*) FROM product_order_item").fetchone() == (1,)
        assert conn.execute(
            "SELECT count(*) FROM pg_attribute WHERE attrelid = 'product_order_item'::regclass"
            " AND attname LIKE 'quoted_%' AND NOT attisdropped"
        ).fetchone() == (0,)
    command.upgrade(cfg, "0008")


@pytest.mark.migration_history
def test_0021_meta_payment_method_and_item_position(temp_db_url):
    """Existing payments answer what they answered (the one word as name and @type);
    existing items keep the order they were listed in (item_id as text); the meta
    columns refuse an empty value; downgrading to 0020 keeps every row."""
    from tests import factories

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0020")
    with psycopg.connect(temp_db_url) as conn:
        account = factories.account(conn)
        conn.execute(
            "INSERT INTO payment (billing_account_id, currency, amount, received_at,"
            " payment_method, status) VALUES (%s, 'USD', 10, %s, 'cash', 'done')",
            (account["id"], factories.NOW),
        )
        order_id = conn.execute(
            "INSERT INTO product_order (billing_account_id, state, order_date)"
            " VALUES (%s, 'rejected', %s) RETURNING id",
            (account["id"], factories.NOW),
        ).fetchone()[0]
        for item_id in ("2", "10", "1"):
            conn.execute(
                "INSERT INTO product_order_item (product_order_id, item_id, action, state)"
                " VALUES (%s, %s, 'modify', 'rejected')",
                (order_id, item_id),
            )
    command.upgrade(cfg, "0021")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT payment_method_name, payment_method_type FROM payment"
        ).fetchone() == ("cash", "cash")
        positions = conn.execute(
            "SELECT item_id FROM product_order_item ORDER BY position"
        ).fetchall()
        assert [row[0] for row in positions] == ["1", "10", "2"]
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute(
                "UPDATE payment SET payment_method_name = NULL, payment_method_type = NULL"
            )
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE party SET base_type = ''")
        with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
            conn.execute("UPDATE product_order_item SET position = 1")
    command.downgrade(cfg, "0020")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT count(*) FROM product_order_item").fetchone() == (3,)
        assert conn.execute("SELECT payment_method FROM payment").fetchone() == ("cash",)
        assert conn.execute(
            "SELECT count(*) FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid"
            " WHERE a.attname = 'base_type' AND NOT a.attisdropped"
            " AND c.relnamespace = 'public'::regnamespace"
        ).fetchone() == (0,)
    command.upgrade(cfg, "0021")


@pytest.mark.migration_history
def test_0022_party_status_and_details(temp_db_url):
    """Existing parties get no status and no documents; a status must be one of its
    party type's; downgrading to 0021 keeps every row."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0021")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute(
            "INSERT INTO party (party_type, given_name, family_name) VALUES"
            " ('Individual', 'Ivan', 'Ivanov')"
        )
        conn.execute(
            "INSERT INTO party (party_type, organization_name) VALUES ('Organization', 'R')"
        )
        conn.execute(
            "INSERT INTO customer (party_id, name, status) SELECT id, 'C', 'Created' FROM party"
        )
    command.upgrade(cfg, "0022")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT DISTINCT status, details FROM party").fetchall() == [(None, {})]
        assert conn.execute("SELECT DISTINCT details FROM customer").fetchall() == [({},)]
        for party_type, wrong in (("Individual", "closed"), ("Organization", "deceased")):
            with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
                conn.execute(
                    "UPDATE party SET status = %s WHERE party_type = %s", (wrong, party_type)
                )
        conn.execute("UPDATE party SET status = 'validated'")
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE customer SET details = '[]'")
    command.downgrade(cfg, "0021")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT count(*) FROM party").fetchone() == (2,)
        assert conn.execute("SELECT count(*) FROM customer").fetchone() == (2,)
    command.upgrade(cfg, "0022")


@pytest.mark.migration_history
def test_0023_account_details(temp_db_url):
    """Existing accounts and cycle specifications get no description, type or documents
    (an account then answers its anchor party alone); details must be an object;
    downgrading to 0022 keeps every row."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0022")
    with psycopg.connect(temp_db_url) as conn:
        party = conn.execute(
            "INSERT INTO party (party_type, organization_name)"
            " VALUES ('Organization', 'Romashka') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO customer (party_id, name, status) VALUES (%s, 'R', 'Active')", (party,)
        )
        conn.execute(
            "INSERT INTO billing_account"
            " (customer_id, name, state, currency, bill_cycle_day, opened_at)"
            " SELECT id, 'Main', 'Active', 'USD', 1, now() FROM customer"
        )
        conn.execute(
            "INSERT INTO financial_account (party_id, name) VALUES (%s, 'Group')", (party,)
        )
        conn.execute(
            "INSERT INTO party_account (kind, party_id, name) VALUES ('PartyAccount', %s, 'P')",
            (party,),
        )
        conn.execute("INSERT INTO billing_cycle_specification (name) VALUES ('Business')")
    command.upgrade(cfg, "0023")
    tables = (
        "billing_account",
        "financial_account",
        "party_account",
        "billing_cycle_specification",
    )
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT description, account_type, details FROM billing_account"
        ).fetchall() == [(None, None, {})]
        for table in tables:
            name = sql.Identifier(table)
            select = sql.SQL("SELECT details FROM {}").format(name)
            assert conn.execute(select).fetchall() == [({},)], table
            with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
                conn.execute(sql.SQL("UPDATE {} SET details = '[]'").format(name))
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE billing_account SET account_type = ''")
        conn.execute('UPDATE billing_account SET details = \'{"paymentStatus": "due"}\'')
    command.downgrade(cfg, "0022")
    with psycopg.connect(temp_db_url) as conn:
        for table in tables:
            count = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
            assert conn.execute(count).fetchone() == (1,), table
    command.upgrade(cfg, "head")


@pytest.mark.migration_history
def test_0024_catalog_details_and_optional_attributes(temp_db_url):
    """An existing offering code becomes the externalIdentifier it was answered as;
    other entries get empty documents. Afterwards an offering may lack a specification
    and validFor, and only an unattached price may lack an amount (with its currency).
    Downgrading to 0023 keeps the rows that fit the old schema."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0023")
    with psycopg.connect(temp_db_url) as conn:
        spec = conn.execute(
            "INSERT INTO product_specification (name, lifecycle_status)"
            " VALUES ('Fiber', 'Active') RETURNING id"
        ).fetchone()[0]
        for code in ("MOB-L", None):
            conn.execute(
                "INSERT INTO product_offering"
                " (product_specification_id, name, lifecycle_status, valid_for, code)"
                " VALUES (%s, 'O', 'Active', tstzrange(now(), NULL), %s)",
                (spec, code),
            )
        offering = conn.execute("SELECT id FROM product_offering LIMIT 1").fetchone()[0]
        conn.execute(
            "INSERT INTO product_offering_price (product_offering_id, name, lifecycle_status,"
            " price_type, recurring_period, amount, currency, valid_for)"
            " VALUES (%s, 'P', 'Active', 'recurring', 'monthly', 5, 'USD', tstzrange(now(), NULL))",
            (offering,),
        )
        conn.execute("INSERT INTO product_catalog (name) VALUES ('Main')")
    command.upgrade(cfg, "0024")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT code, details FROM product_offering ORDER BY code"
        ).fetchall() == [
            (
                "MOB-L",
                {
                    "externalIdentifier": [
                        {
                            "id": "MOB-L",
                            "externalIdentifierType": "offeringCode",
                            "owner": "bss",
                            "@type": "ExternalIdentifier",
                        }
                    ]
                },
            ),
            (None, {}),
        ]
        for table in ("product_specification", "product_offering_price", "product_catalog"):
            select = sql.SQL("SELECT details FROM {}").format(sql.Identifier(table))
            assert conn.execute(select).fetchall() == [({},)], table
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE product_offering_price SET amount = NULL, currency = NULL")
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute(
                "UPDATE product_offering_price SET product_offering_id = NULL, amount = NULL"
            )
        with conn.transaction():  # unattached, no amount: fine; the offering needs nothing
            conn.execute(
                "INSERT INTO product_offering_price (name, lifecycle_status, price_type,"
                " valid_for) VALUES ('D', 'Active', 'oneTime', tstzrange(now(), NULL))"
            )
            conn.execute(
                "INSERT INTO product_offering (name, lifecycle_status) VALUES ('Bare', 'Active')"
            )
            conn.execute("DELETE FROM product_offering WHERE name = 'Bare'")
            conn.execute("DELETE FROM product_offering_price WHERE name = 'D'")
    command.downgrade(cfg, "0023")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT count(*) FROM product_offering").fetchone() == (2,)
        assert conn.execute("SELECT count(*) FROM product_offering_price").fetchone() == (1,)
    command.upgrade(cfg, "head")


@pytest.mark.migration_history
def test_0025_taxes(temp_db_url):
    """Existing ABRs, payments and refunds have no tax. The upgrade refuses a stored price
    tax billing could not apply, and a taxed price on an offering already charged (its
    charges would not match it). Downgrading to 0024 keeps every row."""
    from datetime import date
    from decimal import Decimal

    from app.repository import payments
    from tests import factories

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0024")
    with psycopg.connect(temp_db_url) as conn:
        w = factories.world(conn)
        factories.charge(conn, w, factories.days(date(2026, 1, 1), date(2026, 2, 1)))
        payments.insert_payment(
            conn,
            billing_account_id=w.account["id"],
            amount=Decimal("100.00"),
            currency="USD",
            received_at=w.run["started_at"],
            payment_method="cash",
        )
        price = (
            "INSERT INTO product_offering_price (product_offering_id, name, lifecycle_status,"
            " price_type, recurring_period, amount, currency, valid_for, details)"
            " VALUES (%s, 'Taxed', 'Active', 'recurring', 'monthly', 10, 'USD',"
            " tstzrange(now(), NULL), %s)"
        )
        vat = '{"tax": [{"@type": "TaxItem", "taxCategory": "VAT", "taxRate": 20}]}'
        conn.execute(price, (w.offering["id"], vat))
    with pytest.raises(RuntimeError, match="already charged"):
        command.upgrade(cfg, "0025")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute("UPDATE product_offering_price SET product_offering_id = NULL")
        conn.execute(
            'UPDATE product_offering_price SET details = \'{"tax": [{"taxCategory": "VAT"}]}\''
        )
    with pytest.raises(RuntimeError, match="without taxRate"):
        command.upgrade(cfg, "0025")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute("UPDATE product_offering_price SET details = %s", (vat,))
    command.upgrade(cfg, "0025")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT applied_tax, tax_amount FROM applied_customer_billing_rate"
        ).fetchall() == [([], Decimal("0.00"))]
        assert conn.execute("SELECT tax_amount FROM payment").fetchall() == [(Decimal("0.00"),)]
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE applied_customer_billing_rate SET tax_amount = 1")
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE payment SET tax_amount = amount + 1")
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE payment SET tax_amount = -1")
    command.downgrade(cfg, "0024")
    with psycopg.connect(temp_db_url) as conn:
        for table in ("applied_customer_billing_rate", "payment", "product_offering_price"):
            select = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
            assert conn.execute(select).fetchone() == (1,), table
    command.upgrade(cfg, "head")


@pytest.mark.migration_history
def test_0026_order_details_drafts_and_nested_items(temp_db_url):
    """Existing orders were acknowledged, with no documents, top-level items and an
    account. Afterwards only a draft (or a cancelled order) may lack an account, and a
    nested item's parent is in its own order. Downgrading to 0025 refuses a draft."""
    from tests import factories

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0025")
    with psycopg.connect(temp_db_url) as conn:
        w = factories.world(conn)
        other = factories.add_order(conn, w.account["id"], w.offering["id"])
    command.upgrade(cfg, "0026")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT DISTINCT requested_initial_state, details FROM product_order"
        ).fetchall() == [("acknowledged", {})]
        assert conn.execute(
            "SELECT DISTINCT parent_id, details FROM product_order_item"
        ).fetchall() == [(None, {})]
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE product_order SET billing_account_id = NULL")
        (item,) = conn.execute(
            "SELECT id FROM product_order_item WHERE product_order_id = %s", (other["id"],)
        ).fetchone()
        with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
            conn.execute(
                "UPDATE product_order_item SET parent_id = %s WHERE product_order_id <> %s",
                (item, other["id"]),
            )
        conn.execute(
            "UPDATE product_order SET state = 'draft', billing_account_id = NULL WHERE id = %s",
            (other["id"],),
        )
    with pytest.raises(Exception, match="null value"):
        command.downgrade(cfg, "0025")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute("DELETE FROM product_order_item WHERE product_order_id = %s", (other["id"],))
        conn.execute("DELETE FROM product_order WHERE id = %s", (other["id"],))
    command.downgrade(cfg, "0025")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT count(*) FROM product_order").fetchone() == (1,)
    command.upgrade(cfg, "head")


def _revision_and_drill_table(url):
    with psycopg.connect(url) as conn:
        rev = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        table = conn.execute("SELECT to_regclass('rollback_drill') IS NOT NULL").fetchone()[0]
    return rev, table


@pytest.mark.migration_history
def test_0064_drill_table_refuses_downgrade_while_it_has_rows(temp_db_url):
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0064")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute("INSERT INTO rollback_drill (note) VALUES ('drill')")
    with pytest.raises(Exception, match="rollback_drill has rows"):
        command.downgrade(cfg, "0063")
    assert _revision_and_drill_table(temp_db_url) == ("0064", True)
    with psycopg.connect(temp_db_url) as conn:
        conn.execute("DELETE FROM rollback_drill")
    command.downgrade(cfg, "0063")
    assert _revision_and_drill_table(temp_db_url) == ("0063", False)


@pytest.mark.migration_history
@pytest.mark.parametrize("mode", ["fail", "slow"])
def test_migration_drill_rolls_back_an_upgrade_and_a_downgrade(temp_db_url, monkeypatch, mode):
    """BSS_MIGRATION_DRILL (alembic/env.py, set by deploy.sh only for the rollback drill)
    fails after the migrations ran, inside their one transaction: nothing changes."""
    slept = []
    monkeypatch.setattr("time.sleep", slept.append)
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0063")
    monkeypatch.setenv("BSS_MIGRATION_DRILL", mode)
    with pytest.raises(RuntimeError, match=f"BSS_MIGRATION_DRILL={mode}"):
        command.upgrade(cfg, "0064")
    assert _revision_and_drill_table(temp_db_url) == ("0063", False)
    monkeypatch.delenv("BSS_MIGRATION_DRILL")
    command.upgrade(cfg, "0064")
    monkeypatch.setenv("BSS_MIGRATION_DRILL", mode)
    with pytest.raises(RuntimeError, match=f"BSS_MIGRATION_DRILL={mode}"):
        command.downgrade(cfg, "0063")
    assert _revision_and_drill_table(temp_db_url) == ("0064", True)
    assert slept == ([600, 600] if mode == "slow" else [])


def test_migration_drill_rejects_an_unknown_mode(temp_db_url, monkeypatch):
    monkeypatch.setenv("BSS_MIGRATION_DRILL", "sometimes")
    with pytest.raises(RuntimeError, match="unknown BSS_MIGRATION_DRILL"):
        command.upgrade(Config("alembic.ini"), "0001")


@pytest.mark.migration_history
def test_0065_drops_the_drill_table_and_its_downgrade_recreates_it_empty(temp_db_url):
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0065")
    assert _revision_and_drill_table(temp_db_url) == ("0065", False)
    command.downgrade(cfg, "0064")
    assert _revision_and_drill_table(temp_db_url) == ("0064", True)
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT count(*) FROM rollback_drill").fetchone() == (0,)
    command.upgrade(cfg, "0065")


@pytest.mark.migration_history
def test_0075_backfills_the_stored_run_counts(temp_db_url):
    """member_count by the members' definition (opened before 00:00 of the run date in
    BILLING_TZ), the outcome counts from billing_run_account; downgrade drops the columns."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0074")
    with psycopg.connect(temp_db_url) as conn:
        conn.execute(
            "INSERT INTO party (party_type, given_name, family_name)"
            " VALUES ('Individual', 'Ivan', 'Ivanov')"
        )
        conn.execute(
            "INSERT INTO customer (party_id, name, status) SELECT id, 'I', 'Active' FROM party"
        )
        # opened 2026-01-31 23:59 and 2026-02-01 00:00 Istanbul: members of Feb 1 = 1, Feb 2 = 2
        conn.execute(
            """
            INSERT INTO billing_account
                (customer_id, name, state, currency, bill_cycle_day, opened_at)
            SELECT id, n, 'Active', 'USD', 1, o::timestamptz FROM customer,
                   (VALUES ('A', '2026-01-31 23:59+03'), ('B', '2026-02-01 00:00+03')) v(n, o)
            """
        )
        conn.execute(
            """
            INSERT INTO billing_run (run_date, status, started_at, finished_at, trigger,
                                     failure_kind, error) VALUES
                ('2026-02-01', 'completed', now(), now(), 'scheduled', NULL, NULL),
                ('2026-02-02', 'failed', now(), now(), 'scheduled', 'accounts', '2 of 2')
            """
        )
        conn.execute(
            """
            INSERT INTO billing_run_account
                (run_id, billing_account_id, status, error, waits_for_run_id, finished_at)
            SELECT r.id, a.id, s.status::billing_run_account_status, s.error,
                   CASE WHEN s.status = 'blocked'
                        THEN (SELECT id FROM billing_run WHERE run_date = '2026-02-01') END,
                   now()
              FROM (VALUES ('2026-02-01'::date, 'A', 'ok', NULL),
                           ('2026-02-02'::date, 'A', 'failed', 'boom'),
                           ('2026-02-02'::date, 'B', 'blocked', NULL)) s(day, acc, status, error)
              JOIN billing_run r ON r.run_date = s.day
              JOIN billing_account a ON a.name = s.acc
            """
        )
    command.upgrade(cfg, "0075")
    with psycopg.connect(temp_db_url) as conn:
        counts = conn.execute(
            "SELECT run_date, member_count, ok_count, failed_count, blocked_count"
            " FROM billing_run ORDER BY run_date"
        ).fetchall()
    assert counts == [(date(2026, 2, 1), 1, 1, 0, 0), (date(2026, 2, 2), 2, 0, 1, 1)]
    command.downgrade(cfg, "0074")
    with psycopg.connect(temp_db_url) as conn:
        columns = {
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'billing_run'"
            )
        }
    assert columns.isdisjoint({"member_count", "ok_count", "failed_count", "blocked_count"})


@pytest.mark.migration_history
def test_0076_moves_usage_records_into_month_partitions_and_back(temp_db_url):
    """The conversion copies every record into the partition of its event month (the
    DEFAULT partition stays empty), with the new keys; downgrade puts them back into one
    table with the old unique network id."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0075")
    rows = [
        ("11111111-1111-1111-1111-111111111111", "net-a", date(2026, 3, 15)),
        ("22222222-2222-2222-2222-222222222222", "net-b", date(2026, 10, 1)),
    ]
    with psycopg.connect(temp_db_url) as conn:
        for uid, net, day in rows:
            conn.execute(
                "INSERT INTO usage_record (id, network_record_id, kind, quantity, msisdn,"
                " event_at, event_date, status, rejection_reason, created_at)"
                " VALUES (%s, %s, 'sms', 1, '79990000001', %s, %s, 'rejected', 'noLine', now())",
                (uid, net, day, day),
            )
    command.upgrade(cfg, "0076")
    with psycopg.connect(temp_db_url) as conn:
        placed = conn.execute(
            "SELECT tableoid::regclass::text, network_record_id FROM usage_record ORDER BY 2"
        ).fetchall()
        keys = conn.execute(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conrelid = 'usage_record'::regclass AND contype IN ('p', 'u') ORDER BY 1"
        ).fetchall()
        foreign = conn.execute(
            "SELECT count(*) FROM pg_constraint WHERE contype = 'f'"
            " AND confrelid = 'usage_record'::regclass"
        ).fetchone()
        comment = conn.execute(
            "SELECT col_description('usage_record'::regclass, 4)"  # quantity
        ).fetchone()
    assert placed == [("usage_record_y2026m03", "net-a"), ("usage_record_y2026m10", "net-b")]
    assert keys == [
        ("usage_record_network_record_id_event_date_key", "UNIQUE (network_record_id, event_date)"),
        ("usage_record_pkey", "PRIMARY KEY (id, event_date)"),
    ]
    assert foreign == (0,)  # usage_charge and usage_threshold lost theirs
    assert comment == ("Data in bytes, voice in seconds, sms in messages; always positive.",)
    command.downgrade(cfg, "0075")
    with psycopg.connect(temp_db_url) as conn:
        back = conn.execute(
            "SELECT id::text, network_record_id, event_date FROM usage_record ORDER BY 2"
        ).fetchall()
        kind = conn.execute(
            "SELECT relkind FROM pg_class WHERE relname = 'usage_record'"
        ).fetchone()
        foreign = conn.execute(
            "SELECT count(*) FROM pg_constraint WHERE contype = 'f'"
            " AND confrelid = 'usage_record'::regclass"
        ).fetchone()
    assert back == rows and kind == ("r",) and foreign == (2,)
    command.upgrade(cfg, "head")


SELF_CARE_TABLES = (
    "customer_login",
    "customer_session",
    "customer_login_code",
    "care_signup",
    "identity_check",
)


def _self_care_state(url: str) -> tuple[list[str], list[tuple[str, str]]]:
    with psycopg.connect(url) as conn:
        tables = [
            name
            for name in SELF_CARE_TABLES
            if conn.execute("SELECT to_regclass(%s)", (name,)).fetchone()[0] is not None
        ]
        audit = conn.execute(
            "SELECT action, verification FROM account_audit ORDER BY seq"
        ).fetchall()
    return tables, audit


def _audit(conn, action: str, verification: str) -> None:
    conn.execute(
        "INSERT INTO account_audit (id, at, operator, action, outcome, verification)"
        " VALUES (gen_random_uuid(), now(), 'test', %s, 'done', %s)",
        (action, verification),
    )


def test_0097_removes_the_built_in_self_care(temp_db_url):
    """#525: the self-care tables go with their rows, and so do the audit values only the
    built-in self-care wrote; the external app's selfcare_tmf_write and the rest stay."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0096")
    with psycopg.connect(temp_db_url) as conn:
        party = conn.execute(
            "INSERT INTO party (party_type, family_name) VALUES ('Individual', 'Doe') RETURNING id"
        ).fetchone()[0]
        customer = conn.execute(
            "INSERT INTO customer (party_id, status, name) VALUES (%s, 'Created', 'Doe')"
            " RETURNING id",
            (party,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO customer_login (id, customer_id, email, created_by, created_at,"
            " updated_at) VALUES (gen_random_uuid(), %s, 'doe@example.test', 'test', now(), now())",
            (customer,),
        )
        _audit(conn, "pin_set", "none")
        _audit(conn, "care_sign_in", "password+code")
        _audit(conn, "care_top_up", "session")
        _audit(conn, "selfcare_tmf_write", "none")
        _audit(conn, "sim_swap", "pin")
    assert _self_care_state(temp_db_url)[0] == list(SELF_CARE_TABLES)

    command.upgrade(cfg, "0097")
    tables, audit = _self_care_state(temp_db_url)
    assert tables == []
    assert audit == [("pin_set", "none"), ("selfcare_tmf_write", "none"), ("sim_swap", "pin")]
    for action, verification in (("care_sign_in", "none"), ("pin_set", "code")):
        with psycopg.connect(temp_db_url) as conn, pytest.raises(psycopg.errors.CheckViolation):
            _audit(conn, action, verification)
    with psycopg.connect(temp_db_url) as conn, pytest.raises(psycopg.errors.RaiseException):
        conn.execute("DELETE FROM account_audit")  # the immutability trigger is back on

    command.downgrade(cfg, "0096")
    tables, audit = _self_care_state(temp_db_url)
    assert tables == list(SELF_CARE_TABLES)
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT count(*) FROM customer_login").fetchone() == (0,)
        _audit(conn, "care_add_on", "session")  # the values are allowed again
    command.upgrade(cfg, "head")


def test_0105_takes_the_percentage_of_an_unattached_percentage_discount(temp_db_url):
    """#532: an unattached discount with a percentage and no amount becomes a percentage
    discount; a percentage beside an amount, on another type or out of range stays a record.
    Rolling back drops the column again."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0104")
    prices = {}
    with psycopg.connect(temp_db_url) as conn:
        for name, price_type, amount, percentage in (
            ("ten", "discount", None, 10),
            ("fixed", "discount", 5, 10),
            ("allowance", "allowance", None, 10),
            ("huge", "discount", None, 150),
            ("fine", "discount", None, 12.345),
        ):
            prices[name] = conn.execute(
                "INSERT INTO product_offering_price (name, lifecycle_status, price_type, amount,"
                " currency, valid_for, details)"
                " VALUES (%s, 'Active', %s, %s, %s, tstzrange(now(), NULL), %s)"
                " RETURNING id",
                (
                    name,
                    price_type,
                    amount,
                    None if amount is None else "USD",
                    Jsonb({"percentage": percentage}),
                ),
            ).fetchone()[0]
    command.upgrade(cfg, "0105")
    with psycopg.connect(temp_db_url) as conn:
        found = dict(conn.execute("SELECT name, alteration_percentage FROM product_offering_price"))
    assert found == {
        "ten": Decimal("10.00"),
        "fixed": None,
        "allowance": None,
        "huge": None,
        "fine": None,
    }
    command.downgrade(cfg, "0104")
    with psycopg.connect(temp_db_url) as conn:
        columns = conn.execute(
            "SELECT count(*) FROM information_schema.columns"
            " WHERE table_name = 'product_offering_price' AND column_name = 'alteration_percentage'"
        ).fetchone()
    assert columns == (0,)


def test_0117_billing_run_queue(temp_db_url):
    """#782: the queue of a running run - its primary key the only index, a foreign key to
    the run but none to the account (a deleted account's row is dropped by the drainer),
    autovacuum after 1 % of its rows; the downgrade drops it."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0117")
    with psycopg.connect(temp_db_url) as conn:
        run_id = conn.execute(
            "INSERT INTO billing_run (run_date, status, started_at, trigger)"
            " VALUES ('2026-12-01', 'running', now(), 'scheduled') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO billing_run_queue (run_id, billing_account_id)"
            " VALUES (%s, gen_random_uuid())",  # no such account: no foreign key
            (run_id,),
        )
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            conn.execute(
                "INSERT INTO billing_run_queue (run_id, billing_account_id)"
                " VALUES (gen_random_uuid(), gen_random_uuid())"
            )
    with psycopg.connect(temp_db_url) as conn:
        indexes = conn.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'billing_run_queue'"
        ).fetchall()
        options = conn.execute(
            "SELECT reloptions FROM pg_class WHERE relname = 'billing_run_queue'"
        ).fetchone()[0]
        assert indexes == [("billing_run_queue_pkey",)]
        assert options == ["autovacuum_vacuum_scale_factor=0.01"]
    command.downgrade(cfg, "0116")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT to_regclass('billing_run_queue')").fetchone() == (None,)
    command.upgrade(cfg, "head")


def test_0118_review_queue(temp_db_url):
    """#783: the full review's queue - one row per pass and account (the enum review_pass),
    its primary key the only index, no foreign key to the account, a generation from its
    sequence, autovacuum after 1 % of its rows; the downgrade drops the table, the
    sequence and the enum."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0118")
    with psycopg.connect(temp_db_url) as conn:
        account = conn.execute("SELECT gen_random_uuid()").fetchone()[0]  # no such account
        for pass_ in ("lifecycle", "entitlements"):
            conn.execute(
                "INSERT INTO review_queue (pass, billing_account_id, generation)"
                " VALUES (%s, %s, nextval('review_generation'))",
                (pass_, account),
            )
    with psycopg.connect(temp_db_url) as conn:
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(
                "INSERT INTO review_queue (pass, billing_account_id, generation)"
                " VALUES ('lifecycle', %s, 1)",
                (account,),
            )
    with psycopg.connect(temp_db_url) as conn:
        with pytest.raises(psycopg.errors.InvalidTextRepresentation):
            conn.execute(
                "INSERT INTO review_queue (pass, billing_account_id, generation)"
                " VALUES ('notifications', gen_random_uuid(), 1)"
            )
    with psycopg.connect(temp_db_url) as conn:
        generations = conn.execute(
            "SELECT generation FROM review_queue ORDER BY generation"
        ).fetchall()
        indexes = conn.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'review_queue'"
        ).fetchall()
        options = conn.execute(
            "SELECT reloptions FROM pg_class WHERE relname = 'review_queue'"
        ).fetchone()[0]
        assert generations == [(1,), (2,)]
        assert indexes == [("review_queue_pkey",)]
        assert options == ["autovacuum_vacuum_scale_factor=0.01"]
    command.downgrade(cfg, "0117")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(
            "SELECT to_regclass('review_queue'), to_regclass('review_generation'),"
            " to_regtype('review_pass')"
        ).fetchone() == (None, None, None)
    command.upgrade(cfg, "head")


def test_0119_worker_memory(temp_db_url):
    """#683: one memory reading per worker session - keyed by the backend pid, the role
    coordinator or pool, a limit that may be NULL (no limit) but never 0, the primary key the
    only index, a fill factor for heap-only updates; the downgrade drops the table."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0119")
    insert = (
        "INSERT INTO worker_memory (backend_pid, role, host, rss_bytes, limit_bytes)"
        " VALUES (%s, %s, 'host', %s, %s)"
    )
    with psycopg.connect(temp_db_url) as conn:
        conn.execute(insert, (1, "coordinator", 100, 268435456))
        conn.execute(insert, (2, "pool", 100, None))
    for row, error in (
        ((1, "pool", 1, None), psycopg.errors.UniqueViolation),
        ((3, "api", 1, None), psycopg.errors.CheckViolation),
        ((3, "pool", -1, None), psycopg.errors.CheckViolation),
        ((3, "pool", 1, 0), psycopg.errors.CheckViolation),
    ):
        with psycopg.connect(temp_db_url) as conn, pytest.raises(error):
            conn.execute(insert, row)
    with psycopg.connect(temp_db_url) as conn:
        rows = conn.execute(
            "SELECT backend_pid, role, limit_bytes, reported_at IS NOT NULL FROM worker_memory"
            " ORDER BY 1"
        ).fetchall()
        indexes = conn.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'worker_memory'"
        ).fetchall()
        options = conn.execute(
            "SELECT reloptions FROM pg_class WHERE relname = 'worker_memory'"
        ).fetchone()[0]
        assert rows == [(1, "coordinator", 268435456, True), (2, "pool", None, True)]
        assert indexes == [("worker_memory_pkey",)]
        assert options == ["fillfactor=50"]
    command.downgrade(cfg, "0118")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT to_regclass('worker_memory')").fetchone() == (None,)
    command.upgrade(cfg, "head")


def test_0120_schema_conventions(temp_db_url):
    """#725: the funding shortfall's amounts become numeric(12,2), and sign_in_attempt gets an
    identity primary key that numbers the rows already there; the downgrade restores the
    unscaled columns and drops the key."""
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0119")
    types = (
        "SELECT column_name, format_type(atttypid, atttypmod) FROM information_schema.columns"
        " JOIN pg_attribute ON attrelid = 'prepaid_funding_shortfall'::regclass"
        " AND attname = column_name"
        " WHERE table_name = 'prepaid_funding_shortfall'"
        " AND column_name IN ('required', 'available') ORDER BY 1"
    )
    with psycopg.connect(temp_db_url) as conn:
        conn.execute(
            "INSERT INTO sign_in_attempt (key, at)"
            " VALUES ('address|a', now()), ('address|a', now())"
        )
    command.upgrade(cfg, "0120")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(types).fetchall() == [
            ("available", "numeric(12,2)"),
            ("required", "numeric(12,2)"),
        ]
        conn.execute("INSERT INTO sign_in_attempt (key, at) VALUES ('address|a', now())")
        assert conn.execute("SELECT id FROM sign_in_attempt ORDER BY id").fetchall() == [
            (1,),
            (2,),
            (3,),
        ]
        assert conn.execute(
            "SELECT conname FROM pg_constraint"
            " WHERE conrelid = 'sign_in_attempt'::regclass AND contype = 'p'"
        ).fetchall() == [("sign_in_attempt_pkey",)]
    command.downgrade(cfg, "0119")
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute(types).fetchall() == [
            ("available", "numeric"),
            ("required", "numeric"),
        ]
        assert conn.execute("SELECT count(*) FROM sign_in_attempt").fetchone() == (3,)
        assert conn.execute(
            "SELECT count(*) FROM pg_attribute"
            " WHERE attrelid = 'sign_in_attempt'::regclass AND attname = 'id'"
        ).fetchone() == (0,)
    command.upgrade(cfg, "head")


def test_0121_rounds_legacy_float_applied_taxes(temp_db_url, capsys):
    """#797: a line whose float applied taxes round to cents that add up to its tax_amount
    is repaired (other keys and order kept); one that would still not add up, and a line
    that adds up already, are left alone; a second run changes nothing; the downgrade
    keeps the repair."""
    from loadtest import reconcile
    from tests import factories

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0120")
    line_tax = next(c for c in reconcile.CHECKS if c.name == "line_tax")
    taxes = {
        # one float part, as #797 found them
        "single": (
            "-3.02",
            '[{"taxCategory": "VAT", "taxRate": 20, "taxAmount": -3.0199999999999998712141291435}]',
        ),
        # two float parts, in order, one with a jurisdiction
        "parts": (
            "3.02",
            '[{"taxCategory": "VAT", "taxRate": 10,'
            ' "taxAmount": 1.0100000000000000088817841970012523, "jurisdiction": "S"},'
            ' {"taxCategory": "GST", "taxRate": 20,'
            ' "taxAmount": 2.0099999999999997868371792719699442}]',
        ),
        # rounds to -3.03: still not -3.02, so left alone
        "mismatch": (
            "-3.02",
            '[{"taxCategory": "VAT", "taxRate": 20, "taxAmount": -3.0349999999999999}]',
        ),
        # adds up already (sub-cent parts that sum to cents): not touched
        "clean": (
            "2.01",
            '[{"taxCategory": "VAT", "taxRate": 20, "taxAmount": 1.005},'
            ' {"taxCategory": "VAT", "taxRate": 20, "taxAmount": 1.005}]',
        ),
    }
    ids = {}
    with psycopg.connect(temp_db_url) as conn:
        world = factories.world(conn)
        for n, (name, (tax, applied)) in enumerate(taxes.items()):
            line = factories.charge(
                conn, world, factories.days(date(2026, 1, 1 + n), date(2026, 1, 2 + n))
            )
            conn.execute(
                "UPDATE applied_customer_billing_rate SET tax_amount = %s, applied_tax = %s::jsonb"
                " WHERE id = %s",
                (tax, applied, line["id"]),
            )
            ids[name] = line["id"]
        assert reconcile.violations(conn, line_tax)[0] == 3

    def applied(conn, name):
        return conn.execute(
            "SELECT applied_tax::text FROM applied_customer_billing_rate WHERE id = %s",
            (ids[name],),
        ).fetchone()[0]

    with psycopg.connect(temp_db_url) as conn:
        before = {name: applied(conn, name) for name in taxes}
    capsys.readouterr()
    command.upgrade(cfg, "0121")
    err = capsys.readouterr().err
    assert "0121: 2 line(s) with float applied taxes rounded to cents" in err
    assert "0121: 1 line(s) whose applied taxes do not add up" in err
    with psycopg.connect(temp_db_url) as conn:
        assert applied(conn, "single") == (
            '[{"taxRate": 20, "taxAmount": -3.02, "taxCategory": "VAT"}]'
        )
        assert applied(conn, "parts") == (
            '[{"taxRate": 10, "taxAmount": 1.01, "taxCategory": "VAT", "jurisdiction": "S"},'
            ' {"taxRate": 20, "taxAmount": 2.01, "taxCategory": "GST"}]'
        )
        assert applied(conn, "mismatch") == before["mismatch"]
        assert applied(conn, "clean") == before["clean"]
        count, samples = reconcile.violations(conn, line_tax)
        assert (count, [s[0] for s in samples]) == (1, [f"line {ids['mismatch']}"])
        after = {name: applied(conn, name) for name in taxes}
    command.downgrade(cfg, "0120")
    with psycopg.connect(temp_db_url) as conn:
        assert {name: applied(conn, name) for name in taxes} == after
    capsys.readouterr()
    command.upgrade(cfg, "0121")
    assert "0121: 0 line(s) with float applied taxes rounded" in capsys.readouterr().err
    with psycopg.connect(temp_db_url) as conn:
        assert {name: applied(conn, name) for name in taxes} == after
    command.upgrade(cfg, "head")
