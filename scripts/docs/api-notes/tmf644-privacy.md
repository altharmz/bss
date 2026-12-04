Marketing consent: the built-in specification `marketing`, one derived profile per customer
with recorded decisions, and append-only agreements
([notifications.md](../decisions/notifications.md#tmf644-marketing-consent-issue-434)).

- `POST /hub` and `DELETE /hub/{id}` subscribe to the consent events, sent in the
  transaction that records an agreement: `PartyPrivacyAgreementCreateEvent` for the new
  agreement, `PartyPrivacyAgreementAttributeValueChangeEvent` for the agreement it
  supersedes on the same purpose (its `agreementPeriod` now ends), and
  `PartyPrivacyProfileCreateEvent` (the customer's first decision) or
  `PartyPrivacyProfileAttributeValueChangeEvent` (a choice changed or a purpose was added).
  Delete, StatusChange and the specification's events are never sent
  ([events.md](../decisions/events.md#tmf644-privacy-events-2026-12-04-issue-600)).

Tests `tests/care/test_notifications.py` and `tests/care/test_privacy_events.py`.
