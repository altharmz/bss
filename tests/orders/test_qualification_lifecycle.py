"""TMF679 qualification creation and PATCH (#556, docs/decisions/qualification.md): a check
without items or a query without searchCriteria is acknowledged and searches nothing; a PATCH
that sends the question answers it again as a POST would; the answer stays the server's."""

from datetime import timedelta

import pytest

from tests import apidata, timeline
from tests.builders.orders.qualification import (
    CHECK,
    QUERY,
    account_ref,
    check,
    check_item,
    counts,
    offered,
    query,
    reasons,
    sellable,
)
from tests.builders.tmf.events import stored, subscribe

ITEMS = "checkProductOfferingQualificationItem"
TYPES = {"@type": "QueryProductOfferingQualificationItem"}


def _ids(answer):
    return [i["id"] for i in answer[ITEMS]]


def _patch(api, answer, body, status=200):
    response = api.patch(answer["href"], body)
    assert response.status_code == status, response.text
    return response.json()


def _empty(api, resource, **over):
    """A qualification posted without its question."""
    response = api.post(resource, over)
    assert response.status_code == 201, response.text
    return response.json()


def _two_items(api):
    """An item of the account (1) and one of another account (2): one order cannot have
    both, so together they are unqualified; the first alone is qualified."""
    offering = sellable(api)
    acc = apidata.account(api)
    other = apidata.account(api, name="Other")
    return acc, [
        check_item(apidata.add_item(offering, "1"), acc),
        check_item(apidata.add_item(offering, "2"), other),
    ]


def test_a_check_without_items_is_acknowledged_and_a_patch_answers_it(api, db_conn):
    offering = sellable(api)
    acc = apidata.account(api)
    subscribe(api, "TMF679")
    before = counts(db_conn)

    empty = _empty(api, CHECK, description="draft")

    assert empty["state"] == "acknowledged" and empty["instantSyncQualification"] is True
    for name in ("qualificationResult", ITEMS, "effectiveQualificationDate"):
        assert name not in empty, name
    assert empty["expirationDate"] > empty["creationDate"]
    assert api.get(empty["href"]).json() == empty
    assert [q["id"] for q in api.get(f"{CHECK}?state=acknowledged").json()] == [empty["id"]]

    api.clock.set(api.clock.now() + timedelta(hours=1))
    answered = _patch(api, empty, {ITEMS: [check_item(apidata.add_item(offering), acc)]})

    assert answered["state"] == "done" and answered["qualificationResult"] == "qualified"
    assert answered["description"] == "draft"
    assert answered["effectiveQualificationDate"] == timeline.z(api.clock.now())
    assert answered["creationDate"] == empty["creationDate"]
    (item,) = answered[ITEMS]
    assert item["productOffering"]["id"] == offering["id"]
    listed = api.get(f"{CHECK}?billingAccount.id={acc['id']}").json()
    assert [q["id"] for q in listed] == [empty["id"]]
    db_conn.commit()
    assert [t for t, _ in stored(db_conn, "TMF679")] == [
        "CheckProductOfferingQualificationCreateEvent",
        "CheckProductOfferingQualificationStateChangeEvent",
        "CheckProductOfferingQualificationAttributeValueChangeEvent",
    ]
    del before["event"]
    assert {t: n for t, n in counts(db_conn).items() if t != "event"} == before


def test_flags_alone_on_an_acknowledged_check_are_kept_and_answer_nothing(api):
    empty = _empty(api, CHECK, provideResultReason=False)
    flagged = _patch(api, empty, {"provideOnlyAvailable": True})
    assert flagged["state"] == "acknowledged" and ITEMS not in flagged
    assert flagged["provideOnlyAvailable"] is True and flagged["provideResultReason"] is False


def test_a_query_without_criteria_is_acknowledged_and_searches_nothing(api, db_conn):
    sellable(api, name="Fiber 100")
    fiber = sellable(api, name="Fiber 500")
    acc = apidata.account(api)
    before = counts(db_conn)

    empty = _empty(api, QUERY, **{"@type": "QueryProductOfferingQualification"})

    assert empty["state"] == "acknowledged"
    for name in ("searchCriteria", "qualifiedProductOfferingItem", "effectiveQualificationDate"):
        assert name not in empty, name
    assert counts(db_conn) == before

    criteria = {**TYPES, "product": {"@type": "Product", "billingAccount": account_ref(acc)}}
    answered = _patch(api, empty, {"searchCriteria": criteria})
    assert answered["state"] == "done"
    assert offered(answered) == ["Fiber 100", "Fiber 500"]
    assert answered["searchCriteria"]["product"]["billingAccount"]["id"] == acc["id"]

    # a merge patch of the criteria sent before: the product (and its account) stays
    one = _patch(api, empty, {"searchCriteria": {"productOffering": {"id": fiber["id"]}}})
    assert offered(one) == ["Fiber 500"]
    assert one["searchCriteria"]["product"]["billingAccount"]["id"] == acc["id"]
    again = _patch(api, empty, {"searchCriteria": {"productOffering": None}})
    assert offered(again) == ["Fiber 100", "Fiber 500"]
    assert "productOffering" not in again["searchCriteria"]
    assert counts(db_conn) == before


def test_a_query_criteria_patch_is_checked_whole(api):
    empty = _empty(api, QUERY)
    refused = api.patch(empty["href"], {"searchCriteria": {"productOffering": {"id": empty["id"]}}})
    assert refused.status_code == 422 and "searchCriteria.product" in refused.text
    assert api.get(empty["href"]).json() == empty


def test_patching_the_flags_answers_the_stored_question_again(api):
    _, items = _two_items(api)
    answer = check(api, *items)
    assert answer["qualificationResult"] == "unqualified" and _ids(answer) == ["1", "2"]

    only = _patch(api, answer, {"provideOnlyAvailable": True})
    assert _ids(only) == ["1"] and only["provideOnlyAvailable"] is True
    # the hidden item is still asked about: the question is kept as sent, not as answered
    hidden = _patch(api, answer, {"provideOnlyAvailable": None, "provideResultReason": False})
    assert _ids(hidden) == ["1", "2"] and "provideOnlyAvailable" not in hidden
    assert all("eligibilityResultReason" not in i for i in hidden[ITEMS])
    shown = _patch(api, answer, {"provideResultReason": True})
    assert reasons(shown[ITEMS][1])
    assert shown["qualificationResult"] == "unqualified"


def test_patching_items_and_their_date_answers_again(api):
    offering = sellable(api)
    acc = apidata.account(api)
    item = check_item(apidata.add_item(offering), acc)
    answer = check(api, item)
    assert answer["qualificationResult"] == "qualified"

    api.clock.set(api.clock.now() + timedelta(days=1))  # the next day: a new answer, new expiry
    past = item | {"expectedActivationDate": timeline.iso(timeline.START)}
    late = _patch(api, answer, {ITEMS: [past]})
    assert late["qualificationResult"] == "unqualified"
    assert "requestedStartDateInPast" in reasons(late[ITEMS][0])
    assert late["expirationDate"] > answer["expirationDate"]
    assert late["effectiveQualificationDate"] == timeline.z(api.clock.now())

    on_time = _patch(api, answer, {ITEMS: [item]})
    assert on_time["qualificationResult"] == "qualified"
    assert on_time[ITEMS][0]["qualificationItemResult"] == "qualified"


def test_the_answer_sent_must_be_the_answer(api):
    _, items = _two_items(api)
    answer = check(api, items[0])
    current = {
        name: answer[name]
        for name in (
            "state",
            "qualificationResult",
            "effectiveQualificationDate",
            "expectedQualificationCompletionDate",
            "expirationDate",
            "instantSyncQualification",
        )
    }
    assert _patch(api, answer, current | {"description": "same"})["description"] == "same"
    unchanged = api.get(answer["href"]).json()

    for body in (
        {"state": "inProgress"},
        {"qualificationResult": "unqualified"},
        {"instantSyncQualification": False},
        {"expirationDate": timeline.iso(timeline.START)},
        # contradictory: the new items are unqualified
        {ITEMS: items, "qualificationResult": "qualified"},
        # an item's answer that is not the new one
        {ITEMS: [items[0], items[1] | {"qualificationItemResult": "qualified"}]},
        {ITEMS: [items[0] | {"state": "terminatedWithError"}]},
        {ITEMS: [items[0] | {"eligibilityResultReason": [{"code": "x"}]}]},
        # a new answer has a new date
        {ITEMS: [items[0]], "effectiveQualificationDate": "2020-01-01T00:00:00Z"},
    ):
        refused = api.patch(answer["href"], body)
        assert refused.status_code == 422, (body, refused.text)
        assert "set by the server" in refused.text
        assert api.get(answer["href"]).json() == unchanged, body  # rolled back

    item_answer = answer[ITEMS][0]
    sent = items[0] | {
        "qualificationItemResult": item_answer["qualificationItemResult"],
        "state": item_answer["state"],
    }
    assert _patch(api, answer, {ITEMS: [sent]})["qualificationResult"] == "qualified"


def test_the_query_answer_sent_must_be_the_answer(api):
    sellable(api)
    acc = apidata.account(api)
    answer = query(api, acc)
    kept = _patch(
        api, answer, {"qualifiedProductOfferingItem": answer["qualifiedProductOfferingItem"]}
    )
    assert kept["qualifiedProductOfferingItem"] == answer["qualifiedProductOfferingItem"]
    refused = api.patch(answer["href"], {"qualifiedProductOfferingItem": []})
    assert refused.status_code == 422 and "set by the server" in refused.text


@pytest.mark.parametrize(
    ("resource", "name"), [(CHECK, ITEMS), (QUERY, "searchCriteria")]
)  # fmt: skip
def test_the_question_cannot_be_removed(api, resource, name):
    offering = sellable(api)
    acc = apidata.account(api)
    if resource == CHECK:
        answer = check(api, check_item(apidata.add_item(offering), acc))
    else:
        answer = query(api, acc)
    refused = api.patch(answer["href"], {name: None})
    assert refused.status_code == 422 and "cannot be null" in refused.text


def test_question_edits_change_no_order_payment_or_network_state(api, db_conn):
    _, items = _two_items(api)
    acc = apidata.account(api, name="Funded")
    apidata.payment(api, acc, 50)
    answer = check(api, items[0])

    def snapshot():
        # counts(): the written tables, the qualification's own events left out (#731)
        return {
            **counts(db_conn),
            **{
                t: db_conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: S608
                for t in ("payment", "balance_action")
            },
        }

    before = snapshot()
    balance = api.get(f"{apidata.ACCOUNT}/{acc['id']}").json().get("accountBalance")
    _patch(api, answer, {ITEMS: items, "provideAlternative": True})
    _patch(api, answer, {ITEMS: [check_item(items[0], acc)]})
    _patch(api, answer, {"provideResultReason": False})
    assert snapshot() == before
    assert api.get(f"{apidata.ACCOUNT}/{acc['id']}").json().get("accountBalance") == balance


def test_a_qualification_stored_before_its_question_could_change(api, db_conn):
    offering = sellable(api)
    acc = apidata.account(api)
    answer = check(api, check_item(apidata.add_item(offering), acc))
    listed = query(api, acc)
    db_conn.execute("UPDATE product_offering_qualification SET details = details - 'question'")
    db_conn.commit()

    refused = api.patch(answer["href"], {"provideResultReason": False})
    assert refused.status_code == 422 and "post a new one" in refused.text
    refused = api.patch(listed["href"], {"searchCriteria": {"productOffering": None}})
    assert refused.status_code == 422 and "post a new one" in refused.text
    assert _patch(api, answer, {"description": "still"})["description"] == "still"
    # new items need no stored question
    item = check_item(apidata.add_item(offering, "new"), acc)
    assert _patch(api, answer, {ITEMS: [item]})["qualificationResult"] == "qualified"
