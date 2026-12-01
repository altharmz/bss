"""TMF679 qualification items beyond the order item (#555, docs/decisions/qualification.md):
a check item's nested items, category, promotion, note, terminationError and alternates; a
query's category, promotion and relationships in its criteria and its listed items."""

from uuid import uuid4

from tests import apidata
from tests.apidata import CATALOG
from tests.builders.orders.qualification import (
    CHECK,
    check,
    check_item,
    counts,
    offered,
    query,
    reasons,
    sellable,
)

PROMOTION = {"id": "spring-2027", "name": "Spring", "@type": "PromotionRef"}


def category(api, name, *offerings, parent=None):
    body = {
        "@type": "Category",
        "name": name,
        "lifecycleStatus": "Active",
        "productOffering": [{"id": o["id"], "@type": "ProductOfferingRef"} for o in offerings],
        **({} if parent is None else {"parent": {"id": parent["id"], "@type": "CategoryRef"}}),
    }
    response = api.post(f"{CATALOG}/category", body)
    assert response.status_code == 201, response.text
    return response.json()


def cat_ref(cat):
    return {"id": cat["id"], "@type": "CategoryRef"}


def changed(api, offering, **patch):
    response = api.patch(f"{CATALOG}/productOffering/{offering['id']}", patch)
    assert response.status_code == 200, response.text
    return response.json()


def bundle_of(api, member, name="Family"):
    return changed(
        api,
        sellable(api, name=name),
        isBundle=True,
        bundledProductOffering=[{"id": member["id"], "@type": "BundledProductOffering"}],
    )


def items(answer):
    return answer["checkProductOfferingQualificationItem"]


def test_an_items_category_promotion_note_and_nested_items_are_answered(api, db_conn):
    member = sellable(api, name="Line")
    bundle = bundle_of(api, member)
    plans = category(api, "Plans", bundle)
    acc = apidata.account(api)
    before = counts(db_conn)
    item = check_item(apidata.add_item(bundle), acc) | {
        "category": cat_ref(plans),
        "promotion": PROMOTION,
        "note": [{"author": "Agent", "date": "2026-10-01T12:00:00+02:00", "text": "Asked"}],
        "CheckProductOfferingQualificationItem": [
            {"productOffering": {"id": member["id"]}, "note": [{"text": "Second line"}]}
        ],
    }

    answer = check(api, item)

    (top,) = items(answer)
    assert answer["qualificationResult"] == "qualified"
    assert {k: top["category"][k] for k in ("id", "href", "name", "@type")} == {
        "id": plans["id"],
        "href": plans["href"],
        "name": "Plans",
        "@type": "CategoryRef",
    }
    assert top["promotion"] == PROMOTION
    assert top["note"] == [
        {"author": "Agent", "date": "2026-10-01T10:00:00Z", "text": "Asked", "@type": "Note"}
    ]
    (nested,) = top["CheckProductOfferingQualificationItem"]
    assert nested["id"] == "1.1" and nested["productOffering"]["id"] == member["id"]
    assert nested["qualificationItemResult"] == "qualified" and nested["state"] == "done"
    assert nested["note"] == [{"text": "Second line", "@type": "Note"}]
    assert api.get(answer["href"]).json() == answer
    assert counts(db_conn) == before  # a dry run: no order, product, claim or hold stays


def test_a_nested_item_is_the_orders_nested_item(api):
    """A member the bundle does not include is refused on the nested item, as in the order."""
    member = sellable(api, name="Line")
    stranger = sellable(api, name="Other")
    bundle = bundle_of(api, member)
    acc = apidata.account(api)
    nested = [{"id": "x", "productOffering": {"id": stranger["id"]}}]
    item = check_item(apidata.add_item(bundle), acc)

    (top,) = items(check(api, item | {"CheckProductOfferingQualificationItem": nested}))

    (child,) = top["CheckProductOfferingQualificationItem"]
    assert reasons(child) == ["bundleOfferingNotIncluded"]
    assert child["qualificationItemResult"] == "unqualified"


def test_an_offering_outside_the_items_category_is_unqualified(api):
    inside, outside = sellable(api, name="Inside"), sellable(api, name="Outside")
    root = category(api, "Root")
    category(api, "Child", inside, parent=root)
    acc = apidata.account(api)

    def item(offering, cat):
        return check_item(apidata.add_item(offering), acc) | {"category": cat_ref(cat)}

    assert items(check(api, item(inside, root)))[0]["qualificationItemResult"] == "qualified"
    (refused,) = items(check(api, item(outside, root)))
    assert reasons(refused) == ["offeringNotInCategory"]
    assert refused["eligibilityResultReason"][0]["label"] == (
        "productOffering Outside is not in category Root"
    )
    unknown = api.post(
        CHECK,
        {
            "checkProductOfferingQualificationItem": [
                item(inside, root) | {"category": {"id": str(uuid4())}}
            ]
        },
    )
    assert unknown.status_code == 422 and "does not exist" in unknown.text


def test_alternates_are_the_categorys_offerings_the_order_would_accept(api, db_conn):
    wanted = changed(api, sellable(api, name="A wanted"), isSellable=False)
    good = [sellable(api, name=f"B good {n}") for n in range(4)]
    euro = sellable(api, name="C euro", unit="EUR")  # no USD price: the order refuses it
    bundle = bundle_of(api, good[0], name="D bundle")  # a bundle never replaces an item
    category(api, "Plans", wanted, euro, bundle, *good)
    category(api, "Elsewhere", sellable(api, name="E elsewhere"))
    acc = apidata.account(api)
    item = check_item(apidata.add_item(wanted), acc)
    before = counts(db_conn)

    (top,) = items(check(api, item, provideAlternative=True))

    assert reasons(top) == ["offeringNotSellable"]
    proposals = top["alternateProductOfferingProposal"]
    assert [p["alternateProductOffering"]["name"] for p in proposals] == [
        "B good 0",
        "B good 1",
        "B good 2",
    ]  # at most three, by name
    assert [p["id"] for p in proposals] == ["1", "2", "3"]
    assert {p["@type"] for p in proposals} == {"AlternateProductOfferingProposal"}
    assert counts(db_conn) == before
    assert "alternateProductOfferingProposal" not in items(check(api, item))[0]
    qualified = check_item(apidata.add_item(good[1]), acc)
    assert (
        "alternateProductOfferingProposal"
        not in items(check(api, qualified, provideAlternative=True))[0]
    )


def test_an_alternate_comes_from_the_items_category_when_it_names_one(api):
    wanted = changed(api, sellable(api, name="Wanted"), isSellable=False)
    category(api, "Own", wanted, sellable(api, name="Sibling"))
    named = category(api, "Named", sellable(api, name="Named one"))
    acc = apidata.account(api)
    item = check_item(apidata.add_item(wanted), acc) | {"category": cat_ref(named)}

    (top,) = items(check(api, item, provideAlternative=True))

    assert sorted(reasons(top)) == ["offeringNotInCategory", "offeringNotSellable"]
    assert [
        p["alternateProductOffering"]["name"] for p in top["alternateProductOfferingProposal"]
    ] == ["Named one"]


def test_termination_errors_are_the_missing_inputs(api):
    terms = [
        {"@type": "ProductOfferingTerm", "name": n, "duration": {"amount": a, "units": "months"}}
        for n, a in (("12 months", 12), ("24 months", 24))
    ]
    offering = changed(api, sellable(api), productOfferingTerm=terms)
    acc = apidata.account(api)
    item = check_item(apidata.add_item(offering), acc)

    (top,) = items(check(api, item))

    assert reasons(top) == ["termRequired"]
    assert top["state"] == "terminatedWithError"
    (error,) = top["terminationError"]
    assert error["id"] == "1" and error["@type"] == "TerminationError"
    assert error["value"] == top["eligibilityResultReason"][0]["label"]
    # the server's: accepted when sent as it answers, refused otherwise
    sent = [{"id": "1", "value": error["value"]}]
    assert items(check(api, item | {"terminationError": sent}))[0]["terminationError"] == [error]
    wrong = api.post(
        CHECK,
        {"checkProductOfferingQualificationItem": [item | {"terminationError": [{"value": "x"}]}]},
    )
    assert wrong.status_code == 422 and "terminationError is set by the server" in wrong.text
    plain = check_item(apidata.add_item(sellable(api, name="Plain")), acc)
    done = items(check(api, plain | {"terminationError": []}))[0]
    assert done["state"] == "done" and "terminationError" not in done


def test_a_query_filters_by_category_and_carries_its_criteria(api, db_conn):
    member = sellable(api, name="B line")
    bundle = bundle_of(api, member, name="A family")
    root = category(api, "Root", bundle)
    category(api, "Child", member, parent=root)
    other = sellable(api, name="C other")
    category(api, "Other", other)
    acc = apidata.account(api)
    before = counts(db_conn)
    relationship = [{"id": "1", "relationshipType": "with"}]

    answer = query(
        api, acc, category=cat_ref(root), promotion=PROMOTION,
        qualificationItemRelationship=relationship,
    )  # fmt: skip

    assert offered(answer) == ["A family", "B line"]
    family, line = answer["qualifiedProductOfferingItem"]
    for item in (family, line):
        assert item["category"]["id"] == root["id"] and item["category"]["name"] == "Root"
        assert item["promotion"] == PROMOTION
        assert item["product"]["billingAccount"]["id"] == acc["id"]
        assert item["product"]["@type"] == "Product"
    assert family["qualificationItemRelationship"] == [
        {
            "id": "2",
            "relationshipType": "bundles",
            "@type": "ProductOfferingQualificationItemRelationship",
        }
    ]
    assert line["qualificationItemRelationship"] == [
        {
            "id": "1",
            "relationshipType": "bundledBy",
            "@type": "ProductOfferingQualificationItemRelationship",
        }
    ]
    criteria = answer["searchCriteria"]
    assert criteria["category"]["id"] == root["id"] and criteria["promotion"] == PROMOTION
    assert criteria["qualificationItemRelationship"] == [
        relationship[0] | {"@type": "ProductOfferingQualificationItemRelationship"}
    ]
    assert api.get(answer["href"]).json() == answer
    assert counts(db_conn) == before
    # a named offering outside the category is not listed; one inside is, alone (no bundle)
    outside = {"id": other["id"], "@type": "ProductOfferingRef"}
    assert offered(query(api, acc, category=cat_ref(root), productOffering=outside)) == []
    inside = {"id": member["id"], "@type": "ProductOfferingRef"}
    alone = query(api, acc, category=cat_ref(root), productOffering=inside)
    assert offered(alone) == ["B line"]
    assert "qualificationItemRelationship" not in alone["qualifiedProductOfferingItem"][0]
    # without a category or promotion, an item carries neither
    (plain,) = query(api, acc, productOffering=outside)["qualifiedProductOfferingItem"]
    assert "category" not in plain and "promotion" not in plain
    unknown = query(api, acc, status=422, category={"id": str(uuid4())})
    assert "does not exist" in unknown["message"]
