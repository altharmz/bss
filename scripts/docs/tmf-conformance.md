# BSS TMF conformance statement

The BSS implements the operation and schema subsets described below against the
[vendored TM Forum Open APIs](../spec/README.md). This is an implementation statement.
TM Forum publishes formal certification separately in its
[ODA certification directory](https://www.tmforum.org/oda/directory/conformance/).

## Open API coverage

`make docs` counts method-and-path operations from the same route and spec data as the
[generated API reference](api/README.md). **Served** counts app routes matched to the
vendored contract. **Declared** counts all operations in that contract, including those
under `/listener/`, shown in **Subscriber callbacks**. Subscriber callbacks describe
the receiving end of outbound events. BSS-specific operations such as retrieving a
bill PDF and serving the billing account extension schema are outside these counts.

<!-- API coverage table -->

### Deliberate exclusions and evidence

Each API page lists excluded operations and resources under **Coverage of the spec**
and records behaviour and deviations where applicable. These decisions explain the
main boundaries.

- TMF620 follows the [catalog decisions](decisions/catalog.md), including support for
  storing alteration price types and the limits on rating them.
- TMF622 cancellation and TMF637 product writes follow the
  [order lifecycle](decisions/tmf-api.md#order-cancellation-and-deleting-rejected-orders-2026-10-17)
  and [inventory write rules](decisions/tmf-api.md#product-writes-through-orders-2026-10-17).
- TMF629, TMF632 and TMF666 follow the
  [party, customer and account deletion rules](decisions/tmf-api.md#deleting-parties-customers-and-accounts-2026-10-17)
  and the [account decisions](decisions/accounts.md).
- TMF676 and TMF670 follow the [payment decisions](decisions/payments.md).
  TMF678 and TMF667 follow the [billing decisions](decisions/bills.md), including bill
  creation through billing and the narrow scope of document retrieval.
- TMF638 is a [read-only view of provisioned services](decisions/network.md).
  TMF633 serves its one built-in `mobileLine` specification read-only
  ([service catalog decision](decisions/tmf-api.md#tmf633-service-catalog-2026-12-05-605)).
  TMF639 covers [subscriber-number and SIM inventory](decisions/numbers.md); TMF634 serves
  its built-in `msisdn` and `imsi` specifications read-only
  ([resource catalog decision](decisions/tmf-api.md#tmf634-resource-catalog-2026-12-05-606)).
  Pool and porting workflows use internal interfaces. TMF654 follows the
  [prepaid balance rules](decisions/prepaid.md).
- TMF635 and TMF677 follow the [usage decisions](decisions/usage.md), including
  immutable reported usage and fixed usage kinds outside the TMF767 catalog.
- TMF644 follows the [marketing consent decisions](decisions/notifications.md#tmf644-marketing-consent-issue-434).
  TMF681 follows the [notification decisions](decisions/notifications.md). TMF683 and
  TMF621 follow the [care decisions](decisions/care.md), and TMF679 follows the
  [qualification scope](decisions/qualification.md).

The [vendored-spec policy](decisions/tmf-api.md#following-tmf-2026-10-17) sets the
contract boundary. The [gap lock](../tests/tmf-gaps.txt) records attribute gaps and
accepted deviations. [The gap test](../tests/tmf/test_tmf_gaps.py) checks that inventory.
The [contract client](../tests/apiclient.py) validates responses exercised by the suite
against the vendored schemas. The [gap analysis](tmf-gap-analysis.md) describes the
probe's limits. The [events decision](decisions/events.md) describes subscription and
delivery behaviour, with event types checked against subscriber contracts by
[the hub tests](../tests/tmf/test_api_hub.py).

## ODA component map

Component names, versions and mandatory interfaces come from the linked
[TM Forum component directory](https://projects.tmforum.org/oda/directory/components-map).
The mapping describes functional overlap in one BSS application. The dependent column
shows whether the interface is available in BSS. Collaborators often call local
modules directly, so availability alone gives no evidence of an ODA API integration.

**Served** means the BSS exposes the API and has no uncovered provider-side operation
in the vendored contract. **Partial** means the API is present with operation gaps.
Both statuses describe route coverage. **Missing** means there is no BSS route for the
API. **Unverified** means the directory does not publish the component's requirements.

| ODA component | BSS modules | Mandatory exposed APIs | Mandatory dependent APIs |
|---|---|---|---|
| [TMFC001 Product Catalog Management](https://www.tmforum.org/oda/directory/components-map/production/TMFC001) 2.2.2 | `app/api/catalog/`, `catalog_jobs.py`, `prices.py` | TMF620 served | None listed |
| [TMFC002 Product Order Capture And Validation](https://www.tmforum.org/oda/directory/components-map/x/TMFC002) 2.1.0 | `app/api/ordering.py`, `app/api/qualification.py`, `app/ordering/` | TMF622 served | TMF620 served, TMF637 served |
| [TMFC003 Product Order Delivery Orchestration And Management](https://www.tmforum.org/oda/directory/components-map/party-management/TMFC003) 2.0.0 | `app/ordering/`, `app/worker/`, `app/network/` | None listed | TMF620, TMF622 and TMF637 served. TMF641 consumed (network adapter, [#661](decisions/network.md#tmf641-client-adapter-2026-12-23-issue-661)); not served ([decision](decisions/tmf-api.md#tmf641-service-ordering-boundary-2026-12-06-607)) |
| [TMFC005 Product Inventory](https://www.tmforum.org/oda/directory/components-map/x/TMFC005) 1.0.4 | `app/api/inventory.py`, `app/ordering/` | TMF637 served | TMF620 served |
| [TMFC008 Service Inventory](https://www.tmforum.org/oda/directory/components-map/production/TMFC008) 1.3.0 | `app/api/service_inventory.py`, `app/api/service_catalog.py` | TMF638 partial | TMF633 partial |
| [TMFC012 Resource Inventory](https://www.tmforum.org/oda/directory/components-map/x/TMFC012) 2.3.0 | `app/api/resource_inventory.py`, `app/api/resource_catalog.py`, `app/worker/ports.py` | TMF639 served | TMF634 partial |
| [TMFC013 Service Balance Management](https://www.tmforum.org/oda/directory/components-map/production/TMFC013) | `app/api/balance.py` and balance-action routers. Related BSS API is TMF654 | Unverified | Unverified |
| [TMFC022 Party Privacy Management](https://www.tmforum.org/oda/directory/components-map/x/TMFC022) 1.1.0 | `app/api/privacy.py` | TMF644 partial | TMF632 served, TMF669 served |
| [TMFC023 Party Interaction Management](https://www.tmforum.org/oda/directory/components-map/x/TMFC023) 1.1.2 | `app/api/interaction.py` | TMF683 partial | None listed |
| [TMFC024 Billing Account Management](https://www.tmforum.org/oda/directory/components-map/x/TMFC024) 2.1.1 | `app/api/account.py`, `accounts.py`, `presentation.py` | TMF666 served | TMF632 served, TMF669 served |
| [TMFC028 Party Management](https://www.tmforum.org/oda/directory/components-map/x/TMFC028) 2.2.0 | `app/api/party.py`, `app/api/customer.py`, `app/api/party_role.py` | TMF632 served | TMF669 served |
| [TMFC029 Payment Management](https://www.tmforum.org/oda/directory/components-map/party-management/TMFC029) 1.3.2 | `app/api/payment.py`, `app/api/payment_method.py`, `app/api/refunds.py` | TMF670 and TMF676 served | None listed |
| [TMFC030 Bill Generation Management](https://www.tmforum.org/oda/directory/components-map/x/TMFC030) 2.1.0 | `app/billing/`, `app/worker/`, `app/api/bill.py`, `app/api/on_demand.py` | TMF678 served | TMF666 and TMF632 served. TMF669 served |
| [TMFC031 Bill Calculation](https://www.tmforum.org/oda/directory/components-map/x/TMFC031) 3.1.0 | `app/billing/`, `app/worker/`, `app/api/bill.py` | TMF678 served | TMF666 and TMF637 served |
| [TMFC035 Permissions Management](https://www.tmforum.org/oda/directory/components-map/party-management/TMFC035) 1.2.1 | `app/users.py`, `app/auth.py`, `app/api/roles.py` | TMF669 served, TMF672 missing | TMF632 served |
| [TMFC040 Product Usage Management](https://www.tmforum.org/oda/directory/components-map/x/TMFC040) 1.2.0 | `app/api/usage.py`, `app/api/consumption.py` | TMF635 and TMF677 partial | TMF632 served |
| [TMFC047 Party Problem Management](https://www.tmforum.org/oda/directory/components-map/party-management/TMFC047) | `app/api/trouble_ticket.py`. Related BSS API is TMF621 | Unverified | Unverified |
| [TMFC051 Document Management](https://www.tmforum.org/oda/directory/components-map/party-management/TMFC051) | `app/api/bill.py`. Related BSS API is TMF667 | Unverified | Unverified |

For event evidence, use each API page's subscription routes and the
[hub and delivery design](decisions/events.md). The TMF638 and TMF644 event gaps were
closed by [#595](https://github.com/altharmz/bss/issues/595) and
[#600](https://github.com/altharmz/bss/issues/600).

### Follow-up issues

- TMF669 party roles: `partyRole` ([#638](https://github.com/altharmz/bss/issues/638)) and
  `partyRoleSpecification` ([#639](https://github.com/altharmz/bss/issues/639)) are served as records;
  their hub and events came with [#640](https://github.com/altharmz/bss/issues/640); the admin
  UI's Party roles screen for both came with [#649](https://github.com/altharmz/bss/issues/649).
  TMF672 is not vendored now ([decision](decisions/tmf-api.md#tmf669-party-roles-and-tmf672-permissions-2026-12-05-604)).
- TMF641 is consumed from the network partner, not served ([decision](decisions/tmf-api.md#tmf641-service-ordering-boundary-2026-12-06-607)):
  asynchronous network command answers came with [#660](https://github.com/altharmz/bss/issues/660)
  ([decision](decisions/network.md#asynchronous-answers-2026-12-07-issue-660)); the TMF641 client
  adapter, `BSS_NETWORK_ADAPTER=tmf641`, came with [#661](https://github.com/altharmz/bss/issues/661)
  ([decision](decisions/network.md#tmf641-client-adapter-2026-12-23-issue-661)).
