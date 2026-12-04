"""Builders other test modules share, from tests/care/test_notifications.py (#423)."""

import json
from datetime import datetime, time

from app.notify import events as notify_events
from tests import timeline

MSG = "/tmf-api/communicationManagement/v4/communicationMessage"

PHONE = "12125550123"
PRIVACY = "/tmf-api/privacyManagement/v5"
CONSENT = f"{PRIVACY}/partyPrivacyAgreement"
PROFILE = f"{PRIVACY}/partyPrivacyProfile"


def customer_of(db_conn, acc):
    row = db_conn.execute(
        "SELECT customer_id FROM billing_account WHERE id = %s", (acc["id"],)
    ).fetchone()
    db_conn.commit()
    return row[0]


def contact(db_conn, acc, *, phone=PHONE, email="ada@example.org"):
    media = []
    if email:
        media.append({"@type": "EmailContactMedium", "emailAddress": email})
    if phone:
        media.append({"@type": "PhoneContactMedium", "phoneNumber": phone})
    db_conn.execute(
        "UPDATE customer SET details = details || %s::jsonb WHERE id = %s",
        (json.dumps({"contactMedium": media}), customer_of(db_conn, acc)),
    )
    db_conn.commit()


def messages(api, **filters):
    query = "&".join(f"{k}={v}" for k, v in filters.items())
    response = api.get(f"{MSG}?limit=100" + (f"&{query}" if query else ""))
    assert response.status_code == 200, response.text
    return response.json()


def trait(message, name):
    return next((c["value"] for c in message["characteristic"] if c["name"] == name), None)


def of_event(api, event, **filters):
    return [m for m in messages(api, **filters) if trait(m, "event") == event]


def fetched(db_conn, now, name):
    """The keys detector `name` fetches at `now`: none of a told event (#340)."""
    run = dict(notify_events.detectors(now, timeline.TZ))[name]
    keys = [event.key for event in run(db_conn)]
    db_conn.commit()
    return keys


def quiet(day, hour):
    return datetime.combine(day, time(hour), timeline.TZ)


def agreement(customer, purpose, opted_in, source):
    return {
        "@type": "PartyPrivacyAgreement",
        "name": "Marketing consent",
        "agreementType": "marketingConsent",
        "engagedParty": [{"@type": "PartyRoleRef", "@referredType": "Customer", "id": customer}],
        "partyPrivacyProfileCharacteristic": [
            {
                "@type": "PartyPrivacyProfileCharacteristic",
                "privacyUsagePurpose": purpose,
                "characterisitc": {
                    "@type": "BooleanCharacteristic",
                    "name": "optedIn",
                    "value": opted_in,
                },
            }
        ],
        "characteristic": [{"@type": "StringCharacteristic", "name": "source", "value": source}],
    }


def choices(body):
    return {
        choice["privacyUsagePurpose"]: choice["characterisitc"]["value"]
        for choice in body["partyPrivacyProfileCharacteristic"]
    }
