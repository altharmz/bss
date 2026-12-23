import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, tmfError } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import {
  A,
  O1,
  P1,
  P2,
  INTERNAL,
  usd,
  ACCOUNT,
  product,
  CHARGES,
  TRANSACTIONS,
  backend,
  open,
  selectTab,
  productMenu,
  productAction,
  panel,
  productRow,
} from '../../test/subscriberCardKit';

describe('product lifecycle projection', () => {
  it.each([
    ['active', null, null],
    ['grace', { action: 'suspend', date: '2026-10-08' }, 'Suspend on 2026-10-08'],
    ['suspended', { action: 'deactivate', date: '2026-11-07' }, 'Deactivate on 2026-11-07'],
  ])(
    'shows server lifecycle %s and its next action/date',
    async (state, nextTransition, caption) => {
      backend({
        [`GET ${INTERNAL}/products`]: () =>
          json([
            product(P1, {
              lifecycle: { state, nextTransition },
              suspensionCause: state === 'suspended' ? 'lifecycle' : null,
            }),
          ]),
      });
      await open();
      expect(await screen.findByText(`Lifecycle: ${state}`, { exact: false })).toBeTruthy();
      expectUi('ui.subscriber.productLifecycle');
      if (caption) expect(screen.getByText(caption, { exact: false })).toBeTruthy();
      else expect(screen.queryByText(/Suspend on|Deactivate on/)).toBeNull();
      if (state === 'suspended') {
        expect(screen.getByText('Suspension: lifecycle')).toBeTruthy();
        expectUi('ui.subscriber.lifecycleSuspension');
      }
    },
  );

  it('omits lifecycle for null and absent projections', async () => {
    backend({
      [`GET ${INTERNAL}/products`]: () => json([product(P1, { lifecycle: null }), product(P2, {})]),
    });
    await open();
    await screen.findAllByText('MOB-L · Mobile Voice & Data');
    expect(screen.queryByText(/Lifecycle:/)).toBeNull();
  });
});

describe('Ledger compact products', () => {
  it('uses separate product/status/since columns and one ellipsis menu', async () => {
    backend();
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    expect(row.querySelector('.bss-row')?.className).toContain('density-compact');
    expect(screen.getByRole('columnheader', { name: 'Product' })).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Number' })).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Since' })).toBeTruthy();
    expect(within(row).getByText('Active').closest('[role="cell"]')).not.toBe(
      within(row).getByText('Mobile L').closest('[role="cell"]'),
    );
    expect(within(row).queryByRole('button', { name: 'Deactivate' })).toBeNull();
    const trigger = within(row).getByRole('button', { name: 'Actions' });
    expect(trigger.textContent).not.toContain('Actions');
    fireEvent.click(trigger);
    expect(within(productMenu(row)).getByRole('menuitem', { name: 'Deactivate' })).toBeTruthy();
    expect(
      within(productMenu(row)).getByRole('menuitem', { name: 'Subscriber number' }),
    ).toBeTruthy();
    expect(screen.queryByText('In progress')).toBeNull();
  });
});

describe('Ledger recent activity', () => {
  it('reuses the first eight loaded movements with signed amounts and balance after', async () => {
    const movements = Array.from({ length: 20 }, (_, i) => ({
      ...TRANSACTIONS[0],
      id: `movement-${i}`,
      note: `Movement ${i}`,
      amount: usd(i === 0 ? -1 : 2),
      balanceAfter: usd(100 - i),
    }));
    const api = backend({
      [`GET ${INTERNAL}/transactions?limit=20`]: () => json(movements, { total: 20 }),
    });
    await open();
    const rail = screen.getByRole('complementary', { name: 'Recent activity' });
    expect(expectUi('ui.subscriber.activity')).toBe(rail);
    await within(rail).findByText('Movement 0');
    expect(within(rail).getAllByRole('listitem')).toHaveLength(8);
    expect(within(rail).getByText('Movement 7')).toBeTruthy();
    expect(within(rail).queryByText('Movement 8')).toBeNull();
    const first = within(rail).getAllByRole('listitem')[0];
    if (!first) throw new Error('Expected a first activity movement');
    expect(within(first).getByText('−1.00')).toBeTruthy();
    expect(within(first).getByText('100.00')).toBeTruthy();
    expect(within(first).getByText('2026-12-20')).toBeTruthy();
    expect(within(rail).getAllByText('+2.00')).toHaveLength(7);
    const calls = [...api.calls];
    fireEvent.click(within(rail).getByRole('link', { name: 'All transactions' }));
    expect(window.location.hash).toBe('#transactions');
    expect(
      screen.getByRole('tab', { name: 'Transactions 20+' }).getAttribute('aria-selected'),
    ).toBe('true');
    expect(await screen.findByRole('heading', { name: 'Transaction history' })).toBeTruthy();
    expect(api.calls).toEqual(calls);
    expect(rail.textContent).not.toContain('Holds change Reserved');
  });

  it('shows a payment method label, not its code, in the rail and the transactions table', async () => {
    backend({
      [`GET ${INTERNAL}/transactions?limit=20`]: () =>
        json([{ ...TRANSACTIONS[1], note: 'cash' }], { total: 1 }),
    });
    await open();
    const rail = screen.getByRole('complementary', { name: 'Recent activity' });
    await within(rail).findByText('Cash');
    expect(rail.textContent).not.toContain('cash');
  });

  it('shows an empty rail and explains prepaid ledger movements', async () => {
    backend(
      {
        [`GET ${INTERNAL}/transactions?limit=20`]: () => json([], { total: 0 }),
        [`GET /tmf-api/prepayBalanceManagement/v4/bucket?partyAccount.id=${A}&offset=0&limit=100`]:
          () => json([], { total: 0 }),
      },
      { ...ACCOUNT, ratingType: 'prepaid' },
    );
    await open();
    const rail = screen.getByRole('complementary', { name: 'Recent activity' });
    expect(await within(rail).findByText('No movements yet.')).toBeTruthy();
    expect(
      within(rail).getByText(
        'Ledger balance after each movement. Holds change Reserved, not Ledger.',
      ),
    ).toBeTruthy();
  });
});

describe('subscriber card', () => {
  it.each([
    [-500.01, 500, 'Over by 0.01'],
    [-500, 500, null],
    [-499.99, 500, null],
    [-1, null, null],
  ])('shows the postpaid over-limit boundary for %s and %s', async (amount, limit, caption) => {
    backend(
      {},
      {
        ...ACCOUNT,
        accountBalance: [
          { balanceType: 'currentBalance', amount: usd(amount), '@type': 'AccountBalance' },
        ],
        creditLimit: limit === null ? null : usd(limit),
      },
    );
    await open();
    const strip = expectUi('ui.subscriber.moneyStrip');
    if (caption) expect(within(strip).getByText(caption)).toBeTruthy();
    else expect(within(strip).queryByText(/^Over by/)).toBeNull();
    expect(within(strip).getByText('next bill 2026-10-28')).toBeTruthy();
    expect(within(strip).getByRole('button', { name: 'Record payment' }).className).toContain(
      'primary',
    );
    expect(within(strip).queryByText('Reserved')).toBeNull();
  });
  it('renders the account summary as definition pairs and retains the financial-account link', async () => {
    backend(
      {},
      {
        ...ACCOUNT,
        financialAccount: {
          id: 'fa',
          name: 'Receivables',
          '@type': 'FinancialAccountRef',
          '@referredType': 'FinancialAccount',
        },
      },
    );
    await open();
    selectTab('Account');
    const summary = expectUi('ui.subscriber.account');
    expect(summary.querySelector('dl')?.className).toBe('bss-key-value');
    expect(Array.from(summary.querySelectorAll('dt')).map((el) => el.textContent)).toEqual([
      'Currency',
      'Billing cycle day',
      'Next cycle',
      'Credit limit',
      'Available incl. credit',
      'Due on bills',
      'Unused credit',
      'Financial account',
    ]);
    expect(within(summary).getByRole('link', { name: 'Receivables' }).getAttribute('href')).toBe(
      '/financial-accounts',
    );
  });
  it('links the account to its orders', async () => {
    backend({}, ACCOUNT);
    await open();
    const link = expectUi('ui.subscriber.orders');
    expect(link.getAttribute('href')).toBe(`/orders?account=${ACCOUNT.id}&state=all`);
  });
  it('links the account to its financial account', async () => {
    backend(
      {},
      {
        ...ACCOUNT,
        financialAccount: {
          id: 'f0000001-0000-4000-8000-000000000001',
          name: 'Group receivables',
          '@type': 'FinancialAccountRef',
          '@referredType': 'FinancialAccount',
        },
      },
    );
    await open();
    const link = within(expectUi('ui.subscriber.financialAccount')).getByRole('link', {
      name: 'Group receivables',
    });
    expect(link.getAttribute('href')).toBe('/financial-accounts');
  });
  it('shows no financial account when the account has none', async () => {
    backend();
    await open();
    expect(document.querySelector('[data-ui="ui.subscriber.financialAccount"]')).toBeNull();
  });
  it('shows the account: state, ids, customer status and the KPIs', async () => {
    backend();
    await open();
    const heading = screen.getByRole('heading', { name: /Olga Kuznetsova/ });
    expectUi('ui.subscriber.card');
    expect(within(heading.parentElement as HTMLElement).getByText('Active').className).toContain(
      'status-pill',
    );
    expect(screen.getByText('CCCC2222')).toBeTruthy(); // subscriber no.
    expect(screen.getAllByText('BA-AAAA1111').length).toBeGreaterThan(0);
    expect(
      await screen.findByText('Active', { selector: '.subscriber-meta .status-pill' }),
    ).toBeTruthy();

    const strip = expectUi('ui.subscriber.moneyStrip');
    const balance = within(strip).getByText('−5,784.19');
    expect(balance.closest('.bss-amount')?.className).toContain('negative');
    expect(within(strip).getByText('In arrears')).toBeTruthy();
    const kpis = expectUi('ui.subscriber.account');
    expect(within(kpis).getByText('USD')).toBeTruthy();
    expect(within(kpis).getByText('Day 28')).toBeTruthy();
    expect(within(kpis).getByText('2026-10-28')).toBeTruthy();
    expect(within(kpis).getByText('500.00')).toBeTruthy();
    // available incl. credit = -5,784.19 + 500.00
    expect(within(kpis).getByText('−5,284.19').closest('.bss-amount')?.className).toContain(
      'negative',
    );
    // breadcrumbs end in the customer's name
    const crumbs = screen.getByRole('navigation', { name: 'Breadcrumbs' });
    expect(await within(crumbs).findByText('Olga Kuznetsova')).toBeTruthy();
  });
  it('cannot add products to a suspended account', async () => {
    backend({}, { ...ACCOUNT, state: 'Suspended' });
    await open();
    const add = screen.getByRole('button', { name: 'Add product' }) as HTMLButtonElement;
    expect(add.disabled).toBe(true);
    expect(screen.getByText('Unavailable for suspended accounts')).toBeTruthy();
  });
  it('lists products with code, specification, next charge, price and their status', async () => {
    backend();
    await open();
    const active = await waitFor(() => productRow('Mobile L'));
    expect(within(active).getByText('MOB-L · Mobile Voice & Data')).toBeTruthy();
    expect(within(active).getByText('2026-10-28')).toBeTruthy();
    expect(within(active).getByText('1,290.00')).toBeTruthy();
    expect(within(active).getByText('/ mo')).toBeTruthy();
    expect(productAction(active, 'Deactivate')).toBeTruthy();

    const ending = productRow('Fiber 100');
    expect(within(ending).getByText('Home Internet')).toBeTruthy(); // no code: spec only
    expect(within(ending).queryByRole('button', { name: 'Deactivate' })).toBeNull();
    expect(within(ending).getByText('—')).toBeTruthy(); // no next charge
  });
  // #617: a dated label ("starts 2026-10-06", ~125 px) ran out of the 100 px Status column
  // into Since. The pill says one short word; the dates are in the Since cell.
  it('shows Pending and Ending pills and puts the start and end dates in Since', async () => {
    backend();
    await open();
    const ending = await waitFor(() => productRow('Fiber 100'));
    const endingPill = ending.querySelector('.status-pill') as HTMLElement;
    expect(endingPill.textContent).toBe('Ending');
    expect(endingPill.title).toBe('Ending (pendingTerminate)');
    const endingSince = ending.querySelector('[data-col="activated"]') as HTMLElement;
    expect(endingSince.querySelector('.subscriber-product-next')?.textContent).toBe(
      'Ends 2026-10-13',
    );

    const pill = await screen.findByText('Pending', { selector: '.status-pill' });
    expect(pill.title).toBe('Pending (created)');
    const pending = pill.closest('[role="row"]') as HTMLElement;
    const since = pending.querySelector('[data-col="activated"]') as HTMLElement;
    expect(
      [...since.querySelectorAll('.subscriber-product-next')].map((el) => el.textContent),
    ).toEqual(['Starts 2026-10-06', 'Next charge 2026-10-06']);
    expect(screen.queryByText(/^(starts|ends) 2026-/)).toBeNull();
  });

  it('shows the charge history with periods, proration and signs', async () => {
    backend();
    await open();
    const charges = panel('Charge history');
    expect(await within(charges).findByText('2026-12-20 – 2026-12-31')).toBeTruthy(); // inclusive
    const days = within(charges).getByText('12 of 31');
    expect(days.className).toBe('bss-prorated');
    expect(within(charges).getByText('−116.13')).toBeTruthy();
    expect(within(charges).getAllByText('—').length).toBe(1); // the full-period charge
  });
  it('shows transactions signed, with the balance after each', async () => {
    backend();
    await open();
    const tx = panel('Transaction history');
    expect(await within(tx).findByText('+116.13')).toBeTruthy();
    expect(within(tx).getByText('+116.13').parentElement?.className).not.toContain('positive');
    expect(within(tx).getAllByText('−300.00')).toHaveLength(2); // amount and balance after
    expect(within(tx).getByText('−83.87')).toBeTruthy();
    expect(within(tx).getByText('Refund')).toBeTruthy();
    expect(within(tx).getByText('Bank card')).toBeTruthy();
  });
  it('shows the usage-price name in rated charges and transactions', async () => {
    backend({
      [`GET ${INTERNAL}/charges?limit=20`]: () =>
        json(
          [
            {
              ...CHARGES[1],
              productOffering: { id: O1, name: 'Metered data usage' },
            },
          ],
          { total: 1 },
        ),
      [`GET ${INTERNAL}/transactions?limit=20`]: () =>
        json([{ ...TRANSACTIONS[2], note: 'Metered data usage' }], { total: 1 }),
    });
    await open();
    expect(await within(panel('Charge history')).findByText('Metered data usage')).toBeTruthy();
    expect(
      await within(panel('Transaction history')).findByText('Metered data usage'),
    ).toBeTruthy();
  });
  it('shows a failing panel without taking the card down', async () => {
    backend({ [`GET ${INTERNAL}/charges?limit=20`]: () => tmfError(500, 'Internal Server Error') });
    await open();
    expect(await within(panel('Charge history')).findByText('Failed to load charges')).toBeTruthy();
    expect(await within(panel('Transaction history')).findByText('+116.13')).toBeTruthy();
  });
});
