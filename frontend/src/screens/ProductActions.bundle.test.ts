import { describe, expect, it } from 'vitest';
import type { AccountProduct } from '../api/accounts';
import { product } from '../test/subscriberCardKit';
import { bundleOrder, offeredChanges, productMenuExtra } from './ProductActions';

// Bundles (issue 531): a member is suspended, resumed and deactivated with its bundle, and the
// subscriber card lists it right under the bundle.
const B = 'b0000001-0000-4000-8000-000000000001';
const M1 = 'm0000001-0000-4000-8000-000000000001';
const M2 = 'm0000002-0000-4000-8000-000000000002';
const X = 'x0000001-0000-4000-8000-000000000001';
const link = (id: string) => ({ id, href: `/p/${id}` });
const as = (p: Record<string, unknown>) => p as unknown as AccountProduct;

describe('bundle members', () => {
  const bundle = as(product(B, { bundleProduct: null }));
  const member = as(product(M1, { bundleProduct: link(B), price: null, nextChargeDate: null }));
  const handlers = { onNumber: () => {}, onTransferPin: () => {}, onDevice: () => {} };

  it('offers a member no suspension, resumption, offering change or deactivation', () => {
    expect(offeredChanges(bundle, 'postpaid')).toEqual(['suspend', 'offering', 'end']);
    expect(offeredChanges(member, 'postpaid')).toEqual([]);
    const labels = (p: AccountProduct) =>
      productMenuExtra(p, 'postpaid', '2026-10-01', { ...handlers, onDeactivate: () => {} }).map(
        (item) => ('label' in item ? item.label : ''),
      );
    expect(labels(bundle)).toContain('Deactivate');
    expect(labels(member)).not.toContain('Deactivate');
    expect(labels(member)).toContain('Subscriber number'); // a line's number stays its own
  });

  it('lists each bundle with its members right after it', () => {
    const other = as(product(X, { bundleProduct: null }));
    const second = as(product(M2, { bundleProduct: link(B) }));
    const orphan = as(product('o1', { bundleProduct: link('elsewhere') }));
    expect(bundleOrder([member, other, bundle, orphan, second]).map((p) => p.id)).toEqual([
      X,
      B,
      M1,
      M2,
      'o1',
    ]);
  });
});
