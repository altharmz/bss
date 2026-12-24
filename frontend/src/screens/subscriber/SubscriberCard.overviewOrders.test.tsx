import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, pending, tmfError } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import { A, O2, ORDERS, usd, backend, open } from '../../test/subscriberCardKit';

// G5: account-scoped unfinished orders precede the products, including draft prices.
describe('subscriber Overview orders', () => {
  it('loads all three unfinished states and shows the requested-start offering price', async () => {
    const list = (state: string) =>
      `GET ${ORDERS}?billingAccount.id=${A}&state=${state}&offset=0&limit=50`;
    const { calls } = backend({
      [list('draft')]: () =>
        json(
          [
            {
              id: 'a0000000-0000-4000-8000-000000000002',
              state: 'draft',
              billingAccount: { id: A },
              requestedStartDate: '2026-10-06T09:00:00Z',
              productOrderItem: [
                { id: '1', action: 'add', productOffering: { id: O2, name: 'Draft Fiber' } },
              ],
            },
          ],
          { total: 1 },
        ),
      [list('acknowledged')]: () =>
        json(
          [
            {
              id: 'a0000000-0000-4000-8000-000000000003',
              state: 'acknowledged',
              productOrderItem: [],
            },
          ],
          { total: 1 },
        ),
      [list('inProgress')]: () =>
        json(
          [
            {
              id: 'a0000000-0000-4000-8000-000000000004',
              state: 'inProgress',
              productOrderItem: [],
            },
          ],
          { total: 1 },
        ),
      [`GET /tmf-api/productCatalogManagement/v5/productOffering/${O2}`]: () =>
        json({
          id: O2,
          name: 'Draft Fiber',
          lifecycleStatus: 'Active',
          productOfferingPrice: [{ id: 'old-draft-price' }, { id: 'draft-price' }],
        }),
      'GET /tmf-api/productCatalogManagement/v5/productOfferingPrice/old-draft-price': () =>
        json({
          id: 'old-draft-price',
          name: 'Earlier rate',
          priceType: 'recurring',
          price: usd(111),
          validFor: { endDateTime: '2026-10-05T21:00:00Z' },
        }),
      'GET /tmf-api/productCatalogManagement/v5/productOfferingPrice/draft-price': () =>
        json({
          id: 'draft-price',
          name: 'Draft rate',
          priceType: 'recurring',
          price: usd(777),
          validFor: { startDateTime: '2026-10-05T21:00:00Z', endDateTime: '2026-10-06T21:00:00Z' },
        }),
      'GET /tmf-api/productOrderingManagement/v5/cancelProductOrder?productOrder.id=a0000000-0000-4000-8000-000000000002&offset=0&limit=100':
        () => json([], { total: 0 }),
    });
    await open();
    const box = expectUi('ui.subscriber.unfinishedOrders');
    await within(box).findByText('777.00');
    expect(within(box).getByText('Draft Fiber')).toBeTruthy();
    expect(within(box).getAllByRole('button', { name: 'Open' })).toHaveLength(3);
    for (const state of ['draft', 'acknowledged', 'inProgress'])
      expect(calls).toContain(list(state));
    expect(
      box.compareDocumentPosition(screen.getByText('Active products')) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    fireEvent.click(within(box).getAllByRole('button', { name: 'Open' })[0] as HTMLElement);
    expect(await screen.findByRole('dialog', { name: /Order/ })).toBeTruthy();
    expectUi('ui.subscriber.openOrder');
  });

  it('labels the customer and future product start explicitly', async () => {
    backend();
    await open();
    expect(screen.getByText(/Customer no\./)).toBeTruthy();
    // a caption in the Since cell, "Starts" and the date on their own lines (#617)
    expect(
      await screen.findByText(
        (_, el) =>
          el?.classList.contains('subscriber-product-next') === true &&
          el.textContent === 'Starts 2026-10-06',
      ),
    ).toBeTruthy();
  });

  // #487: a draft submitted from the card that the worker completes later is followed there
  it('follows a draft submitted from the card that is accepted in progress', async () => {
    const DRAFT_ID = 'a0000000-0000-4000-8000-000000000002';
    const draft = {
      id: DRAFT_ID,
      state: 'draft',
      billingAccount: { id: A },
      requestedStartDate: '2026-10-06T09:00:00Z',
      productOrderItem: [
        { id: '1', action: 'add', productOffering: { id: O2, name: 'Draft Fiber' } },
      ],
    };
    const { fetchMock } = backend({
      [`GET ${ORDERS}?billingAccount.id=${A}&state=draft&offset=0&limit=50`]: () =>
        json([draft], { total: 1 }),
      [`GET ${ORDERS}/${DRAFT_ID}`]: () => json(draft),
      [`PATCH ${ORDERS}/${DRAFT_ID}`]: () => json({ id: DRAFT_ID, state: 'inProgress' }),
      [`GET /internal/v1/prepaid/command/${DRAFT_ID}`]: pending,
      'GET /*': pending,
    });
    await open();
    const box = expectUi('ui.subscriber.unfinishedOrders');
    fireEvent.click(await within(box).findByRole('button', { name: 'Open' }));
    const dialog = await screen.findByRole('dialog', { name: /Order/ });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Submit' }));
    const watch = await waitFor(() => expectUi('ui.subscriber.prepaid.orderWatch'));
    expect(watch.textContent).toContain('Order A0000000 accepted');
    expect(
      fetchMock.mock.calls
        .filter(([, init]) => init?.method === 'PATCH')
        .map(([, init]) => init?.body),
    ).toEqual(['{"state":"acknowledged"}']);
  });
});

// #498: a draft price that fails to load retries in place; the order dialog closes
describe('subscriber Overview draft price', () => {
  const DRAFT_ID = 'a0000000-0000-4000-8000-000000000002';
  const draft = {
    id: DRAFT_ID,
    state: 'draft',
    billingAccount: { id: A },
    requestedStartDate: '2026-10-06T09:00:00Z',
    productOrderItem: [
      { id: '1', action: 'add', productOffering: { id: O2, name: 'Draft Fiber' } },
    ],
  };

  it('shows a failed draft price with Retry, then the price', async () => {
    let fail = true;
    backend({
      [`GET ${ORDERS}?billingAccount.id=${A}&state=draft&offset=0&limit=50`]: () =>
        json([draft], { total: 1 }),
      [`GET /tmf-api/productCatalogManagement/v5/productOffering/${O2}`]: () =>
        fail
          ? tmfError(503, 'catalog unavailable')
          : json({
              id: O2,
              name: 'Draft Fiber',
              lifecycleStatus: 'Active',
              productOfferingPrice: [{ id: 'draft-price' }],
            }),
      'GET /tmf-api/productCatalogManagement/v5/productOfferingPrice/draft-price': () =>
        json({
          id: 'draft-price',
          name: 'Draft rate',
          priceType: 'recurring',
          price: usd(777),
          validFor: { startDateTime: '2026-10-05T21:00:00Z' },
        }),
    });
    await open();
    const box = expectUi('ui.subscriber.unfinishedOrders');
    expect(await within(box).findByText('Failed to load draft price')).toBeTruthy();
    fail = false;
    fireEvent.click(within(box).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(within(box).queryByText('Failed to load draft price')).toBeNull());
    expect(await within(box).findByText('777.00')).toBeTruthy();
  });

  it('closes an order opened from the Overview', async () => {
    backend({
      [`GET ${ORDERS}?billingAccount.id=${A}&state=draft&offset=0&limit=50`]: () =>
        json([draft], { total: 1 }),
      [`GET ${ORDERS}/${DRAFT_ID}`]: () => json(draft),
      'GET /*': pending,
    });
    await open();
    const box = expectUi('ui.subscriber.unfinishedOrders');
    fireEvent.click(await within(box).findByRole('button', { name: 'Open' }));
    const dialog = await screen.findByRole('dialog', { name: /Order/ });
    // the footer's Close (the header has a close icon of the same name)
    fireEvent.click(within(dialog).getByText('Close'));
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});
