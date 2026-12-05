The mobile-line service inventory is read-only. Each service represents the network
side of a TMF637 product and uses the same ID. The product links to the service via
`realizingService`.

- Both reads support `fields`. The collection supports `offset`, `limit`,
  paging headers, and equality filters `id`, `state`, `relatedParty.id` and
  `supportingResource.id`.
- Confirmed network commands supply the state, characteristics and confirmation dates.
  The latest effective request supplies identifiers, including the target SIM on a swap.
  `supportingResource` links those identifiers to the line's TMF639 resources.
- `serviceSpecification` refers to the built-in TMF633 `mobileLine` specification (`href`,
  `version` `1.0`), which declares every characteristic a service can return.
- Service writes return 405. Product orders drive the network changes.
- `POST /hub` and `DELETE /hub/{id}` subscribe to the service events, sent when the network
  confirms a command: `ServiceCreateEvent` for an activation, `ServiceStateChangeEvent` and
  `ServiceAttributeValueChangeEvent` for any later change. Refused or unanswered commands
  send nothing; Delete and OperatingStatusChange are never sent
  ([events.md](../decisions/events.md#tmf638-service-events-2026-12-04-issue-595)).

Tests `tests/resources/test_service_inventory.py`, `tests/resources/test_service_events.py`
and `tests/tmf/test_tmf_gaps.py`.
