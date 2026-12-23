import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, pending, stubFetch, tmfError, type Handler } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import { accountBody, billBody, billsUrl } from '../../test/fixtures';
import {
  A,
  C,
  P1,
  INTERNAL,
  usd,
  ACCOUNT,
  product,
  PRODUCTS,
  CHARGES,
  TRANSACTIONS,
  backend,
  open,
  selectTab,
  productMenu,
  productRow,
  ACCOUNT_URL,
  BUCKET,
} from '../../test/subscriberCardKit';

describe('delete a billing account', () => {
  const EMPTY: Record<string, Handler> = {
    [`GET ${INTERNAL}/products`]: () => json([], { total: 0 }),
    [`GET ${INTERNAL}/charges?limit=20`]: () => json([], { total: 0 }),
    [`GET ${INTERNAL}/transactions?limit=20`]: () => json([], { total: 0 }),
  };
  const LIST = '/internal/v1/subscriber?offset=0&limit=50';
  const DELETE_KEY = `DELETE ${ACCOUNT_URL}`;
  const deleteButton = () => screen.queryByRole('menuitem', { name: 'Delete…' });
  const deletes = (calls: string[]) => calls.filter((c) => c.startsWith('DELETE'));

  it('is offered for an empty postpaid account: DELETE with no body, then the list', async () => {
    const { fetchMock, calls } = backend({
      ...EMPTY,
      [DELETE_KEY]: () => new Response(null, { status: 204 }),
      [`GET ${LIST}`]: () => json([], { total: 0 }),
    });
    await open();
    await screen.findByText('No active products');
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    await waitFor(() => expect(deleteButton()).toBeTruthy());
    expectUi('ui.subscriber.delete');
    fireEvent.click(deleteButton() as HTMLElement);
    const dialog = await screen.findByRole('dialog', { name: 'Delete billing account' });
    expectUi('ui.subscriber.deleteConfirm');
    expect(dialog.textContent).toContain(
      'Deletes the billing account. Its customer and party stay (delete them under Parties).',
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(window.location.pathname).toBe('/billing-accounts'));
    expect(deletes(calls)).toEqual([DELETE_KEY]);
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'DELETE');
    expect(call?.[1]?.body).toBeUndefined();
  });

  it('adds a billing account for the same customer from More actions', async () => {
    const NEW = 'ffff6666-0000-4000-8000-0000000000a6';
    const { fetchMock } = backend({
      ...EMPTY,
      'POST /tmf-api/accountManagement/v5/billingAccount': () => json({ id: NEW }, { status: 201 }),
      [`GET /tmf-api/accountManagement/v5/billingAccount/${NEW}`]: pending,
    });
    await open();
    await screen.findByText('No active products');
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    expectUi('ui.subscriber.addAccount');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Add billing account' }));
    const dialog = await screen.findByRole('dialog', { name: 'Add billing account' });
    fireEvent.change(within(dialog).getByLabelText('Billing cycle day (1-28)'), {
      target: { value: '15' },
    });
    fireEvent.change(within(dialog).getByLabelText('Credit limit, USD (optional)'), {
      target: { value: '1500.50' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add billing account' }));
    await waitFor(() => expect(window.location.pathname).toBe(`/billing-accounts/${NEW}`));
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(String(post?.[1]?.body)).toBe(
      '{"@type":"BssBillingAccount","name":"Olga Kuznetsova main","billCycleDay":15,' +
        '"currency":"USD","relatedParty":[{"@type":"RelatedPartyRefOrPartyRoleRef",' +
        `"role":"customer","partyOrPartyRole":{"id":"${C}","name":"Olga Kuznetsova",` +
        '"@type":"PartyRoleRef","@referredType":"Customer"}}],' +
        '"creditLimit":{"unit":"USD","value":1500.50}}',
    );
  });

  it('is not offered with a product, a charge, a transaction or a bill', async () => {
    backend(); // the default card has products, charges and transactions
    await open();
    await screen.findByText('Fiber 100');
    await screen.findByText('Transaction history');
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    expect(deleteButton()).toBeNull();
  });

  it.each([
    ['a charge', { [`GET ${INTERNAL}/charges?limit=20`]: () => json(CHARGES, { total: 2 }) }],
    [
      'a transaction',
      { [`GET ${INTERNAL}/transactions?limit=20`]: () => json(TRANSACTIONS, { total: 3 }) },
    ],
    [
      'a bill',
      {
        [billsUrl(A)]: () => json([billBody('b9', '2026-09-01', 10, 10, 'new')], { total: 1 }),
      },
    ],
    ['a product', { [`GET ${INTERNAL}/products`]: () => json(PRODUCTS, { total: 3 }) }],
  ])('is not offered with %s alone', async (_what, extra) => {
    backend({ ...EMPTY, ...extra });
    await open();
    await new Promise((resolve) => setTimeout(resolve, 30));
    await screen.findByText('Transaction history');
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    expect(deleteButton()).toBeNull();
  });

  it('is never offered for a prepaid account', async () => {
    backend(
      {
        ...EMPTY,
        'GET /tmf-api/prepayBalanceManagement/v4/bucket?partyAccount.id=aaaa1111-0000-4000-8000-0000000000a1&offset=0&limit=100':
          () => json([], { total: 0 }),
      },
      accountBody(A, { id: C, name: 'Olga Kuznetsova' }, { ratingType: 'prepaid' }),
    );
    await open();
    await new Promise((resolve) => setTimeout(resolve, 30));
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    expect(deleteButton()).toBeNull();
  });

  it('shows the 409 as close it instead and keeps the dialog', async () => {
    backend({ ...EMPTY, [DELETE_KEY]: () => tmfError(409, 'billingAccount has charges') });
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    await waitFor(() => expect(deleteButton()).toBeTruthy());
    fireEvent.click(deleteButton() as HTMLElement);
    const dialog = await screen.findByRole('dialog', { name: 'Delete billing account' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert.textContent).toContain('close it instead');
    expect(window.location.pathname).toBe(`/billing-accounts/${A}`);
  });

  // #499: an unanswered delete offers Refresh (the list), another refusal is shown as it is,
  // and a refused new account keeps what was typed
  const openDelete = async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    await waitFor(() => expect(deleteButton()).toBeTruthy());
    fireEvent.click(deleteButton() as HTMLElement);
    return screen.findByRole('dialog', { name: 'Delete billing account' });
  };

  it('offers Refresh after an unanswered delete, which opens the list', async () => {
    const { calls } = backend({
      ...EMPTY,
      [DELETE_KEY]: () => tmfError(504, 'Gateway Timeout'),
      [`GET ${LIST}`]: () => json([], { total: 0 }),
    });
    const dialog = await openDelete();
    expect(within(dialog).queryByRole('button', { name: 'Refresh' })).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));

    const alert = await within(dialog).findByRole('alert');
    expect(alert.textContent).toContain('Unsure whether it was saved: Refresh to check.');
    expect(alert.textContent).not.toContain('close it instead');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(window.location.pathname).toBe('/billing-accounts'));
    expect(await screen.findByText('Refreshed')).toBeTruthy();
    expect(deletes(calls)).toEqual([DELETE_KEY]);
  });

  it('shows another refusal as the server words it, with no Refresh', async () => {
    const { calls } = backend({
      ...EMPTY,
      [DELETE_KEY]: () => tmfError(403, 'operator may not delete accounts'),
    });
    const dialog = await openDelete();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));

    const alert = await within(dialog).findByRole('alert');
    expect(alert.textContent).toBe(`DELETE ${ACCOUNT_URL} → 403 operator may not delete accounts`);
    expect(within(dialog).queryByRole('button', { name: 'Refresh' })).toBeNull();
    expect(within(dialog).getByRole('button', { name: 'Delete' })).toHaveProperty(
      'disabled',
      false,
    );
    expect(window.location.pathname).toBe(`/billing-accounts/${A}`);
    expect(deletes(calls)).toEqual([DELETE_KEY]);
  });

  it('keeps the new account typed in after a refusal', async () => {
    const { fetchMock } = backend({
      ...EMPTY,
      'POST /tmf-api/accountManagement/v5/billingAccount': () =>
        tmfError(422, 'creditLimit exceeds the allowed maximum'),
    });
    await open();
    await screen.findByText('No active products');
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Add billing account' }));
    const dialog = await screen.findByRole('dialog', { name: 'Add billing account' });
    const day = within(dialog).getByLabelText('Billing cycle day (1-28)');
    const limit = within(dialog).getByLabelText('Credit limit, USD (optional)');
    fireEvent.change(day, { target: { value: '15' } });
    fireEvent.change(limit, { target: { value: '999999' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add billing account' }));

    expect(await within(dialog).findByText(/creditLimit exceeds the allowed maximum/)).toBeTruthy();
    expect(day).toHaveProperty('value', '15');
    expect(limit).toHaveProperty('value', '999999');
    expect(window.location.pathname).toBe(`/billing-accounts/${A}`);
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1);
  });
});

describe('Ledger subscriber header', () => {
  it('uses the account identity header and opens postpaid payment from More actions', async () => {
    backend();
    await open();
    const heading = screen.getByRole('heading', { name: 'Olga Kuznetsova' });
    expect(heading.closest('.bss-panel')).toBeNull();
    expect(screen.getByText('POSTPAID')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Add product' }).className).toContain('secondary');
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    expectUi('ui.subscriber.moreActions');
    expect(screen.queryByRole('menuitem', { name: 'Delete…' })).toBeNull();
    await waitFor(() =>
      expect(screen.getByRole('menuitem', { name: 'Record payment' })).toHaveProperty(
        'disabled',
        false,
      ),
    );
    fireEvent.click(screen.getByRole('menuitem', { name: 'Record payment' }));
    expect(await screen.findByRole('dialog', { name: 'Record payment' })).toBeTruthy();
  });
});

describe('Ledger subscriber tabs', () => {
  it.each(['#bills', '#unknown', '#balance', '#commands', ''])(
    'resolves the initial hash %s',
    async (hash) => {
      backend();
      await open(hash);
      expect(
        screen
          .getByRole('tab', { name: hash === '#bills' ? /^Bills/ : 'Overview' })
          .getAttribute('aria-selected'),
      ).toBe('true');
      expect(screen.getAllByRole('tabpanel')).toHaveLength(1);
      expectUi('ui.subscriber.tabs');
    },
  );

  it('moves every postpaid panel into its labelled pane, keeps loaders eager and reuses their data', async () => {
    const { calls } = backend();
    await open();
    await waitFor(() => expect(screen.getByRole('tab', { name: /^Payments 0$/ })).toBeTruthy());
    const before = [...calls];
    for (const [tab, marker] of [
      ['Bills', 'ui.subscriber.bills'],
      ['Payments', 'ui.subscriber.payments'],
      ['Charges', 'ui.subscriber.charges'],
      ['Transactions', 'ui.subscriber.transactions'],
      ['Account', 'ui.subscriber.account'],
    ]) {
      if (!tab || !marker) throw new Error('missing test case');
      selectTab(tab);
      const active = screen.getByRole('tabpanel');
      expect(active.querySelector(`[data-ui="${marker}"]`)).toBeTruthy();
      expect(window.location.hash).toBe(`#${tab.toLowerCase()}`);
      expectUi(marker);
    }
    expect(calls).toEqual(before);
    expect(screen.queryByRole('tab', { name: 'Balance actions' })).toBeNull();
    expect(screen.queryByRole('tab', { name: /^Commands/ })).toBeNull();
    selectTab('Overview');
    expect(screen.getByRole('tabpanel').querySelector('.subscriber-overview')).toBeTruthy();
  });

  it('counts loaded bills, payments plus refunds and caps history labels at 20+', async () => {
    backend({
      [`GET /tmf-api/payment/v4/payment?account.id=${A}&offset=0&limit=100`]: () =>
        json(
          [
            {
              id: 'pay',
              paymentDate: '2026-09-01T09:00:00Z',
              totalAmount: usd(1),
              paymentMethod: { name: 'Cash' },
              status: 'done',
            },
          ],
          { total: 1 },
        ),
      [`GET /tmf-api/payment/v4/refund?account.id=${A}&offset=0&limit=100`]: () =>
        json(
          [
            {
              id: 'ref',
              refundDate: '2026-09-01T09:00:00Z',
              totalAmount: usd(1),
              paymentMethod: { name: 'Cash' },
            },
          ],
          { total: 1 },
        ),
      [`GET ${INTERNAL}/charges?limit=20`]: () =>
        json(Array.from({ length: 20 }, (_, i) => ({ ...CHARGES[0], id: `charge-${i}` }))),
      [billsUrl(A)]: () => json([billBody('b1', '2026-09-01', 10, 10, 'new')], { total: 1 }),
    });
    await open();
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Payments 2' })).toBeTruthy());
    expect(screen.getByRole('tab', { name: 'Bills 1' })).toBeTruthy();
    expect(screen.getByRole('tab', { name: 'Charges 20+' })).toBeTruthy();
    expect(screen.getByRole('tab', { name: 'Transactions 3' })).toBeTruthy();
  });

  it('shows prepaid Balance actions and Commands and follows browser hash changes', async () => {
    backend(
      {
        [`GET /tmf-api/prepayBalanceManagement/v4/bucket?partyAccount.id=${A}&offset=0&limit=100`]:
          () =>
            json(
              [
                {
                  id: BUCKET,
                  remainingValue: { amount: 10, units: 'USD' },
                  reservedValue: { amount: 0, units: 'USD' },
                },
              ],
              { total: 1 },
            ),
      },
      { ...ACCOUNT, ratingType: 'prepaid' },
    );
    await open();
    selectTab('Balance actions');
    await waitFor(() =>
      expect(
        screen.getByRole('tabpanel').querySelector('[data-ui="ui.subscriber.prepaid.history"]'),
      ).toBeTruthy(),
    );
    selectTab('Commands');
    expect(
      within(screen.getByRole('tabpanel'))
        .getByRole('link', { name: 'Prepaid commands' })
        .getAttribute('href'),
    ).toBe(`/prepaid-commands?account=${A}`);
    window.history.replaceState(null, '', `#account`);
    fireEvent(window, new HashChangeEvent('hashchange'));
    expect(
      screen.getByRole('tabpanel').querySelector('[data-ui="ui.subscriber.account"]'),
    ).toBeTruthy();
  });
});

describe('same-day status Undo', () => {
  const products = (rows: object[]) => ({
    [`GET ${INTERNAL}/products`]: () => json(rows, { total: rows.length }),
  });
  const posts = (fetchMock: ReturnType<typeof stubFetch>['fetchMock']) =>
    fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST');
  const openMenu = (row: HTMLElement) =>
    fireEvent.click(within(row).getByRole('button', { name: 'Actions' }));
  it.each([
    ['suspended', 'Undo suspension', 'Resume…'],
    ['active', 'Undo resumption', 'Suspend…'],
  ])('cancels an applied %s change through its menu', async (status, label, opposite) => {
    const { fetchMock } = backend({
      ...products([
        product(P1, {
          status,
          undoableStatusChange: {
            date: '2026-10-05',
            status,
            productOrder: { id: 'ord-today' },
          },
        }),
      ]),
      [`POST /tmf-api/productOrderingManagement/v5/cancelProductOrder`]: () =>
        json({ id: 'k1', state: 'done', '@type': 'CancelProductOrder' }, { status: 201 }),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    const menu = productMenu(row);
    expect(within(menu).queryByRole('menuitem', { name: opposite })).toBeNull();
    const undo = within(menu).getByRole('menuitem', { name: label });
    expect(undo).toBe(expectUi('ui.subscriber.undoStatusChange'));
    fireEvent.click(undo);
    await screen.findByRole('status');
    expect(String(posts(fetchMock)[0]?.[1]?.body)).toBe(
      JSON.stringify({
        '@type': 'CancelProductOrder',
        productOrder: { id: 'ord-today', '@type': 'ProductOrderRef' },
      }),
    );
  });

  it('undoes a future suspension from its pending line', async () => {
    const { fetchMock } = backend({
      ...products([
        product(P1, {
          pendingChanges: [
            {
              kind: 'status',
              date: '2026-11-03',
              status: 'suspended',
              productOrder: { id: 'ord-future' },
            },
          ],
        }),
      ]),
      [`POST /tmf-api/productOrderingManagement/v5/cancelProductOrder`]: () =>
        json({ id: 'k1', state: 'done', '@type': 'CancelProductOrder' }, { status: 201 }),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    expect(within(row).getByText('Suspends on 2026-11-03')).toBeTruthy();
    fireEvent.click(within(row).getByRole('button', { name: 'Undo' }));
    await screen.findByRole('status');
    expect(String(posts(fetchMock)[0]?.[1]?.body)).toBe(
      JSON.stringify({
        '@type': 'CancelProductOrder',
        productOrder: { id: 'ord-future', '@type': 'ProductOrderRef' },
      }),
    );
  });
});
