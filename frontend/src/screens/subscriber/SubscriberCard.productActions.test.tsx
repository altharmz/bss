import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, stubFetch, type Handler } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import { accountBody } from '../../test/fixtures';
import {
  A,
  C,
  O1,
  O2,
  P1,
  P2,
  P3,
  ORDERS,
  INTERNAL,
  usd,
  product,
  FIRST_CHARGE,
  backend,
  open,
  productMenu,
  productAction,
  productRow,
  BUCKET,
} from '../../test/subscriberCardKit';

describe('product actions', () => {
  const CMD = '/internal/v1/prepaid/command';
  const ORDER_ID = 'a0000001-0000-4000-8000-0000000000a1';
  const PREPAID = accountBody(
    A,
    { id: C, name: 'Olga Kuznetsova' },
    { ratingType: 'prepaid', accountBalance: [{ amount: usd(120), '@type': 'AccountBalance' }] },
  );
  const BUCKETS = `GET /tmf-api/prepayBalanceManagement/v4/bucket?partyAccount.id=${A}&offset=0&limit=100`;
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
  const FAILED = `GET ${CMD}?billingAccount.id=${A}&state=failedTechnical&offset=0&limit=100`;
  const completed = () =>
    json({ id: 'o1', state: 'completed', '@type': 'ProductOrder' }, { status: 201 });
  const only = (rows: object[]) => () => json(rows, { total: rows.length });
  const products = (rows: object[]) => ({ [`GET ${INTERNAL}/products`]: only(rows) });
  const posts = (fetchMock: ReturnType<typeof stubFetch>['fetchMock']) =>
    fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST');
  const menuOf = (row: HTMLElement) => within(row).queryByRole('button', { name: 'Actions' });
  const openMenu = (row: HTMLElement) =>
    fireEvent.click(within(row).getByRole('button', { name: 'Actions' }));
  const items = (row: HTMLElement) =>
    within(productMenu(row))
      .queryAllByRole('menuitem')
      .map((b) => b.textContent);
  const prepaidBackend = (routes: Record<string, Handler>) =>
    backend({ [BUCKETS]: bucket, [FAILED]: only([]), ...routes }, PREPAID);
  it('offers the menu items each status and cause allows', async () => {
    backend(
      products([
        product(P1, {}),
        product(P2, { status: 'suspended', productOffering: { id: O2, name: 'Fiber 100' } }),
        product(P3, {
          pendingChanges: [
            {
              kind: 'status',
              date: '2026-11-03',
              status: 'suspended',
              productOrder: { id: 'ord-s', href: '/o' },
            },
          ],
          productOffering: { id: O2, name: 'Pending 1' },
        }),
        product('p0000004-0000-4000-8000-000000000004', {
          status: 'pendingTerminate',
          terminationDate: '2026-10-13',
          productOffering: { id: O2, name: 'Ending 1' },
        }),
      ]),
    );
    await open();
    const active = await waitFor(() => productRow('Mobile L'));
    expect(within(active).getByRole('button', { name: 'Actions' })).toBe(
      expectUi('ui.subscriber.productActions'),
    );
    openMenu(active);
    expect(items(active)).toEqual([
      'Subscriber number',
      'Number Transfer PIN…',
      'Deactivate',
      'Suspend…',
      'Change offering…',
      'End on a date…',
    ]);
    expect(within(productMenu(active)).getByRole('menuitem', { name: 'Suspend…' })).toBe(
      expectUi('ui.subscriber.suspend'),
    );
    expect(within(productMenu(active)).getByRole('menuitem', { name: 'End on a date…' })).toBe(
      expectUi('ui.subscriber.endOnDate'),
    );
    expect(within(productMenu(active)).getByRole('menuitem', { name: 'Change offering…' })).toBe(
      expectUi('ui.subscriber.changeOffering'),
    );
    expect(
      within(productMenu(active)).getByRole('menuitem', { name: 'Number Transfer PIN…' }),
    ).toBe(expectUi('ui.subscriber.transferPinItem'));
    const suspended = productRow('Fiber 100');
    openMenu(suspended);
    expect(items(suspended)).toEqual([
      'Subscriber number',
      'Number Transfer PIN…',
      'Deactivate',
      'Resume…',
      'Change offering…',
      'End on a date…',
    ]);
    expect(within(productMenu(suspended)).getByRole('menuitem', { name: 'Resume…' })).toBe(
      expectUi('ui.subscriber.resume'),
    );
    // a pending status change leaves no second one; an ending product only its Undo
    const pending = productRow('Pending 1');
    expect(expectUi('ui.subscriber.pendingChange').textContent).toContain('2026-11-03');
    openMenu(pending);
    expect(items(pending)).toEqual([
      'Subscriber number',
      'Number Transfer PIN…',
      'Deactivate',
      'Change offering…',
      'End on a date…',
    ]);
    expect(menuOf(productRow('Ending 1'))).toBeNull();
  });
  it('offers no Resume for a funding or account suspension; funding gets a Top up', async () => {
    prepaidBackend(
      products([
        product(P1, {
          status: 'suspended',
          suspensionCause: 'funding',
          paidThrough: '2026-10-12',
          needs_topup: {
            required: 30,
            available: 12.25,
            shortfall: 17.75,
            observedAt: '2026-10-12T00:30:00Z',
          },
        }),
        product(P2, {
          status: 'suspended',
          suspensionCause: 'account',
          paidThrough: '2026-10-12',
          needs_topup: null,
          productOffering: { id: O2, name: 'Fiber 100' },
        }),
        product(P3, {
          status: 'suspended',
          suspensionCause: 'manual',
          paidThrough: '2026-10-12',
          needs_topup: null,
          productOffering: { id: O2, name: 'Manual 1' },
        }),
      ]),
    );
    await open();
    const funding = await waitFor(() => productRow('Mobile L'));
    openMenu(funding);
    expect(items(funding)).toEqual([
      'Subscriber number',
      'Number Transfer PIN…',
      'Device…',
      'Top up',
      'Deactivate',
      'Change offering…',
      'End on a date…',
    ]);
    expect(within(productMenu(funding)).getByRole('menuitem', { name: 'Top up' })).toBe(
      expectUi('ui.subscriber.topUpProduct'),
    );
    expect(within(funding).getByText(/Waiting for funds: short 17\.75/)).toBeTruthy();
    openMenu(productRow('Fiber 100'));
    expect(items(productRow('Fiber 100'))).toEqual([
      'Subscriber number',
      'Number Transfer PIN…',
      'Device…',
      'Deactivate',
      'Change offering…',
      'End on a date…',
    ]);
    openMenu(productRow('Manual 1'));
    expect(items(productRow('Manual 1'))).toEqual([
      'Subscriber number',
      'Number Transfer PIN…',
      'Device…',
      'Deactivate',
      'Resume…',
      'Change offering…',
      'End on a date…',
    ]);

    fireEvent.click(productAction(funding, 'Top up'));
    const form = await screen.findByRole('dialog', { name: /Top up/ });
    expect((within(form).getByLabelText('Amount') as HTMLInputElement).value).toBe('17.75');
  });
  it('suspends a postpaid product on a future date with the pinned order body', async () => {
    const { fetchMock } = backend({ [`POST ${ORDERS}`]: completed });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'Suspend…' }));
    const dialog = screen.getByRole('dialog');
    expect(dialog).toBe(expectUi('ui.subscriber.productChange'));
    expect(
      within(dialog).getByText(/Billing does not change while a product is suspended/),
    ).toBeTruthy();
    const date = within(dialog).getByLabelText('Date') as HTMLInputElement;
    expect(date.value).toBe('2026-10-01');
    expect(date.readOnly).toBe(false);
    fireEvent.change(date, { target: { value: '2026-11-03' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Suspend' }));

    expect(await screen.findByRole('status')).toHaveProperty(
      'textContent',
      'Mobile L: suspend recorded for 2026-11-03',
    );
    expect(JSON.parse(String(posts(fetchMock)[0]?.[1]?.body))).toEqual({
      '@type': 'ProductOrder',
      billingAccount: { id: A, '@type': 'BillingAccountRef' },
      requestedStartDate: '2026-11-03T12:00:00+03:00',
      productOrderItem: [
        {
          '@type': 'ProductOrderItem',
          id: '1',
          action: 'modify',
          product: { id: P1, '@type': 'ProductRef', status: 'suspended' },
        },
      ],
    });
    expect(screen.queryByRole('dialog')).toBeNull();
  });
  it('does not end a product on Enter from its date field', async () => {
    const { fetchMock } = backend({ [`POST ${ORDERS}`]: completed });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'End on a date…' }));
    const dialog = screen.getByRole('dialog');
    fireEvent.keyDown(within(dialog).getByLabelText('Date'), { key: 'Enter' });
    expect(posts(fetchMock)).toEqual([]);
    expect(screen.getByRole('dialog')).toBe(dialog);
  });
  it('ends a postpaid product on a date with a delete item and says how it is billed', async () => {
    const { fetchMock } = backend({ [`POST ${ORDERS}`]: completed });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'End on a date…' }));
    const dialog = screen.getByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Date'), { target: { value: '2026-11-03' } });
    expect(
      within(dialog).getByText('The product is billed up to the day before 2026-11-03.'),
    ).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'End on a date' }));
    await screen.findByRole('status');
    expect(JSON.parse(String(posts(fetchMock)[0]?.[1]?.body))).toEqual({
      '@type': 'ProductOrder',
      billingAccount: { id: A, '@type': 'BillingAccountRef' },
      requestedStartDate: '2026-11-03T12:00:00+03:00',
      productOrderItem: [
        {
          '@type': 'ProductOrderItem',
          id: '1',
          action: 'delete',
          product: { id: P1, '@type': 'ProductRef' },
        },
      ],
    });
  });
  it('resumes a prepaid product today (date fixed) and follows the accepted order', async () => {
    const { fetchMock } = prepaidBackend({
      [`GET ${INTERNAL}/firstCharge?productOffering.id=${O1}&startDate=2026-10-01`]: () =>
        json({ ...FIRST_CHARGE, shortfall: usd(0), required: usd(585), available: usd(900) }),
      ...products([
        product(P1, {
          status: 'suspended',
          suspensionCause: 'manual',
          paidThrough: '2026-09-20',
          needs_topup: null,
        }),
      ]),
      [`POST ${ORDERS}`]: () =>
        json({ id: ORDER_ID, state: 'inProgress', '@type': 'ProductOrder' }, { status: 201 }),
      [`GET ${CMD}/${ORDER_ID}`]: () =>
        json({
          id: ORDER_ID,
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
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'Resume…' }));
    const dialog = screen.getByRole('dialog');
    const date = within(dialog).getByLabelText('Date') as HTMLInputElement;
    expect([date.value, date.readOnly]).toEqual(['2026-10-01', false]);
    expect(
      within(dialog).getByText(/The paid interval has ended: resuming starts a new interval/),
    ).toBeTruthy();
    await within(dialog).findByTestId('prepaid-required');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Resume' }));

    expect(await screen.findByText('Resume of Mobile L completed')).toBeTruthy();
    expect(JSON.parse(String(posts(fetchMock)[0]?.[1]?.body))).toEqual({
      '@type': 'ProductOrder',
      billingAccount: { id: A, '@type': 'BillingAccountRef' },
      requestedStartDate: '2026-10-01T12:00:00+03:00',
      productOrderItem: [
        {
          '@type': 'ProductOrderItem',
          id: '1',
          action: 'modify',
          product: { id: P1, '@type': 'ProductRef', status: 'active' },
        },
      ],
    });
  });
  it('suspends a prepaid product on a later date with the pinned order body', async () => {
    const { fetchMock } = prepaidBackend({
      ...products([product(P1, { paidThrough: '2026-10-20', needs_topup: null })]),
      [`POST ${ORDERS}`]: () =>
        json({ id: ORDER_ID, state: 'inProgress', '@type': 'ProductOrder' }, { status: 201 }),
      [`GET ${CMD}/${ORDER_ID}`]: () =>
        json({
          id: ORDER_ID,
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
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'Suspend…' }));
    const dialog = screen.getByRole('dialog');
    const date = within(dialog).getByLabelText('Date') as HTMLInputElement;
    expect([date.value, date.readOnly]).toEqual(['2026-10-01', false]);
    expect(within(dialog).getByText(/Paid days are not extended by a suspension\./)).toBeTruthy();
    fireEvent.change(date, { target: { value: '2026-10-12' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Suspend' }));

    expect(
      await screen.findByText(/suspend accepted, the billing worker completes it/),
    ).toBeTruthy();
    expect(JSON.parse(String(posts(fetchMock)[0]?.[1]?.body))).toEqual({
      '@type': 'ProductOrder',
      billingAccount: { id: A, '@type': 'BillingAccountRef' },
      requestedStartDate: '2026-10-12T12:00:00+03:00',
      productOrderItem: [
        {
          '@type': 'ProductOrderItem',
          id: '1',
          action: 'modify',
          product: { id: P1, '@type': 'ProductRef', status: 'suspended' },
        },
      ],
    });
  });
  it('ends a prepaid product on a date and says unused days are credited', async () => {
    const { fetchMock } = prepaidBackend({
      ...products([product(P1, { paidThrough: '2026-10-20', needs_topup: null })]),
      [`POST ${ORDERS}`]: () =>
        json({ id: ORDER_ID, state: 'inProgress', '@type': 'ProductOrder' }, { status: 201 }),
      [`GET ${CMD}/${ORDER_ID}`]: () => new Promise<Response>(() => {}),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'End on a date…' }));
    const dialog = screen.getByRole('dialog');
    expect((within(dialog).getByLabelText('Date') as HTMLInputElement).readOnly).toBe(false);
    fireEvent.change(within(dialog).getByLabelText('Date'), { target: { value: '2026-10-10' } });
    expect(
      within(dialog).getByText('Unused paid days from 2026-10-10 are credited to the balance.'),
    ).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'End on a date' }));
    expect(
      await screen.findByText('Mobile L: end on a date accepted, the billing worker completes it'),
    ).toBeTruthy();
    expect(JSON.parse(String(posts(fetchMock)[0]?.[1]?.body))).toMatchObject({
      requestedStartDate: '2026-10-10T12:00:00+03:00',
      productOrderItem: [{ action: 'delete', product: { id: P1, '@type': 'ProductRef' } }],
    });
  });
});
