import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, tmfError, type Handler } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import { accountBody } from '../../test/fixtures';
import { A, C, P1, INTERNAL, usd, product, backend, open } from '../../test/subscriberCardKit';

describe('usage tab', () => {
  const SUMMARY = `GET /internal/v1/usage/summary?product.id=${P1}`;
  const RECORDS = `GET /tmf-api/productUsageManagement/v5/productUsage?product.id=${P1}&offset=0&limit=25`;
  const PREPAID = accountBody(
    A,
    { id: C, name: 'Olga Kuznetsova' },
    {
      ratingType: 'prepaid',
      accountBalance: [
        { balanceType: 'currentBalance', amount: usd(120), '@type': 'AccountBalance' },
      ],
    },
  );
  const MIB = 1024 ** 2;
  const plan = product(P1, {
    offeringKind: 'plan',
    paidThrough: '2026-10-20',
    suspensionCause: null,
    needs_topup: null,
  });
  const summary = (over: Record<string, unknown> = {}) => ({
    product: { id: P1, href: '' },
    date: '2026-10-01',
    period: { startDate: '2026-09-20', endDate: '2026-10-20' },
    allowances: [
      {
        kind: 'data',
        zone: 'domestic',
        unit: 'bytes',
        used: 850 * MIB,
        included: 1000 * MIB,
        remaining: 150 * MIB,
        percent: 85,
        thresholds: [80],
      },
      {
        kind: 'voice',
        zone: 'domestic',
        unit: 'seconds',
        used: 600,
        included: 6000,
        remaining: 5400,
        percent: 10,
        thresholds: [],
      },
      {
        kind: 'sms',
        zone: 'domestic',
        unit: 'messages',
        used: 3,
        included: 0,
        remaining: 0,
        percent: null,
        thresholds: [],
      },
    ],
    throttled: true,
    payAsYouGo: null,
    ...over,
  });
  const record = (id: string, over: Record<string, unknown> = {}) => ({
    id,
    status: 'notRated',
    usageType: 'data',
    usageCharacteristic: [
      { name: 'quantity', value: 5 * MIB },
      { name: 'unit', value: 'bytes' },
      { name: 'eventTime', value: '2026-10-01T06:00:00Z' },
      { name: 'roaming', value: true },
      { name: 'throttled', value: false },
    ],
    ...over,
  });
  const lazy = (routes: Record<string, Handler>) =>
    backend(
      {
        [`GET ${INTERNAL}/products`]: () => json([plan], { total: 1 }),
        [`GET /tmf-api/prepayBalanceManagement/v4/bucket?partyAccount.id=${A}&offset=0&limit=100`]:
          () => json([], { total: 0 }),
        ...routes,
      },
      PREPAID,
    );

  it('shows allowance bars with used, included, remaining and the marks', async () => {
    lazy({
      [SUMMARY]: () => json(summary()),
      [RECORDS]: () => json([record('u1')], { total: 1 }),
    });
    await open('#usage');
    const data = await waitFor(() => expectUi('ui.subscriber.usage.data'));
    expect(expectUi('ui.subscriber.usage').contains(data)).toBe(true);
    expect(data.textContent).toContain('850.0 MB of 1000.0 MB');
    expect(data.textContent).toContain('150.0 MB left');
    expect(data.textContent).toContain('80% reached');
    expect(within(data).getByRole('progressbar').getAttribute('aria-valuenow')).toBe('85');
    expect(expectUi('ui.subscriber.usage.voice').textContent).toContain('10 min 0 s of 100 min');
    expect(expectUi('ui.subscriber.usage.sms').textContent).toContain('nothing included');
    expect(within(expectUi('ui.subscriber.usage.throttled')).getByText('Throttled')).toBeTruthy();
    expect(screen.getByText('2026-09-20 – 2026-10-20 (end excluded)')).toBeTruthy();
  });

  it('lists the records with roaming and pages them', async () => {
    const second = `GET /tmf-api/productUsageManagement/v5/productUsage?product.id=${P1}&offset=25&limit=25`;
    lazy({
      [SUMMARY]: () => json(summary({ throttled: false })),
      [RECORDS]: () => json([record('u1')], { more: true }),
      [second]: () => json([record('u2', { usageType: 'sms' })], { more: false }),
    });
    await open('#usage');
    expect(await screen.findByText('Roaming')).toBeTruthy();
    expect(screen.getByText('2026-10-01 09:00:00')).toBeTruthy();
    expect(screen.getByText('5.0 MB')).toBeTruthy();
    expect(expectUi('ui.subscriber.usage.status').textContent).toContain('Not rated');
    expect(screen.queryByText('Throttled', { selector: '.bss-badge' })).toBeNull();
    expect(expectUi('ui.subscriber.usage.previous').hasAttribute('disabled')).toBe(true);
    fireEvent.click(expectUi('ui.subscriber.usage.next'));
    expect(await screen.findByText('Showing 26–26')).toBeTruthy();
    // the first page's rows stay on screen until the second page answers
    await waitFor(() =>
      expect(expectUi('ui.subscriber.usage.next').hasAttribute('disabled')).toBe(true),
    );
    expect(expectUi('ui.subscriber.usage.previous').hasAttribute('disabled')).toBe(false);
  });

  it('shows roaming and international sections with their own bars (#383)', async () => {
    const zoned = summary({
      throttled: false,
      allowances: [
        ...summary().allowances,
        {
          kind: 'data',
          zone: 'roaming',
          unit: 'bytes',
          used: 850 * MIB,
          included: 1000 * MIB,
          remaining: 150 * MIB,
          percent: 85,
          thresholds: [80],
        },
        {
          kind: 'voice',
          zone: 'international',
          unit: 'seconds',
          used: 30 * 60,
          included: 100 * 60,
          remaining: 70 * 60,
          percent: 30,
          thresholds: [],
        },
      ],
    });
    const international = record('u1', {
      usageType: 'voice',
      usageCharacteristic: [
        { name: 'quantity', value: 120 },
        { name: 'unit', value: 'seconds' },
        { name: 'eventTime', value: '2026-10-01T06:00:00Z' },
        { name: 'roaming', value: false },
        { name: 'international', value: true },
        { name: 'throttled', value: false },
      ],
    });
    lazy({ [SUMMARY]: () => json(zoned), [RECORDS]: () => json([international], { total: 1 }) });
    await open('#usage');
    await waitFor(() => expectUi('ui.subscriber.usage.zone'));
    const sections = document.querySelectorAll('[data-ui="ui.subscriber.usage.zone"]');
    expect([...sections].map((z) => z.querySelector('h4')?.textContent)).toEqual([
      'Roaming',
      'International',
    ]);
    const [roaming, world] = [...sections] as HTMLElement[];
    expect(roaming?.textContent).toContain('850.0 MB of 1000.0 MB');
    expect(roaming?.textContent).toContain('80% reached');
    expect(world?.textContent).toContain('30 min 0 s of 100 min');
    // the domestic bars stay above, outside the zone sections
    const domestic = document.querySelectorAll('[data-ui="ui.subscriber.usage.data"]')[0];
    expect(domestic?.closest('[data-ui="ui.subscriber.usage.zone"]')).toBeNull();
    expect(domestic?.textContent).toContain('850.0 MB of 1000.0 MB');
    expect(
      await screen.findByText('International', { selector: '.usage-record-flags *' }),
    ).toBeTruthy();
  });

  it('shows no zone section when the summary lists only domestic pools (#383)', async () => {
    lazy({ [SUMMARY]: () => json(summary()), [RECORDS]: () => json([], { total: 0 }) });
    await open('#usage');
    await waitFor(() => expectUi('ui.subscriber.usage.data'));
    expect(document.querySelector('[data-ui="ui.subscriber.usage.zone"]')).toBeNull();
  });

  it('shows the rating status and the applied price only on a rated record', async () => {
    lazy({
      [SUMMARY]: () => json(summary({ throttled: false })),
      [RECORDS]: () =>
        json(
          [
            record('u1', {
              status: 'rated',
              usageProductPrice: [
                {
                  name: 'Metered data usage',
                  unitOfMeasure: '1 MB',
                  price: { dutyFreeAmount: usd(0.25) },
                },
              ],
            }),
            record('u2'),
          ],
          { total: 2 },
        ),
    });
    await open('#usage');
    const applied = await waitFor(() => expectUi('ui.subscriber.usage.appliedPrice'));
    expect(within(applied).getByText('0.25')).toBeTruthy();
    expect(within(applied).getByText('USD')).toBeTruthy();
    expect(within(applied).getByText('Metered data usage · per 1 MB')).toBeTruthy();
    const rated = screen.getByText('Rated').closest('[role="row"]') as HTMLElement;
    expect(rated.querySelector('[data-ui="ui.subscriber.usage.status"]')?.textContent).toBe(
      'Rated',
    );
    const unrated = screen.getByText('Not rated').closest('[role="row"]') as HTMLElement;
    expect(within(unrated).getByText('—')).toBeTruthy();
    expect(unrated.querySelector('[data-ui="ui.subscriber.usage.appliedPrice"]')).toBeNull();
  });

  it('asks nothing of usage until the tab is opened', async () => {
    const { fetchMock } = lazy({
      [SUMMARY]: () => json(summary()),
      [RECORDS]: () => json([], { total: 0 }),
    });
    await open();
    await within(expectUi('ui.subscriber.moneyStrip')).findByText('Ledger');
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('usage'))).toBe(false);
  });

  it('reports a failing summary with a retry, records unaffected', async () => {
    let fail = true;
    lazy({
      [SUMMARY]: () => (fail ? tmfError(503, 'Unavailable') : json(summary())),
      [RECORDS]: () => json([record('u1')], { total: 1 }),
    });
    await open('#usage');
    expect(await screen.findByText('Failed to load the usage summary')).toBeTruthy();
    expect(await screen.findByText('Roaming')).toBeTruthy();
    fail = false;
    // the usage panel's Retry (the balance note, failing on no bucket, has its own: #412)
    fireEvent.click(
      within(expectUi('ui.subscriber.usage')).getByRole('button', { name: /retry/i }),
    );
    expect(await screen.findByText(/150.0 MB left/)).toBeTruthy();
  });

  // #499: small byte counts, Previous, a second line picked, and an account with no line
  it('shows kilobytes and bytes, and pages back with Previous', async () => {
    const second = `GET /tmf-api/productUsageManagement/v5/productUsage?product.id=${P1}&offset=25&limit=25`;
    const sized = (id: string, bytes: number) =>
      record(id, {
        usageCharacteristic: [
          { name: 'quantity', value: bytes },
          { name: 'unit', value: 'bytes' },
          { name: 'eventTime', value: '2026-10-01T06:00:00Z' },
        ],
      });
    const { calls } = lazy({
      [SUMMARY]: () => json(summary({ throttled: false })),
      [RECORDS]: () => json([sized('u1', 2048), sized('u2', 512)], { more: true }),
      [second]: () => json([record('u3')], { more: false }),
    });
    await open('#usage');
    expect(await screen.findByText('2.0 KB')).toBeTruthy();
    expect(screen.getByText('512 B')).toBeTruthy();
    fireEvent.click(expectUi('ui.subscriber.usage.next'));
    await screen.findByText('Showing 26–26');
    fireEvent.click(expectUi('ui.subscriber.usage.previous'));
    expect(await screen.findByText('Showing 1–2')).toBeTruthy();
    expect(calls.filter((c) => c === RECORDS)).toHaveLength(2);
  });

  it('reads the summary and records of the line picked', async () => {
    // hexadecimal ids: the picker names each line by its short id
    const L1 = 'ab000001-0000-4000-8000-000000000001';
    const L2 = 'ab000002-0000-4000-8000-000000000002';
    const usage = (id: string) =>
      `GET /tmf-api/productUsageManagement/v5/productUsage?product.id=${id}&offset=0&limit=25`;
    const first = product(L1, {
      offeringKind: 'plan',
      paidThrough: '2026-10-20',
      suspensionCause: null,
      needs_topup: null,
    });
    const other = product(L2, {
      offeringKind: 'payAsYouGo',
      suspensionCause: null,
      needs_topup: null,
      productOffering: { id: 'o-payg', name: 'Pay as you go', code: null },
    });
    const { calls } = lazy({
      [`GET ${INTERNAL}/products`]: () => json([first, other], { total: 2 }),
      [`GET /internal/v1/usage/summary?product.id=${L1}`]: () =>
        json(summary({ product: { id: L1, href: '' }, throttled: false })),
      [usage(L1)]: () => json([], { total: 0 }),
      [`GET /internal/v1/usage/summary?product.id=${L2}`]: () =>
        json(summary({ product: { id: L2, href: '' }, throttled: false, allowances: [] })),
      [usage(L2)]: () => json([], { total: 0 }),
    });
    await open('#usage');
    const line = (await screen.findByLabelText('Line')) as HTMLSelectElement;
    expect(line.value).toBe(L1);
    expect(within(line).getByRole('option', { name: 'Pay as you go · PRD-AB000002' })).toBeTruthy();
    fireEvent.change(line, { target: { value: L2 } });
    await waitFor(() => expect(calls).toContain(usage(L2)));
    expect(calls).toContain(`GET /internal/v1/usage/summary?product.id=${L2}`);
    expect((screen.getByLabelText('Line') as HTMLSelectElement).value).toBe(L2);
  });

  it('says there is no usage for an account without a plan or pay-as-you-go line', async () => {
    const { fetchMock } = lazy({ [`GET ${INTERNAL}/products`]: () => json([], { total: 0 }) });
    await open('#usage');
    expect(
      await screen.findByText(
        'This account has no plan or pay-as-you-go line, so there is no usage.',
      ),
    ).toBeTruthy();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('usage'))).toBe(false);
  });

  it('shows the pay-as-you-go balance and a barred line', async () => {
    lazy({
      [SUMMARY]: () =>
        json(
          summary({
            payAsYouGo: {
              balance: { unit: 'USD', value: -2.5 },
              barred: true,
              barring: null,
              unratedRecords: 4,
            },
          }),
        ),
      [RECORDS]: () => json([], { total: 0 }),
    });
    await open('#usage');
    expect(await screen.findByText('Barred')).toBeTruthy();
    expect(expectUi('ui.subscriber.usage.barred').textContent).toContain('Barred');
    expect(screen.getByText('-2.5 USD')).toBeTruthy();
    expect(await screen.findByText('No usage')).toBeTruthy();
  });

  // the account data pool (issue 379): the domestic data entry of a pooled line is the pool's
  const POOL = { id: A, startDate: '2026-09-15', endDate: '2026-10-15', members: 3 };
  const pooled = (over: Record<string, unknown> = {}) => {
    const base = summary({ throttled: false });
    return {
      ...base,
      allowances: base.allowances.map((a) =>
        a.kind === 'data'
          ? {
              ...a,
              used: 2500 * MIB,
              included: 3000 * MIB,
              remaining: 500 * MIB,
              percent: 83,
              pooled: true,
              pool: POOL,
            }
          : { ...a, pooled: false, pool: null },
      ),
      ...over,
    };
  };

  it('shows the Data pool panel and reads the pooled bar from the pool', async () => {
    lazy({
      [SUMMARY]: () => json(pooled()),
      [RECORDS]: () => json([], { total: 0 }),
    });
    await open('#usage');
    const panel = await waitFor(() => expectUi('ui.subscriber.dataPool'));
    expect(expectUi('ui.subscriber.usage').contains(panel)).toBe(true);
    expect(within(panel).getByText('Data pool')).toBeTruthy();
    expect(panel.textContent).toContain('2.44 GB of 2.93 GB (83%)');
    expect(panel.textContent).toContain('500.0 MB');
    expect(panel.textContent).toContain('3 lines');
    expect(panel.textContent).toContain('2026-09-15 – 2026-10-15 (end excluded)');
    const data = expectUi('ui.subscriber.usage.data');
    expect(data.textContent).toContain('Data · shared pool');
    expect(data.textContent).toContain('2.44 GB of 2.93 GB');
    expect(expectUi('ui.subscriber.usage.pooled').textContent).toContain(
      'data pool of 3 lines, 2026-09-15 – 2026-10-15',
    );
    expect(expectUi('ui.subscriber.usage.voice').textContent).not.toContain('pool');
  });

  it('finds the pool on a later line, the shown line keeping its own bar', async () => {
    // two lines show a select with PRD-<short id>, which needs real UUIDs
    const L1 = 'a0000001-0000-4000-8000-000000000001';
    const L2 = 'a0000002-0000-4000-8000-000000000002';
    const line = (id: string) =>
      product(id, {
        offeringKind: 'plan',
        paidThrough: '2026-10-20',
        suspensionCause: null,
        needs_topup: null,
      });
    const plain = summary({ throttled: false, product: { id: L1, href: '' } });
    const unpooled = {
      ...plain,
      allowances: plain.allowances.map((a) => ({ ...a, pooled: false, pool: null })),
    };
    lazy({
      [`GET ${INTERNAL}/products`]: () => json([line(L1), line(L2)], { total: 2 }),
      [`GET /internal/v1/usage/summary?product.id=${L1}`]: () => json(unpooled),
      [`GET /internal/v1/usage/summary?product.id=${L2}`]: () =>
        json({ ...pooled(), product: { id: L2, href: '' } }),
      [`GET /tmf-api/productUsageManagement/v5/productUsage?product.id=${L1}&offset=0&limit=25`]:
        () => json([], { total: 0 }),
    });
    await open('#usage');
    const panel = await waitFor(() => expectUi('ui.subscriber.dataPool'));
    expect(panel.textContent).toContain('3 lines');
    // the shown line (the first) is not pooled: its own bar
    expect(expectUi('ui.subscriber.usage.data').textContent).toContain('850.0 MB of 1000.0 MB');
    expect(document.querySelector('[data-ui="ui.subscriber.usage.pooled"]')).toBeNull();
  });

  it('shows no Data pool panel for an account without a pool', async () => {
    lazy({
      [SUMMARY]: () => json(summary()),
      [RECORDS]: () => json([], { total: 0 }),
    });
    await open('#usage');
    await waitFor(() => expectUi('ui.subscriber.usage.data'));
    expect(document.querySelector('[data-ui="ui.subscriber.dataPool"]')).toBeNull();
  });
});
