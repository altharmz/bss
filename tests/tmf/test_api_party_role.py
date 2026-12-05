"""TMF669 partyRole as records (docs/decisions/tmf-api.md, "TMF669 party roles and TMF672
permissions"): an engagedParty resolved to a TMF632 party, the other attributes stored as
sent and checked against the spec, the five PartyRole types (a Customer is TMF629's), and a
party that a role engages cannot be deleted."""

from uuid import uuid4

from tests import apidata
from tests.builders.catalog.api_catalog_delete import gone, refused

BASE = "/tmf-api/partyRoleManagement/v5"
ROLES = f"{BASE}/partyRole"
JSON_PATCH = "application/json-patch+json"


def engaged(party: dict) -> dict:
    return {"id": party["id"], "@referredType": party["@type"]}


def create(api, party: dict, **over) -> dict:
    response = api.post(ROLES, {"name": "Handset supplier", "engagedParty": engaged(party), **over})
    assert response.status_code == 201, response.text
    return response.json()


def test_a_party_role_round_trips_its_attributes(api):
    org = apidata.organization(api)
    spec = api.post(f"{BASE}/partyRoleSpecification", {"name": "Supplier"}).json()
    sent = {
        "@type": "Supplier",
        "name": "Handset supplier",
        "description": "Ships the demo handsets",
        "role": "handset vendor",
        "status": "approved",
        "statusReason": "contract signed",
        "engagedParty": {"id": org["id"], "@type": "PartyRef"},
        "partyRoleSpecification": {"@type": "PartyRoleSpecificationRef", "id": spec["id"]},
        "characteristic": [{"@type": "StringCharacteristic", "name": "tier", "value": "gold"}],
        "contactMedium": [
            {"@type": "EmailContactMedium", "contactType": "orders", "emailAddress": "o@x.test"}
        ],
        "validFor": {"startDateTime": "2026-12-01T00:00:00Z"},
        "@baseType": "PartyRole",
    }
    response = api.post(ROLES, sent)
    assert response.status_code == 201, response.text
    role = response.json()
    assert role["href"] == f"{ROLES}/{role['id']}"
    assert role["@type"] == "Supplier" and role["@baseType"] == "PartyRole"
    assert role["engagedParty"]["id"] == org["id"]
    assert role["engagedParty"]["@referredType"] == "Organization"
    assert role["engagedParty"]["name"] == org["name"]
    for name in ("name", "description", "role", "status", "statusReason", "validFor"):
        assert role[name] == sent[name], name
    assert role["characteristic"] == sent["characteristic"]
    assert role["contactMedium"] == sent["contactMedium"]
    assert role["partyRoleSpecification"] == {
        "id": spec["id"],
        "href": spec["href"],
        "name": "Supplier",
        "@type": "PartyRoleSpecificationRef",
        "@referredType": "PartyRoleSpecification",
    }
    assert api.get(role["href"]).json() == role
    assert api.get(role["href"], params={"fields": "role"}).json() == {
        "id": role["id"],
        "href": role["href"],
        "@type": "Supplier",
        "role": "handset vendor",
    }


def test_the_type_defaults_to_party_role_and_takes_the_five_types(api):
    person = apidata.individual(api)
    assert create(api, person)["@type"] == "PartyRole"
    for role_type in ("PartyRole", "Supplier", "Producer", "Consumer", "BusinessPartner"):
        assert create(api, person, **{"@type": role_type})["@type"] == role_type


def test_a_customer_is_tmf629s_and_other_types_are_refused(api):
    person = apidata.individual(api)
    body = {"name": "Retail", "engagedParty": engaged(person)}
    response = api.post(ROLES, body | {"@type": "Customer"})
    assert response.status_code == 422, response.text
    assert "TMF629" in response.json()["message"]
    for other in ("Individual", "Partner", 7):
        response = api.post(ROLES, body | {"@type": other})
        assert response.status_code == 422, response.text
    assert api.get(ROLES).json() == []


def test_the_engaged_party_must_exist_and_have_the_type_it_names(api):
    person = apidata.individual(api)
    missing = api.post(ROLES, {"name": "x", "engagedParty": {"id": str(uuid4())}})
    assert missing.status_code == 422 and "does not exist" in missing.json()["message"]
    wrong = api.post(
        ROLES, {"name": "x", "engagedParty": {"id": person["id"], "@referredType": "Organization"}}
    )
    assert wrong.status_code == 422 and "@referredType" in wrong.json()["message"]
    assert api.post(ROLES, {"name": "x"}).status_code in (400, 422)
    assert api.post(ROLES, {"engagedParty": engaged(person)}).status_code in (400, 422)


def test_unknown_attributes_are_a_400_at_any_depth(api):
    person = apidata.individual(api)
    body = {"name": "x", "engagedParty": engaged(person)}
    assert api.post(ROLES, body | {"colour": "red"}).status_code == 400
    characteristic = {"@type": "StringCharacteristic", "name": "a", "value": "b", "x": "y"}
    deep = body | {"characteristic": [characteristic]}
    assert api.post(ROLES, deep).status_code == 400
    role = create(api, person)
    assert api.patch(role["href"], {"colour": "red"}).status_code == 400


def test_list_filters_pages_and_fields(api):
    person, org = apidata.individual(api), apidata.organization(api)
    supplier = create(api, org, **{"@type": "Supplier", "status": "approved", "role": "vendor"})
    partner = create(api, person, name="Reseller", **{"@type": "BusinessPartner"})
    consumer = create(api, person, name="Wholesale buyer", **{"@type": "Consumer"})

    def ids(**params) -> set[str]:
        response = api.get(ROLES, params=params)
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()}

    assert ids() == {consumer["id"], partner["id"], supplier["id"]}
    assert ids(**{"@type": "Supplier"}) == {supplier["id"]}
    assert ids(name="Reseller") == {partner["id"]}
    assert ids(status="approved") == {supplier["id"]}
    assert ids(role="vendor") == {supplier["id"]}
    assert ids(**{"engagedParty.id": person["id"]}) == {consumer["id"], partner["id"]}
    pages = [ids(limit="1", offset=str(n)) for n in range(3)]
    assert set().union(*pages) == ids() and all(len(page) == 1 for page in pages)
    assert api.get(ROLES, params={"colour": "red"}).status_code == 400
    names = api.get(ROLES, params={"fields": "name", "@type": "Consumer"}).json()
    assert names == [
        {
            "id": consumer["id"],
            "href": consumer["href"],
            "@type": "Consumer",
            "name": "Wholesale buyer",
        }
    ]


def test_patch_changes_and_removes_attributes(api):
    person, org = apidata.individual(api), apidata.organization(api)
    role = create(api, person, status="pending", description="first")
    response = api.patch(
        role["href"],
        {
            "@type": "PartyRole",
            "status": "approved",
            "description": None,
            "engagedParty": engaged(org),
            "validFor": {"endDateTime": "2027-12-01T00:00:00Z"},
        },
    )
    assert response.status_code == 200, response.text
    patched = response.json()
    assert patched["status"] == "approved" and "description" not in patched
    assert patched["engagedParty"]["id"] == org["id"]
    assert patched["validFor"] == {"endDateTime": "2027-12-01T00:00:00Z"}
    assert api.get(role["href"]).json() == patched
    json_patch = api.patch(
        role["href"], [{"op": "replace", "path": "/name", "value": "Renamed"}], JSON_PATCH
    )
    assert json_patch.status_code == 200 and json_patch.json()["name"] == "Renamed"


def test_patch_keeps_the_type_the_name_and_the_engaged_party(api):
    person = apidata.individual(api)
    role = create(api, person, **{"@type": "Supplier"})
    for body in (
        {"@type": "Producer"},
        {"@type": "Customer"},
        {"name": None},
        {"engagedParty": None},
        {"engagedParty": {"id": str(uuid4())}},
    ):
        response = api.patch(role["href"], body)
        assert response.status_code == 422, (body, response.text)
    assert api.patch(role["href"], {"id": str(uuid4())}).status_code == 422
    assert api.get(role["href"]).json() == role


def test_delete_removes_a_role_and_frees_its_party(api):
    org = apidata.organization(api)
    role = create(api, org)
    refused(api, org["href"], "1 partyRole", "delete those first")
    assert api.delete(role["href"]).status_code == 204
    gone(api, role["href"])
    assert api.delete(org["href"]).status_code == 204


def test_a_role_that_does_not_exist_is_a_404(api):
    assert api.get(f"{ROLES}/{uuid4()}").status_code == 404
    assert api.patch(f"{ROLES}/{uuid4()}", {"status": "x"}).status_code == 404
    assert api.get(f"{ROLES}/not-a-uuid").status_code == 404
