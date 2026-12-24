import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, tmfError, type Handler } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import { accountBody } from '../../test/fixtures';
import {
  A,
  C,
  O1,
  P1,
  P2,
  ORDERS,
  INTERNAL,
  usd,
  product,
  backend,
  open,
  productMenu,
  productAction,
  productRow,
  BUCKET,
} from '../../test/subscriberCardKit';

describe('prepaid plans (#212)', () => {
  const ADDON = 'o0000009-0000-4000-8000-000000000009';
  const BUCKETS = `GET /tmf-api/prepayBalanceManagement/v4/bucket?partyAccount.id=${A}&offset=0&limit=100`;
  const FAILED = `GET /internal/v1/prepaid/command?billingAccount.id=${A}&state=failedTechnical&offset=0&limit=100`;
  const PREPAID = accountBody(
    A,
    { id: C, name: 'Olga Kuznetsova' },
    { ratingType: 'prepaid', accountBalance: [{ amount: usd(120), '@type': 'AccountBalance' }] },
  );
  const plan = product(P1, {
    offeringKind: 'plan',
    fundingSource: 'balanceThenCard',
    parentProduct: null,
    paidThrough: '2026-10-20',
    nextChargeDate: '2026-10-20',
    renewalHistory: [
      {
        authorizedAt: '2026-09-20T09:00:00Z',
        period: { start: '2026-09-20', end: '2026-10-20' },
        kind: 'renewal',
        amount: usd(12),
        tax: usd(2),
        appliedTax: [
          {
            taxCategory: 'sales_tax',
            taxRate: 7.25,
            taxAmount: usd(0.72),
            jurisdiction: 'CA state',
          },
          {
            taxCategory: 'federal_usf',
            taxRate: 3,
            taxAmount: usd(0.3),
            jurisdiction: 'US federal',
          },
          {
            taxCategory: 'prepaid_wireless_e911',
            taxRate: 0,
            taxAmount: usd(0.98),
            jurisdiction: 'CA state',
          },
        ],
        discount: null,
        fundedBy: 'card',
        bill: { id: 'b0000001-0000-4000-8000-000000000001' },
      },
    ],
  });
  const pack = product(P2, {
    offeringKind: 'addOn',
    fundingSource: 'balance',
    parentProduct: { id: 'abcd1234-0000-4000-8000-0000000000ff', href: '/p' },
    terminationDate: '2026-10-20',
    price: null,
    nextChargeDate: null,
    productOffering: { id: ADDON, name: 'Extra 2 GB', code: null },
  });
  const quote = {
    billingAccount: { id: A },
    productOffering: { id: ADDON, name: 'Extra 2 GB' },
    startDate: '2026-10-01',
    period: { start: '2026-10-01', end: '2026-10-02' },
    cyclePeriod: { start: '2026-10-01', end: '2026-10-02' },
    billableDays: 1,
    periodDays: 1,
    prorated: false,
    price: usd(0),
    amount: usd(4.8),
    chargeRunDate: '2026-10-01',
    billDate: '2026-10-01',
    next: null,
    balance: usd(3),
    balanceAfter: usd(-1.8),
    creditLimit: null,
    exceedsCreditLimit: true,
    required: usd(4.8),
    available: usd(3),
    shortfall: usd(1.8),
    fees: [{ name: 'Extra 2 GB', amount: usd(4), tax: usd(0.8), gross: usd(4.8) }],
  };
  // the quote names the plan the add-on is for: it then gives the add-on's end (#383)
  const QUOTE = `GET ${INTERNAL}/firstCharge?productOffering.id=${ADDON}&startDate=2026-10-01&parentProduct.id=${P1}`;
  const routes = (extra: Record<string, Handler> = {}) =>
    backend(
      {
        [BUCKETS]: () =>
          json(
            [
              {
                id: BUCKET,
                remainingValue: { amount: 120, units: 'USD' },
                reservedValue: { amount: 0, units: 'USD' },
              },
            ],
            { total: 1 },
          ),
        [FAILED]: () => json([], { total: 0 }),
        [`GET ${INTERNAL}/products`]: () => json([plan, pack], { total: 2 }),
        'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100':
          () =>
            json(
              [
                { id: O1, name: 'Plan 10', '@type': 'ProductOffering' },
                {
                  id: ADDON,
                  name: 'Extra 2 GB',
                  productOfferingCharacteristic: [
                    {
                      name: 'offeringKind',
                      characteristicValueSpecification: [{ value: 'addOn' }],
                    },
                  ],
                  '@type': 'ProductOffering',
                },
              ],
              { total: 2 },
            ),
        ...extra,
      },
      PREPAID,
    );

  it('shows the kind, funding source, add-on parent and end date, and the renewal history', async () => {
    routes();
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    expect(within(row).getByText(/Plan · Renews from the balance, then the default card/)).toBe(
      expectUi('ui.subscriber.planFacts'),
    );
    expect(within(row).getByText(/on 2026-10-20/)).toBeTruthy();
    const addOn = productRow('Extra 2 GB');
    expect(within(addOn).getByText(/Add-on · plan PRD-ABCD1234 · ends 2026-10-20/)).toBeTruthy();
    fireEvent.click(within(row).getByRole('button', { name: /renewal history \(1\)/ }));
    const table = within(row).getByRole('table', { name: 'Renewal history' });
    expect(expectUi('ui.subscriber.renewalHistory').contains(table)).toBe(true);
    expect(table.textContent).toContain('2026-09-20 – 2026-10-20');
    expect(table.textContent).toContain('Card');
    expect(table.textContent).toContain('12.00 USD');
    // #207: each tax line with its jurisdiction; a fixed fee shows no rate
    const taxes = within(table).getByRole('table', { name: 'Tax lines' });
    const lines = within(taxes)
      .getAllByRole('row')
      .slice(1)
      .map((r) => Array.from(r.querySelectorAll('td')).map((c) => c.textContent));
    expect(lines).toEqual([
      ['Sales tax', 'CA state', '7.25%', '0.72'],
      ['Federal USF', 'US federal', '3%', '0.30'],
      ['Prepaid wireless E911', 'CA state', '—', '0.98'],
    ]);
  });

  it('shows the multi-line discount of an interval in the renewal history (#380)', async () => {
    const [first] = (plan as unknown as { renewalHistory: Record<string, unknown>[] })
      .renewalHistory;
    const tiered = {
      ...plan,
      renewalHistory: [
        {
          ...first,
          amount: usd(30),
          discount: { amount: usd(5), productOfferingPrice: { id: 'tier-2' } },
        },
        { ...first, kind: 'purchase', authorizedAt: '2026-08-20T09:00:00Z' },
      ],
    };
    routes({ [`GET ${INTERNAL}/products`]: () => json([tiered, pack], { total: 2 }) });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    fireEvent.click(within(row).getByRole('button', { name: /renewal history \(2\)/ }));
    const table = within(row).getByRole('table', { name: 'Renewal history' });
    const discounts = within(table).getAllByText('Multi-line −$5.00');
    expect(discounts).toHaveLength(1);
    expect(discounts[0]).toBe(expectUi('ui.subscriber.multiLineDiscount'));
    expect(discounts[0]?.closest('td')?.textContent).toBe('30.00 USD Multi-line −$5.00');
  });

  it('offers Buy add-on on a plan only, quotes the fee and orders the add item', async () => {
    const { fetchMock } = routes({
      [QUOTE]: () => json(quote),
      [`POST ${ORDERS}`]: () =>
        json({ id: 'o1', state: 'completed', '@type': 'ProductOrder' }, { status: 201 }),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    expect(productAction(row, 'Buy add-on…')).toBe(expectUi('ui.subscriber.buyAddOnItem'));
    const packRow = productRow('Extra 2 GB');
    fireEvent.click(within(packRow).getByRole('button', { name: 'Actions' }));
    expect(
      within(productMenu(packRow)).queryByRole('menuitem', { name: 'Buy add-on…' }),
    ).toBeNull();
    fireEvent.click(productAction(row, 'Buy add-on…'));
    const dialog = await screen.findByRole('dialog', { name: /Buy add-on/ });
    expect(dialog).toBe(expectUi('ui.subscriber.buyAddOn'));
    // only the add-on offering is listed, not the plan
    const radios = await within(dialog).findAllByRole('radio');
    expect(radios).toHaveLength(1);
    fireEvent.click(radios[0] as HTMLElement);
    expect((await within(dialog).findByTestId('addon-required')).textContent).toContain('4.80 USD');
    expect(within(dialog).getByText(/4\.00 \+ tax 0\.80 = 4\.80 USD/)).toBeTruthy();
    expect(within(dialog).getByText(/Insufficient funds: top up at least 1\.80/)).toBeTruthy();
    expect(expectUi('ui.subscriber.buyAddOn.quote').textContent).toContain('4.80 USD');
    expect(dialog.contains(expectUi('ui.subscriber.buyAddOn.topUp'))).toBe(true);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Buy add-on' }));
    await screen.findByRole('status');
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({
      '@type': 'ProductOrder',
      billingAccount: { id: A, '@type': 'BillingAccountRef' },
      productOrderItem: [
        {
          '@type': 'ProductOrderItem',
          id: '1',
          action: 'add',
          productOffering: { id: ADDON, '@type': 'ProductOfferingRef' },
          product: {
            '@type': 'ProductRefOrValue',
            productRelationship: [
              { '@type': 'ProductRelationship', relationshipType: 'addOn', id: P1 },
            ],
          },
        },
      ],
    });
  });

  it('quotes a pass with its length and end date (#383)', async () => {
    routes({
      [QUOTE]: () =>
        json({
          ...quote,
          addOn: {
            parentProduct: { id: P1, href: '/p1' },
            passDays: 7,
            endDate: '2026-10-08',
          },
        }),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    fireEvent.click(productAction(row, 'Buy add-on…'));
    const dialog = await screen.findByRole('dialog', { name: /Buy add-on/ });
    fireEvent.click((await within(dialog).findAllByRole('radio'))[0] as HTMLElement);
    await within(dialog).findByTestId('addon-required');
    const end = expectUi('ui.subscriber.buyAddOn.passEnd');
    expect(expectUi('ui.subscriber.buyAddOn.quote').contains(end)).toBe(true);
    expect(end.textContent).toBe('Pass length7-day · ends 2026-10-08');
  });

  it('quotes an add-on without a pass length as lasting the plan period (#383)', async () => {
    routes({
      [QUOTE]: () =>
        json({
          ...quote,
          addOn: { parentProduct: { id: P1, href: '/p1' }, passDays: null, endDate: '2026-10-20' },
        }),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    fireEvent.click(productAction(row, 'Buy add-on…'));
    const dialog = await screen.findByRole('dialog', { name: /Buy add-on/ });
    fireEvent.click((await within(dialog).findAllByRole('radio'))[0] as HTMLElement);
    await within(dialog).findByTestId('addon-required');
    expect(expectUi('ui.subscriber.buyAddOn.passEnd').textContent).toBe(
      'Laststhe plan period · ends 2026-10-20',
    );
  });

  it("lists a plan's live passes with their end dates, not a plain pack (#383)", async () => {
    // a hexadecimal plan id: the add-on rows show it shortened
    const PLAN = 'abcd1234-0000-4000-8000-0000000000ff';
    const owner = { ...plan, id: PLAN };
    const roam = product('p0000003-0000-4000-8000-000000000003', {
      offeringKind: 'addOn',
      fundingSource: 'balance',
      parentProduct: { id: PLAN, href: '/p1' },
      passDays: 7,
      startDate: '2026-09-28',
      terminationDate: '2026-10-05',
      price: null,
      nextChargeDate: null,
      productOffering: { id: 'o-roam', name: 'Roam 7 days', code: null },
    });
    const ended = product('p0000004-0000-4000-8000-000000000004', {
      offeringKind: 'addOn',
      fundingSource: 'balance',
      parentProduct: { id: PLAN, href: '/p1' },
      passDays: 1,
      startDate: '2026-09-29',
      terminationDate: '2026-10-01',
      price: null,
      nextChargeDate: null,
      productOffering: { id: 'o-day', name: 'Roam 1 day', code: null },
    });
    const ownPack = { ...pack, parentProduct: { id: PLAN, href: '/p1' }, passDays: null };
    routes({
      [`GET ${INTERNAL}/products`]: () => json([owner, ownPack, roam, ended], { total: 4 }),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    const passes = within(row).getByText(/Live passes/);
    expect(passes).toBe(expectUi('ui.subscriber.passes'));
    expect(passes.textContent).toBe('Live passes: Roam 7 days (7-day) ends 2026-10-05');
    expect(within(productRow('Roam 7 days')).getByText(/Add-on · 7-day pass · plan/)).toBeTruthy();
    expect(within(productRow('Extra 2 GB')).queryByText(/Live passes/)).toBeNull();
  });

  it('shows the readable reason when the server rejects the add-on', async () => {
    routes({
      [QUOTE]: () => json(quote),
      [`POST ${ORDERS}`]: () =>
        json(
          {
            id: 'o1',
            state: 'rejected',
            productOrderErrorMessage: [{ code: 'addOnParentNotActive', reason: 'raw' }],
            '@type': 'ProductOrder',
          },
          { status: 201 },
        ),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    fireEvent.click(productAction(row, 'Buy add-on…'));
    const dialog = await screen.findByRole('dialog', { name: /Buy add-on/ });
    fireEvent.click((await within(dialog).findAllByRole('radio'))[0] as HTMLElement);
    await within(dialog).findByTestId('addon-required');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Buy add-on' }));
    expect(await within(dialog).findByText(/no paid period running today/)).toBeTruthy();
  });

  // #487: Top up from Buy add-on closes it and opens Top up with the shortfall; Escape
  // closes Buy add-on without an order
  it('tops up the add-on shortfall in place of the purchase, or closes without ordering', async () => {
    const { fetchMock } = routes({ [QUOTE]: () => json(quote) });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    fireEvent.click(productAction(row, 'Buy add-on…'));
    expect(await screen.findByRole('dialog', { name: /Buy add-on/ })).toBeTruthy();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();

    fireEvent.click(productAction(row, 'Buy add-on…'));
    const dialog = await screen.findByRole('dialog', { name: /Buy add-on/ });
    fireEvent.click((await within(dialog).findAllByRole('radio'))[0] as HTMLElement);
    await within(dialog).findByTestId('addon-required');
    expect(expectUi('ui.subscriber.buyAddOn.topUp').textContent).toBe('Top up 1.80');
    fireEvent.click(expectUi('ui.subscriber.buyAddOn.topUp'));
    const form = await screen.findByRole('dialog', { name: 'Top up' });
    expect(within(form).getByLabelText('Amount')).toHaveProperty('value', '1.80');
    expect(screen.queryByRole('dialog', { name: /Buy add-on/ })).toBeNull();
    expect(
      fetchMock.mock.calls.filter(([, init]) => init?.method && init.method !== 'GET'),
    ).toEqual([]);
  });

  // #499: an add-on the worker completes later, a refusal, an unanswered order, a busy
  // dialog and the keyboard pick
  const buyAddOn = async () => {
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    fireEvent.click(productAction(row, 'Buy add-on…'));
    return screen.findByRole('dialog', { name: /Buy add-on/ });
  };
  const nonGets = (calls: [RequestInfo | URL, (RequestInit | undefined)?][]) =>
    calls.filter(([, init]) => init?.method && init.method !== 'GET');

  it('picks an add-on with the keyboard and follows an order the worker completes', async () => {
    const { fetchMock } = routes({
      [QUOTE]: () => json(quote),
      [`POST ${ORDERS}`]: () =>
        json({ id: 'o1', state: 'inProgress', '@type': 'ProductOrder' }, { status: 201 }),
      'GET /internal/v1/prepaid/command/o1': () => new Promise<Response>(() => {}),
    });
    const dialog = await buyAddOn();
    const radio = (await within(dialog).findAllByRole('radio'))[0] as HTMLElement;
    fireEvent.keyDown(radio, { key: 'Tab' });
    expect(radio.getAttribute('aria-checked')).toBe('false');
    fireEvent.keyDown(radio, { key: ' ' });
    expect(radio.getAttribute('aria-checked')).toBe('true');
    fireEvent.keyDown(radio, { key: 'Enter' });
    expect(radio.getAttribute('aria-checked')).toBe('true');
    await within(dialog).findByTestId('addon-required');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Buy add-on' }));

    expect(
      await screen.findByText('Extra 2 GB accepted for Mobile L, the billing worker completes it'),
    ).toBeTruthy();
    expect(screen.queryByRole('dialog', { name: /Buy add-on/ })).toBeNull();
    expect(
      await screen.findByText('Add-on Extra 2 GB for Mobile L accepted, checking…'),
    ).toBeTruthy();
    expect(nonGets(fetchMock.mock.calls)).toHaveLength(1);
  });

  it('keeps the pick after a refused order, and ignores Escape while the order is sent', async () => {
    let answer: (response: Response) => void = () => undefined;
    const { fetchMock } = routes({
      [QUOTE]: () => json(quote),
      [`POST ${ORDERS}`]: () =>
        new Promise<Response>((resolve) => {
          answer = resolve;
        }),
    });
    const dialog = await buyAddOn();
    const radio = (await within(dialog).findAllByRole('radio'))[0] as HTMLElement;
    fireEvent.click(radio);
    await within(dialog).findByTestId('addon-required');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Buy add-on' }));
    await waitFor(() => expect(nonGets(fetchMock.mock.calls)).toHaveLength(1));

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.getByRole('dialog', { name: /Buy add-on/ })).toBe(dialog);
    answer(tmfError(422, 'add-on not allowed on this plan'));

    expect(await within(dialog).findByText(/add-on not allowed on this plan/)).toBeTruthy();
    expect(within(dialog).getByText('Refused.')).toBeTruthy();
    expect(radio.getAttribute('aria-checked')).toBe('true');
    expect(within(dialog).getByRole('button', { name: 'Buy add-on' })).toHaveProperty(
      'disabled',
      false,
    );
    expect(nonGets(fetchMock.mock.calls)).toHaveLength(1);
  });

  it('offers only Refresh after an unanswered order, which closes and reloads the card', async () => {
    let productLoads = 0;
    const { fetchMock } = routes({
      [QUOTE]: () => json(quote),
      [`POST ${ORDERS}`]: () => tmfError(503, 'Service Unavailable'),
      [`GET ${INTERNAL}/products`]: () => {
        productLoads += 1;
        return json([plan, pack], { total: 2 });
      },
    });
    const dialog = await buyAddOn();
    fireEvent.click((await within(dialog).findAllByRole('radio'))[0] as HTMLElement);
    await within(dialog).findByTestId('addon-required');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Buy add-on' }));

    expect(await within(dialog).findByText('Unsure whether it was saved.')).toBeTruthy();
    expect(within(dialog).queryByRole('button', { name: 'Buy add-on' })).toBeNull();
    const loads = productLoads;
    fireEvent.click(within(dialog).getByRole('button', { name: 'Refresh' }));

    expect(screen.queryByRole('dialog', { name: /Buy add-on/ })).toBeNull();
    await waitFor(() => expect(productLoads).toBeGreaterThan(loads));
    expect(nonGets(fetchMock.mock.calls)).toHaveLength(1);
  });
});
