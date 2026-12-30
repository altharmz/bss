import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, tmfError, type Handler } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import { accountBody } from '../../test/fixtures';
import {
  A,
  C,
  O2,
  ORDERS,
  INTERNAL,
  usd,
  FIRST_CHARGE,
  backend,
  open,
  selectTab,
  productAction,
  productRow,
  BUCKET,
} from '../../test/subscriberCardKit';

describe('prepaid orders and commands', () => {
  const CMD = '/internal/v1/prepaid/command';
  const ORDER_ID = 'a0000001-0000-4000-8000-0000000000a1';
  const FAILED = `GET ${CMD}?billingAccount.id=${A}&state=failedTechnical&offset=0&limit=100`;
  const PREPAID = accountBody(
    A,
    { id: C, name: 'Olga Kuznetsova' },
    { ratingType: 'prepaid', accountBalance: [{ amount: usd(120), '@type': 'AccountBalance' }] },
  );
  const command = (over: Record<string, unknown> = {}) => ({
    id: ORDER_ID,
    kind: 'order',
    state: 'pending',
    billingAccount: { id: A, name: 'Olga' },
    dueDate: '2026-10-01',
    createdAt: '2026-10-01T06:00:00Z',
    attempts: 0,
    attemptedAt: null,
    nextRetryAt: null,
    outcome: null,
    reason: null,
    error: null,
    needs_topup: null,
    productOrder: null,
    products: [],
    billingRun: null,
    bills: [],
    ...over,
  });
  const inProgress = () =>
    json({ id: ORDER_ID, state: 'inProgress', '@type': 'ProductOrder' }, { status: 201 });
  const bucket = () =>
    json(
      [
        {
          id: BUCKET,
          remainingValue: { amount: 100, units: 'USD' },
          reservedValue: { amount: 0, units: 'USD' },
        },
      ],
      { total: 1 },
    );
  const base = (routes: Record<string, Handler>) =>
    backend(
      {
        [`GET /tmf-api/prepayBalanceManagement/v4/bucket?partyAccount.id=${A}&offset=0&limit=100`]:
          bucket,
        ...routes,
      },
      PREPAID,
    );

  /** Deactivate Mobile L: the prepaid account answers inProgress, the worker ends it. */
  async function deactivate(routes: Record<string, Handler>) {
    const stub = base({ [`POST ${ORDERS}`]: inProgress, ...routes });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    fireEvent.click(productAction(row, 'Deactivate'));
    fireEvent.click(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'End on a date' }),
    );
    return stub;
  }

  it('keeps the Overview watch mounted through a card refresh and tab changes', async () => {
    let accountReads = 0;
    let release: ((response: Response) => void) | undefined;
    const { calls } = await deactivate({
      [`GET /tmf-api/accountManagement/v5/billingAccount/${A}`]: () =>
        ++accountReads === 1
          ? json(PREPAID)
          : new Promise<Response>((resolve) => {
              release = resolve;
            }),
      [`GET ${CMD}/${ORDER_ID}`]: () => json(command()),
    });
    const steps = await screen.findByRole('list', { name: 'Command steps' });
    const progress = expectUi('ui.subscriber.inProgress');
    expect(screen.getByRole('tabpanel').contains(progress)).toBe(true);
    const watched = expectUi('ui.subscriber.prepaid.orderWatch');
    expect(progress.contains(watched)).toBe(true);
    expect(within(steps).getByText('Accepted')).toBeTruthy();
    expect(within(steps).getByText('Waiting for the worker').getAttribute('aria-current')).toBe(
      'step',
    );
    await waitFor(() => expect(release).toBeDefined());
    release?.(json(PREPAID));
    await waitFor(() => expect(expectUi('ui.subscriber.prepaid.orderWatch')).toBe(watched));
    selectTab('Transactions');
    expect(document.contains(watched)).toBe(true);
    expect(watched.closest('[hidden]')).toBeTruthy();
    selectTab('Overview');
    expect(expectUi('ui.subscriber.prepaid.orderWatch')).toBe(watched);
    expect(calls.filter((call) => call === `GET ${CMD}/${ORDER_ID}`)).toHaveLength(1);
  });

  it('does not report an accepted prepaid order as a failure, and settles when the worker is done', async () => {
    await deactivate({
      [`GET ${CMD}/${ORDER_ID}`]: () =>
        json(command({ state: 'completed', outcome: 'terminated' })),
    });
    expect(await screen.findByText('Deactivation of Mobile L ended')).toBeTruthy();
    expect(screen.queryByText(/Rejected/)).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('follows a postpaid order, which has no command, until the network refuses it', async () => {
    const reads: string[] = [];
    await deactivate({
      [`GET ${CMD}/${ORDER_ID}`]: () => json({ code: '404', reason: 'not found' }, { status: 404 }),
      [`GET /tmf-api/productOrderingManagement/v5/productOrder/${ORDER_ID}`]: () => {
        reads.push('order');
        return json({
          id: ORDER_ID,
          '@type': 'ProductOrder',
          state: reads.length === 1 ? 'inProgress' : 'failed',
          productOrderItem: [],
          productOrderErrorMessage: [{ code: 'networkRefused', reason: 'line barred' }],
        });
      },
    });
    await screen.findByText(/waiting for the network/);
    fireEvent.click(screen.getByRole('button', { name: 'Check now' }));
    await waitFor(() =>
      expect(expectUi('ui.subscriber.networkOrderWatch').textContent).toContain(
        'The network refused Deactivation of Mobile L: line barred. Nothing changed',
      ),
    );
    expect(document.querySelector('[data-ui="ui.subscriber.prepaid.orderWatch"]')).toBeNull();
  });

  it('says a funding wait needs a top-up, apart from a technical failure', async () => {
    await deactivate({
      [`GET ${CMD}/${ORDER_ID}`]: () =>
        json(
          command({
            needs_topup: {
              required: 650,
              available: 100,
              shortfall: 550,
              observedAt: '2026-10-01T06:00:00Z',
            },
          }),
        ),
    });
    const note = await screen.findByText(/needs a top-up/);
    expectUi('ui.subscriber.prepaid.orderWatch');
    expect(screen.getByText('Needs top-up').getAttribute('aria-current')).toBe('step');
    expect(note.parentElement?.textContent).toContain('requires 650.00');
    expect(note.parentElement?.textContent).toContain('short 550.00');
    expect(screen.queryByText(/technical/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retry now' })).toBeNull();
  });

  it('says a future-dated order is scheduled instead of waiting for the worker', async () => {
    await deactivate({
      [`GET ${CMD}/${ORDER_ID}`]: () => json(command({ dueDate: '2026-10-06' })),
    });
    expect(await screen.findByText(/is scheduled for 2026-10-06/)).toBeTruthy();
    expect(screen.queryByText(/waiting for the billing worker/)).toBeNull();
  });

  it('shows a technical failure with its error and retries it without a body', async () => {
    let state = 'failedTechnical';
    const { fetchMock } = await deactivate({
      [`GET ${CMD}/${ORDER_ID}`]: () =>
        json(
          state === 'failedTechnical'
            ? command({
                state,
                error: 'connection reset',
                attempts: 1,
                nextRetryAt: '2026-10-01T06:01:00Z',
              })
            : command(),
        ),
      [`POST ${CMD}/${ORDER_ID}/retry`]: () => {
        state = 'pending';
        return json(command(), { status: 202 });
      },
    });
    await screen.findByText(/connection reset/);
    expect(screen.getByText('Failed (technical)').getAttribute('aria-current')).toBe('step');
    expect(expectUi('ui.subscriber.prepaid.orderWatch').textContent).toContain(
      'retries by itself after 2026-10-01 09:01',
    );
    expect(screen.queryByText(/needs a top-up/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Retry now' }));
    await screen.findByText(/waiting for the billing worker/);
    const retry = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/retry'));
    expect(retry?.[1]?.method).toBe('POST');
    expect(retry?.[1]?.body).toBeUndefined();
  });

  it('looks again, without an error, when a retry finds the command already retried', async () => {
    let calls = 0;
    await deactivate({
      [`GET ${CMD}/${ORDER_ID}`]: () =>
        json(++calls === 1 ? command({ state: 'failedTechnical', error: 'boom' }) : command()),
      [`POST ${CMD}/${ORDER_ID}/retry`]: () => tmfError(409, 'not failedTechnical'),
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Retry now' }));
    await screen.findByText(/waiting for the billing worker/);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  // #499: a refused retry says why and keeps Retry now; a failed list load has its own Retry
  it('shows why a retry was refused and keeps Retry now offered', async () => {
    const { fetchMock } = await deactivate({
      [`GET ${CMD}/${ORDER_ID}`]: () =>
        json(command({ state: 'failedTechnical', error: 'connection reset' })),
      [`POST ${CMD}/${ORDER_ID}/retry`]: () => tmfError(403, 'retry not allowed'),
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Retry now' }));
    expect(
      await screen.findByText(`POST ${CMD}/${ORDER_ID}/retry → 403 retry not allowed`),
    ).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Retry now' })).toHaveProperty('disabled', false);
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/retry'))).toHaveLength(1);
  });

  it('says the failed commands could not be loaded, and Retry lists them', async () => {
    let reads = 0;
    base({
      [FAILED]: () =>
        ++reads === 1
          ? tmfError(503, 'Service Unavailable')
          : json(
              [
                command({
                  id: 'c0000001-0000-4000-8000-0000000000c1',
                  kind: 'renewal',
                  dueDate: '2026-09-28',
                  state: 'failedTechnical',
                  error: 'deadlock detected',
                }),
              ],
              { total: 1 },
            ),
    });
    await open();
    selectTab('Commands');
    const error = await screen.findByText('Failed to load prepaid commands');
    fireEvent.click(
      within(error.closest('[role="alert"]') as HTMLElement).getByRole('button', {
        name: 'Retry',
      }),
    );
    const strip = await waitFor(() => expectUi('ui.subscriber.prepaid.failedCommands'));
    expect(strip.textContent).toContain('deadlock detected');
  });

  it('lists the account’s technically failed commands and retries one', async () => {
    let failed = [
      command({
        id: 'c0000001-0000-4000-8000-0000000000c1',
        kind: 'renewal',
        dueDate: '2026-09-28',
        state: 'failedTechnical',
        error: 'deadlock detected',
      }),
    ];
    const { fetchMock } = base({
      [FAILED]: () => json(failed, { total: failed.length }),
      [`POST ${CMD}/c0000001-0000-4000-8000-0000000000c1/retry`]: () => {
        failed = [];
        return json(command(), { status: 202 });
      },
    });
    await open();
    await screen.findByRole('tab', { name: 'Commands 1' });
    selectTab('Commands');
    expect(
      screen.getByRole('tab', { name: 'Commands 1' }).querySelector('.badge-info'),
    ).toBeTruthy();
    const strip = await waitFor(() => expectUi('ui.subscriber.prepaid.failedCommands'));
    expect(strip.textContent).toContain('The renewal due 2026-09-28');
    expect(strip.textContent).toContain('deadlock detected');
    fireEvent.click(within(strip).getByRole('button', { name: 'Retry now' }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.filter(([url]) => String(url).includes(FAILED.slice(4))),
      ).toHaveLength(2),
    );
    await waitFor(() =>
      expect(document.querySelector('[data-ui="ui.subscriber.prepaid.failedCommands"]')).toBeNull(),
    );
  });

  it('shows no commands panel when nothing failed, and asks nothing of a postpaid account', async () => {
    base({});
    await open();
    await waitFor(() =>
      expect((screen.getByRole('button', { name: 'Top up' }) as HTMLButtonElement).disabled).toBe(
        false,
      ),
    );
    expect(document.querySelector('[data-ui="ui.subscriber.prepaid.failedCommands"]')).toBeNull();
    expect(screen.queryByText('Needs attention')).toBeNull();
  });

  it('accepts an inProgress add: closes the dialog and follows the order instead of showing a failure', async () => {
    const offerings = [
      {
        id: O2,
        name: 'Fiber 100',
        externalIdentifier: [{ id: 'NET-100', externalIdentifierType: 'offeringCode' }],
        productSpecification: { name: 'Home Internet' },
        productOfferingPrice: [{ id: 'pr2' }],
      },
    ];
    base({
      'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100':
        () => json(offerings, { total: 1 }),
      'GET /tmf-api/productCatalogManagement/v5/productOfferingPrice?priceType=recurring&offset=0&limit=100':
        () =>
          json(
            [{ id: 'pr2', price: usd(650), validFor: { startDateTime: '2026-06-01T21:00:00Z' } }],
            {
              total: 1,
            },
          ),
      [`GET ${INTERNAL}/firstCharge?productOffering.id=${O2}&startDate=2026-10-01`]: () =>
        json(FIRST_CHARGE),
      [`POST ${ORDERS}`]: inProgress,
      [`GET ${CMD}/${ORDER_ID}`]: () => json(command({ state: 'completed', outcome: 'funded' })),
    });
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Add product' }));
    const dialog = screen.getByRole('dialog', { name: 'Add product' });
    fireEvent.click((await within(dialog).findAllByRole('radio'))[0] as HTMLElement);
    const add = await within(dialog).findByRole('button', { name: 'Add Fiber 100' });
    await waitFor(() => expect((add as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(add);
    expect(await screen.findByText('Order for Fiber 100 completed')).toBeTruthy();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByText(/The order was/)).toBeNull();
  });

  // #487: the watch's own Top up opens the card's Top up with the shortfall; Dismiss drops
  // the watch and leaves the order alone
  it('tops up a funding wait from the watch and dismisses the watch', async () => {
    const { fetchMock } = await deactivate({
      [`GET ${CMD}/${ORDER_ID}`]: () =>
        json(
          command({
            needs_topup: {
              required: 650,
              available: 100,
              shortfall: 550,
              observedAt: '2026-10-01T06:00:00Z',
            },
          }),
        ),
    });
    const watch = await waitFor(() => expectUi('ui.subscriber.prepaid.orderWatch'));
    await within(watch).findByText(/needs a top-up/);
    fireEvent.click(within(watch).getByRole('button', { name: 'Top up' }));
    const form = await screen.findByRole('dialog', { name: 'Top up' });
    expect(within(form).getByLabelText('Amount')).toHaveProperty('value', '550.00');
    fireEvent.click(within(form).getByRole('button', { name: 'Cancel' }));
    fireEvent.click(within(watch).getByRole('button', { name: 'Dismiss' }));
    expect(document.querySelector('[data-ui="ui.subscriber.prepaid.orderWatch"]')).toBeNull();
    expect(document.querySelector('[data-ui="ui.subscriber.inProgress"]')).toBeNull();
    // only the deactivation was sent
    expect(
      fetchMock.mock.calls.filter(([, init]) => init?.method && init.method !== 'GET'),
    ).toHaveLength(1);
  });
});
