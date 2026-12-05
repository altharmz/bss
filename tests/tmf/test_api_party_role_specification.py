"""TMF669 partyRoleSpecification as records (docs/decisions/tmf-api.md, "TMF669 party roles and
TMF672 permissions"), and party roles resolving their partyRoleSpecification: an unknown one is
a 422, a referenced one cannot be deleted, and a reference stored as sent before #639 stays."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from tests import apidata
from tests.builders.catalog.api_catalog_delete import gone, refused

BASE = "/tmf-api/partyRoleManagement/v5"
SPECS = f"{BASE}/partyRoleSpecification"
ROLES = f"{BASE}/partyRole"
JSON_PATCH = "application/json-patch+json"


def create(api, **over) -> dict:
    response = api.post(SPECS, {"name": "Supplier", **over})
    assert response.status_code == 201, response.text
    return response.json()


def role(api, party: dict, **over) -> dict:
    response = api.post(
        ROLES, {"name": "Handset supplier", "engagedParty": {"id": party["id"]}, **over}
    )
    assert response.status_code == 201, response.text
    return response.json()


def spec_ref(spec: dict) -> dict:
    return {"id": spec["id"]}


def test_a_specification_round_trips_its_attributes(api):
    sent = {
        "@type": "PartyRoleSpecification",
        "name": "Supplier",
        "description": "Ships goods to us",
        "version": "1.0",
        "lifecycleStatus": "Active",
        "status": "approved",
        "isBundle": False,
        "validFor": {"startDateTime": "2026-12-01T00:00:00Z"},
        "specCharacteristic": [
            {"@type": "CharacteristicSpecification", "name": "tier", "valueType": "string"}
        ],
        "permissionSpecificationSet": [
            {"@type": "PermissionSpecificationSetRef", "id": "catalog-readers"}
        ],
        "@baseType": "EntitySpecification",
    }
    response = api.post(SPECS, sent)
    assert response.status_code == 201, response.text
    spec = response.json()
    assert spec["href"] == f"{SPECS}/{spec['id']}"
    assert response.headers["Location"] == spec["href"]
    assert spec["@type"] == "PartyRoleSpecification"
    assert spec["@baseType"] == "EntitySpecification"
    assert "lastUpdate" in spec
    for name in (
        "name",
        "description",
        "version",
        "lifecycleStatus",
        "status",
        "isBundle",
        "validFor",
        "specCharacteristic",
        "permissionSpecificationSet",
    ):
        assert spec[name] == sent[name], name
    assert api.get(spec["href"]).json() == spec
    assert api.get(spec["href"], params={"fields": "version"}).json() == {
        "id": spec["id"],
        "href": spec["href"],
        "@type": "PartyRoleSpecification",
        "version": "1.0",
    }


def test_name_is_required_and_unknown_attributes_are_a_400(api):
    assert api.post(SPECS, {"description": "x"}).status_code in (400, 422)
    assert api.post(SPECS, {"name": ""}).status_code == 422
    assert api.post(SPECS, {"name": "x", "colour": "red"}).status_code == 400
    deep = {
        "name": "x",
        "specCharacteristic": [
            {
                "@type": "CharacteristicSpecification",
                "name": "a",
                "valueType": "string",
                "colour": "red",
            }
        ],
    }
    assert api.post(SPECS, deep).status_code == 400
    assert api.post(SPECS, {"name": "x", "@type": "PartyRole"}).status_code == 400
    assert api.post(SPECS, {"name": "x", "lastUpdate": "2020-01-01T00:00:00Z"}).status_code == 422
    assert api.get(SPECS).json() == []


def test_list_filters_pages_and_fields(api):
    active = create(api, lifecycleStatus="Active", version="2", status="approved")
    draft = create(api, name="Reseller", lifecycleStatus="Draft")
    third = create(api, name="Producer")

    def ids(**params) -> set[str]:
        response = api.get(SPECS, params=params)
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()}

    assert ids() == {active["id"], draft["id"], third["id"]}
    assert ids(name="Reseller") == {draft["id"]}
    assert ids(lifecycleStatus="Active") == {active["id"]}
    assert ids(status="approved") == {active["id"]}
    assert ids(version="2") == {active["id"]}
    pages = [ids(limit="1", offset=str(n)) for n in range(3)]
    assert set().union(*pages) == ids() and all(len(page) == 1 for page in pages)
    assert api.get(SPECS, params={"colour": "red"}).status_code == 400
    assert api.get(SPECS, params={"fields": "name", "name": "Producer"}).json() == [
        {
            "id": third["id"],
            "href": third["href"],
            "@type": "PartyRoleSpecification",
            "name": "Producer",
        }
    ]


def test_patch_changes_and_removes_attributes(api):
    spec = create(api, description="first", lifecycleStatus="Draft")
    response = api.patch(
        spec["href"],
        {
            "@type": "PartyRoleSpecification",
            "lifecycleStatus": "Active",
            "description": None,
            "validFor": {"endDateTime": "2027-12-01T00:00:00Z"},
        },
    )
    assert response.status_code == 200, response.text
    patched = response.json()
    assert patched["lifecycleStatus"] == "Active" and "description" not in patched
    assert patched["validFor"] == {"endDateTime": "2027-12-01T00:00:00Z"}
    assert api.get(spec["href"]).json() == patched
    json_patch = api.patch(
        spec["href"], [{"op": "replace", "path": "/name", "value": "Vendor"}], JSON_PATCH
    )
    assert json_patch.status_code == 200 and json_patch.json()["name"] == "Vendor"
    for body in ({"name": None}, {"name": ""}, {"id": str(uuid4())}):
        assert api.patch(spec["href"], body).status_code == 422, body
    assert api.patch(spec["href"], {"colour": "red"}).status_code == 400
    assert api.patch(spec["href"], {"@type": "Supplier"}).status_code == 400


def test_a_party_role_resolves_its_specification(api):
    org = apidata.organization(api)
    spec, other = create(api), create(api, name="Producer")
    missing = api.post(
        ROLES,
        {
            "name": "x",
            "engagedParty": {"id": org["id"]},
            "partyRoleSpecification": {"id": str(uuid4())},
        },
    )
    assert missing.status_code == 422 and "does not exist" in missing.json()["message"]
    stored_as_sent = {
        "name": "x",
        "engagedParty": {"id": org["id"]},
        "partyRoleSpecification": {"id": "supplier-spec"},
    }
    assert api.post(ROLES, stored_as_sent).status_code == 422
    wrong_type = {"id": spec["id"], "@referredType": "PartyRole"}
    assert (
        api.post(ROLES, stored_as_sent | {"partyRoleSpecification": wrong_type}).status_code == 422
    )

    supplier = role(api, org, partyRoleSpecification={"id": spec["id"], "name": "stale name"})
    assert supplier["partyRoleSpecification"] == {
        "id": spec["id"],
        "href": spec["href"],
        "name": "Supplier",
        "@type": "PartyRoleSpecificationRef",
        "@referredType": "PartyRoleSpecification",
    }
    plain = role(api, org, name="No specification")
    assert "partyRoleSpecification" not in plain
    listed = api.get(ROLES, params={"partyRoleSpecification.id": spec["id"]}).json()
    assert [item["id"] for item in listed] == [supplier["id"]]

    renamed = api.patch(spec["href"], {"name": "Vendor"}).json()
    assert api.get(supplier["href"]).json()["partyRoleSpecification"]["name"] == renamed["name"]
    moved = api.patch(supplier["href"], {"partyRoleSpecification": spec_ref(other)})
    assert moved.status_code == 200, moved.text
    assert moved.json()["partyRoleSpecification"]["id"] == other["id"]
    unknown = api.patch(supplier["href"], {"partyRoleSpecification": {"id": str(uuid4())}})
    assert unknown.status_code == 422
    cleared = api.patch(supplier["href"], {"partyRoleSpecification": None})
    assert cleared.status_code == 200 and "partyRoleSpecification" not in cleared.json()


def test_a_referenced_specification_cannot_be_deleted(api):
    org = apidata.organization(api)
    spec = create(api)
    supplier = role(api, org, partyRoleSpecification=spec_ref(spec))
    refused(api, spec["href"], "1 partyRole", "change their partyRoleSpecification first")
    assert api.patch(supplier["href"], {"partyRoleSpecification": None}).status_code == 200
    assert api.delete(spec["href"]).status_code == 204
    gone(api, spec["href"])
    assert api.delete(f"{SPECS}/{uuid4()}").status_code == 404
    assert api.get(f"{SPECS}/not-a-uuid").status_code == 404
    assert api.patch(f"{SPECS}/{uuid4()}", {"status": "x"}).status_code == 404


def test_a_reference_stored_as_sent_before_639_stays_until_sent_again(api, db_conn):
    """Party roles written before #639 kept partyRoleSpecification as sent in details."""
    org = apidata.organization(api)
    legacy = role(api, org)
    old_ref = {"@type": "PartyRoleSpecificationRef", "id": "supplier-spec", "name": "Supplier"}
    db_conn.execute(
        "UPDATE party_role SET details = details || %s WHERE id = %s",
        (Jsonb({"partyRoleSpecification": old_ref}), legacy["id"]),
    )
    db_conn.commit()
    assert api.get(legacy["href"]).json()["partyRoleSpecification"] == old_ref
    renamed = api.patch(legacy["href"], {"status": "approved"})
    assert renamed.status_code == 200 and renamed.json()["partyRoleSpecification"] == old_ref

    spec = create(api)
    resolved = api.patch(legacy["href"], {"partyRoleSpecification": spec_ref(spec)}).json()
    assert resolved["partyRoleSpecification"]["href"] == spec["href"]
    cleared = api.patch(legacy["href"], {"partyRoleSpecification": None}).json()
    assert "partyRoleSpecification" not in cleared
    details = db_conn.execute("SELECT details FROM party_role WHERE id = %s", (legacy["id"],))
    assert "partyRoleSpecification" not in details.fetchone()[0]
