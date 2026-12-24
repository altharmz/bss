import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, pending, stubFetch, tmfError } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import { accountBody } from '../../test/fixtures';
import {
  A,
  C,
  O1,
  O2,
  P1,
  ORDERS,
  INTERNAL,
  usd,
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
  const forProduct = (start: string) => `${preview(start)}&product.id=${P1}`;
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

  it('defaults the prepaid date to paidThrough, shows the funds preview and follows an accepted order', async () => {
    let finish: (() => void) | undefined;
    const { fetchMock } = backend(
      {
        ...catalog,
        ...prepaidRoutes,
        [`GET ${INTERNAL}/products`]: only([
          product(P1, { paidThrough: '2026-10-20', needs_topup: null, suspensionCause: null }),
        ]),
        [forProduct('2026-10-20')]: () =>
          json({
            ...FIRST_CHARGE,
            startDate: '2026-10-20',
            required: usd(780),
            available: usd(100),
            shortfall: usd(680),
            amount: usd(780),
            balanceAfter: usd(-680),
          }),
        [`POST ${ORDERS}`]: () =>
          json({ id: 'oa', state: 'inProgress', '@type': 'ProductOrder' }, { status: 201 }),
        'GET /internal/v1/prepaid/command/oa': () =>
          new Promise<Response>((resolve) => {
            finish = () =>
              resolve(
                json({
                  id: 'oa',
                  kind: 'order',
                  state: 'completed',
                  outcome: 'funded',
                  billingAccount: { id: A, name: 'Olga' },
                  dueDate: '2026-10-01',
                  createdAt: '2026-10-01T06:00:00Z',
                  attempts: 1,
                  attemptedAt: null,
                  nextRetryAt: null,
                  reason: null,
                  error: null,
                  needs_topup: null,
                  productOrder: null,
                  products: [],
                  billingRun: null,
                  bills: [],
                }),
              );
          }),
      },
      PREPAID,
    );
    const { dialog } = await openDialog();
    await within(dialog).findByText('Fiber 100');
    const date = within(dialog).getByLabelText('Date') as HTMLInputElement;
    expect(date.value).toBe('2026-10-20');
    expect(date.readOnly).toBe(false);
    expect(date.max).toBe('2026-10-20');
    fireEvent.change(date, { target: { value: '2026-10-25' } });
    // after the paid-through date the order would be refused: the dialog says so
    expect(within(dialog).getByText('Enter a date from 2026-10-01 to 2026-10-20.')).toBeTruthy();
    fireEvent.change(date, { target: { value: '2026-10-20' } });
    expect(
      within(dialog).getByText(/The change applies at the next renewal \(2026-10-20\)/),
    ).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('radio', { name: /Fiber 100/ }));
    expect(await within(dialog).findByTestId('prepaid-required')).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change offering' }));
    await waitFor(() => expect(posts(fetchMock)).toHaveLength(1));
    const body = JSON.parse(String(posts(fetchMock)[0]?.[1]?.body));
    expect(body.requestedStartDate).toBe('2026-10-20T12:00:00+03:00');
    expect(body.productOrderItem[0].productOffering.id).toBe(O2);
    expect(body.productOrderItem[0].product).toEqual({ id: P1, '@type': 'ProductRef' });
    const accepted = await screen.findByText(
      'Mobile L: change to Fiber 100 accepted, the billing worker completes it',
    );
    expect(accepted.closest('[role="status"]')).toBeTruthy();
    await waitFor(() => expect(finish).toBeDefined());
    finish?.();
    await screen.findByText('Change of Mobile L to Fiber 100 completed');
  });
  it('changes a prepaid offering inside the paid interval and shows the credit', async () => {
    const { fetchMock } = backend(
      {
        ...catalog,
        ...prepaidRoutes,
        [`GET ${INTERNAL}/products`]: only([
          product(P1, { paidThrough: '2026-10-20', needs_topup: null, suspensionCause: null }),
        ]),
        [forProduct('2026-10-10')]: () =>
          json({
            ...FIRST_CHARGE,
            startDate: '2026-10-10',
            required: usd(780),
            available: usd(900),
            shortfall: usd(0),
            amount: usd(780),
            credit: usd(300),
            balanceAfter: usd(-360),
          }),
        [`POST ${ORDERS}`]: () =>
          json({ id: 'ob', state: 'inProgress', '@type': 'ProductOrder' }, { status: 201 }),
        'GET /internal/v1/prepaid/command/ob': () =>
          json({
            id: 'ob',
            kind: 'order',
            state: 'pending',
            outcome: null,
            billingAccount: { id: A, name: 'Olga' },
            dueDate: '2026-10-10',
            createdAt: '2026-10-01T06:00:00Z',
            attempts: 0,
            attemptedAt: null,
            nextRetryAt: null,
            reason: null,
            error: null,
            needs_topup: null,
            productOrder: null,
            products: [],
            billingRun: null,
            bills: [],
          }),
      },
      PREPAID,
    );
    const { dialog } = await openDialog();
    await within(dialog).findByText('Fiber 100');
    fireEvent.change(within(dialog).getByLabelText('Date'), { target: { value: '2026-10-10' } });
    fireEvent.click(within(dialog).getByRole('radio', { name: /Fiber 100/ }));
    await within(dialog).findByTestId('prepaid-required');
    expect(within(dialog).getByText('Held now')).toBeTruthy();
    expect(within(dialog).getByText('Credit for unused days')).toBeTruthy();
    expect(within(dialog).getByText('300.00 USD')).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change offering' }));
    await waitFor(() => expect(posts(fetchMock)).toHaveLength(1));
    const body = JSON.parse(String(posts(fetchMock)[0]?.[1]?.body));
    expect(body.requestedStartDate).toBe('2026-10-10T12:00:00+03:00');
    expect(body.productOrderItem[0].product).toEqual({ id: P1, '@type': 'ProductRef' });
  });
  it('uses today for a prepaid product whose paid interval has ended', async () => {
    const { fetchMock } = backend(
      {
        ...catalog,
        ...prepaidRoutes,
        [`GET ${INTERNAL}/products`]: only([
          product(P1, { paidThrough: '2026-09-20', needs_topup: null, suspensionCause: null }),
        ]),
        [forProduct('2026-10-01')]: () => json(FIRST_CHARGE),
        [`POST ${ORDERS}`]: completed,
      },
      PREPAID,
    );
    const { dialog } = await openDialog();
    await within(dialog).findByText('Fiber 100');
    expect((within(dialog).getByLabelText('Date') as HTMLInputElement).value).toBe('2026-10-01');
    fireEvent.click(within(dialog).getByRole('radio', { name: /Fiber 100/ }));
    await within(dialog).findByTestId('first-charge');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change offering' }));
    await screen.findByRole('status');
    expect(JSON.parse(String(posts(fetchMock)[0]?.[1]?.body)).requestedStartDate).toBe(
      '2026-10-01T12:00:00+03:00',
    );
  });
  it('shows the server rejection and a 422 and keeps the dialog open', async () => {
    let answer = 0;
    backend({
      ...catalog,
      [preview('2026-10-28')]: () => json({ ...FIRST_CHARGE, startDate: '2026-10-28' }),
      [`POST ${ORDERS}`]: () =>
        answer++ === 0
          ? json(
              {
                id: 'o2',
                state: 'rejected',
                '@type': 'ProductOrder',
                productOrderErrorMessage: [
                  {
                    code: 'offeringChangeNotAtRenewal',
                    reason: 'a prepaid offering changes at its renewal on 2026-10-20',
                  },
                ],
              },
              { status: 201 },
            )
          : tmfError(422, 'offeringChangeNotAtRenewal: a prepaid offering changes at its renewal'),
    });
    const { dialog } = await openDialog();
    await within(dialog).findByText('Fiber 100');
    fireEvent.click(within(dialog).getByRole('radio', { name: /Fiber 100/ }));
    await within(dialog).findByTestId('first-charge');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change offering' }));
    expect(await within(dialog).findByRole('alert')).toHaveProperty(
      'textContent',
      expect.stringContaining(
        'Choose a date from today to the prepaid product’s paid-through date for the offering change.',
      ),
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change offering' }));
    await waitFor(() =>
      expect(within(dialog).getByRole('alert').textContent).toContain('offeringChangeNotAtRenewal'),
    );
    expect(screen.getByRole('dialog')).toBe(dialog);
  });
  // #487: the filter, a keyboard pick and the unknown outcome of the change order
  it('filters offerings by name or code and picks one from the keyboard', async () => {
    backend({
      ...catalog,
      [CATALOG]: () =>
        json(
          [
            offering(O1, 'Mobile L', 'pr1'),
            offering(O2, 'Fiber 100', 'pr2'),
            offering('o3', 'Fiber 500', 'pr2'),
          ],
          { total: 3 },
        ),
      [preview('2026-10-28')]: pending,
      [`GET ${INTERNAL}/firstCharge?productOffering.id=o3&startDate=2026-10-28`]: pending,
    });
    const { dialog } = await openDialog();
    await within(dialog).findByRole('radio', { name: /Fiber 100/ });
    const filter = within(dialog).getByLabelText('Filter offerings');
    fireEvent.change(filter, { target: { value: ' 500 ' } });
    expect(within(dialog).queryByRole('radio', { name: /Fiber 100/ })).toBeNull();
    // the code matches too (offeringCode: the upper-case name)
    fireEvent.change(filter, { target: { value: 'FIBER 1' } });
    const fiber = within(dialog).getByRole('radio', { name: /Fiber 100/ });
    expect(within(dialog).queryByRole('radio', { name: /Fiber 500/ })).toBeNull();
    fireEvent.keyDown(fiber, { key: 'Tab' });
    expect(fiber.getAttribute('aria-checked')).toBe('false');
    fireEvent.keyDown(fiber, { key: ' ' });
    expect(fiber.getAttribute('aria-checked')).toBe('true');
    fireEvent.change(filter, { target: { value: '' } });
    const other = within(dialog).getByRole('radio', { name: /Fiber 500/ });
    fireEvent.keyDown(other, { key: 'Enter' });
    expect(other.getAttribute('aria-checked')).toBe('true');
    expect(fiber.getAttribute('aria-checked')).toBe('false');
  });
  it('says a change order with no answer may have happened and Refresh reloads the card', async () => {
    let productReads = 0;
    const { fetchMock } = backend({
      ...catalog,
      [`GET ${INTERNAL}/products`]: () => {
        productReads += 1;
        return json([product(P1, {})], { total: 1 });
      },
      [preview('2026-10-28')]: () => json({ ...FIRST_CHARGE, startDate: '2026-10-28' }),
      [`POST ${ORDERS}`]: () => tmfError(502, 'bad gateway'),
    });
    const { dialog } = await openDialog();
    fireEvent.click(await within(dialog).findByRole('radio', { name: /Fiber 100/ }));
    await within(dialog).findByTestId('first-charge');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change offering' }));
    await within(dialog).findByText(/The request was sent but no answer came back/);
    expect(dialog.querySelector('.bss-write-note')?.textContent).toBe(
      'Unsure whether it was saved. The request was sent but no answer came back. Refresh to read it back before trying again.',
    );
    // the choice stays for a look before trying again
    expect(
      within(dialog)
        .getByRole('radio', { name: /Fiber 100/ })
        .getAttribute('aria-checked'),
    ).toBe('true');
    const before = productReads;
    fireEvent.click(within(dialog).getByRole('button', { name: 'Refresh' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    await waitFor(() => expect(productReads).toBeGreaterThan(before));
    expect(posts(fetchMock)).toHaveLength(1);
  });
  it('keeps the change dialog open on Escape while the order is in flight', async () => {
    let answer: ((response: Response) => void) | undefined;
    backend({
      ...catalog,
      [preview('2026-10-28')]: () => json({ ...FIRST_CHARGE, startDate: '2026-10-28' }),
      [`POST ${ORDERS}`]: () =>
        new Promise<Response>((resolve) => {
          answer = resolve;
        }),
    });
    const { dialog } = await openDialog();
    fireEvent.click(await within(dialog).findByRole('radio', { name: /Fiber 100/ }));
    await within(dialog).findByTestId('first-charge');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change offering' }));
    await waitFor(() => expect(answer).toBeDefined());
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.getByRole('dialog')).toBe(dialog);
    answer?.(tmfError(422, 'the offering is retired'));
    await within(dialog).findByText(/the offering is retired/);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});
