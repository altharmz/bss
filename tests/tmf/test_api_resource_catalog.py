"""TMF634 serves the built-in msisdn and imsi resource specifications read-only, and TMF639
refers to them (docs/decisions/tmf-api.md, "TMF634 resource catalog")."""

from typing import Any

import pytest

from app.api import resource_inventory
from tests import contract

BASE = "/tmf-api/resourceCatalog/v5"
SPECS = f"{BASE}/resourceSpecification"
RESOURCES = "/tmf-api/resourceInventory/v5/resource"
SIM_CHARACTERISTICS = {
    "iccid",
    "simType",
    "simState",
    "smdpAddress",
    "matchingId",
    "activationCode",
}


def declared(api, kind: str) -> dict[str, dict[str, Any]]:
    response = api.get(f"{SPECS}/{kind}")
    assert response.status_code == 200, response.text
    return {entry["name"]: entry for entry in response.json()["resourceSpecCharacteristic"]}


@pytest.mark.capability(
    "api.tmf634.resourceSpecification.list", "api.tmf634.resourceSpecification.get"
)
@pytest.mark.parametrize(("kind", "name"), [("msisdn", "MSISDN"), ("imsi", "IMSI")])
def test_specification_is_served_and_conforms(api, kind, name):
    href = f"{SPECS}/{kind}"
    body = api.get(href).json()
    assert not list(contract.validator("TMF634", "ResourceSpecification").iter_errors(body))
    assert (body["id"], body["href"], body["@type"], body["name"]) == (
        kind,
        href,
        "ResourceSpecification",
        name,
    )
    assert (body["version"], body["lifecycleStatus"], body["isBundle"]) == ("1.0", "Active", False)
    assert body["description"]
    names = {entry["name"] for entry in body["resourceSpecCharacteristic"]}
    assert names == (SIM_CHARACTERISTICS if kind == "imsi" else set())
    for entry in body["resourceSpecCharacteristic"]:
        assert entry["valueType"] == "string", entry

    for query in (f"id={kind}", f"name={name}"):
        assert api.get(f"{SPECS}?{query}").json() == [body], query
    assert api.get(f"{href}?fields=version").json() == {
        "id": kind,
        "href": href,
        "@type": "ResourceSpecification",
        "version": "1.0",
    }


def test_list_filters_and_unknown_id(api):
    listed = api.get(SPECS).json()
    assert [b["id"] for b in listed] == ["msisdn", "imsi"]
    assert api.get(f"{SPECS}?lifecycleStatus=Active").json() == listed
    assert [b["id"] for b in api.get(f"{SPECS}?offset=1&limit=1").json()] == ["imsi"]
    for query in ("id=other", "name=msisdn", "lifecycleStatus=Retired", "offset=2"):
        assert api.get(f"{SPECS}?{query}").json() == [], query
    assert api.get(f"{SPECS}?unknown=1").status_code == 400
    missing = api.get(f"{SPECS}/iccid")
    assert missing.status_code == 404 and "iccid" in missing.json()["message"]


def test_the_specifications_cannot_be_written(api):
    assert api.post(SPECS, {"name": "ICCID"}).status_code == 405
    assert api.patch(f"{SPECS}/imsi", {"version": "2.0"}).status_code == 405
    assert api.delete(f"{SPECS}/imsi").status_code == 405
    assert api.get(f"{SPECS}/imsi").json()["version"] == "1.0"


def test_the_unserved_catalog_resources_are_absent(api):
    for resource in (
        "resourceCatalog",
        "resourceCategory",
        "resourceCandidate",
        "importJob",
        "hub",
    ):
        assert api.client.get(f"{BASE}/{resource}").status_code == 404, resource


def test_the_internal_specification_endpoint_is_gone(api):
    assert api.client.get("/internal/v1/resourceSpecification/msisdn").status_code == 404


def sim_row(**values: Any) -> dict[str, Any]:
    row = {
        "attrs": {},
        "iccid": None,
        "sim_type": None,
        "sim_state": None,
        "esim_smdp_address": None,
        "esim_matching_id": None,
    }
    return row | values


def test_every_characteristic_the_server_sets_is_declared(api):
    """Every server-set characteristic of every SIM shape is declared on the imsi
    specification with its valueType; a plain number carries none."""
    rows = {
        "imsi": [
            sim_row(iccid="8970100000000000001"),
            sim_row(iccid="8970100000000000002", sim_type="physical", sim_state="in_stock"),
            *(
                sim_row(
                    iccid="8970100000000000003",
                    sim_type="esim",
                    sim_state=state,
                    esim_smdp_address="smdp.example.test",
                    esim_matching_id="MATCH-1",
                )
                for state in ("in_stock", "reserved", "active", "retired")
            ),
        ],
        "msisdn": [sim_row()],
    }
    for kind, kind_rows in rows.items():
        spec = declared(api, kind)
        returned = [
            c
            for row in kind_rows
            for c in resource_inventory.characteristics(row).get("resourceCharacteristic", [])
        ]
        for characteristic in returned:
            entry = spec.get(characteristic["name"])
            assert entry is not None, f"{characteristic['name']} is not declared on {kind}"
            assert entry["valueType"] == characteristic["valueType"], characteristic["name"]
        assert {c["name"] for c in returned} == set(spec), kind
    # a characteristic derived from the stock columns is declared too
    assert set(resource_inventory.SIM_DERIVED) <= set(declared(api, "imsi"))


@pytest.mark.parametrize("kind", ["msisdn", "imsi"])
def test_a_resource_refers_to_the_served_specification(api, kind):
    created = api.post(
        RESOURCES, {"resourceSpecification": {"id": kind, "@type": "ResourceSpecificationRef"}}
    )
    assert created.status_code == 201, created.text
    ref = created.json()["resourceSpecification"]
    assert ref == {
        "id": kind,
        "href": f"{SPECS}/{kind}",
        "name": kind.upper(),
        "version": "1.0",
        "@type": "ResourceSpecificationRef",
        "@referredType": "ResourceSpecification",
    }
    body = api.get(ref["href"]).json()
    assert (body["id"], body["name"], body["version"]) == (ref["id"], ref["name"], ref["version"])


@pytest.mark.parametrize("kind", ["msisdn", "imsi"])
def test_an_echoed_legacy_reference_is_accepted(api, kind):
    legacy = {
        "id": kind,
        "href": f"/internal/v1/resourceSpecification/{kind}",
        "name": kind.upper(),
        "version": "1.0",
        "@type": "ResourceSpecificationRef",
        "@referredType": "ResourceSpecification",
    }
    posted = api.post(RESOURCES, {"resourceSpecification": legacy})
    assert posted.status_code == 201, posted.text
    current = posted.json()["resourceSpecification"]
    assert current == legacy | {"href": f"{SPECS}/{kind}"}
    patched = api.patch(posted.json()["href"], {"resourceSpecification": legacy})
    assert patched.status_code == 200, patched.text
    assert patched.json()["resourceSpecification"] == current
    assert api.patch(posted.json()["href"], {"resourceSpecification": current}).status_code == 200
    # another kind's old href or another version is still a different specification
    other = "imsi" if kind == "msisdn" else "msisdn"
    wrong = legacy | {"href": f"/internal/v1/resourceSpecification/{other}"}
    assert api.post(RESOURCES, {"resourceSpecification": wrong}).status_code == 422
    assert (
        api.post(RESOURCES, {"resourceSpecification": legacy | {"version": "2.0"}}).status_code
        == 422
    )
