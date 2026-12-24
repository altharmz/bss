import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { json, pending, type Handler } from '../../test/fetch';
import { NUMBERS } from '../../api/numbers';
import { expectUi } from '../../test/expectUi';
import { accountBody } from '../../test/fixtures';
import {
  A,
  C,
  O2,
  P1,
  ORDERS,
  INTERNAL,
  usd,
  FIRST_CHARGE,
  backend,
  open,
  productAction,
  productRow,
  BUCKET,
} from '../../test/subscriberCardKit';

describe('prepaid first-charge preview in Add product', () => {
  const PREPAY = '/tmf-api/prepayBalanceManagement/v4';
  const BUCKETS = `GET ${PREPAY}/bucket?partyAccount.id=${A}&offset=0&limit=100`;
  const PREPAID = accountBody(
    A,
    { id: C, name: 'Olga Kuznetsova' },
    { ratingType: 'prepaid', accountBalance: [{ amount: usd(120), '@type': 'AccountBalance' }] },
  );
  const OFFER = {
    id: O2,
    name: 'Fiber 100',
    externalIdentifier: [{ id: 'NET-100', externalIdentifierType: 'offeringCode' }],
    productSpecification: { name: 'Home Internet' },
    productOfferingPrice: [{ id: 'pr2' }],
  };
  const firstCharge = (over: Record<string, unknown> = {}) => ({
    ...FIRST_CHARGE,
    period: { start: '2026-10-01', end: '2026-11-01' },
    prorated: false,
    billableDays: 31,
    periodDays: 31,
    amount: usd(780),
    next: null,
    balance: usd(120),
    balanceAfter: usd(-660),
    creditLimit: null,
    exceedsCreditLimit: true,
    required: usd(780),
    available: usd(120),
    shortfall: usd(660),
    ...over,
  });
  const urlOf = (start: string) =>
    `GET ${INTERNAL}/firstCharge?productOffering.id=${O2}&startDate=${start}`;

  function stubbed(routes: Record<string, Handler>) {
    return backend(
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
        'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100':
          () => json([OFFER], { total: 1 }),
        'GET /tmf-api/productCatalogManagement/v5/productOfferingPrice?priceType=recurring&offset=0&limit=100':
          () =>
            json(
              [
                {
                  id: 'pr2',
                  price: usd(650),
                  validFor: { startDateTime: '2026-06-01T21:00:00Z' },
                },
              ],
              { total: 1 },
            ),
        ...routes,
      },
      PREPAID,
    );
  }

  async function chooseOffering() {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Add product' }));
    const dialog = screen.getByRole('dialog', { name: 'Add product' });
    fireEvent.click((await within(dialog).findAllByRole('radio'))[0] as HTMLElement);
    return dialog;
  }

  it('shows the multi-line discount of the quote (#380)', async () => {
    stubbed({
      [urlOf('2026-10-01')]: () =>
        json(
          firstCharge({
            discount: { amount: usd(5), productOfferingPrice: { id: 'tier-2' } },
          }),
        ),
    });
    const dialog = await chooseOffering();
    await within(dialog).findByTestId('prepaid-required');
    const box = expectUi('ui.addProduct.prepaidPreview');
    expect(within(box).getByText('Multi-line −$5.00')).toBe(
      expectUi('ui.subscriber.multiLineDiscount'),
    );
    expect(box.textContent).toContain('Discount');
  });

  it('shows the percentage discount of the quote beside the multi-line one (#577)', async () => {
    stubbed({
      [urlOf('2026-10-01')]: () =>
        json(
          firstCharge({
            discount: { amount: usd(5), productOfferingPrice: { id: 'tier-2' } },
            percentageDiscount: {
              percentage: 12.5,
              amount: usd(8.13),
              productOfferingPrice: { id: 'pct' },
            },
          }),
        ),
    });
    const dialog = await chooseOffering();
    await within(dialog).findByTestId('prepaid-required');
    const box = expectUi('ui.addProduct.prepaidPreview');
    expect(within(box).getByText('12.5% −$8.13')).toBe(
      expectUi('ui.subscriber.percentageDiscount'),
    );
    expect(within(box).getByText('Multi-line −$5.00')).toBeTruthy();
    expect(box.textContent).toContain('Percentage discount');
  });

  it('shows no discount on a quote without a tier', async () => {
    stubbed({ [urlOf('2026-10-01')]: () => json(firstCharge()) });
    const dialog = await chooseOffering();
    await within(dialog).findByTestId('prepaid-required');
    expect(document.querySelector('[data-ui="ui.subscriber.multiLineDiscount"]')).toBeNull();
    expect(document.querySelector('[data-ui="ui.subscriber.percentageDiscount"]')).toBeNull();
  });

  it('shows the server preview and makes Top up primary for an immediate shortfall', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-10-01T12:34:56Z'));
    const { fetchMock } = stubbed({ [urlOf('2026-10-01')]: () => json(firstCharge()) });
    const dialog = await chooseOffering();
    await within(dialog).findByTestId('prepaid-required');
    const box = expectUi('ui.addProduct.prepaidPreview');
    expect(within(box).getByTestId('prepaid-required').textContent).toBe('780.00 USD');
    const text = box.textContent ?? '';
    expect(text).toContain('Required now');
    expect(within(dialog).getByText('Paid from the balance on 2026-10-01')).toBeTruthy();
    expect(within(dialog).queryByText(/billing run of/)).toBeNull();
    expect(within(dialog).queryByText(/billing day/)).toBeNull();
    expect(text).toContain('paid in full in advance, no proration');
    expect(text).toContain('2026-10-01 – 2026-10-31');
    expect(text).toContain('Available120.00 USD');
    expect(text).toContain('Shortfall');
    expect(text).toContain('660.00');
    expect(text).toContain('Ledger after');
    expect(text).toContain('Submitting holds the full interval with its taxes');
    expect(within(dialog).queryByTestId('first-charge')).toBeNull();
    expect(within(dialog).getByText('Shortfall 660.00 USD.')).toBeTruthy();
    expect(
      within(dialog).getByText(
        /The first charge needs 780.00 and 120.00 is available\. Top up first/,
      ),
    ).toBeTruthy();
    expect(
      (within(dialog).getByRole('button', { name: 'Save as draft' }) as HTMLButtonElement).disabled,
    ).toBe(false);
    const add = within(dialog).getByRole('button', { name: 'Add Fiber 100' });
    expect((add as HTMLButtonElement).disabled).toBe(true);
    expect(add.className).toContain('secondary');
    const topUp = expectUi('ui.addProduct.topUpShortfall');
    expect(topUp.textContent).toBe('Top up 660.00 USD…');
    expect(topUp.className).toContain('primary');
    expect(within(dialog).getByText('15:34:56').parentElement?.textContent).toBe(
      'Preview from the server · 15:34:56',
    );
    expect(
      fetchMock.mock.calls.filter(([url]) => String(url).includes('/firstCharge')),
    ).toHaveLength(1);
  });

  it('hands the shortfall to the Top-up form, which sends it as the amount', async () => {
    const { fetchMock } = stubbed({
      [urlOf('2026-10-01')]: () => json(firstCharge({ shortfall: usd(1250.5) })),
      [`POST ${PREPAY}/topupBalance`]: () =>
        json({ id: 'x1', status: 'completed' }, { status: 201 }),
    });
    const dialog = await chooseOffering();
    await within(dialog).findByTestId('prepaid-required');
    const button = expectUi('ui.addProduct.topUpShortfall');
    expect(button.textContent).toBe('Top up 1,250.50 USD…');
    fireEvent.click(button);
    expect(screen.queryByRole('dialog', { name: 'Add product' })).toBeNull();
    const form = await screen.findByRole('dialog', { name: 'Top up' });
    expect((within(form).getByLabelText('Amount') as HTMLInputElement).value).toBe('1250.50');
    fireEvent.click(within(form).getByRole('button', { name: 'Cash' }));
    fireEvent.click(within(form).getByRole('button', { name: /^Top up [\d,]+\.\d{2} USD$/ }));
    await screen.findByRole('status');
    const sent = fetchMock.mock.calls.find(
      ([url, init]) => url === `${PREPAY}/topupBalance` && init?.method === 'POST',
    );
    expect(String(sent?.[1]?.body)).toBe(
      '{"@type":"TopupBalance","amount":{"amount":1250.50,"units":"USD"},"usageType":"monetary",' +
        `"bucket":{"id":"${BUCKET}"},"partyAccount":{"id":"${A}","@referredType":"BillingAccount"},` +
        '"paymentMethod":{"id":"cash","name":"cash"}}',
    );
  });

  it('a future start shows a hint and no Top-up button, and no ledger after', async () => {
    stubbed({
      [urlOf('2026-10-01')]: () => json(firstCharge()),
      [urlOf('2026-10-20')]: () =>
        json(firstCharge({ period: { start: '2026-10-20', end: '2026-11-20' } })),
    });
    const dialog = await chooseOffering();
    fireEvent.change(within(dialog).getByLabelText('Start date'), {
      target: { value: '2026-10-20' },
    });
    await within(dialog).findByText('Required on 2026-10-20');
    expect(within(dialog).getByText('Paid from the balance on 2026-10-20')).toBeTruthy();
    expect(
      (
        within(dialog).getByRole('button', {
          name: 'Add Fiber 100',
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false);
    expect(
      within(dialog).getByText(
        'Funds are checked on 2026-10-20; nothing is held now. Top up before then.',
      ),
    ).toBeTruthy();
    expect(document.querySelector('[data-ui="ui.addProduct.topUpShortfall"]')).toBeNull();
    expect(within(dialog).queryByText(/Insufficient funds/)).toBeNull();
    expect(within(dialog).queryByText('Ledger after')).toBeNull();
    expect(
      within(dialog).getByText(
        'On 2026-10-20 the billing worker takes the interval from the funds available then.',
      ),
    ).toBeTruthy();
  });

  it('shows no shortfall, warning or button when the funds cover the interval', async () => {
    stubbed({
      [urlOf('2026-10-01')]: () =>
        json(
          firstCharge({
            available: usd(900),
            shortfall: usd(0),
            balanceAfter: usd(120),
            exceedsCreditLimit: false,
          }),
        ),
    });
    const dialog = await chooseOffering();
    await within(dialog).findByTestId('prepaid-required');
    expect(within(dialog).queryByText('Shortfall')).toBeNull();
    expect(within(dialog).queryByText(/Insufficient funds/)).toBeNull();
    expect(document.querySelector('[data-ui="ui.addProduct.topUpShortfall"]')).toBeNull();
  });

  it("opens a prepaid product's Device dialog from its menu", async () => {
    stubbed({
      [`GET /internal/v1/device?product.id=${P1}`]: () =>
        json([
          {
            id: 'd1',
            product: { id: P1 },
            imei: '356938035643809',
            compatibility: 'compatible',
            reasons: [],
            checkedAt: '2026-10-01T09:00:00Z',
            startedAt: '2026-10-01T09:00:00Z',
            endedAt: null,
            recordedByItem: { id: 'i1' },
          },
        ]),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    const item = productAction(row, 'Device…');
    expect(item.getAttribute('data-ui')).toBe('ui.subscriber.deviceItem');
    expectUi('ui.subscriber.deviceItem');
    fireEvent.click(item);
    const dialog = await screen.findByRole('dialog', { name: 'Device' });
    expect(await within(dialog).findByText(/Works on the network · since 2026-10-01/)).toBeTruthy();
  });

  it('sends the optional device IMEI of a line and shows the unconfirmed-device warning', async () => {
    const IMEI = '356938035643809'; // Luhn-valid
    const { fetchMock } = stubbed({
      'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100':
        () =>
          json([{ ...OFFER, productSpecification: { id: 'spec-line', name: 'Mobile' } }], {
            total: 1,
          }),
      'GET /tmf-api/productCatalogManagement/v5/productSpecification/spec-line': () =>
        json({ id: 'spec-line', resourceSpecification: [{ id: 'imsi' }] }),
      [`GET ${NUMBERS}?resourceSpecification.id=imsi&administrativeState=unlocked&allocationStatus=available&offset=0&limit=50`]:
        pending,
      [urlOf('2026-10-01')]: () =>
        json(
          firstCharge({
            available: usd(900),
            shortfall: usd(0),
            balanceAfter: usd(120),
            exceedsCreditLimit: false,
          }),
        ),
      [`POST ${ORDERS}`]: () =>
        json(
          {
            id: 'o-imei',
            state: 'completed',
            '@type': 'ProductOrder',
            productOrderItem: [
              {
                id: '1',
                action: 'add',
                product: {
                  productCharacteristic: [
                    { name: 'imei', value: IMEI },
                    { name: 'deviceCompatibility', value: 'unknown' },
                    { name: 'deviceReasons', value: 'device not in the database' },
                  ],
                },
              },
            ],
          },
          { status: 201 },
        ),
    });
    const dialog = await chooseOffering();
    fireEvent.change(await within(dialog).findByLabelText('SIM'), { target: { value: 'esim' } });
    const field = expectUi('ui.subscriber.addProductImei');
    const add = within(dialog).getByRole('button', { name: 'Add Fiber 100' }) as HTMLButtonElement;
    fireEvent.change(field, { target: { value: '356938035643801' } }); // wrong check digit
    expect(within(dialog).getByText('The check digit (the last one) is wrong.')).toBeTruthy();
    await within(dialog).findByTestId('prepaid-required');
    expect(add.disabled).toBe(true);
    fireEvent.change(field, { target: { value: IMEI } });
    await waitFor(() => expect(add.disabled).toBe(false));
    fireEvent.click(add);
    expect(
      await screen.findByText(/could not confirm the device works: device not in the database/),
    ).toBeTruthy();
    const post = fetchMock.mock.calls.find(
      ([url, init]) => url === ORDERS && init?.method === 'POST',
    );
    const body = JSON.parse(String(post?.[1]?.body));
    expect(body.productOrderItem[0].product).toEqual({
      '@type': 'ProductRefOrValue',
      productCharacteristic: [
        { '@type': 'StringCharacteristic', name: 'simType', valueType: 'string', value: 'esim' },
        { '@type': 'StringCharacteristic', name: 'imei', valueType: 'string', value: IMEI },
      ],
    });
  });

  // #487: an accepted device change closes the dialog, says so and is followed on the card
  it('follows an accepted device change from the card', async () => {
    const IMEI = '356938035643809'; // Luhn-valid
    const { fetchMock } = stubbed({
      [`GET /internal/v1/device?product.id=${P1}`]: () => json([]),
      [`POST ${ORDERS}`]: () =>
        json({ id: 'o-device', state: 'inProgress', '@type': 'ProductOrder' }, { status: 201 }),
      'GET /internal/v1/prepaid/command/o-device': pending,
    });
    await open();
    fireEvent.click(productAction(await waitFor(() => productRow('Mobile L')), 'Device…'));
    const dialog = await screen.findByRole('dialog', { name: 'Device' });
    await within(dialog).findByText('No device is recorded for this line.');
    fireEvent.change(within(dialog).getByLabelText('IMEI'), { target: { value: IMEI } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change device' }));
    expect(
      await screen.findByText('Device change accepted, the billing worker completes it shortly'),
    ).toBeTruthy();
    expect(screen.queryByRole('dialog')).toBeNull();
    const watch = await waitFor(() => expectUi('ui.subscriber.prepaid.orderWatch'));
    expect(watch.textContent).toContain('Device change accepted');
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(String(post?.[1]?.body)).productOrderItem[0].product).toMatchObject({
      id: P1,
      productCharacteristic: [{ name: 'imei', value: IMEI }],
    });
  });
});
