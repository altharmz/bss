import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, tmfError } from '../../test/fetch';
import { QUALIFICATION_CHECK } from '../../api/orders';
import { expectUi } from '../../test/expectUi';
import {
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

  it('asks for one of several commitment terms and sends it as itemTerm', async () => {
    const terms = [
      {
        '@type': 'ProductOfferingTerm',
        name: '12 months',
        duration: { amount: 12, units: 'months' },
      },
      {
        '@type': 'ProductOfferingTerm',
        name: '24 months',
        duration: { amount: 24, units: 'months' },
      },
      { '@type': 'ProductOfferingTerm', name: 'Loyalty' }, // no duration: a record, not offered
    ];
    const { fetchMock } = backend({
      ...catalog,
      'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100':
        () =>
          json(
            OFFERINGS.map((o) => (o.id === O2 ? { ...o, productOfferingTerm: terms } : o)),
            { total: 2 },
          ),
      [preview('2026-10-01')]: () => json(FIRST_CHARGE),
      [`POST ${ORDERS}`]: () =>
        json({ id: 'o', state: 'completed', '@type': 'ProductOrder' }, { status: 201 }),
    });
    const dialog = await openModal();
    fireEvent.click((await within(dialog).findAllByRole('radio'))[1] as HTMLElement);
    const term = within(dialog).getByLabelText('Commitment') as HTMLSelectElement;
    expect(expectUi('ui.addProduct.term')).toBe(term);
    expect([...term.options].map((o) => o.text)).toEqual([
      'Choose a commitment term',
      '12 months (12 months)',
      '24 months (24 months)',
    ]);
    const activate = await within(dialog).findByRole('button', { name: 'Add Fiber 100' });
    await waitFor(() => expect(within(dialog).getByTestId('first-charge')).toBeTruthy());
    expect((activate as HTMLButtonElement).disabled).toBe(true); // no term chosen yet
    fireEvent.change(term, { target: { value: '24 months' } });
    await waitFor(() => expect((activate as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(activate);

    await screen.findByRole('status');
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(String(post?.[1]?.body)).productOrderItem).toEqual([
      {
        '@type': 'ProductOrderItem',
        id: '1',
        action: 'add',
        productOffering: { id: O2, '@type': 'ProductOfferingRef' },
        itemTerm: [{ '@type': 'OrderTerm', name: '24 months' }],
      },
    ]);
  });
  it('shows a bundle offering with its members and sends them as nested add items', async () => {
    const bundled = [
      {
        '@type': 'BundledProductOffering',
        id: O1,
        bundledProductOfferingOption: {
          '@type': 'BundledProductOfferingOption',
          numberRelOfferLowerLimit: 1,
          numberRelOfferDefault: 2,
          numberRelOfferUpperLimit: 3,
        },
      },
    ];
    const { fetchMock } = backend({
      ...catalog,
      'GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true&offset=0&limit=100':
        () =>
          json(
            OFFERINGS.map((o) =>
              o.id === O2 ? { ...o, isBundle: true, bundledProductOffering: bundled } : o,
            ),
            { total: 2 },
          ),
      [preview('2026-10-01')]: () => json(FIRST_CHARGE),
      [`POST ${ORDERS}`]: () =>
        json({ id: 'o', state: 'completed', '@type': 'ProductOrder' }, { status: 201 }),
    });
    const dialog = await openModal();
    fireEvent.click((await within(dialog).findAllByRole('radio'))[1] as HTMLElement);
    expect(expectUi('ui.addProduct.bundle')).toBeTruthy();
    const count = within(dialog).getByLabelText('Mobile L members') as HTMLInputElement;
    expect(count.value).toBe('2'); // the default
    const activate = await within(dialog).findByRole('button', { name: 'Add Fiber 100' });
    fireEvent.change(count, { target: { value: '4' } }); // above the upper limit
    await waitFor(() => expect(within(dialog).getByTestId('first-charge')).toBeTruthy());
    expect((activate as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(count, { target: { value: '3' } });
    await waitFor(() => expect((activate as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(activate);

    await screen.findByRole('status');
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    const member = (id: string) => ({
      '@type': 'ProductOrderItem',
      id,
      action: 'add',
      productOffering: { id: O1, '@type': 'ProductOfferingRef' },
    });
    expect(JSON.parse(String(post?.[1]?.body)).productOrderItem).toEqual([
      {
        '@type': 'ProductOrderItem',
        id: '1',
        action: 'add',
        productOffering: { id: O2, '@type': 'ProductOfferingRef' },
        productOrderItem: [member('1.1'), member('1.2'), member('1.3')],
      },
    ]);
  });
  it('keeps the dialog open with the reasons when the order is rejected', async () => {
    backend({
      ...catalog,
      [preview('2026-10-01')]: () => json(FIRST_CHARGE),
      [`POST ${ORDERS}`]: () =>
        json(
          {
            id: 'o',
            state: 'rejected',
            productOrderErrorMessage: [
              { code: 'offeringNotSellable', reason: 'productOffering Fiber 100 is not for sale' },
            ],
            '@type': 'ProductOrder',
          },
          { status: 201 },
        ),
    });
    const dialog = await openModal();
    fireEvent.click((await within(dialog).findAllByRole('radio'))[1] as HTMLElement);
    await within(dialog).findByTestId('first-charge');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add Fiber 100' }));
    expect(
      await within(dialog).findByText('This offering is no longer available for sale.'),
    ).toBeTruthy();
    expect(screen.getByRole('dialog')).toBeTruthy();
  });
  it.each(['Add Fiber 100', 'Save as draft'])(
    'keeps a refused %s submission and offering selection',
    async (action) => {
      backend({
        ...catalog,
        [preview('2026-10-01')]: () => json(FIRST_CHARGE),
        [`POST ${ORDERS}`]: () =>
          json(
            {
              id: 'r1',
              state: 'rejected',
              productOrderErrorMessage: [{ code: 'openModifyItem', reason: 'server detail' }],
            },
            { status: 201 },
          ),
      });
      const dialog = await openModal();
      const choice = (await within(dialog).findAllByRole('radio'))[1] as HTMLElement;
      fireEvent.click(choice);
      await within(dialog).findByTestId('first-charge');
      fireEvent.click(within(dialog).getByRole('button', { name: action }));
      const alert = await within(dialog).findByRole('alert');
      expect(alert.textContent).toContain('Refused.');
      expect(alert.textContent).toContain(
        'Another order already changes this product. Undo that change first.',
      );
      expect(alert.textContent).toContain('openModifyItem');
      expect(alert.closest('.bss-write-actions')).toBeNull();
      expect(choice.getAttribute('aria-checked')).toBe('true');
      expect(screen.getByRole('dialog')).toBe(dialog);
    },
  );
  it('shows why there is no preview (the server message of a 422)', async () => {
    backend({
      ...catalog,
      [preview('2026-10-01')]: () =>
        json(
          {
            '@type': 'Error',
            code: '422',
            reason: 'Unprocessable Entity',
            message: 'productOffering Fiber 100 has no recurring price in USD valid on 2026-10-01',
            status: '422',
          },
          { status: 422 },
        ),
    });
    const dialog = await openModal();
    fireEvent.click((await within(dialog).findAllByRole('radio'))[1] as HTMLElement);
    expect(
      await within(dialog).findByText(
        'productOffering Fiber 100 has no recurring price in USD valid on 2026-10-01',
      ),
    ).toBeTruthy();
    expect(
      (within(dialog).getByRole('button', { name: 'Add Fiber 100' }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });
  // #498: refused and unanswered writes, and an empty filter
  it('keeps a refused draft save with a hint to check Orders, and offers it again', async () => {
    let posts = 0;
    backend({
      ...catalog,
      [preview('2026-10-01')]: () => json(FIRST_CHARGE),
      [`POST ${ORDERS}`]: () => {
        posts += 1;
        return tmfError(409, 'an open draft already adds Fiber 100');
      },
    });
    const dialog = await openModal();
    fireEvent.click((await within(dialog).findAllByRole('radio'))[1] as HTMLElement);
    const save = within(dialog).getByRole('button', { name: 'Save as draft' }) as HTMLButtonElement;
    await waitFor(() => expect(save.disabled).toBe(false));
    fireEvent.click(save);
    const alert = await within(dialog).findByRole('alert');
    expect(alert.textContent).toContain('an open draft already adds Fiber 100');
    expect(alert.textContent).toContain('Close and check Orders before saving again.');
    // a 4xx stored nothing: Save as draft stays offered
    await waitFor(() => expect(save.disabled).toBe(false));
    expect(posts).toBe(1);
  });
  it.each([
    ['Save as draft', 'a draft'],
    ['Add Fiber 100', 'an order'],
  ])('offers only Refresh after %s gets no answer (%s)', async (action) => {
    const { fetchMock } = backend({
      ...catalog,
      [preview('2026-10-01')]: () => json(FIRST_CHARGE),
      [`POST ${ORDERS}`]: () => tmfError(502, 'bad gateway'),
    });
    const dialog = await openModal();
    fireEvent.click((await within(dialog).findAllByRole('radio'))[1] as HTMLElement);
    await within(dialog).findByTestId('first-charge');
    const button = within(dialog).getByRole('button', { name: action }) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    fireEvent.click(button);
    expect(await within(dialog).findByText('Unsure whether it was saved.')).toBeTruthy();
    expect(within(dialog).queryByRole('button', { name: 'Add Fiber 100' })).toBeNull();
    expect(within(dialog).queryByRole('button', { name: 'Save as draft' })).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Refresh' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(
      fetchMock.mock.calls.filter(
        ([url, init]) => url !== QUALIFICATION_CHECK && init?.method === 'POST',
      ),
    ).toHaveLength(1);
  });
  it('says when no offering matches the filter and picks one from the keyboard', async () => {
    backend({ ...catalog, [preview('2026-10-01')]: () => json(FIRST_CHARGE) });
    const dialog = await openModal();
    await within(dialog).findAllByRole('radio');
    const filter = within(dialog).getByLabelText('Filter offerings');
    fireEvent.change(filter, { target: { value: 'satellite' } });
    expect(within(dialog).getByText('No active offerings match.')).toBeTruthy();
    expect(within(dialog).queryAllByRole('radio')).toHaveLength(0);
    fireEvent.change(filter, { target: { value: 'net-100' } });
    const fiber = within(dialog).getByRole('radio', { name: /Fiber 100/ });
    fireEvent.keyDown(fiber, { key: 'Enter' });
    expect(fiber.getAttribute('aria-checked')).toBe('true');
    expect(await within(dialog).findByTestId('first-charge')).toBeTruthy();
  });
});
