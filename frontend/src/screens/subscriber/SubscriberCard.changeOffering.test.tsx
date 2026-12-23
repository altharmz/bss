import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, stubFetch } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import { accountBody } from '../../test/fixtures';
import {
  A,
  C,
  O1,
  O2,
  P1,
  P2,
  ORDERS,
  INTERNAL,
  usd,
  ACCOUNT,
  product,
  FIRST_CHARGE,
  backend,
  open,
  productMenu,
  productRow,
  BUCKET,
} from '../../test/subscriberCardKit';

describe('change offering', () => {
  const CATALOG =
    'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100';
  const PRICES =
    'GET /tmf-api/productCatalogManagement/v5/productOfferingPrice?priceType=recurring&offset=0&limit=100';
  const offering = (id: string, name: string, price: string) => ({
    id,
    name,
    externalIdentifier: [{ id: name.toUpperCase(), externalIdentifierType: 'offeringCode' }],
    productSpecification: { id: 'same-spec', name: 'Spec' },
    productOfferingPrice: [{ id: price }],
  });
  const catalog = {
    [`GET /tmf-api/productCatalogManagement/v5/productOffering/${O1}`]: () =>
      json({ ...offering(O1, 'Mobile L', 'pr1'), lifecycleStatus: 'Active' }),
    [CATALOG]: () =>
      json([offering(O1, 'Mobile L', 'pr1'), offering(O2, 'Fiber 100', 'pr2')], { total: 2 }),
    [PRICES]: () =>
      json(
        [
          { id: 'pr1', price: usd(1290), validFor: { startDateTime: '2026-06-01T21:00:00Z' } },
          { id: 'pr2', price: usd(650), validFor: { startDateTime: '2026-06-01T21:00:00Z' } },
        ],
        { total: 2 },
      ),
  };
  const only = (rows: object[]) => () => json(rows, { total: rows.length });
  const posts = (fetchMock: ReturnType<typeof stubFetch>['fetchMock']) =>
    fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST');
  const preview = (start: string) =>
    `GET ${INTERNAL}/firstCharge?productOffering.id=${O2}&startDate=${start}`;

  const PREPAID = accountBody(
    A,
    { id: C, name: 'Olga Kuznetsova' },
    { ratingType: 'prepaid', accountBalance: [{ amount: usd(120), '@type': 'AccountBalance' }] },
  );
  const prepaidRoutes = {
    [`GET /tmf-api/prepayBalanceManagement/v4/bucket?partyAccount.id=${A}&offset=0&limit=100`]:
      () =>
        json(
          [
            {
              id: BUCKET,
              remainingValue: { amount: 100, units: 'USD' },
              reservedValue: { amount: 0, units: 'USD' },
            },
          ],
          { total: 1 },
        ),
    [`GET /internal/v1/prepaid/command?billingAccount.id=${A}&state=failedTechnical&offset=0&limit=100`]:
      only([]),
  };
  const completed = () =>
    json({ id: 'o1', state: 'completed', '@type': 'ProductOrder' }, { status: 201 });
  async function openDialog() {
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    fireEvent.click(within(row).getByRole('button', { name: 'Actions' }));
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'Change offering…' }));
    const dialog = screen.getByRole('dialog');
    expect(dialog).toBe(expectUi('ui.subscriber.offeringChange'));
    return { row, dialog };
  }
  it('filters out offerings using another specification even when the current offering is retired', async () => {
    backend({
      ...catalog,
      [`GET /tmf-api/productCatalogManagement/v5/productOffering/${O1}`]: () =>
        json({ ...offering(O1, 'Mobile L', 'pr1'), lifecycleStatus: 'Retired', isSellable: false }),
      [CATALOG]: () =>
        json(
          [
            offering(O2, 'Fiber 100', 'pr2'),
            {
              ...offering('other', 'Other specification', 'pr2'),
              productSpecification: { id: 'other-spec' },
            },
          ],
          { total: 2 },
        ),
    });
    const { dialog } = await openDialog();
    expect(await within(dialog).findByRole('radio', { name: /Fiber 100/ })).toBeTruthy();
    expect(within(dialog).queryByRole('radio', { name: /Other specification/ })).toBeNull();
  });
  it('explains when no other offering uses the current specification', async () => {
    backend({
      ...catalog,
      [CATALOG]: () =>
        json(
          [
            {
              ...offering(O2, 'Other specification', 'pr2'),
              productSpecification: { id: 'other-spec' },
            },
          ],
          { total: 1 },
        ),
    });
    const { dialog } = await openDialog();
    expect(
      await within(dialog).findByText("No other offering uses this product's specification."),
    ).toBeTruthy();
    expect(within(dialog).queryByRole('radio')).toBeNull();
  });
  it('is not offered for an ending product, a pending offering change or an unstarted prepaid product', async () => {
    backend(
      {
        [`GET ${INTERNAL}/products`]: only([
          product(P1, {
            pendingChanges: [
              {
                kind: 'offering',
                date: '2026-11-01',
                productOffering: { id: O2, name: 'Fiber 100' },
                productOrder: { id: 'ord-o', href: '/o/ord-o' },
              },
            ],
          }),
          product(P2, {
            status: 'pendingTerminate',
            terminationDate: '2026-10-13',
            productOffering: { id: O2, name: 'Ending 1' },
          }),
        ]),
      },
      ACCOUNT,
    );
    await open();
    const pending = await waitFor(() => productRow('Mobile L'));
    fireEvent.click(within(pending).getByRole('button', { name: 'Actions' }));
    expect(
      within(productMenu(pending)).queryByRole('menuitem', { name: 'Change offering…' }),
    ).toBeNull();
    expect(within(productRow('Ending 1')).queryByRole('button', { name: 'Actions' })).toBeNull();
  });
  it('hides the item for a prepaid product without paidThrough', async () => {
    backend(
      {
        ...prepaidRoutes,
        [`GET ${INTERNAL}/products`]: only([
          product(P1, { paidThrough: null, needs_topup: null, suspensionCause: null }),
        ]),
      },
      PREPAID,
    );
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    fireEvent.click(within(row).getByRole('button', { name: 'Actions' }));
    expect(
      within(productMenu(row)).queryByRole('menuitem', { name: 'Change offering…' }),
    ).toBeNull();
  });
  it('changes a postpaid offering on the cycle boundary with the pinned body and previews it', async () => {
    const { fetchMock } = backend({
      ...catalog,
      [preview('2026-10-28')]: () => json({ ...FIRST_CHARGE, startDate: '2026-10-28' }),
      [`POST ${ORDERS}`]: completed,
    });
    const { dialog } = await openDialog();
    // the current offering is not a choice
    await within(dialog).findByText('Fiber 100');
    expect(within(dialog).queryByText('Mobile L')).toBeNull();
    const date = within(dialog).getByLabelText('Date') as HTMLInputElement;
    expect(date.value).toBe('2026-10-28');
    expect(date.readOnly).toBe(false);
    expect(
      within(dialog).getByText(
        'The old offering is billed until 2026-10-27, the new one from 2026-10-28; a charge already billed for the period is adjusted by a prorated refund.',
      ),
    ).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('radio', { name: /Fiber 100/ }));
    expect(await within(dialog).findByText(/3\. New offering from 2026-10-28/)).toBeTruthy();
    expect(await within(dialog).findByTestId('first-charge')).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change offering' }));
    expect(await screen.findByRole('status')).toHaveProperty(
      'textContent',
      'Mobile L: change to Fiber 100 recorded for 2026-10-28',
    );
    expect(JSON.parse(String(posts(fetchMock)[0]?.[1]?.body))).toEqual({
      '@type': 'ProductOrder',
      billingAccount: { id: A, '@type': 'BillingAccountRef' },
      requestedStartDate: '2026-10-28T12:00:00+03:00',
      productOrderItem: [
        {
          '@type': 'ProductOrderItem',
          id: '1',
          action: 'modify',
          product: { id: P1, '@type': 'ProductRef' },
          productOffering: {
            id: O2,
            href: `/tmf-api/productCatalogManagement/v5/productOffering/${O2}`,
            '@type': 'ProductOfferingRef',
          },
        },
      ],
    });
  });
  it('shows the price at the change date midnight without reloading offerings', async () => {
    const { calls } = backend({
      ...catalog,
      [CATALOG]: () =>
        json(
          [
            offering(O1, 'Mobile L', 'pr1'),
            {
              ...offering(O2, 'Fiber 100', 'pr2'),
              productOfferingPrice: [{ id: 'pr2' }, { id: 'pr2-next' }],
            },
          ],
          { total: 2 },
        ),
      [PRICES]: () =>
        json(
          [
            { id: 'pr1', price: usd(1290), validFor: { startDateTime: '2026-06-01T21:00:00Z' } },
            {
              id: 'pr2',
              price: usd(650),
              validFor: {
                startDateTime: '2026-06-01T21:00:00Z',
                endDateTime: '2026-10-31T21:00:00Z',
              },
            },
            {
              id: 'pr2-next',
              price: usd(700),
              validFor: { startDateTime: '2026-10-31T21:00:00Z' },
            },
          ],
          { total: 3 },
        ),
    });
    const { dialog } = await openDialog();
    const fiber = await within(dialog).findByRole('radio', { name: /Fiber 100/ });
    expect(within(fiber).getByText('650.00 / month')).toBeTruthy();
    const catalogCalls = () => calls.filter((call) => call === CATALOG || call === PRICES).length;
    const loaded = catalogCalls();
    fireEvent.change(within(dialog).getByLabelText('Date'), { target: { value: '2026-11-01' } });
    expect(within(fiber).getByText('700.00 / month')).toBeTruthy();
    expect(catalogCalls()).toBe(loaded);
  });
  it('accepts another date from today and sends it', async () => {
    const { fetchMock } = backend({
      ...catalog,
      [preview('2026-10-05')]: () => json({ ...FIRST_CHARGE, startDate: '2026-10-05' }),
      [`POST ${ORDERS}`]: completed,
    });
    const { dialog } = await openDialog();
    await within(dialog).findByText('Fiber 100');
    fireEvent.change(within(dialog).getByLabelText('Date'), { target: { value: '2026-10-05' } });
    fireEvent.click(within(dialog).getByRole('radio', { name: /Fiber 100/ }));
    await within(dialog).findByTestId('first-charge');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change offering' }));
    await screen.findByRole('status');
    const body = JSON.parse(String(posts(fetchMock)[0]?.[1]?.body));
    expect(body.requestedStartDate).toBe('2026-10-05T12:00:00+03:00');
  });
});
