"""TMF639 inventory: schema-checked bodies, retained history and transactional events."""

from datetime import timedelta
from uuid import uuid4

import pytest

from app.config import settings
from tests.apiclient import total
from tests.builders.resources.api_resource_inventory import URL, number
from tests.builders.resources.number_persistence import assignment
from tests.builders.tmf.events import stored, subscribe
from tests.factories import world
from tests.timeline import TODAY, midnight


def test_number_crud_and_immutable_identity(api):
    uid = str(uuid4())
    created = number(
        api,
        id=uid,
        description="Stock",
        **{
            "@baseType": "Resource",
            "@schemaLocation": "https://example.test/number.json",
            "resourceSpecification": {"id": "msisdn", "@type": "ResourceSpecificationRef"},
        },
    )
    assert created["id"] == uid and created["usageState"] == "idle"
    assert created["allocationStatus"] == "available"
    assert created["resourceSpecification"] == {
        "id": "msisdn",
        "href": "/tmf-api/resourceCatalog/v5/resourceSpecification/msisdn",
        "name": "MSISDN",
        "version": "1.0",
        "@type": "ResourceSpecificationRef",
        "@referredType": "ResourceSpecification",
    }
    assert created["@baseType"] == "Resource"
    assert api.get(created["href"]).json() == created
    edited = api.patch(
        created["href"],
        {
            "name": "Reserved stock",
            "description": None,
            "administrativeState": "locked",
            "value": created["value"],
        },
    )
    assert edited.status_code == 200, edited.text
    assert "description" not in edited.json()
    assert edited.json()["administrativeState"] == "locked"
    for body, status in [
        ({"value": "12025550124"}, 409),
        ({"resourceSpecification": {"id": "other", "@type": "ResourceSpecificationRef"}}, 422),
        (
            {
                "resourceSpecification": {
                    "id": "msisdn",
                    "@type": "ResourceSpecificationRef",
                    "zzProbe": True,
                }
            },
            400,
        ),
        ({"resourceSpecification": {"id": "msisdn", "href": "/fake"}}, 422),
        ({"usageState": "busy"}, 422),
        ({"allocationStatus": "allocated"}, 422),
        ({"creationDate": "2020-01-01T00:00:00Z"}, 422),
        ({"administrativeState": "shuttingDown"}, 422),
        ({"name": None}, 422),
        ({"value": None}, 422),
        ({"administrativeState": None}, 422),
        ({"@type": "PhysicalResource"}, 400),
        ({"id": str(uuid4())}, 422),
        ({"zzProbe": True}, 400),
    ]:
        result = api.patch(created["href"], body)
        assert result.status_code == status, result.text
    assert (
        api.patch(
            created["href"],
            {
                key: created[key]
                for key in (
                    "creationDate",
                    "usageState",
                    "allocationStatus",
                    "resourceSpecification",
                )
            },
        ).status_code
        == 200
    )
    assert api.delete(created["href"]).status_code == 204
    assert api.get(created["href"]).status_code == 404
    assert api.patch(created["href"], {}).status_code == 404
    assert api.delete(created["href"]).status_code == 404


def test_post_base_type_resource_creates_a_logical_resource(api):
    """#602: `Resource` is mapped by the Resource_FVO discriminator, the first type a
    generic client sends."""
    response = api.post(URL, {"@type": "Resource", "name": "Base", "value": "12025550161"})
    assert response.status_code == 201, response.text
    assert response.json()["@type"] == "LogicalResource"
    assert api.get(response.json()["href"]).json() == response.json()


@pytest.mark.parametrize(
    "resource_type", ["PhysicalResource", "SoftwareResource", "ResourceFunction"]
)
def test_post_other_subtypes_are_refused_with_a_create_message(api, resource_type):
    response = api.post(URL, {"@type": resource_type, "name": "Elsewhere"})
    assert response.status_code == 422, response.text
    assert response.json()["message"] == (
        "@type: only LogicalResource can be created here "
        "(a PhysicalResource SIM comes from stock import)"
    )
    assert api.get(URL + "?name=Elsewhere").json() == []


@pytest.mark.parametrize("resource_type", ["Foreign", None])
def test_post_foreign_or_null_type_stays_a_400(api, resource_type):
    response = api.post(URL, {"@type": resource_type, "name": "Foreign"})
    assert response.status_code == 400, response.text


@pytest.mark.parametrize("kind", ["msisdn", "imsi"])
def test_builtin_specification_resolves_and_accepts_matching_reference(api, kind):
    href = f"/tmf-api/resourceCatalog/v5/resourceSpecification/{kind}"
    target = api.get(href)
    assert target.status_code == 200
    data = target.json()
    assert (data["@type"], data["id"], data["href"], data["name"], data["version"]) == (
        "ResourceSpecification",
        kind,
        href,
        kind.upper(),
        "1.0",
    )
    ref = {key: data[key] for key in ("id", "href", "name", "version")} | {
        "@type": "ResourceSpecificationRef",
        "@referredType": data["@type"],
    }
    posted = api.post(URL, {"resourceSpecification": ref})
    assert posted.status_code == 201, posted.text
    assert posted.json()["resourceSpecification"] == ref
    assert api.patch(posted.json()["href"], {"resourceSpecification": ref}).status_code == 200
    assert api.post(URL, {"resourceSpecification": ref | {"version": "2.0"}}).status_code == 422
    assert api.get("/tmf-api/resourceCatalog/v5/resourceSpecification/other").status_code == 404


def test_resource_identifiers_are_canonical_on_create_and_patch(api):
    uid = str(uuid4())
    href = f"{URL}/{uid}"
    created = api.post(URL, {"id": uid, "href": href})
    assert created.status_code == 201, created.text
    assert created.headers["Location"] == href
    body = created.json()
    assert (body["id"], body["href"]) == (uid, href)
    assert api.patch(href, {"id": uid, "href": href}).json() == body
    other_uid = str(uuid4())
    other_href = f"{URL}/{other_uid}"
    for method, url, identifiers in [
        ("POST", URL, {"id": other_uid, "href": href}),
        ("POST", URL, {"href": other_href}),
        ("PATCH", href, {"id": other_uid}),
        ("PATCH", href, {"href": other_href}),
        ("PATCH", href, {"href": None}),
    ]:
        assert api.request(method, url, json=identifiers).status_code == 422
    for content_type in ("application/json-patch+json", "application/json-patch-query+json"):
        changed = api.patch(
            href,
            [
                {"op": "replace", "path": "/id", "value": uid},
                {"op": "replace", "path": "/href", "value": href},
                {"op": "add", "path": "/name", "value": "Imported"},
            ],
            content_type=content_type,
        )
        assert changed.status_code == 200, changed.text
        assert (changed.json()["id"], changed.json()["href"]) == (uid, href)
        refused = api.patch(
            href,
            [{"op": "replace", "path": "/href", "value": other_href}],
            content_type=content_type,
        )
        assert refused.status_code == 422, refused.text
    assert api.get(href).json() == body | {"name": "Imported"}
    assert api.get(other_href).status_code == 404


def test_omitted_name_and_value_round_trip_and_value_can_be_set_once(api):
    unnamed = api.post(URL, {"value": "12025550123"})
    assert unnamed.status_code == 201, unnamed.text
    assert "name" not in unnamed.json()
    assert unnamed.json()["allocationStatus"] == "available"
    first = api.post(URL, {"name": "Pending"}).json()
    second = api.post(URL, {}).json()
    assert first["id"] != second["id"]
    assert "value" not in first and "name" not in second and "value" not in second
    assert first["allocationStatus"] == second["allocationStatus"] == "unavailable"
    unavailable = api.get(URL + "?allocationStatus=unavailable").json()
    assert {row["id"]: row for row in unavailable} == {first["id"]: first, second["id"]: second}
    assert api.get(URL + "?allocationStatus=available").json() == [unnamed.json()]
    assert api.patch(first["href"], {"value": "+12025550124"}).status_code == 422
    assert api.patch(first["href"], {"value": unnamed.json()["value"]}).status_code == 409
    assert api.get(first["href"]).json() == first
    completed = api.patch(first["href"], {"value": "12025550124"})
    assert completed.status_code == 200, completed.text
    assert completed.json() == first | {"value": "12025550124", "allocationStatus": "available"}
    assert api.patch(first["href"], {"value": "12025550125"}).status_code == 409
    assert api.post(URL, {"value": "12025550124"}).status_code == 409


@pytest.mark.parametrize(
    "value",
    [
        "+12025550123",
        "120 25550123",
        "012345678",
        "1234567",
        "1" * 16,
        "１２３４５６７８",
        "12025550123\n",
        12025550123,
    ],
)
def test_invalid_number_values_are_not_normalized(api, value):
    assert api.post(URL, {"name": "Bad", "value": value}).status_code == 422
    assert api.get(URL).json() == []


def test_duplicate_and_failed_creation_leave_no_event(api, db_conn):
    subscribe(api, "TMF639")
    created = number(api)
    assert api.post(URL, {"name": "Duplicate", "value": created["value"]}).status_code == 409
    assert (
        api.post(
            URL, {"id": created["id"], "name": "Duplicate", "value": "12025550124"}
        ).status_code
        == 409
    )
    assert (
        api.post(
            URL, {"name": "Bad state", "value": "12025550124", "usageState": "busy"}
        ).status_code
        == 422
    )
    assert len(api.get(URL).json()) == 1
    assert [kind for kind, _ in stored(db_conn, "TMF639")] == ["ResourceCreateEvent"]


def test_descriptive_documents_validate_at_depth_and_round_trip(api):
    documents = {
        "note": [{"@type": "Note", "text": "Ported", "date": "2026-01-01T03:00:00+03:00"}],
        "resourceCharacteristic": [
            {"@type": "StringCharacteristic", "name": "Region", "value": "US"}
        ],
        "externalIdentifier": [
            {
                "@type": "ExternalIdentifier",
                "owner": "import",
                "externalIdentifierType": "legacy",
                "id": "n1",
            }
        ],
        "validFor": {"startDateTime": "2026-01-01T00:00:00Z"},
    }
    created = number(api, **documents)
    assert created["note"][0]["date"] == "2026-01-01T00:00:00Z"
    assert created["resourceCharacteristic"] == documents["resourceCharacteristic"]
    for body, expected in [
        ({"note": [{"@type": "Note", "zzProbe": 1}]}, 400),
        ({"note": [{"@type": "Note", "date": "2026-01-01"}]}, 422),
        (
            {
                "resourceCharacteristic": [
                    {"@type": "StringCharacteristic", "name": "Region", "value": 5}
                ]
            },
            422,
        ),
    ]:
        response = api.patch(created["href"], body)
        assert response.status_code == expected, response.text
    response = api.patch(created["href"], {"note": None, "@baseType": None})
    assert response.status_code == 200 and "note" not in response.json()


@pytest.mark.parametrize(
    "field,initial,replacement,invalid",
    [
        ("alarmStatus", ["critical", "minor"], [], ["critical", "unsupported"]),
        ("availabilityStatus", "online", "offline", "unsupported"),
        ("controlStatus", "subjectToTest", "suspended", "unsupported"),
        ("lifecycleState", "installed", "pendingRemoval", "unsupported"),
        ("operationalState", "enabled", "disabled", "unsupported"),
        ("proceduralStatus", "reporting", "initializing", "unsupported"),
        ("unknownStatus", False, True, "false"),
    ],
)
def test_reported_resource_states(api, field, initial, replacement, invalid):
    existing = number(api, "12025550122")
    assert field not in api.get(existing["href"]).json()
    assert field not in number(api, "12025550124", **{field: None})
    assert (
        api.post(URL, {"name": "Invalid", "value": "12025550123", field: invalid}).status_code
        == 422
    )

    created = number(api, **{field: initial})
    assert created[field] == initial
    href = created["href"]
    assert api.get(f"{href}?fields={field}").json()[field] == initial
    listed = api.get(f"{URL}?id={created['id']}&fields={field}").json()
    assert listed[0][field] == initial
    assert api.patch(href, {field: invalid}).status_code == 422
    assert api.patch(href, {"description": "Reported state"}).json()[field] == initial

    changed = api.patch(href, {field: replacement})
    assert changed.status_code == 200, changed.text
    assert changed.json()[field] == replacement
    assert api.get(href).json()[field] == replacement
    cleared = api.patch(
        href, [{"op": "remove", "path": f"/{field}"}], content_type="application/json-patch+json"
    )
    assert cleared.status_code == 200, cleared.text
    assert field not in cleared.json()
    assert field not in api.get(href).json()

    assert api.patch(existing["href"], {field: initial}).json()[field] == initial
    cleared = api.patch(existing["href"], {field: None})
    assert cleared.status_code == 200, cleared.text
    assert field not in api.get(existing["href"]).json()


@pytest.mark.parametrize(
    "content_type,body",
    [
        ("application/json", {"description": "Edited"}),
        ("application/merge-patch+json", {"description": "Edited"}),
        ("application/json-patch+json", [{"op": "add", "path": "/description", "value": "Edited"}]),
        (
            "application/json-patch-query+json",
            [{"op": "add", "path": "/description", "value": "Edited"}],
        ),
    ],
)
def test_all_declared_patch_formats(api, content_type, body):
    created = number(api)
    response = api.patch(created["href"], body, content_type=content_type)
    assert response.status_code == 200, response.text
    assert response.json()["description"] == "Edited"


@pytest.mark.parametrize("wrong", [["msisdn"], [["msisdn"]], {"id": "msisdn"}])
def test_a_specification_id_that_is_no_text_is_refused(api, wrong):
    """Found by the no-5xx fuzz (seed 20261228): a list as the id was a 500."""
    ref = {"id": wrong, "@type": "ResourceSpecificationRef"}
    created = number(api)
    for response in (
        api.post(URL, {"@type": "LogicalResource", "resourceSpecification": ref}),
        api.patch(created["href"], {"resourceSpecification": ref}),
    ):
        assert response.status_code == 422, response.text
        assert response.json()["message"] == "resourceSpecification.id: must be a string"


def test_a_json_patch_op_that_is_no_text_is_refused(api):
    created = number(api)
    response = api.patch(
        created["href"],
        [{"op": ["add"], "path": "/description", "value": "x"}],
        content_type="application/json-patch+json",
    )
    assert response.status_code == 400, response.text
    assert "op must be one of" in response.json()["message"]


def test_fields_filters_and_pagination(api):
    first = number(api)
    second = number(api, "12025550124", administrativeState="locked")
    third = number(api, "12025550125")
    ordered = sorted([first, second, third], key=lambda row: row["id"])
    for field, value, expected in [
        ("value", first["value"], [first]),
        ("id", second["id"], [second]),
        ("administrativeState", "locked", [second]),
        ("usageState", "idle", ordered),
        ("allocationStatus", "available", ordered),
        ("resourceSpecification.id", "msisdn", ordered),
        ("administrativeState", "unknown", []),
    ]:
        result = api.get(URL + f"?{field}={value}")
        assert result.status_code == 200, result.text
        assert result.json() == expected
        assert int(total(result, api)) == len(expected)
    response = api.get(URL + "?offset=1&limit=1&fields=value")
    assert response.json() == [{key: ordered[1][key] for key in ("id", "href", "@type", "value")}]
    assert total(response, api) == "3"
    assert response.headers["X-Result-Count"] == "1"
    assert set(api.get(first["href"] + "?fields=value").json()) == {"id", "href", "@type", "value"}
    for query in (
        "fields=zzProbe",
        "limit=101",
        "zzProbe=1",
        "offset=-1",
        "fields=value&fields=name",
    ):
        assert api.get(URL + "?" + query).status_code == 400
    assert api.delete(first["href"] + "?fields=value").status_code == 400


def test_effective_dates_quarantine_future_claims_and_retained_history(api, db_conn, monkeypatch):
    created = number(api)
    w = world(db_conn)
    start, release = TODAY - timedelta(days=2), TODAY
    uid = assignment(db_conn, created["id"], w.product, start=start, end=release)
    db_conn.commit()
    monkeypatch.setattr(settings, "msisdn_quarantine_days", 2)
    assert api.get(created["href"]).json()["allocationStatus"] == "quarantined"
    api.clock.set(midnight(TODAY + timedelta(days=2)))
    assert api.get(created["href"]).json()["allocationStatus"] == "available"
    api.clock.set(midnight(start))
    current = api.get(created["href"]).json()
    assert current["usageState"] == "busy" and current["allocationStatus"] == "allocated"
    locked = api.patch(created["href"], {"administrativeState": "locked"}).json()
    assert locked["usageState"] == "busy"
    api.clock.set(midnight(start - timedelta(days=1)))
    assert api.get(created["href"]).json()["allocationStatus"] == "reserved"
    for state, date in [
        ("reserved", start - timedelta(days=1)),
        ("allocated", start),
        ("quarantined", release),
        ("available", release + timedelta(days=2)),
    ]:
        api.clock.set(midnight(date))
        response = api.get(URL + f"?allocationStatus={state}&limit=1")
        assert total(response, api) == "1", response.text
        assert response.json()[0] == api.get(created["href"]).json()
    assert api.delete(created["href"]).status_code == 409
    db_conn.execute(
        "UPDATE number_assignment SET cancelled_at = %s,"
        " cancelled_by_item_id = assigned_by_item_id WHERE id = %s",
        (api.clock.now(), uid),
    )
    db_conn.commit()
    api.clock.set(midnight(start))
    assert api.get(created["href"]).json()["allocationStatus"] == "available"
    assert api.delete(created["href"]).status_code == 409  # cancelled audit also retained


def test_outbox_changes_and_noops(api, db_conn):
    subscribe(api, "TMF639")
    created = number(api)
    for body in (
        {"administrativeState": "locked"},
        {"description": "Edited"},
        {"administrativeState": "unlocked", "name": "Ready"},
        {"name": "Ready"},
    ):
        assert api.patch(created["href"], body).status_code == 200
    assert api.delete(created["href"]).status_code == 204
    events = stored(db_conn, "TMF639")
    assert [kind for kind, _ in events] == [
        "ResourceCreateEvent",
        "ResourceStateChangeEvent",
        "ResourceAttributeValueChangeEvent",
        "ResourceStateChangeEvent",
        "ResourceAttributeValueChangeEvent",
        "ResourceDeleteEvent",
    ]
    assert events[-1][1]["event"]["resource"]["name"] == "Ready"
