import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { QUALIFICATION_CHECK } from '../../api/orders';
import { json, type Handler } from '../../test/fetch';
import { pickOption } from '../../test/combobox';
import { expectUi } from '../../test/expectUi';
import { accountBody } from '../../test/fixtures';
import {
  A,
  BUCKET,
  C,
  FIRST_CHARGE,
  INTERNAL,
  O2,
  ORDERS,
  backend,
  open,
  usd,
} from '../../test/subscriberCardKit';

// The E911 address of Wi-Fi calling lines (#384, docs/decisions/network.md): Add product's
// E911 address group, the product row's address, Edit E911 address (a modify order with only
// product.place, PIN header when typed) and the pending change until the network confirms.
// The order bodies are replayed against the API in tests/resources/test_e911.py
// (test_e911_address_orders_as_the_ui_sends_them).

const SERVICE = {
  '@type': 'Contact',
  contactType: 'serviceAddress',
  contactMedium: [
    {
      '@type': 'GeographicAddressContactMedium',
      street1: '1 Market St',
      street2: 'Suite 5',
      city: 'San Francisco',
      stateOrProvince: 'CA',
      postCode: '94105',
      country: 'US',
    },
  ],
};
const prepaid = (contact: object[]) =>
  accountBody(
    A,
    { id: C, name: 'Olga Kuznetsova' },
    {
      ratingType: 'prepaid',
      accountBalance: [{ amount: usd(900), '@type': 'AccountBalance' }],
      contact,
    },
  );
const BUCKETS = `GET /tmf-api/prepayBalanceManagement/v4/bucket?partyAccount.id=${A}&offset=0&limit=100`;
const bucket = () =>
  json(
    [
      {
        id: BUCKET,
        remainingValue: { amount: 900, units: 'USD' },
        reservedValue: { amount: 0, units: 'USD' },
      },
    ],
    { total: 1 },
  );
const OFFERINGS =
  'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100';
const PRICES =
  'GET /tmf-api/productCatalogManagement/v5/productOfferingPrice?priceType=recurring&offset=0&limit=100';
const SPEC = 'GET /tmf-api/productCatalogManagement/v5/productSpecification/spec-wifi';
const wifiUse = (value: number) => ({
  '@type': 'ProductSpecificationCharacteristicValueUse',
  name: 'wifiCalling',
  valueType: 'integer',
  productSpecCharacteristicValue: [
    { '@type': 'IntegerCharacteristicValueSpecification', valueType: 'integer', value },
  ],
});
const offer = (over: Record<string, unknown> = {}) => ({
  id: O2,
  name: 'Wi-Fi Talk',
  productSpecification: { id: 'spec-wifi', name: 'Mobile' },
  productOfferingPrice: [{ id: 'pr2' }],
  ...over,
});
const spec = (wifiValues: number[]) => ({
  id: 'spec-wifi',
  productSpecCharacteristic: [
    {
      name: 'wifiCalling',
      valueType: 'integer',
      characteristicValueSpecification: wifiValues.map((value) => ({ value })),
    },
  ],
});
const FUNDED = {
  ...FIRST_CHARGE,
  period: { start: '2026-10-01', end: '2026-11-01' },
  prorated: false,
  billableDays: 31,
  periodDays: 31,
  amount: usd(30),
  next: null,
  balance: usd(900),
  balanceAfter: usd(870),
  creditLimit: null,
  exceedsCreditLimit: false,
  required: usd(30),
  available: usd(900),
  shortfall: usd(0),
};
const OFFICE = {
  streetNr: '742',
  streetName: 'Evergreen',
  streetSuffix: 'Terrace',
  city: 'Springfield',
  stateOrProvince: 'OR',
  postcode: '97403',
  country: 'US',
};
function addBackend(
  contact: object[],
  routes: Record<string, Handler> = {},
  offering: object = offer(),
  wifiValues = [1, 0],
) {
  return backend(
    {
      [BUCKETS]: bucket,
      [OFFERINGS]: () => json([offering], { total: 1 }),
      [PRICES]: () =>
        json([{ id: 'pr2', price: usd(30), validFor: { startDateTime: '2026-06-01T21:00:00Z' } }], {
          total: 1,
        }),
      [SPEC]: () => json(spec(wifiValues)),
      [`GET ${INTERNAL}/firstCharge?productOffering.id=${O2}&startDate=2026-10-01`]: () =>
        json(FUNDED),
      ...routes,
    },
    prepaid(contact),
  );
}
async function chooseOffering() {
  await open();
  fireEvent.click(screen.getByRole('button', { name: 'Add product' }));
  const dialog = screen.getByRole('dialog', { name: 'Add product' });
  fireEvent.click((await within(dialog).findAllByRole('radio'))[0] as HTMLElement);
  return dialog;
}
const type = (dialog: HTMLElement, label: string, value: string) =>
  fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
function posts(fetchMock: ReturnType<typeof backend>['fetchMock']) {
  return fetchMock.mock.calls
    .filter(([url, init]) => url === ORDERS && init?.method === 'POST')
    .map(([, init]) => ({
      body: JSON.parse(String(init?.body)) as { productOrderItem: Record<string, unknown>[] },
      pin: (init?.headers as Record<string, string> | undefined)?.['X-Account-Pin'],
    }));
}
/** The API's 422 (app/api/errors.py): the problems by path in `message`. */
const unprocessable = (message: string) =>
  json(
    { '@type': 'Error', code: '422', reason: 'Unprocessable Content', message, status: '422' },
    { status: 422 },
  );
const COMPLETED = () =>
  json(
    { id: 'o1', state: 'completed', '@type': 'ProductOrder', productOrderItem: [] },
    { status: 201 },
  );

describe('E911 address in Add product', () => {
  it('defaults to the service address and then sends no place (the server copies it)', async () => {
    const { fetchMock } = addBackend([SERVICE], { [`POST ${ORDERS}`]: COMPLETED });
    const dialog = await chooseOffering();
    const group = await waitFor(() => expectUi('ui.addProduct.e911'));
    const same = within(group).getByLabelText('Same as service address') as HTMLInputElement;
    expect(same.checked).toBe(true);
    const street = within(group).getByLabelText('Street') as HTMLInputElement;
    expect(street.value).toBe('1 Market St');
    expect(street.readOnly).toBe(true);
    expect(
      (within(group).getByLabelText('Apartment, suite or floor') as HTMLInputElement).value,
    ).toBe('Suite 5');
    const add = within(dialog).getByRole('button', { name: 'Add Wi-Fi Talk' }) as HTMLButtonElement;
    await waitFor(() => expect(add.disabled).toBe(false));
    fireEvent.click(add);
    expect(await screen.findByText(/Wi-Fi Talk ordered/)).toBeTruthy();
    const sent = posts(fetchMock);
    expect(sent).toHaveLength(1);
    const body = sent[0]?.body;
    expect(body?.productOrderItem[0]).not.toHaveProperty('product');
  });

  it('qualifies the same number, SIM, IMEI and typed E911 address that it orders', async () => {
    const numberId = '10000000-0000-4000-8000-000000000001';
    const imei = '356938035643809';
    const { fetchMock } = addBackend([SERVICE], {
      [SPEC]: () =>
        json({
          ...spec([1, 0]),
          resourceSpecification: [{ id: 'msisdn' }, { id: 'imsi' }],
        }),
      'GET /tmf-api/resourceInventory/v5/resource?resourceSpecification.id=msisdn&administrativeState=unlocked&allocationStatus=available&offset=0&limit=50':
        () => json([{ id: numberId, value: '12025550123' }], { total: 1 }),
      'GET /tmf-api/resourceInventory/v5/resource?resourceSpecification.id=imsi&administrativeState=unlocked&allocationStatus=available&offset=0&limit=50':
        () => json([], { total: 0 }),
      [`GET ${INTERNAL}/firstCharge?productOffering.id=${O2}&startDate=2026-10-02`]: () =>
        json(FUNDED),
      [`POST ${QUALIFICATION_CHECK}`]: () =>
        json(
          {
            checkProductOfferingQualificationItem: [
              { id: '1', qualificationItemResult: 'qualified' },
            ],
          },
          { status: 201 },
        ),
      [`POST ${ORDERS}`]: COMPLETED,
    });
    const dialog = await chooseOffering();
    const group = await waitFor(() => expectUi('ui.addProduct.e911'));
    fireEvent.click(within(group).getByLabelText('Same as service address'));
    const street = within(group).getByLabelText('Street') as HTMLInputElement;
    expect(street.readOnly).toBe(false);
    expect(street.value).toBe('1 Market St'); // prefilled, then edited
    type(group, 'Street number', '742');
    type(group, 'Street', ' Evergreen ');
    type(group, 'Street suffix', 'Terrace');
    type(group, 'Apartment, suite or floor', '');
    type(group, 'City', 'Springfield');
    fireEvent.change(within(group).getByLabelText('State'), { target: { value: 'OR' } });
    type(group, 'ZIP code', '97403');
    const picker = within(dialog).getByRole('combobox', { name: 'Subscriber number' });
    await waitFor(() => expect(picker).toHaveProperty('disabled', false));
    pickOption(picker, '12025550123');
    type(dialog, 'Start date', '2026-10-02');
    fireEvent.change(within(dialog).getByLabelText('SIM'), { target: { value: 'esim' } });
    type(dialog, 'Device IMEI', imei);
    const qualification = await within(dialog).findByRole('region', {
      name: 'Product qualification',
    });
    expect(await within(qualification).findByText('Qualified')).toBeTruthy();
    expect(expectUi('ui.addProduct.qualification')).toBe(qualification);
    expect(posts(fetchMock)).toHaveLength(0);

    const product = {
      '@type': 'ProductRefOrValue',
      realizingResource: [
        { id: numberId, '@type': 'ResourceRef', '@referredType': 'LogicalResource' },
      ],
      productCharacteristic: [
        { '@type': 'StringCharacteristic', name: 'simType', valueType: 'string', value: 'esim' },
        { '@type': 'StringCharacteristic', name: 'imei', valueType: 'string', value: imei },
      ],
      place: [
        {
          '@type': 'RelatedPlaceRefOrValue',
          role: 'e911Address',
          place: { '@type': 'GeographicAddress', ...OFFICE },
        },
      ],
    };
    const offering = { id: O2, '@type': 'ProductOfferingRef' };
    const [, check] = fetchMock.mock.calls.find(([url]) => url === QUALIFICATION_CHECK) ?? [];
    expect(check?.method).toBe('POST');
    expect(check?.headers).toMatchObject({ 'Content-Type': 'application/json' });
    expect(JSON.parse(String(check?.body))).toEqual({
      '@type': 'CheckProductOfferingQualification',
      provideResultReason: true,
      checkProductOfferingQualificationItem: [
        {
          '@type': 'CheckProductOfferingQualificationItem',
          id: '1',
          action: 'add',
          productOffering: offering,
          expectedActivationDate: '2026-10-02T12:00:00+03:00',
          product: {
            ...product,
            '@type': 'Product',
            billingAccount: { id: A, '@type': 'BillingAccountRef' },
          },
        },
      ],
    });
    const add = within(dialog).getByRole('button', { name: 'Add Wi-Fi Talk' }) as HTMLButtonElement;
    await waitFor(() => expect(add.disabled).toBe(false));
    fireEvent.click(add);
    expect(await screen.findByText(/Wi-Fi Talk ordered/)).toBeTruthy();
    const sent = posts(fetchMock);
    expect(sent).toHaveLength(1);
    const body = sent[0]?.body;
    expect(body?.productOrderItem[0]).toEqual({
      '@type': 'ProductOrderItem',
      id: '1',
      action: 'add',
      productOffering: offering,
      product,
    });
  });

  it('asks for an address when the account has none and shows a 422 at its input', async () => {
    const { fetchMock } = addBackend([], {
      [`POST ${ORDERS}`]: () =>
        unprocessable(
          'productOrderItem.0.product.place.0.place.postcode: postcode must be a ZIP (12345) or ZIP+4 (12345-6789)',
        ),
    });
    const dialog = await chooseOffering();
    const group = await waitFor(() => expectUi('ui.addProduct.e911'));
    const same = within(group).getByLabelText('Same as service address') as HTMLInputElement;
    expect(same.checked).toBe(false);
    expect(same.disabled).toBe(true);
    expect(group.textContent).toContain('The account has no service address');
    const add = within(dialog).getByRole('button', { name: 'Add Wi-Fi Talk' }) as HTMLButtonElement;
    await within(dialog).findByText(/Paid from the balance/);
    expect(add.disabled).toBe(true);
    type(group, 'Street', 'Main St');
    type(group, 'City', 'Albany');
    fireEvent.change(within(group).getByLabelText('State'), { target: { value: 'NY' } });
    type(group, 'ZIP code', '1220');
    await waitFor(() => expect(add.disabled).toBe(false));
    fireEvent.click(add);
    expect(
      await within(group).findByText('postcode must be a ZIP (12345) or ZIP+4 (12345-6789)'),
    ).toBeTruthy();
    expect(screen.getByRole('dialog', { name: 'Add product' })).toBeTruthy();
    expect(posts(fetchMock)).toHaveLength(1);
  });

  it('shows the e911AddressRequired refusal with its copy', async () => {
    addBackend([SERVICE], {
      [`POST ${ORDERS}`]: () =>
        json(
          {
            id: 'o2',
            state: 'rejected',
            '@type': 'ProductOrder',
            productOrderErrorMessage: [
              { code: 'e911AddressRequired', reason: 'a Wi-Fi calling line needs an E911 address' },
            ],
          },
          { status: 201 },
        ),
    });
    const dialog = await chooseOffering();
    await waitFor(() => expectUi('ui.addProduct.e911'));
    const add = within(dialog).getByRole('button', { name: 'Add Wi-Fi Talk' }) as HTMLButtonElement;
    await waitFor(() => expect(add.disabled).toBe(false));
    fireEvent.click(add);
    expect(
      await within(dialog).findByText(/A Wi-Fi calling line needs an E911 address: send one/),
    ).toBeTruthy();
  });

  it('asks nothing when the offering narrows Wi-Fi calling off', async () => {
    addBackend([SERVICE], {}, offer({ prodSpecCharValueUse: [wifiUse(0)] }));
    const dialog = await chooseOffering();
    await within(dialog).findByText(/Paid from the balance/);
    expect(document.querySelector('[data-ui="ui.addProduct.e911"]')).toBeNull();
  });

  it("follows the offering's narrowing over the specification default", async () => {
    addBackend([SERVICE], {}, offer({ prodSpecCharValueUse: [wifiUse(1)] }), [0, 1]);
    await chooseOffering();
    await waitFor(() => expectUi('ui.addProduct.e911'));
  });
});
