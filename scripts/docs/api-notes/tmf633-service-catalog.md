The service catalog is read-only and holds one specification, `mobileLine`, defined in code
(`app/api/service_catalog.py`) next to the TMF638 view whose services it describes
([decision](../decisions/tmf-api.md#tmf633-service-catalog-2026-12-05-605)). TMF633 v4.0.0 is
the latest published release; there is no v5.

- Both reads support `fields`. The collection supports `offset`, `limit`, paging headers
  and equality filters `id`, `name` and `lifecycleStatus`. An unknown id is a 404.
- `mobileLine` is version `1.0`, `lifecycleStatus` `Active`, `isBundle` false. Its
  `specCharacteristic` declares every characteristic a TMF638 service can return: the
  network profile names (`app/network/profile.py`; flags are integers 0 or 1) and the line
  identifiers `msisdn`, `imsi`, `iccid`, `e911Address`, `dataPoolId`, `dataPoolMb`, each
  with the `valueType` TMF638 gives it. `resourceSpecification` names the TMF639 `msisdn`
  and `imsi` specifications.
- TMF638 `serviceSpecification` refers to it with its `href` and `version`.
- `POST`, `PATCH` and `DELETE` return 405: a specification written through the API could
  not change the network contract it describes. `serviceCatalog`, `serviceCategory`,
  `serviceCandidate`, `importJob`, `exportJob` and the hub are not served (no events: the
  specification changes only with a deploy).

Tests `tests/tmf/test_api_service_catalog.py` and `tests/tmf/test_tmf_gaps.py`.
