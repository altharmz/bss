import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, tmfError } from '../../test/fetch';
import { QUALIFICATION_CHECK } from '../../api/orders';
import { expectUi } from '../../test/expectUi';
import { pickOption } from '../../test/combobox';
import {
  A,
  O1,
  O2,
  ORDERS,
  INTERNAL,
  usd,
  FIRST_CHARGE,
  backend,
  open,
} from '../../test/subscriberCardKit';

describe('add product', () => {
  const OFFERINGS = [
    {
      id: O1,
      name: 'Mobile L',
      externalIdentifier: [{ id: 'MOB-L', externalIdentifierType: 'offeringCode' }],
      productSpecification: { name: 'Mobile Voice & Data' },
      productOfferingPrice: [{ id: 'pr1' }],
    },
    {
      id: O2,
      name: 'Fiber 100',
      externalIdentifier: [{ id: 'NET-100', externalIdentifierType: 'offeringCode' }],
      productSpecification: { name: 'Home Internet' },
      productOfferingPrice: [{ id: 'pr2' }],
    },
  ];
  const PRICES = [
    { id: 'pr1', price: usd(1290), validFor: { startDateTime: '2026-06-01T21:00:00Z' } },
    { id: 'pr2', price: usd(650), validFor: { startDateTime: '2026-06-01T21:00:00Z' } },
  ];
  const catalog = {
    'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100':
      () => json(OFFERINGS, { total: 2 }),
    'GET /tmf-api/productCatalogManagement/v5/productOfferingPrice?priceType=recurring&offset=0&limit=100':
      () => json(PRICES, { total: 2 }),
  };
  const preview = (start: string) =>
    `GET ${INTERNAL}/firstCharge?productOffering.id=${O2}&startDate=${start}`;
  async function openModal() {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Add product' }));
    return screen.getByRole('dialog', { name: 'Add product' });
  }
  it.each(['unqualified', 'failed'] as const)(
    'shows the %s qualification state and still lets the order decide',
    async (result) => {
      const { calls } = backend({
        ...catalog,
        [preview('2026-10-01')]: () => json(FIRST_CHARGE),
        [`POST ${QUALIFICATION_CHECK}`]: () =>
          result === 'failed'
            ? tmfError(503, 'Service Unavailable')
            : json(
                {
                  checkProductOfferingQualificationItem: [
                    {
                      id: '1',
                      qualificationItemResult: 'unqualified',
                      eligibilityResultReason: [
                        { code: 'offeringNotValid', label: 'Raw reason' },
                        { code: 'newRule', label: 'A new server reason' },
                      ],
                    },
                  ],
                },
                { status: 201 },
              ),
        [`POST ${ORDERS}`]: () =>
          json({
            state: 'rejected',
            productOrderErrorMessage: [{ reason: 'The order was refused by the server' }],
          }),
      });
      const dialog = await openModal();
      fireEvent.click(await within(dialog).findByRole('radio', { name: /Fiber 100/ }));
      const qualification = await within(dialog).findByRole('region', {
        name: 'Product qualification',
      });
      if (result === 'unqualified') {
        expect(await within(qualification).findByText('Unqualified')).toBeTruthy();
        expect(
          within(qualification).getByText('This offering is not valid on the selected date.'),
        ).toBeTruthy();
        expect(within(qualification).getByText('A new server reason')).toBeTruthy();
        expect(within(qualification).queryByText('Raw reason')).toBeNull();
      } else {
        expect(await within(qualification).findByText('Qualification check failed.')).toBeTruthy();
        expect(
          within(qualification).getByRole('button', { name: 'Retry qualification' }),
        ).toBeTruthy();
      }
      expect(calls).not.toContain(`POST ${ORDERS}`);
      const add = within(dialog).getByRole('button', { name: 'Add Fiber 100' });
      await waitFor(() => expect(add).toHaveProperty('disabled', false));
      fireEvent.click(add);
      expect(await within(dialog).findByText('The order was refused by the server')).toBeTruthy();
    },
  );
  it('requires explicit number selection for an msisdn offering', async () => {
    const numberId = '10000000-0000-4000-8000-000000000001';
    const { fetchMock } = backend({
      ...catalog,
      'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100':
        () =>
          json(
            OFFERINGS.map((o) => ({
              ...o,
              productSpecification: { ...o.productSpecification, id: 'number-spec' },
            })),
            { total: 2 },
          ),
      'GET /tmf-api/productCatalogManagement/v5/productSpecification/number-spec': () =>
        json({ resourceSpecification: [{ id: 'msisdn' }] }),
      'GET /tmf-api/resourceInventory/v5/resource?resourceSpecification.id=msisdn&administrativeState=unlocked&allocationStatus=available&offset=0&limit=50':
        () =>
          json(
            [
              {
                id: numberId,
                value: '12025550123',
                administrativeState: 'unlocked',
                allocationStatus: 'available',
              },
            ],
            { total: 1 },
          ),
      [preview('2026-10-01')]: () => json(FIRST_CHARGE),
      [`POST ${ORDERS}`]: () =>
        json({
          state: 'rejected',
          productOrderErrorMessage: [{ reason: 'Number no longer available' }],
        }),
    });
    const dialog = await openModal();
    fireEvent.click((await within(dialog).findAllByRole('radio'))[1] as HTMLElement);
    await within(dialog).findByTestId('first-charge');
    const picker = within(dialog).getByRole('combobox', { name: 'Subscriber number' });
    await waitFor(() => expect(picker.hasAttribute('disabled')).toBe(false));
    expect(
      within(dialog).getByRole('button', { name: 'Add Fiber 100' }).hasAttribute('disabled'),
    ).toBe(true);
    pickOption(picker, '12025550123');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Fiber 100' }));
    expect(await within(dialog).findByText('Number no longer available')).toBeTruthy();
    const post = fetchMock.mock.calls.find(
      ([url, init]) => url === ORDERS && init?.method === 'POST',
    );
    expect(JSON.parse(String(post?.[1]?.body)).productOrderItem[0].product).toEqual({
      '@type': 'ProductRefOrValue',
      realizingResource: [
        { id: numberId, '@type': 'ResourceRef', '@referredType': 'LogicalResource' },
      ],
    });
  });
  it('ports a number in: creates the port request, then orders with the number it made (once)', async () => {
    const portedId = '10000000-0000-4000-8000-000000000009';
    let orders = 0;
    const { fetchMock } = backend({
      ...catalog,
      'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100':
        () =>
          json(
            OFFERINGS.map((o) => ({
              ...o,
              productSpecification: { ...o.productSpecification, id: 'number-spec' },
            })),
            { total: 2 },
          ),
      'GET /tmf-api/productCatalogManagement/v5/productSpecification/number-spec': () =>
        json({ resourceSpecification: [{ id: 'msisdn' }] }),
      'GET /tmf-api/resourceInventory/v5/resource?resourceSpecification.id=msisdn&administrativeState=unlocked&allocationStatus=available&offset=0&limit=50':
        () => json([], { total: 0 }),
      [preview('2026-10-01')]: () => json(FIRST_CHARGE),
      'POST /internal/v1/port/in': () =>
        json({ id: 'port1', resource: { id: portedId }, state: 'submitted' }, { status: 201 }),
      [`POST ${ORDERS}`]: () => {
        orders += 1;
        return orders === 1
          ? json({ state: 'rejected', productOrderErrorMessage: [{ reason: 'Try again' }] })
          : json({ id: 'o1', state: 'completed' });
      },
    });
    const dialog = await openModal();
    fireEvent.click((await within(dialog).findAllByRole('radio'))[1] as HTMLElement);
    await within(dialog).findByTestId('first-charge');
    fireEvent.change(await within(dialog).findByLabelText('Number source'), {
      target: { value: 'port' },
    });
    const add = within(dialog).getByRole('button', { name: 'Add Fiber 100' });
    expect(add.hasAttribute('disabled')).toBe(true);
    const type = (label: string, value: string) =>
      fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
    type('Number to port', '15551234567');
    type('Carrier account number', 'ACC-9');
    type('Number Transfer PIN', '123456');
    type('Billing ZIP', '12345');
    type('First name', 'Ada');
    type('Last name', 'Lovelace');
    fireEvent.click(add);
    expect(await within(dialog).findByText('Try again')).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Fiber 100' }));
    await waitFor(() => expect(orders).toBe(2));
    const ports = fetchMock.mock.calls.filter(([url]) => url === '/internal/v1/port/in');
    expect(ports).toHaveLength(1);
    expect(JSON.parse(String(ports[0]?.[1]?.body))).toEqual({
      number: '15551234567',
      carrierAccountNumber: 'ACC-9',
      transferPin: '123456',
      billingZip: '12345',
      firstName: 'Ada',
      lastName: 'Lovelace',
    });
    const post = fetchMock.mock.calls.find(([url]) => url === ORDERS);
    expect(JSON.parse(String(post?.[1]?.body)).productOrderItem[0].product).toEqual({
      '@type': 'ProductRefOrValue',
      realizingResource: [
        { id: portedId, '@type': 'ResourceRef', '@referredType': 'LogicalResource' },
      ],
    });
  });
  it('saves the choice as a draft: requestedInitialState draft under an Idempotency-Key, a toast links to Orders', async () => {
    let saved = false;
    const { fetchMock } = backend({
      ...catalog,
      [preview('2026-10-01')]: () => json(FIRST_CHARGE),
      [`GET ${ORDERS}?billingAccount.id=${A}&state=draft&offset=0&limit=50`]: () =>
        json(
          saved
            ? [{ id: 'a0000000-0000-4000-8000-000000000001', state: 'draft', productOrderItem: [] }]
            : [],
          {
            total: saved ? 1 : 0,
          },
        ),
      [`POST ${ORDERS}`]: () => {
        saved = true;
        return json(
          { id: 'a0000000-0000-4000-8000-000000000001', state: 'draft', '@type': 'ProductOrder' },
          { status: 201 },
        );
      },
    });
    const dialog = await openModal();
    const save = within(dialog).getByRole('button', { name: 'Save as draft' });
    expect(expectUi('ui.addProduct.saveDraft')).toBe(save);
    expect((save as HTMLButtonElement).disabled).toBe(true); // no offering yet
    fireEvent.click((await within(dialog).findAllByRole('radio'))[1] as HTMLElement);
    await waitFor(() => expect((save as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(save);

    const toast = await screen.findByRole('status');
    expect(toast.textContent).toBe('Draft saved · Open in Orders');
    expect(within(toast).getByRole('link').getAttribute('href')).toBe(
      `/orders?account=${A}&state=all`,
    );
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(
      await within(expectUi('ui.subscriber.unfinishedOrders')).findByRole('button', {
        name: 'Open',
      }),
    ).toBeTruthy();
    const post = fetchMock.mock.calls.find(
      ([url, init]) => url === ORDERS && init?.method === 'POST',
    );
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      '@type': 'ProductOrder',
      billingAccount: { id: A, '@type': 'BillingAccountRef' },
      requestedStartDate: '2026-10-01T12:00:00+03:00',
      requestedInitialState: 'draft',
      productOrderItem: [
        {
          '@type': 'ProductOrderItem',
          id: '1',
          action: 'add',
          productOffering: { id: O2, '@type': 'ProductOfferingRef' },
        },
      ],
    });
    expect((post?.[1]?.headers as Record<string, string>)['Idempotency-Key']).toMatch(
      /^[\x21-\x7e]{8,}$/,
    );
  });
  it('lists radio offerings, marks those already active, and previews from the backend', async () => {
    backend({ ...catalog, [preview('2026-10-01')]: () => json(FIRST_CHARGE) });
    const dialog = await openModal();
    expect(within(dialog).getByText('Olga Kuznetsova · BA-AAAA1111 · postpaid')).toBeTruthy();
    expect(within(dialog).getByText('Select an offering to see the calculation')).toBeTruthy();
    const options = await within(dialog).findAllByRole('radio');
    expect(options).toHaveLength(2);
    expect(within(options[0] as HTMLElement).getByText('already active')).toBeTruthy();
    expect(within(options[1] as HTMLElement).getByText('650.00 / month')).toBeTruthy();
    expect(
      (within(dialog).getByRole('button', { name: 'Add product' }) as HTMLButtonElement).disabled,
    ).toBe(true);

    fireEvent.click(options[1] as HTMLElement);
    expect(options[0]?.getAttribute('aria-checked')).toBe('false');
    expect(options[1]?.getAttribute('aria-checked')).toBe('true');
    expect(within(dialog).getByRole('button', { name: 'Add Fiber 100' })).toBeTruthy();
    expect(await within(dialog).findByTestId('first-charge')).toHaveProperty(
      'textContent',
      '585.00 USD',
    );
    expect(within(dialog).getByText('2026-10-01 – 2026-10-27')).toBeTruthy();
    expect(within(dialog).getByText('27 of 30 (prorated)')).toBeTruthy();
    expect(within(dialog).getByText('650.00 × 27 / 30')).toBeTruthy();
    expect(
      within(dialog).getByText('in the run of 2026-10-02 · on the bill of 2026-10-28'),
    ).toBeTruthy();
    expect(within(dialog).getByText('Then from 2026-10-28')).toBeTruthy();
    expect(
      within(dialog)
        .getByText(/Balance will exceed the credit limit/)
        .closest('[role="note"]')?.textContent,
    ).toContain('Balance will exceed the credit limit of 500.00 USD');
    expect(
      within(dialog).getByText(/today · the charge is written by the billing run of 2026-10-02/),
    ).toBeTruthy();
  });
  it('shows the price at the selected start midnight without reloading the catalog', async () => {
    const scheduled = {
      ...catalog,
      'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100':
        () =>
          json(
            OFFERINGS.map((offering) =>
              offering.id === O2
                ? { ...offering, productOfferingPrice: [{ id: 'pr2' }, { id: 'pr2-next' }] }
                : offering,
            ),
            { total: 2 },
          ),
      'GET /tmf-api/productCatalogManagement/v5/productOfferingPrice?priceType=recurring&offset=0&limit=100':
        () =>
          json(
            [
              ...PRICES.map((price) =>
                price.id === 'pr2'
                  ? {
                      ...price,
                      validFor: {
                        ...price.validFor,
                        endDateTime: '2026-10-05T21:00:00Z',
                      },
                    }
                  : price,
              ),
              {
                id: 'pr2-next',
                price: usd(700),
                validFor: { startDateTime: '2026-10-05T21:00:00Z' },
              },
            ],
            { total: 3 },
          ),
    };
    const { calls } = backend(scheduled);
    const dialog = await openModal();
    const fiber = await within(dialog).findByRole('radio', { name: /Fiber 100/ });
    expect(within(fiber).getByText('650.00 / month')).toBeTruthy();
    const catalogCalls = () =>
      calls.filter((call) => call.startsWith('GET /tmf-api/productCatalogManagement/')).length;
    const loaded = catalogCalls();
    fireEvent.change(within(dialog).getByLabelText('Start date'), {
      target: { value: '2026-10-06' },
    });
    expect(within(fiber).getByText('700.00 / month')).toBeTruthy();
    expect(catalogCalls()).toBe(loaded);
  });
  it('orders the offering with the start date and closes', async () => {
    const { fetchMock } = backend({
      ...catalog,
      [preview('2026-10-01')]: () => json(FIRST_CHARGE), // the default start, before the change
      [preview('2026-10-06')]: () =>
        json({ ...FIRST_CHARGE, startDate: '2026-10-06', chargeRunDate: '2026-10-06' }),
      [`POST ${ORDERS}`]: () =>
        json({ id: 'o', state: 'completed', '@type': 'ProductOrder' }, { status: 201 }),
    });
    const dialog = await openModal();
    expect(dialog).toBe(expectUi('ui.subscriber.addProduct'));
    fireEvent.click((await within(dialog).findAllByRole('radio'))[1] as HTMLElement);
    fireEvent.change(within(dialog).getByLabelText('Start date'), {
      target: { value: '2026-10-06' },
    });
    const activate = await within(dialog).findByRole('button', {
      name: 'Add Fiber 100',
    });
    await waitFor(() => expect((activate as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(activate);

    expect(await screen.findByRole('status')).toHaveProperty(
      'textContent',
      'Fiber 100 ordered · first charge 585.00 USD in the run of 2026-10-06',
    );
    expect(screen.queryByRole('dialog')).toBeNull();
    const post = fetchMock.mock.calls.find(
      ([url, init]) => url === ORDERS && init?.method === 'POST',
    );
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      '@type': 'ProductOrder',
      billingAccount: { id: A, '@type': 'BillingAccountRef' },
      requestedStartDate: '2026-10-06T12:00:00+03:00', // noon in BILLING_TZ: the right date
      productOrderItem: [
        {
          '@type': 'ProductOrderItem',
          id: '1',
          action: 'add',
          productOffering: { id: O2, '@type': 'ProductOfferingRef' },
        },
      ],
    });
  });
});
