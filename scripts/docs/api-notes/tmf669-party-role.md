## Behaviour and deviations

- `partyRole`: party roles other than the customer, stored as records (table
  `party_role`). They gate nothing in orders, billing or access, and they are not operator
  roles (docs/decisions/tmf-api.md, "TMF669 party roles and TMF672 permissions") -
  `app/api/party_role.py`; `tests/tmf/test_api_party_role.py`.
- `@type` is one of the `PartyRole` discriminator's five types (`PartyRole` by default,
  `Supplier`, `Producer`, `Consumer`, `BusinessPartner`) and cannot change in a PATCH. A
  `Customer` is a 422 naming TMF629, where customers live; any other value is a 422
  (`::test_a_customer_is_tmf629s_and_other_types_are_refused`).
- `engagedParty` must be an existing TMF632 individual or organization (422 otherwise, and
  when its `@referredType` contradicts the party's type); the role takes the party FOR KEY
  SHARE, and the party's DELETE is a 409 while a role engages it
  (`::test_the_engaged_party_must_exist_and_have_the_type_it_names`,
  `::test_delete_removes_a_role_and_frees_its_party`).
- `partyRoleSpecification` must be a stored specification (422 otherwise, and when its
  `@referredType` is not `PartyRoleSpecification`); the response states its current name and
  href. A reference stored as sent before #639 is returned as stored until the attribute is
  sent again (`tests/tmf/test_api_party_role_specification.py`,
  `::test_a_party_role_resolves_its_specification`,
  `::test_a_reference_stored_as_sent_before_639_stays_until_sent_again`).
- `status` is free text, as the spec defines no values. Every other attribute
  (`characteristic`, `account`, `agreement`, `contactMedium`, `paymentMethod`,
  `creditProfile`, `relatedParty`, `validFor`, ...) is stored as sent, checked against
  `PartyRole_FVO`/`_MVO` (unknown attributes at any depth are a 400).
- List filters: `name`, `status`, `role`, `@type`, `engagedParty.id`,
  `partyRoleSpecification.id`; newest first.
- DELETE is a 204: nothing in the BSS references a party role.
- `partyRoleSpecification` (table `party_role_specification`,
  `app/api/party_role_specification.py`): `name` required; `description`, `version`,
  `lifecycleStatus` and `status` are free text (the spec defines no values); `lastUpdate` is
  set by the server; the other attributes (`validFor`, `specCharacteristic`,
  `permissionSpecificationSet`, `agreementSpecification`, ...) are stored as sent, checked
  against `PartyRoleSpecification_FVO`/`_MVO`. `permissionSpecificationSet` refers to TMF672,
  which is not served, and grants nothing. List filters: `name`, `lifecycleStatus`, `status`,
  `version`; newest first. DELETE is a 409 while a party role refers to the specification
  (`::test_a_referenced_specification_cannot_be_deleted`).
- `POST /hub` and `DELETE /hub/{id}` subscribe to the events, sent in the writing
  transaction with the body GET answers: `PartyRoleCreateEvent` and
  `PartyRoleSpecificationCreateEvent`, the `...DeleteEvent`s (the body before the delete), and
  from a PATCH a StateChange (a role's `status`, a specification's `lifecycleStatus`) and/or
  AttributeValueChange (any other attribute); a PATCH that changes nothing sends none
  ([events.md](../decisions/events.md#tmf669-party-role-events-2026-12-05-issue-640),
  `tests/tmf/test_party_role_events.py`).
