## Behaviour and deviations

- Subscriber numbers and plain IMSIs are `LogicalResource` instances. The built-in
  specification references (`msisdn`, `imsi`) include a name, version and href to the
  TMF634 `/tmf-api/resourceCatalog/v5/resourceSpecification/{id}`, which declares the
  characteristics the server sets. A write that echoes a reference with the old
  `/internal/v1/resourceSpecification/{id}` href is accepted as the same specification;
  the answer carries the TMF634 href. Supplied values are unique per
  specification. An MSISDN has 8..15 ASCII digits with a nonzero first digit. An IMSI
  has 14 or 15 ASCII digits.
- POST creates only `LogicalResource`. `@type: Resource` (the base type the `Resource_FVO`
  discriminator maps) creates one too, and the answer names `LogicalResource`. The
  other subtypes (`PhysicalResource`, `SoftwareResource`, `ResourceFunction`) are a 422:
  a physical SIM comes from stock import. Any other or null `@type` is a 400.
- A create request may omit the display `name` or `value`. A resource with no value
  is visible but unavailable for allocation until PATCH supplies its first valid
  unique value. An omitted name has no effect on allocation. Explicit null gives 422
  for either field.
- POST may use a client-supplied UUID. A supplied `href` must match the canonical
  link for that UUID. PATCH accepts matching `id` and `href`. Mismatches give 422.
- `name`, `description`, descriptive documents and `administrativeState` (`locked` or
  `unlocked`) are editable. Locking preserves current and future accepted assignments.
  POST and PATCH also accept optional reported state metadata using the TMF639 v5
  schemas. Inventory clients supply `alarmStatus` (an array of alarm enums),
  `availabilityStatus`, `controlStatus`, `lifecycleState`, `operationalState`,
  `proceduralStatus` (single enums) and `unknownStatus` (a boolean). GET returns
  stored values and omits unset fields, including on existing records. PATCH
  replaces each supplied field, including the entire alarm array. Merge PATCH
  null and JSON Patch remove clear the field. Omission on PATCH preserves it.
  These fields report external state. Provisioning, assignments and reuse eligibility
  follow the existing lifecycle.
- `usageState` is `busy` during a current assignment, otherwise `idle`.
  `allocationStatus` is `unavailable` without a value. With a value it is `allocated`,
  `reserved` for a future claim, `quarantined` after release, otherwise `available`,
  in that priority order. States use the injected
  business date and half-open assignment intervals; cancelled and empty claims occupy
  no dates. `MSISDN_QUARANTINE_DAYS` defaults to zero and must be nonnegative.
- Creation date, usage/allocation and the fixed specification may only repeat their
  server values (422 otherwise). Changing an existing number value gives 409. Descriptive
  documents are checked recursively against the pinned TMF639 schemas, stored and
  returned as sent, with date-times normalized to UTC. They do not change assignments.
- Lists support equality filters on `id`, `name`, `value`, `administrativeState`,
  `usageState`, `allocationStatus`, `resourceSpecification.id`; counts and paging apply
  after filtering. Standard `fields` projections and all four declared PATCH formats
  are supported. DELETE permits only never-assigned numbers; any retained assignment
  history, including cancelled versions, gives 409.
- POST/GET/DELETE hubs subscribe to the four resource events. Create/delete, lock state
  changes and descriptive changes (including reported state metadata) use the
  transactional outbox. No-op PATCH emits no event. All eight operations are also
  MCP tools. Orders assign, change and release
  numbers under stable number locks; assignment transitions emit resource change
  events in the same transaction. Scheduled state reads follow their effective dates.

Tests: `tests/resources/test_api_resource_inventory.py`, `tests/tmf/test_api_hub.py`,
`tests/mcp/test_mcp_tools.py`; the gap ledger locks excluded attributes and subclasses.
