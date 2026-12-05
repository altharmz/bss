The resource catalog is read-only and holds two specifications, `msisdn` and `imsi`, defined
in code (`app/api/resource_inventory.py`) next to the TMF639 view whose resources they
describe ([decision](../decisions/tmf-api.md#tmf634-resource-catalog-2026-12-05-606)).

- Both reads support `fields`. The collection supports `offset`, `limit`, paging headers
  and equality filters `id`, `name` and `lifecycleStatus`. An unknown id is a 404.
- Each is `@type` `ResourceSpecification`, version `1.0`, `lifecycleStatus` `Active`,
  `isBundle` false, named `MSISDN` or `IMSI`. `resourceSpecCharacteristic` declares every
  characteristic the server sets on a TMF639 resource of the kind, each with `valueType`
  `string`: on `imsi` `iccid`, `simType`, `simState`, `smdpAddress`, `matchingId` and
  `activationCode`; `msisdn` declares none. Other `resourceCharacteristic` entries a client
  sends are stored as sent.
- TMF639 `resourceSpecification` refers to them with this `href`, and TMF633 and TMF638
  resource references use the same one.
- `POST`, `PATCH` and `DELETE` return 405: a specification written through the API could
  not change the code that enforces it. `resourceCatalog`, `resourceCategory`,
  `resourceCandidate`, `importJob`, `exportJob` and the hub are not served (no events: the
  specifications change only with a deploy).

Tests `tests/tmf/test_api_resource_catalog.py` and `tests/tmf/test_tmf_gaps.py`.
