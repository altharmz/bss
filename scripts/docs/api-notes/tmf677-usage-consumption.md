POST a report with exactly one reference in `product`, `partyAccount` or `logicalResource`.
The response includes the current funded allowance buckets with their remaining quantities.
The Location header identifies the saved snapshot.

Coverage of the spec:

- `name`, `description` and `relatedParty` are stored as sent and returned (a reference is
  not resolved).
- `creationDate` is set by the server: send its current value or omit it (422 otherwise).
- `validPeriod`: a report is a snapshot of the buckets current today, so the period must
  include part of today (BILLING_TZ); it is stored and returned. Any other period is a
  422 `validPeriod: a report covers the current period only`.
