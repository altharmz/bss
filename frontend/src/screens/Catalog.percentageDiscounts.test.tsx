import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { expectUi } from '../test/expectUi';
import { json, tmfError, type Handler } from '../test/fetch';
import { CAT, usd, ids, OFFERINGS, PRICES, backend, open, row } from '../test/catalogKit';

// Percentage discounts (#577, docs/decisions/catalog.md "Percentage discounts"): a discount
// price with `percentage`, linked to a recurring price of its offering by relyOn.

const TEN = {
  id: 'pct10',
  name: 'Mobile L 10% discount',
  priceType: 'discount',
  percentage: 10,
  popRelationship: [
    { id: 'pr1', relationshipType: 'relyOn', '@type': 'ProductOfferingPriceRelationship' },
  ],
  validFor: { startDateTime: '2026-06-01T21:00:00Z', endDateTime: '2026-12-31T21:00:00Z' },
};
// linked only from the recurring price's side (discountedBy)
const HALF = {
  id: 'pct-half',
  name: 'Half off',
  priceType: 'discount',
  percentage: 12.5,
  validFor: { startDateTime: '2026-07-01T21:00:00Z' },
};
const TIER = {
  id: 'tier3',
  name: 'Mobile L 3+ lines',
  priceType: 'discount',
  recurringChargePeriodType: 'monthly',
  unitOfMeasure: { amount: 3, units: 'lines' },
  price: usd(10),
  validFor: { startDateTime: '2026-06-01T21:00:00Z' },
};
const MOBILE_L = {
  ...OFFERINGS[0],
  productOfferingPrice: [{ id: 'pr1' }, { id: 'pct10' }, { id: 'pct-half' }, { id: 'tier3' }],
};
const RECURRING = PRICES.map((p) =>
  p.id === 'pr1'
    ? {
        ...p,
        name: 'Mobile L monthly',
        popRelationship: [{ id: 'pct-half', relationshipType: 'discountedBy' }],
      }
    : p,
);

function discounted(
  routes: Record<string, Handler> = {},
  discounts: unknown[] = [TEN, HALF, TIER],
) {
  return backend(
    {
      [`GET ${CAT}/productOfferingPrice?priceType=recurring&offset=0&limit=100`]: () =>
        json(RECURRING, { total: RECURRING.length }),
      [`GET ${CAT}/productOfferingPrice?priceType=discount&offset=0&limit=100`]: () =>
        json(discounts, { total: discounts.length }),
      ...routes,
    },
    [MOBILE_L, ...OFFERINGS.slice(1)],
  );
}

async function plan() {
  await open();
  await waitFor(() => row('Mobile L'));
  fireEvent.click(row('Mobile L'));
  return screen.getByRole('dialog', { name: 'Mobile L' });
}

describe('percentage discounts (#577)', () => {
  it('lists each discount with the price it alters, from either side of the link', async () => {
    const { fetchMock } = discounted();
    const detail = await plan();
    const group = await waitFor(() => {
      const found = expectUi('ui.catalog.percentageDiscounts');
      expect(found.textContent).toContain('10% off');
      return found;
    });
    expect(detail.contains(group)).toBe(true);
    const lines = Array.from(group.querySelectorAll('dd > div.num')).map((d) => d.textContent);
    expect(lines).toEqual([
      '10% off · 1,290.00 USD / month · from 2026-06-02 to 2026-12-31',
      '12.5% off · 1,290.00 USD / month · from 2026-07-02',
    ]);
    // the tiers still list from the same single read, without the percentage discounts
    const tiers = expectUi('ui.catalog.multiLineTiers');
    expect(Array.from(tiers.querySelectorAll('dd > div.num')).map((d) => d.textContent)).toEqual([
      '3+ lines · −10.00 USD per line / month · from 2026-06-02',
    ]);
    const reads = fetchMock.mock.calls.filter(([url]) =>
      String(url).includes('productOfferingPrice?priceType=discount'),
    );
    expect(reads).toHaveLength(1);
  });

  // valid from today: a price takes effect from now on, so it starts now (no validFor)
  it('creates a percentage discount relying on the recurring price, with exact numbers', async () => {
    const { fetchMock } = discounted(
      {
        [`POST ${CAT}/productOfferingPrice`]: () => json({ id: 'new-pct' }, { status: 201 }),
        [`PATCH ${CAT}/productOffering/${ids(1)}`]: () => json({ id: ids(1) }),
      },
      [],
    );
    const detail = await plan();
    expect(await within(detail).findByText('no percentage discounts')).toBeTruthy();
    fireEvent.click(expectUi('ui.catalog.percentageDiscounts.new'));
    const dialog = screen.getByRole('dialog', { name: 'Add price · Mobile L' });
    expect((within(dialog).getByLabelText('Charge type') as HTMLSelectElement).value).toBe(
      'percentage',
    );
    // no amount of its own
    expect(within(dialog).queryByLabelText(/^Amount/)).toBeNull();
    const relyOn = within(dialog).getByLabelText('Discounted price') as HTMLSelectElement;
    expect(relyOn).toBe(expectUi('ui.catalog.percentageDiscounts.relyOn'));
    expect(relyOn.value).toBe('pr1');
    expect(Array.from(relyOn.options).map((o) => o.textContent)).toEqual([
      '1,290.00 USD / month · from 2026-06-02',
    ]);
    const add = within(dialog).getByRole('button', { name: 'Add price' }) as HTMLButtonElement;
    const percent = within(dialog).getByLabelText('Percentage off');
    expect(add.disabled).toBe(true);
    for (const bad of ['0', '100.5', '10.555', '-5']) {
      fireEvent.change(percent, { target: { value: bad } });
      expect(within(dialog).getByRole('alert').textContent).toBe(
        'Percentage must be more than 0 and at most 100, with at most 2 decimals',
      );
      expect(add.disabled).toBe(true);
    }
    fireEvent.change(percent, { target: { value: '12.5' } });
    await waitFor(() => expect(add.disabled).toBe(false));
    fireEvent.click(add);
    expect(await screen.findByRole('status')).toHaveProperty(
      'textContent',
      '12.5% discount added to Mobile L',
    );
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(String(post?.[1]?.body)).toBe(
      '{"@type":"ProductOfferingPrice","name":"Mobile L 12.5% discount",' +
        '"lifecycleStatus":"Active","priceType":"discount","percentage":12.50,' +
        '"popRelationship":[{"id":"pr1","relationshipType":"relyOn",' +
        '"@type":"ProductOfferingPriceRelationship"}]}',
    );
    const patch = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({
      productOfferingPrice: [
        { id: 'pr1', '@type': 'ProductOfferingPriceRef' },
        { id: 'pct10', '@type': 'ProductOfferingPriceRef' },
        { id: 'pct-half', '@type': 'ProductOfferingPriceRef' },
        { id: 'tier3', '@type': 'ProductOfferingPriceRef' },
        { id: 'new-pct', '@type': 'ProductOfferingPriceRef' },
      ],
    });
  });

  it('sends a later start as validFor at that midnight', async () => {
    const { fetchMock } = discounted(
      {
        [`POST ${CAT}/productOfferingPrice`]: () => json({ id: 'new-pct' }, { status: 201 }),
        [`PATCH ${CAT}/productOffering/${ids(1)}`]: () => json({ id: ids(1) }),
      },
      [],
    );
    await plan();
    fireEvent.click(await waitFor(() => expectUi('ui.catalog.percentageDiscounts.new')));
    const dialog = screen.getByRole('dialog', { name: 'Add price · Mobile L' });
    fireEvent.change(within(dialog).getByLabelText('Percentage off'), { target: { value: '100' } });
    fireEvent.change(within(dialog).getByLabelText('Valid from'), {
      target: { value: '2026-11-01' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add price' }));
    await screen.findByRole('status');
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(String(post?.[1]?.body)).toContain(
      '"percentage":100.00,"popRelationship":[{"id":"pr1","relationshipType":"relyOn",' +
        '"@type":"ProductOfferingPriceRelationship"}],' +
        '"validFor":{"startDateTime":"2026-11-01T00:00:00+03:00"}}',
    );
  });

  it('offers Percentage discount in Add price on a plan only', async () => {
    discounted();
    const detail = await plan();
    fireEvent.click(await within(detail).findByRole('button', { name: 'Add price…' }));
    const dialog = screen.getByRole('dialog', { name: 'Add price · Mobile L' });
    expect(within(dialog).getByRole('option', { name: 'Percentage discount' })).toBeTruthy();
  });

  it('shows the discount, the price it alters and that it freezes; edits the percentage', async () => {
    const { fetchMock } = discounted({
      [`GET ${CAT}/productOfferingPrice/pct10`]: () => json(TEN),
      [`GET ${CAT}/productOfferingPrice/pr1`]: () => json(RECURRING[0]),
      [`PATCH ${CAT}/productOfferingPrice/pct10`]: () =>
        tmfError(409, 'the discount has priced a charge: end its validFor and attach a new price'),
    });
    const detail = await plan();
    fireEvent.click(await within(detail).findByRole('button', { name: 'Open discount 10%' }));
    const dialog = await screen.findByRole('dialog', { name: 'Mobile L 10% discount' });
    expect(expectUi('ui.catalog.percentageDiscounts.percentage').textContent).toBe('10% off');
    await waitFor(() =>
      expect(expectUi('ui.catalog.percentageDiscounts.alters').textContent).toBe(
        'Mobile L monthly · 1,290.00 USD / month',
      ),
    );
    expect(expectUi('ui.catalog.percentageDiscounts.frozen').textContent).toContain(
      'Frozen once it has priced a charge',
    );
    const field = within(dialog).getByLabelText(/^Percentage off, %/) as HTMLInputElement;
    expect(field.value).toBe('10.00');
    fireEvent.change(field, { target: { value: '101' } });
    expect(within(dialog).getByRole('alert').textContent).toBe(
      'Percentage must be more than 0 and at most 100, with at most 2 decimals',
    );
    fireEvent.change(field, { target: { value: '15' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(within(dialog).getByRole('alert').textContent).toContain(
        'This discount has priced a charge: end it and add a new discount.',
      ),
    );
    const patch = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(String(patch?.[1]?.body)).toBe('{"percentage":15.00}');
  });
});
