import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, stubFetch, tmfError, type Handler } from '../../test/fetch';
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
  product,
  PRODUCTS,
  backend,
  open,
  productMenu,
  productRow,
  BUCKET,
} from '../../test/subscriberCardKit';

describe('product actions', () => {
  const CANCEL = '/tmf-api/productOrderingManagement/v5/cancelProductOrder';
  const CMD = '/internal/v1/prepaid/command';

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

  const openMenu = (row: HTMLElement) =>
    fireEvent.click(within(row).getByRole('button', { name: 'Actions' }));

  const prepaidBackend = (routes: Record<string, Handler>) =>
    backend({ [BUCKETS]: bucket, [FAILED]: only([]), ...routes }, PREPAID);

  it('shows a Resume refusal after Suspend completes and the card reloads', async () => {
    let suspended = false;
    const { fetchMock } = backend({
      [`GET ${INTERNAL}/products`]: () =>
        json([product(P1, { status: suspended ? 'suspended' : 'active' })], { total: 1 }),
      [`POST ${ORDERS}`]: () => {
        if (!suspended) {
          suspended = true;
          return completed();
        }
        return json(
          {
            id: 'r1',
            state: 'rejected',
            productOrderErrorMessage: [
              { code: 'openModifyItem', reason: 'another order already changes its status today' },
            ],
          },
          { status: 201 },
        );
      },
    });
    await open();
    let row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'Suspend…' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Suspend' }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.filter(([url]) => url === `${INTERNAL}/products`)).toHaveLength(
        2,
      ),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'Resume…' }));
    const dialog = screen.getByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Resume' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert.textContent).toContain('Refused.');
    expect(alert.textContent).toContain(
      'Another order already changes this product. Undo that change first.',
    );
    expect(within(alert).getByText('openModifyItem').className).toContain('code');
    expect(alert.closest('.bss-write-actions')).toBeNull();
    expect(screen.getByRole('dialog')).toBe(dialog);
    expect((within(dialog).getByLabelText('Date') as HTMLInputElement).value).toBe('2026-10-01');
  });
  it.each([
    ['Suspend', 'active'],
    ['Resume', 'suspended'],
    ['End on a date', 'active'],
  ])('keeps %s inputs and maps a refused order above its footer', async (action, status) => {
    backend({
      ...products([product(P1, { status })]),
      [`POST ${ORDERS}`]: () =>
        json(
          {
            id: 'r1',
            state: 'rejected',
            productOrderErrorMessage: [{ code: 'openModifyItem', reason: 'server reason' }],
          },
          { status: 201 },
        ),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: `${action}…` }));
    const dialog = screen.getByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Date'), { target: { value: '2026-11-03' } });
    fireEvent.click(within(dialog).getByRole('button', { name: action }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert.textContent).toContain(
      'Another order already changes this product. Undo that change first.',
    );
    expect(alert.textContent).toContain('openModifyItem');
    expect(alert.closest('.bss-write-actions')).toBeNull();
    expect(screen.getByRole('dialog')).toBe(dialog);
    expect((within(dialog).getByLabelText('Date') as HTMLInputElement).value).toBe('2026-11-03');
  });
  it('keeps the dialog open and shows the reasons of a rejected order', async () => {
    backend({
      [`POST ${ORDERS}`]: () =>
        json(
          {
            id: 'o1',
            state: 'rejected',
            productOrderErrorMessage: [{ code: 'x', reason: 'the product is not active' }],
            '@type': 'ProductOrder',
          },
          { status: 201 },
        ),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'Suspend…' }));
    const dialog = screen.getByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Date'), { target: { value: '2026-11-03' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Suspend' }));
    expect(await within(dialog).findByText('the product is not active')).toBeTruthy();
    expect((within(dialog).getByLabelText('Date') as HTMLInputElement).value).toBe('2026-11-03');
    expect(screen.queryByRole('status')).toBeNull();
  });
  it('shows pending changes and undoes one by cancelling its order', async () => {
    const pendingChanges = [
      {
        kind: 'status',
        date: '2026-11-03',
        status: 'suspended',
        productOrder: { id: 'ord-s', href: '/o/ord-s' },
      },
      {
        kind: 'offering',
        date: '2026-11-01',
        productOffering: { id: O2, name: 'Basic 20' },
        productOrder: { id: 'ord-o', href: '/o/ord-o' },
      },
    ];
    const { fetchMock } = prepaidBackend({
      ...products([product(P1, { pendingChanges, paidThrough: '2026-10-20', needs_topup: null })]),
      [`POST ${CANCEL}`]: () =>
        json({ id: 'k1', state: 'done', '@type': 'CancelProductOrder' }, { status: 201 }),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    const lines = within(row).getAllByText(/on 2026-1/);
    for (const line of lines) {
      const subrow = line.closest('.subscriber-pending-change');
      expect(subrow?.getAttribute('role')).toBe('row');
      expect(subrow?.parentElement).toBe(row);
      expect(within(subrow as HTMLElement).getByText('Pending change')).toBeTruthy();
    }
    expect(lines.map((l) => l.textContent?.replace(/Undo$/, '').trim())).toEqual([
      'Suspends on 2026-11-03',
      'Changes to Basic 20 on 2026-11-01',
    ]);
    const undo = within(row).getAllByRole('button', { name: 'Undo' });
    expect(undo[0]).toBe(expectUi('ui.subscriber.undoChange'));
    fireEvent.click(undo[0] as HTMLElement);
    await screen.findByRole('status');
    expect(JSON.parse(String(posts(fetchMock)[0]?.[1]?.body))).toEqual({
      '@type': 'CancelProductOrder',
      productOrder: { id: 'ord-s', '@type': 'ProductOrderRef' },
    });
  });
  it('says a prepaid offering change dated in the past waits for funds, and shows a 409', async () => {
    prepaidBackend({
      ...products([
        product(P1, {
          paidThrough: '2026-09-25',
          needs_topup: null,
          pendingChanges: [
            {
              kind: 'offering',
              date: '2026-09-25',
              productOffering: { id: O2, name: 'Basic 20' },
              productOrder: { id: 'ord-o', href: '/o/ord-o' },
            },
          ],
        }),
      ]),
      [`POST ${CANCEL}`]: () => tmfError(409, 'the change was already applied'),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    expect(
      within(row).getByText(/Changes to Basic 20 on 2026-09-25 \(waits for funds\)/),
    ).toBeTruthy();
    fireEvent.click(within(row).getByRole('button', { name: 'Undo' }));
    expect(await within(row).findByRole('alert')).toHaveProperty(
      'textContent',
      expect.stringContaining('the change was already applied'),
    );
  });
  // #487: a refused change keeps the dialog and its date; an unknown outcome offers Refresh,
  // which closes the dialog and reloads the card
  it('keeps a refused suspend in the dialog and refreshes after an unknown outcome', async () => {
    let answer = () => tmfError(422, 'the date is outside the paid period');
    let productReads = 0;
    const { fetchMock } = backend({
      [`GET ${INTERNAL}/products`]: () => {
        productReads += 1;
        return json(PRODUCTS, { total: PRODUCTS.length });
      },
      [`POST ${ORDERS}`]: () => answer(),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'Suspend…' }));
    const dialog = screen.getByRole('dialog', { name: 'Suspend: Mobile L' });
    fireEvent.change(within(dialog).getByLabelText('Date'), { target: { value: '2026-11-03' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Suspend' }));
    expect((await within(dialog).findByRole('alert')).textContent).toContain(
      'the date is outside the paid period',
    );
    expect(within(dialog).queryByRole('button', { name: 'Refresh' })).toBeNull();
    expect(within(dialog).getByLabelText('Date')).toHaveProperty('value', '2026-11-03');

    answer = () => tmfError(504, 'upstream timed out');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Suspend' }));
    await within(dialog).findByText(/The request was sent but no answer came back/);
    expect(dialog.querySelector('.bss-write-note')?.textContent).toBe(
      'Unsure whether it was saved. The request was sent but no answer came back. Refresh to read it back before trying again.',
    );
    const before = productReads;
    fireEvent.click(within(dialog).getByRole('button', { name: 'Refresh' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    await waitFor(() => expect(productReads).toBeGreaterThan(before));
    expect(posts(fetchMock)).toHaveLength(2);
  });
  it('keeps the suspend dialog open on Escape while the order is in flight', async () => {
    let answer: ((response: Response) => void) | undefined;
    backend({
      [`POST ${ORDERS}`]: () =>
        new Promise<Response>((resolve) => {
          answer = resolve;
        }),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    openMenu(row);
    fireEvent.click(within(productMenu(row)).getByRole('menuitem', { name: 'Suspend…' }));
    const dialog = screen.getByRole('dialog', { name: 'Suspend: Mobile L' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Suspend' }));
    await waitFor(() => expect(answer).toBeDefined());
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.getByRole('dialog', { name: 'Suspend: Mobile L' })).toBeTruthy();
    answer?.(tmfError(422, 'the date is taken'));
    await within(dialog).findByText(/the date is taken/);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});
