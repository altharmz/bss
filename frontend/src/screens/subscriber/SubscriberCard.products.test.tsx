import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, tmfError, pending } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import { pickOption } from '../../test/combobox';
import {
  A,
  O2,
  P1,
  P2,
  ORDERS,
  INTERNAL,
  product,
  backend,
  open,
  productAction,
  productRow,
  P3,
} from '../../test/subscriberCardKit';
import { NUMBERS } from '../../api/numbers';

describe('subscriber card', () => {
  it('deactivates through a TMF622 delete order, confirming first', async () => {
    let completed = 0;
    const { fetchMock } = backend({
      [`POST ${ORDERS}`]: () => {
        completed++;
        return json({ id: 'o1', state: 'completed', '@type': 'ProductOrder' }, { status: 201 });
      },
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    expect(productAction(row, 'Deactivate')).toBe(expectUi('ui.subscriber.deactivate'));
    fireEvent.click(productAction(row, 'Deactivate'));
    expect(within(screen.getByRole('dialog')).getByLabelText('Date')).toBeTruthy();
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    expect(completed).toBe(0);
    fireEvent.click(productAction(row, 'Deactivate'));
    fireEvent.click(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'End on a date' }),
    );

    expect(await screen.findByRole('status')).toHaveProperty(
      'textContent',
      'Mobile L deactivated as of 2026-10-01',
    );
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      '@type': 'ProductOrder',
      billingAccount: { id: A, '@type': 'BillingAccountRef' },
      productOrderItem: [
        {
          '@type': 'ProductOrderItem',
          id: '1',
          action: 'delete',
          product: { id: P1, '@type': 'ProductRef' },
        },
      ],
    });
    // the card reloads: products asked for a second time
    await waitFor(() =>
      expect(fetchMock.mock.calls.filter(([url]) => url === `${INTERNAL}/products`)).toHaveLength(
        2,
      ),
    );
  });
  it('keeps a rejected deactivation in its dialog', async () => {
    backend({
      [`POST ${ORDERS}`]: () =>
        json(
          {
            id: 'o1',
            state: 'rejected',
            productOrderErrorMessage: [
              { code: 'accountNotActive', reason: 'the billing account is Suspended' },
            ],
            '@type': 'ProductOrder',
          },
          { status: 201 },
        ),
    });
    await open();
    const row = await waitFor(() => productRow('Mobile L'));
    fireEvent.click(productAction(row, 'Deactivate'));
    fireEvent.click(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'End on a date' }),
    );
    expect(
      await within(screen.getByRole('dialog')).findByText(
        'The billing account must be active for this order.',
      ),
    ).toBeTruthy();
    expect(screen.queryByRole('status')).toBeNull(); // no success toast
  });
  const CANCEL = '/tmf-api/productOrderingManagement/v5/cancelProductOrder';
  const ENDING_PRODUCT = {
    id: P2,
    status: 'pendingTerminate',
    productOrderItem: [
      { orderId: 'order-add', role: 'creation', orderItemAction: 'add' },
      { orderId: 'order-end', role: 'termination', orderItemAction: 'delete' },
    ],
    '@type': 'Product',
  };
  it('undoes a pending deactivation by cancelling the order that ends the product', async () => {
    const { fetchMock } = backend({
      [`GET /tmf-api/productInventory/v5/product/${P2}`]: () => json(ENDING_PRODUCT),
      [`POST ${CANCEL}`]: () =>
        json({ id: 'k1', state: 'done', '@type': 'CancelProductOrder' }, { status: 201 }),
    });
    await open();
    const row = await waitFor(() => productRow('Fiber 100'));
    const undo = within(row).getByRole('button', { name: 'Undo deactivation' });
    expect(undo).toBe(expectUi('ui.subscriber.undoDeactivation'));
    expect(
      within(productRow('Mobile L')).queryByRole('button', { name: 'Undo deactivation' }),
    ).toBeNull();
    fireEvent.click(undo);

    expect(await screen.findByRole('status')).toHaveProperty(
      'textContent',
      'Fiber 100 stays active: the deactivation was cancelled',
    );
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(post?.[0]).toBe(CANCEL);
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      '@type': 'CancelProductOrder',
      productOrder: { id: 'order-end', '@type': 'ProductOrderRef' },
    });
  });
  it('shows why a deactivation cannot be undone any more', async () => {
    backend({
      [`GET /tmf-api/productInventory/v5/product/${P2}`]: () => json(ENDING_PRODUCT),
      [`POST ${CANCEL}`]: () => tmfError(409, 'billing already charged its product'),
    });
    await open();
    const row = await waitFor(() => productRow('Fiber 100'));
    fireEvent.click(within(row).getByRole('button', { name: 'Undo deactivation' }));
    expect(await within(row).findByRole('alert')).toHaveProperty(
      'textContent',
      expect.stringContaining('billing already charged its product'),
    );
    expect(screen.queryByRole('status')).toBeNull();
  });
});

describe('product identities (#456)', () => {
  const identities = (name: string) =>
    productRow(name).querySelector('[data-ui="ui.subscriber.productNumber"]');

  it('shows each line number, its IMSI and SIM, and — for a product without them', async () => {
    const rows = [
      product(P1, {
        msisdn: '12025550101',
        imsi: '310260000000001',
        iccid: '8901260000000000001',
      }),
      product(P2, {
        msisdn: '12025550102',
        productOffering: { id: O2, name: 'Fiber 100', code: null },
      }),
      product(P3, { productOffering: { id: O2, name: 'No number', code: null } }),
    ];
    backend({ [`GET ${INTERNAL}/products`]: () => json(rows, { total: rows.length }) });
    await open();
    await waitFor(() => productRow('Mobile L'));
    expect(screen.getByRole('columnheader', { name: 'Number' })).toBeTruthy();

    const sim = identities('Mobile L');
    expect(sim?.textContent).toBe('12025550101IMSI 310260000000001SIM 8901260000000000001');
    expectUi('ui.subscriber.productNumber');
    expect(identities('Fiber 100')?.textContent).toBe('12025550102');
    expect(identities('No number')).toBeNull();
    expect(within(productRow('No number')).getByText('—')).toBeTruthy();
  });

  // #487: an accepted number change closes the dialog, says so and is followed on the card
  it('marks only a line the network never activated', async () => {
    const named = (id: string, name: string, onNetwork: boolean | null) =>
      product(id, { productOffering: { id: O2, name, code: null }, onNetwork });
    const rows = [
      named(P1, 'Old line', false),
      named(P2, 'New line', true),
      named(P3, 'No line', null),
    ];
    backend({ [`GET ${INTERNAL}/products`]: () => json(rows, { total: rows.length }) });
    await open();
    const row = await waitFor(() => productRow('Old line'));
    expect(row.textContent).toContain('Not on the network');
    expect(document.querySelectorAll('[data-ui="ui.subscriber.notOnNetwork"]')).toHaveLength(1);
  });

  it('follows a subscriber number change the card accepted', async () => {
    const OLD = '10000000-0000-4000-8000-0000000000aa';
    const NEW = '10000000-0000-4000-8000-0000000000bb';
    const number = (id: string, value: string, allocationStatus: string) => ({
      id,
      '@type': 'LogicalResource',
      name: `MSISDN ${value}`,
      value,
      allocationStatus,
      administrativeState: 'unlocked',
      usageState: 'idle',
    });
    const numbers = [
      number(OLD, '12025550122', 'allocated'),
      number(NEW, '12025550123', 'available'),
    ];
    const { fetchMock } = backend({
      [`GET /tmf-api/productInventory/v5/product/${P1}`]: () =>
        json({
          id: P1,
          status: 'active',
          productSpecification: { id: 'spec' },
          realizingResource: [{ id: OLD, name: '12025550122' }],
        }),
      'GET /tmf-api/productCatalogManagement/v5/productSpecification/spec': () =>
        json({ resourceSpecification: [{ id: 'msisdn' }] }),
      [`GET ${NUMBERS}?*`]: (url) => {
        const query = new URL(url ?? '', 'http://test').searchParams;
        return json(
          numbers.filter(
            (n) =>
              (!query.has('allocationStatus') ||
                n.allocationStatus === query.get('allocationStatus')) &&
              (!query.has('value') || n.value === query.get('value')),
          ),
        );
      },
      ...Object.fromEntries(numbers.map((n) => [`GET ${NUMBERS}/${n.id}`, () => json(n)])),
      [`POST ${ORDERS}`]: () =>
        json({ id: 'o-number', state: 'inProgress', '@type': 'ProductOrder' }, { status: 201 }),
      'GET /internal/v1/prepaid/command/o-number': pending,
    });
    await open();
    fireEvent.click(
      productAction(await waitFor(() => productRow('Mobile L')), 'Subscriber number'),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Subscriber number' });
    const picker = await within(dialog).findByRole('combobox', { name: 'Subscriber number' });
    await waitFor(() => expect(picker.hasAttribute('disabled')).toBe(false));
    pickOption(picker, '12025550123');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change number' }));
    expect(
      await screen.findByText(
        'Subscriber number change accepted, the billing worker completes it shortly',
      ),
    ).toBeTruthy();
    expect(screen.queryByRole('dialog')).toBeNull();
    const watch = await waitFor(() => expectUi('ui.subscriber.prepaid.orderWatch'));
    expect(watch.textContent).toContain('Subscriber number change accepted');
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(
      JSON.parse(String(post?.[1]?.body)).productOrderItem[0].product.realizingResource,
    ).toEqual([{ id: NEW, '@type': 'ResourceRef', '@referredType': 'LogicalResource' }]);
  });
});
