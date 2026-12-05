"""TMF633 serves the built-in mobileLine service specification read-only, and TMF638 refers to
it (docs/decisions/tmf-api.md, "TMF633 service catalog")."""
# ruff: noqa: F811

from typing import Any

import pytest

from app.api import service_inventory
from app.api.service_catalog import LINE_IDENTIFIERS
from app.network.profile import PROFILE
from tests import contract
from tests.builders.prepaid.prepaid_renewal_producer import tick
from tests.builders.resources.network_provisioning import buy, stub, world  # noqa: F401

BASE = "/tmf-api/serviceCatalogManagement/v4"
SPECS = f"{BASE}/serviceSpecification"
MOBILE_LINE = f"{SPECS}/mobileLine"


def declared(api) -> dict[str, dict[str, Any]]:
    response = api.get(MOBILE_LINE)
    assert response.status_code == 200, response.text
    return {entry["name"]: entry for entry in response.json()["specCharacteristic"]}


@pytest.mark.capability(
    "api.tmf633.serviceSpecification.list", "api.tmf633.serviceSpecification.get"
)
def test_mobile_line_is_served_and_conforms(api):
    body = api.get(MOBILE_LINE).json()
    assert not list(contract.validator("TMF633", "ServiceSpecification").iter_errors(body))
    assert (body["id"], body["href"], body["@type"]) == (
        "mobileLine",
        MOBILE_LINE,
        "ServiceSpecification",
    )
    assert (body["name"], body["version"], body["lifecycleStatus"], body["isBundle"]) == (
        "mobileLine",
        "1.0",
        "Active",
        False,
    )
    assert [(r["id"], r["version"]) for r in body["resourceSpecification"]] == [
        ("msisdn", "1.0"),
        ("imsi", "1.0"),
    ]
    for ref in body["resourceSpecification"]:
        assert api.get(ref["href"]).json()["id"] == ref["id"]

    assert api.get(SPECS).json() == [body]
    for query in ("id=mobileLine", "name=mobileLine", "lifecycleStatus=Active"):
        assert api.get(f"{SPECS}?{query}").json() == [body], query
    for query in ("id=other", "name=other", "lifecycleStatus=Retired", "offset=1"):
        assert api.get(f"{SPECS}?{query}").json() == [], query
    assert api.get(f"{SPECS}?unknown=1").status_code == 400
    assert api.get(f"{MOBILE_LINE}?fields=version").json() == {
        "id": "mobileLine",
        "href": MOBILE_LINE,
        "@type": "ServiceSpecification",
        "version": "1.0",
    }
    missing = api.get(f"{SPECS}/fixedLine")
    assert missing.status_code == 404 and "fixedLine" in missing.json()["message"]


def test_the_specification_cannot_be_written(api):
    assert api.post(SPECS, {"name": "fixedLine"}).status_code == 405
    assert api.patch(MOBILE_LINE, {"version": "2.0"}).status_code == 405
    assert api.delete(MOBILE_LINE).status_code == 405
    assert api.get(MOBILE_LINE).json()["version"] == "1.0"


def test_the_unserved_catalog_resources_are_absent(api):
    for resource in ("serviceCatalog", "serviceCategory", "serviceCandidate", "importJob", "hub"):
        assert api.client.get(f"{BASE}/{resource}").status_code == 404, resource


class Recording(dict):
    """A retained network request that records which keys TMF638 reads from it."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.read: set[str] = set()

    def get(self, key: str, default: Any = None) -> Any:
        self.read.add(key)
        return super().get(key, default)


def test_every_characteristic_a_service_returns_is_declared(api):
    # every profile name and identifier, with the value types the network commands carry
    request = Recording(
        profile=dict.fromkeys(PROFILE, 1),
        msisdn="79991234500",
        imsi="250010000000001",
        iccid="8970100000000000001",
        e911Address={"streetName": "Main"},
        dataPoolId="pool-1",
        dataPoolMb=5000,
    )
    returned = service_inventory._characteristics(request)
    # a new identifier TMF638 reads must be declared too (newImsi/newIccid replace imsi/iccid)
    assert request.read - {"profile", "newImsi", "newIccid"} <= set(LINE_IDENTIFIERS)
    spec = declared(api)
    assert {c["name"] for c in returned} == set(PROFILE) | set(LINE_IDENTIFIERS)
    for characteristic in returned:
        entry = spec.get(characteristic["name"])
        assert entry is not None, f"{characteristic['name']} is not in specCharacteristic"
        assert entry["valueType"] == characteristic["valueType"], characteristic["name"]
    flags = [name for name, kind in PROFILE.items() if kind == "flag"]
    for name in flags:
        values = [v["value"] for v in spec[name]["characteristicValueSpecification"]]
        assert values == [0, 1], name


def test_a_service_refers_to_the_served_specification(api, db_conn, world, stub):
    order = buy(api, world, "79991234500")
    uid = order["productOrderItem"][0]["product"]["id"]
    tick(db_conn, api.clock.now())
    service = api.get(f"/tmf-api/serviceInventory/v5/service/{uid}").json()
    ref = service["serviceSpecification"]
    assert (ref["id"], ref["href"], ref["version"]) == ("mobileLine", MOBILE_LINE, "1.0")
    body = api.get(ref["href"]).json()
    assert (body["id"], body["name"], body["version"]) == (ref["id"], ref["name"], ref["version"])
    spec = declared(api)
    assert service["serviceCharacteristic"]
    for characteristic in service["serviceCharacteristic"]:
        assert spec[characteristic["name"]]["valueType"] == characteristic["valueType"]
