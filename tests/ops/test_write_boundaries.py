"""Who may create and end products, ABRs and bills (CLAUDE.md, docs/decisions/data-model.md):
orders alone create or end products; only the billing run creates ABRs and bills. A
static scan of app/, so a new caller fails here before it ships."""

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.smoke

APP = Path(__file__).resolve().parents[2] / "app"

# table -> the one module that may INSERT it
INSERTS = {
    "product": "repository/products.py",
    "applied_customer_billing_rate": "repository/billing/rates.py",
    "customer_bill": "repository/billing/bills.py",
}
# function -> the packages or modules that may call it
CALLERS = {
    "create_product": ("ordering/",),
    "terminate_product": ("ordering/",),
    # worker/network.py: a network command that fails for good aborts its order item
    "cancel_unstarted": ("ordering/", "worker/network.py"),
    "insert_abr": ("billing/", "worker/", "repository/billing/rates.py"),
    "insert_bill": ("billing/", "worker/", "repository/billing/bills.py"),
}
INSERT = re.compile(r"INSERT\s+INTO\s+(\w+)\b", re.I)


def sources():
    files = sorted(APP.rglob("*.py"))
    assert len(files) > 50, "the scan found suspiciously few files"
    return [(path.relative_to(APP).as_posix(), path.read_text()) for path in files]


def calls(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name:
                yield name, node.lineno


def insert_offenders(files):
    return [
        f"app/{name}: INSERT INTO {table}"
        for name, text in files
        for table in INSERT.findall(text)
        if table in INSERTS and INSERTS[table] != name
    ]


def call_offenders(files):
    return [
        f"app/{name}:{line}: {function}()"
        for name, text in files
        for function, line in calls(ast.parse(text))
        if function in CALLERS and not name.startswith(CALLERS[function])
    ]


def test_only_the_owning_repository_inserts_products_abrs_and_bills():
    assert insert_offenders(sources()) == []


def test_only_orders_create_or_end_products_and_only_billing_creates_abrs_and_bills():
    files = sources()
    assert call_offenders(files) == []
    # each rule must still find its function, or it checks nothing
    called = {function for _, text in files for function, _ in calls(ast.parse(text))}
    assert set(CALLERS) <= called


def test_the_scan_finds_a_caller_out_of_place():
    api = "def post(conn):\n    products.create_product(conn)\n    insert_bill(conn)\n"
    sql = 'conn.execute("""\n  INSERT INTO\n customer_bill (id) VALUES (1)""")\n'
    assert call_offenders([("api/inventory.py", api)]) == [
        "app/api/inventory.py:2: create_product()",
        "app/api/inventory.py:3: insert_bill()",
    ]
    assert insert_offenders([("api/on_demand.py", sql)]) == [
        "app/api/on_demand.py: INSERT INTO customer_bill"
    ]
    assert insert_offenders([("api/on_demand.py", "INSERT INTO customer_bill_on_demand")]) == []
