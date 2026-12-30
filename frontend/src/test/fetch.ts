import { vi } from 'vitest';

// A fetch stub for component tests: maps "METHOD path" (path with query) to a handler.
// An unmatched request fails the test loudly instead of hanging: the fetch rejects (the
// UI shows a network error) and setup.ts fails the test after it ends, so a missing stub
// can never decide a test by timing - whether its error rendered before an assertion.

const unexpected: string[] = [];

/** The unmatched requests since the last call, cleared (setup.ts, after every test). */
export function takeUnexpectedRequests(): string[] {
  return unexpected.splice(0);
}

/** An answer to one request; a prefix route (`'GET /path?*'`) gets the request URL. */
export type Handler = (url?: string) => Response | Promise<Response>;

/** A JSON answer. `total` describes a list: the rows the server holds beyond this page
 * make it send `Link: rel="next"` (the app sends no total, #312); `more` says so directly. */
export function json(
  body: unknown,
  init: ResponseInit & { total?: number; more?: boolean } = {},
): Response {
  const { total, more, ...rest } = init;
  const headers = new Headers(rest.headers);
  headers.set('Content-Type', 'application/json');
  if (total !== undefined || more !== undefined) {
    const count = Array.isArray(body) ? body.length : 1;
    headers.set('X-Result-Count', String(count));
    if (more ?? (total !== undefined && total > count)) {
      headers.set('Link', '</next>; rel="next"');
    }
  }
  return new Response(JSON.stringify(body), { status: 200, ...rest, headers });
}

/** A request the test does not care about the answer to (e.g. the screen it navigates to
 * loads data): it stays in flight, so it can neither render nor fail anything. */
export const pending: Handler = () => new Promise<Response>(() => {});

export function tmfError(status: number, reason: string): Response {
  return json(
    { '@type': 'Error', code: String(status), reason, message: reason, status: String(status) },
    { status },
  );
}

/** The app's answer beyond BSS_MAX_IN_FLIGHT (app/overload.py): 503 `overloaded` with
 * Retry-After. */
export function overloadedError(): Response {
  return json(
    {
      '@type': 'Error',
      code: 'overloaded',
      reason: 'Service Unavailable',
      message: 'the server is at capacity; retry shortly',
      status: '503',
    },
    { status: 503, headers: { 'Retry-After': '1' } },
  );
}

/** A TMF Error with a business code, as the server sends a refusal like `pinRequired`. */
export function tmfCodeError(status: number, code: string, message: string): Response {
  return json(
    { '@type': 'Error', code, reason: 'Forbidden', message, status: String(status) },
    { status },
  );
}

// The subscriber card's Payment methods panel (issue 185b) loads the saved cards and the
// auto top-up rule on every render; a test that is not about them gets an empty answer.
function paymentPanelDefault(key: string): Handler | undefined {
  if (key.startsWith('GET /tmf-api/paymentMethod/v4/paymentMethod?account.id='))
    return () => json([], { total: 0 });
  if (/^GET \/internal\/v1\/billingAccount\/[^/]+\/autoTopup$/.test(key))
    return () =>
      json({
        enabled: false,
        threshold: null,
        amount: null,
        defaultPaymentMethod: null,
        changedAt: null,
      });
  return undefined;
}

// The order and product dialogs list the network commands of the order or product
// (issue 205); a test that is not about them gets an empty answer.
function networkDefault(key: string): Handler | undefined {
  if (
    /^GET \/internal\/v1\/network\/command\?(productOrder|product)\.id=[^&]+&offset=0&limit=100$/.test(
      key,
    )
  )
    return () => json([], { total: 0 });
  return undefined;
}

// The number detail shows its TMF634 resource specification (#644); a test that is not
// about it gets the built-in one without characteristics.
function resourceSpecificationDefault(key: string): Handler | undefined {
  const kind = /^GET \/tmf-api\/resourceCatalog\/v5\/resourceSpecification\/(msisdn|imsi)$/.exec(
    key,
  );
  if (kind)
    return () =>
      json({
        id: kind[1],
        '@type': 'ResourceSpecification',
        name: kind[1] === 'imsi' ? 'IMSI' : 'MSISDN',
        version: '1.0',
        lifecycleStatus: 'Active',
        resourceSpecCharacteristic: [],
      });
  return undefined;
}

// The postpaid subscriber card's dunning panel and the bill dialog's delivery line (#386)
// load with the card and the dialog; a test that is not about them gets "not in dunning" and
// "not emailed".
function dunningDefault(key: string): Handler | undefined {
  const account = /^GET \/internal\/v1\/billingAccount\/([^/]+)\/dunning$/.exec(key);
  if (account)
    return () =>
      json({
        billingAccount: { id: account[1], name: 'Account' },
        exempt: false,
        inDunning: false,
        overdueSince: null,
        overdueAmount: null,
        stepsTaken: [],
        nextStep: null,
        suspendedProducts: [],
      });
  if (
    /^GET \/tmf-api\/communicationManagement\/v4\/communicationMessage\?billingAccount\.id=[^&]+&attachment\.id=[^&]+-pdf&offset=0&limit=5$/.test(
      key,
    )
  )
    return () => json([], { total: 0 });
  return undefined;
}

// STUB_DELAY_MS (make web-test-late): every stubbed answer arrives this many ms late, so an
// assertion made before the answer fails every time, not only on a loaded host (#890).
// Under fake timers the answer comes at once: such a test counts time on its own clock.
const stubDelayMs = () => (vi.isFakeTimers() ? 0 : Number(process.env.STUB_DELAY_MS ?? 0));

async function late(answer: Response | Promise<Response>, ms: number): Promise<Response> {
  const response = await answer;
  await new Promise((resolve) => setTimeout(resolve, ms));
  return response;
}

export function stubFetch(routes: Record<string, Handler>) {
  const calls: string[] = [];
  routes = {
    [NAV_COMMANDS]: noCommands,
    // Add product checks eligibility automatically. Qualification tests override this reply.
    'POST /tmf-api/productOfferingQualification/v5/checkProductOfferingQualification': () =>
      json(
        {
          checkProductOfferingQualificationItem: [
            { id: '1', qualificationItemResult: 'qualified' },
          ],
        },
        { status: 201 },
      ),
    ...routes,
  };
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input.toString();
    const key = `${init?.method ?? 'GET'} ${url}`;
    calls.push(key);
    const prefix = Object.keys(routes).find(
      (route) => route.endsWith('*') && key.startsWith(route.slice(0, -1)),
    );
    const handler =
      routes[key] ??
      (prefix ? routes[prefix] : undefined) ??
      paymentPanelDefault(key) ??
      networkDefault(key) ??
      resourceSpecificationDefault(key) ??
      dunningDefault(key);
    if (!handler) {
      unexpected.push(key);
      throw new Error(`unexpected request in test: ${key}`);
    }
    // like a real fetch, an aborted request rejects (and frees what it held)
    const signal = init?.signal;
    const delay = stubDelayMs();
    const reply = () => (delay > 0 ? late(handler(url), delay) : handler(url));
    if (!signal) return reply();
    if (signal.aborted) throw new DOMException('aborted', 'AbortError');
    const answer = reply();
    return new Promise<Response>((resolve, reject) => {
      signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')), {
        once: true,
      });
      Promise.resolve(answer).then(resolve, reject);
    });
  });
  vi.stubGlobal('fetch', fetchMock);
  return { calls, fetchMock };
}

/** The sidebar's Billing runs item (failed badge) loads the latest run on every
 * screen; tests that do not care stub it with no runs. */
export const NAV_RUNS = 'GET /internal/v1/billingRun?limit=1';
export const noRuns: Handler = () => json([], { total: 0 });

/** The sidebar's Prepaid commands badge (failedTechnical, one row): stubbed with none by
 * default in stubFetch; a test of the badge overrides it. */
export const NAV_COMMANDS = 'GET /internal/v1/prepaid/command?state=failedTechnical&limit=1';
export const noCommands: Handler = () => json([], { total: 0 });

export const CONTEXT = {
  businessDate: '2026-10-01',
  now: '2026-10-01T09:00:00Z',
  timeZone: 'Europe/Istanbul',
  utcOffset: '+03:00',
  environment: 'prod',
  operator: 'i.petrova',
  currency: 'USD',
  billingRunAt: '00:30',
  paymentTermDays: 30,
};
