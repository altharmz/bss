# Decision records

The project's decisions and design detail, by area. [CLAUDE.md](../../CLAUDE.md) keeps
only what every session needs and points here; read the file for an area before
changing it, and record a new decision in it.

| File | Sections (headings kept from the old CLAUDE.md) |
|---|---|
| [accounts.md](accounts.md) | TMF666 financial, party and settlement accounts: owner, links, per-currency balance (2026-10-16); every account attribute, relatedParty roles (2026-10-18); account PIN, CPNI verification, line locks and audit log (2026-11-06, issue #193) |
| [events.md](events.md) | Event notifications: TMF hubs, callback rules, events and their delivery (2026-10-17) |
| [billing-completion.md](billing-completion.md) | Refund payouts, on-demand bills, presentation preferences and issued JSON documents (2026-10-16) |
| [data-model.md](data-model.md) | Domain model & decisions (SID/TMF, orders, half-open ranges, enums, money, injected clock, cycle day, exclusion constraints, scope, stage order, rounding, billable days) |
| [tmf-api.md](tmf-api.md) | TMF API conventions (stage 2); TMF632, TMF629, TMF666 mapping; TMF676 (v4) mapping; TMF637 and TMF678 mapping; TMF622 mapping and order processing; TMF669 party roles and TMF672 permissions (2026-12-05, #604); TMF633 service catalog (2026-12-05, #605); TMF634 resource catalog (2026-12-05, #606); TMF641 service ordering boundary (2026-12-06, #607) |
| [catalog.md](catalog.md) | TMF620 mapping: lifecycle, price rules, D-W18, D-W21 price change, offering code; every catalog attribute, inline prices (2026-10-18) |
| [billing-core.md](billing-core.md) | Billing (stage 3); the billing repository package (#708); Open questions (changing `billCycleDay`, suspension semantics) |
| [charge-periods.md](charge-periods.md) | Product charge intervals and activation-date anniversaries; monthly invoices remain separate (2026-10-20) |
| [prepaid.md](prepaid.md) | Prepaid MVNO on T-Mobile: scope and the placeholder pattern for external systems (2026-11-05, epic #182); subscriber numbers and prepaid as built; multi-line discounts (2026-11-16, issue #196); the full design is [prepaid-design.md](../prepaid-design.md) |
| [network.md](network.md) | Network provisioning adapter (T-Mobile placeholder): commands, profile, gating, refusals (2026-11-05, issue #183); device IMEI and compatibility check (issue #194); data pool commands (issue #379) |
| [sim.md](sim.md) | SIM and eSIM inventory on the IMSI resource, activation pick, SIM swap (2026-11-05, issue #186) |
| [numbers.md](numbers.md) | Carrier number pools, port-in and port-out, Number Transfer PIN (2026-11-06, issue #189) |
| [usage.md](usage.md) | Usage records (TMF635), the network usage feed, allowance tracking and 80/100% thresholds (2026-11-06, issue #190); pooled data per account (issue #379) |
| [qualification.md](qualification.md) | TMF679 product offering qualification: a check is a dry run of the order engine (the order's reasons, nothing kept), the offering query, sync only, 30-day retention; the device check stays (2026-11-28, issue #429) |
| [care.md](care.md) | Customer care: interaction notes (TMF683) and cases (TMF621), linked to the audit log (2026-11-15, issue #199) |
| [self-care.md](self-care.md) | Customer self-care is its own app `altharmz/selfcare` (2026-11-28, #428): what the BSS provides it (the `selfcare` credential #521, TMF639 reads #542); the built-in self-care (#195, #376, #377, #378) removed with migration 0096 (2026-11-30, #525) |
| [wholesale.md](wholesale.md) | Wholesale reconciliation with the partner's invoices: CSV import, matching, discrepancies, cost and margin per line (2026-11-16, issue #197) |
| [notifications.md](notifications.md) | Customer SMS and email: TMF681 message log, triggers, consent, quiet hours, retries (2026-11-06, issue #192) |
| [taxes.md](taxes.md) | Tax engine adapter (Avalara-style placeholder) and the service address of prepaid charges (2026-11-05, issue #184) |
| [payments.md](payments.md) | Payment gateway adapter (a stub, or Stripe in test mode, #922): saved cards (TMF670), card top-ups, auto top-up (2026-11-05, issue #185) |
| [worker.md](worker.md) | Billing worker (stage 4): slices b-h, Q1-Q14 and D-W decisions as recorded; resolved questions (stale runs, `APP_ENV`); account review and its set-based full review (#292, #404); worker liveness in metrics (#692); usage_bar, port_request and the usage feed in metrics (#721); parallel billing run and prepaid review design (#781); worker memory: the report, the alert and the heap trim (#683) |
| [bills.md](bills.md) | Bill lifecycle (option C): slices 1-4, migration 0006, settlement; bill PDFs and email delivery (#202) |
| [dunning.md](dunning.md) | Postpaid dunning: reminders, suspension and restoration through internal orders from the first overdue date, exemption (2026-11-23, issue #385) |
| [internal-api.md](internal-api.md) | Internal API (stage 5): endpoints, `X-Remote-User` trust |
| [mcp.md](mcp.md) | MCP connector: service, SDK, scopes, money as decimal strings, operator `mcp:<name>`, identity check |
| [frontend.md](frontend.md) | Sidebar grouped by TMF area and global Orders screen (2026-10-21); Frontend (stage 5) decisions; Frontend conventions; render error boundaries (#695); polling paused in hidden tabs, Billing runs 30-minute cap (#729); Billing runs "Completed with errors" (#876) |
| [infra.md](infra.md) | Environments (image size); Base image; Layout; Conventions (healthchecks, tests, local postgres, pinned dependencies, immutable migrations); Shared infrastructure (vps-infra); Known compose pitfalls; Deploying the UI; Metrics and alerts (overload and statement-timeout alerts, #694; a runbook per alert, #723; accounts left unbilled, #877); schema version check (#722); expand-only migrations (#712) |
| [users.md](users.md) | UI user management: users, roles (admin, user), sessions, the plan (2026-10-19) |
| [harness.md](harness.md) | Development cycle and gates (hooks); the guard; CI; Codex |
| [reporting.md](reporting.md) | Prepaid KPIs by month: lines, net adds, churn, billed revenue by source, ARPU (2026-11-15, issue #198) |
| [platform.md](platform.md) | Kubernetes lab (2026-12-18, #771): scope (local k3d, 10k and 100k, the Architecture and Performance Review), portability rules, public-repository rules, decisions K-01 to K-17 |
| [tracking.md](tracking.md) | Progress tracker (make progress, scope.yaml); UI/MCP parity check; the board's Priority field |
