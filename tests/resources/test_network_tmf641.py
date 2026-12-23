"""Every network command's serviceOrderItem conforms to the vendored TMF641 (issue #592).

TMF641 Service Ordering v4.2.0 is vendored as a test oracle only (spec/README.md, no API
served). The request of every command kind and purpose is built by the real builder
(`app.worker.network.line_request`) for a real line and checked against `ServiceOrderItem`:
the schema itself, and no attribute it does not declare. A kind or purpose the database
allows without a case here fails `test_every_kind_and_purpose_has_a_case`.
docs/decisions/network.md.
"""
# ruff: noqa: F811

import json
import re
import uuid
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.integrations.network import tmf641
from app.repository import products
from app.worker import network
from tests import contract
from tests.builders.resources.network_provisioning import (  # noqa: F401 - fixtures
    PROFILE,
    line,
    make_line,
    stub,
    world,
)

pytestmark = pytest.mark.capability("db.network_command")

ADDRESS = {
    "streetNr": "742",
    "streetName": "Evergreen",
    "streetSuffix": "Terrace",
    "city": "Springfield",
    "stateOrProvince": "OR",
    "postcode": "97403",
    "country": "US",
}
WIFI = PROFILE | {"wifiCalling": 1, "roaming": 1, "roamingDataMb": 500}
POOL = {"id": "pool-account", "mb": 20000}
ISTANBUL = ZoneInfo("Europe/Istanbul")

# (kind, purpose) -> (profile, data pool): every command the worker can build
CASES: dict[tuple[str, str], tuple[dict[str, int], dict[str, Any] | None]] = {
    ("activate", "order"): (WIFI, POOL),
    ("suspend", "order"): (PROFILE, None),
    ("restore", "order"): (PROFILE, None),
    ("deactivate", "order"): (PROFILE, None),
    ("change_profile", "order"): (WIFI, POOL),
    ("change_profile", "passEnd"): (PROFILE, None),
    ("change_profile", "dataPool"): (PROFILE, POOL),
    ("swap_sim", "order"): (PROFILE, None),
    ("update_e911", "order"): (WIFI, None),
}


def _allowed(conn, constraint: str) -> set[str]:
    (definition,) = conn.execute(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = %s", (constraint,)
    ).fetchone()
    return set(re.findall(r"'([A-Za-z_0-9]+)'", definition))


def undeclared(schema_name: str, instance: Any, path: str = "") -> list[str]:
    """Attributes of `instance` that the TMF641 schema does not declare (JSON Schema lets
    them through; the network contract does not). A schema without properties (`Any`, a
    characteristic's value) takes anything."""
    definitions = contract.spec("TMF641")["definitions"]

    def resolve(schema: dict[str, Any]) -> dict[str, Any]:
        while "$ref" in schema:
            schema = definitions[schema["$ref"].rsplit("/", 1)[-1]]
        return schema

    def walk(schema: dict[str, Any], value: Any, at: str) -> list[str]:
        schema = resolve(schema)
        if isinstance(value, list) and "items" in schema:
            return [e for i, v in enumerate(value) for e in walk(schema["items"], v, f"{at}/{i}")]
        props = dict(schema.get("properties", {}))
        for part in schema.get("allOf", ()):
            props |= resolve(part).get("properties", {})
        if not isinstance(value, dict) or not props:
            return []
        found = [f"{at}/{key}: not declared" for key in value if key not in props]
        return found + [
            e for k, v in value.items() if k in props for e in walk(props[k], v, f"{at}/{k}")
        ]

    return walk({"$ref": f"#/definitions/{schema_name}"}, instance, path or "<item>")


def _command(conn, product_id: str, kind: str, purpose: str, profile: dict[str, int]):
    """The command row as the worker reads it; an update_e911 carries its item's address."""
    (item_id,) = conn.execute(
        "SELECT id FROM product_order_item WHERE product_id = %s AND action = 'add'",
        (product_id,),
    ).fetchone()
    if kind == "update_e911":
        place = [
            {
                "@type": "RelatedPlaceRefOrValue",
                "role": "e911Address",
                "place": ADDRESS | {"@type": "GeographicAddress"},
            }
        ]
        conn.execute(
            "UPDATE product_order_item SET details = jsonb_set("
            " coalesce(details, '{}'), '{product}',"
            " coalesce(details->'product', '{}') || jsonb_build_object('place', %s::jsonb))"
            " WHERE id = %s",
            (json.dumps(place), item_id),
        )
    return {
        "id": uuid.uuid4(),
        "kind": kind,
        "purpose": purpose,
        "product_id": uuid.UUID(product_id),
        "product_order_item_id": None if purpose == "dataPool" else item_id,
        "profile": profile,
        "due_date": date(2026, 12, 23),
    }


def test_every_kind_and_purpose_has_a_case(db_conn):
    kinds = _allowed(db_conn, "network_command_kind_check")
    purposes = _allowed(db_conn, "network_command_purpose_check")
    assert {kind for kind, _ in CASES} == kinds == set(network.ACTION)
    assert {purpose for _, purpose in CASES} == purposes


@pytest.mark.parametrize(
    ("kind", "purpose"), sorted(CASES), ids=[f"{k}-{p}" for k, p in sorted(CASES)]
)
def test_the_service_order_item_conforms_to_tmf641(api, db_conn, world, kind, purpose):
    product = line(api, db_conn, world)["id"]
    products.set_e911_address(db_conn, uuid.UUID(product), ADDRESS)
    profile, pool = CASES[(kind, purpose)]
    request = network.line_request(
        db_conn, _command(db_conn, product, kind, purpose, profile), pool
    )

    item = request["serviceOrderItem"]
    assert contract.errors("TMF641", "ServiceOrderItem", item) == []
    assert undeclared("ServiceOrderItem", item) == []
    assert item["action"] == network.ACTION[kind]
    names = {c["name"] for c in item["service"]["serviceCharacteristic"]}
    if profile is WIFI:  # the cases carry what a line can: the E911 address, the pool
        assert "e911Address" in names
    if pool is not None:
        assert {"dataPoolId", "dataPoolMb"} <= names

    # the whole service order the tmf641 adapter sends from it (#661)
    order = tmf641.checked(tmf641.service_order(str(uuid.uuid4()), kind, request, ISTANBUL))
    assert contract.errors("TMF641", "ServiceOrder_Create", order) == []
    assert undeclared("ServiceOrder_Create", order) == []
    sent = {c["name"] for c in order["serviceOrderItem"][0]["service"]["serviceCharacteristic"]}
    assert "msisdn" in sent
    assert order["requestedStartDate"].endswith("Z")


def test_the_oracle_refuses_what_tmf641_does_not_allow():
    """The checks above can fail: the pre-#592 shape (no item id, a null state) and an
    undeclared attribute are each refused."""
    old = {"action": "modify", "service": {"state": None, "serviceCharacteristic": []}}
    problems = contract.errors("TMF641", "ServiceOrderItem", old)
    assert any("'id' is a required property" in p for p in problems)
    assert any(p.startswith("service/state") for p in problems)
    bad = {"id": "1", "action": "modify", "service": {"profile": {}}, "command": "x"}
    assert undeclared("ServiceOrderItem", bad) == [
        "<item>/command: not declared",
        "<item>/service/profile: not declared",
    ]
    assert contract.errors("TMF641", "ServiceOrderItem", bad | {"action": "change"})
