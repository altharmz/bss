import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { json, stubFetch, tmfError, type Handler } from '../../test/fetch';
import { POLL_CAP_MS } from '../watched';
import { expectUi } from '../../test/expectUi';
import { accountBody } from '../../test/fixtures';
import { A, C, P1, usd, backend, open, BUCKET } from '../../test/subscriberCardKit';

describe('prepaid transfer', () => {
  const PREPAY = '/tmf-api/prepayBalanceManagement/v4';
  const RESOURCES = '/tmf-api/resourceInventory/v5/resource';
  const PRODUCT_API = '/tmf-api/productInventory/v5/product';
  const BILLING = '/tmf-api/accountManagement/v5/billingAccount';
  const N1 = 'n0000001-0000-4000-8000-000000000001';
  const N2 = 'n0000002-0000-4000-8000-000000000002';
  const B = 'bbbb7777-0000-4000-8000-0000000000b7';
  const RX_BUCKET = 'bbbb6666-0000-4000-8000-0000000000b6';
  const TRANSFER = 'f0000001-0000-4000-8000-000000000001';
  const SENDER = accountBody(
    A,
    { id: C, name: 'Olga Kuznetsova' },
    { ratingType: 'prepaid', accountBalance: [{ amount: usd(120), '@type': 'AccountBalance' }] },
  );
  const receiverAccount = (over: Record<string, unknown> = {}) =>
    accountBody(B, { id: 'cust-b', name: 'Ivan Sidorov' }, { ratingType: 'prepaid', ...over });
  const bucketOf = (id: string, remaining: number, reserved: number) => () =>
    json(
      [
        {
          id,
          remainingValue: { amount: remaining, units: 'USD' },
          reservedValue: { amount: reserved, units: 'USD' },
        },
      ],
      { total: 1 },
    );
  const stored =
    (status: string, extra: Record<string, unknown> = {}) =>
    () =>
      json({ id: TRANSFER, status, ...extra }, { status: 201 });
  const posts = (fetchMock: ReturnType<typeof stubFetch>['fetchMock']) =>
    fetchMock.mock.calls
      .filter(([, init]) => init?.method === 'POST')
      .map(([url, init]) => ({
        url: String(url),
        body: String(init?.body),
        key: (init?.headers as Record<string, string>)['Idempotency-Key'] as string,
      }));

  const routes = (over: Record<string, Handler> = {}): Record<string, Handler> => ({
    [`GET ${PREPAY}/bucket?partyAccount.id=${A}&offset=0&limit=100`]: bucketOf(BUCKET, 100.5, 19.5),
    [`GET ${PRODUCT_API}?billingAccount.id=${A}&status=active&offset=0&limit=100`]: () =>
      json([{ id: P1, realizingResource: [{ id: N1 }] }], { total: 1 }),
    [`GET ${RESOURCES}/${N1}`]: () => json({ id: N1, value: '79991234000' }),
    [`GET ${RESOURCES}?value=79991234001&offset=0&limit=100`]: () =>
      json([{ id: N2, value: '79991234001' }], { total: 1 }),
    [`GET ${PRODUCT_API}?realizingResource.id=${N2}&offset=0&limit=100`]: () =>
      json([{ id: 'px', status: 'active', billingAccount: { id: B } }], { total: 1 }),
    [`GET ${BILLING}/${B}`]: () => json(receiverAccount()),
    [`GET ${PREPAY}/bucket?partyAccount.id=${B}&offset=0&limit=100`]: bucketOf(RX_BUCKET, 8, 0),
    ...over,
  });

  async function transferForm(extra: Record<string, Handler> = {}) {
    const stub = backend(routes(extra), SENDER);
    await open();
    await waitFor(() =>
      expect((screen.getByRole('button', { name: 'Transfer' }) as HTMLButtonElement).disabled).toBe(
        false,
      ),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Transfer' }));
    const form = await screen.findByRole('dialog', { name: 'Transfer funds' });
    expectUi('ui.subscriber.prepaid.transfer');
    await within(form).findByRole('button', { name: '79991234000' });
    return { ...stub, form };
  }
  const press = (scope: HTMLElement, name: string) =>
    fireEvent.click(within(scope).getByRole('button', { name }));
  const type = (scope: HTMLElement, label: string, value: string) =>
    fireEvent.change(within(scope).getByLabelText(label), { target: { value } });
  async function fill(form: HTMLElement, amount = '30', digits = '79991234001') {
    type(form, 'Receiver number', digits);
    press(form, 'Find');
    await within(form).findByText(/Ivan Sidorov/);
    expectUi('ui.subscriber.prepaid.transfer.recipient');
    const next = within(form).getByRole('button', { name: 'Next' }) as HTMLButtonElement;
    if (next.disabled) return;
    press(form, 'Next');
    type(form, 'Amount', amount);
    type(form, 'Reason', ' Customer asked ');
  }
  const review = (form: HTMLElement) =>
    within(form).getByRole('button', { name: 'Review transfer' }) as HTMLButtonElement;

  it('is offered on a prepaid account only', async () => {
    backend();
    await open();
    expect(screen.queryByRole('button', { name: 'Transfer' })).toBeNull();
  });

  it('confirms finality, sends the exact body under one key and follows it to completion', async () => {
    const { fetchMock, form } = await transferForm({
      [`POST ${PREPAY}/transferBalance`]: stored('created'),
      [`GET ${PREPAY}/transferBalance/${TRANSFER}`]: () =>
        json({ id: TRANSFER, status: 'completed' }),
    });
    await fill(form);
    expectUi('ui.subscriber.prepaid.transfer.balances');
    press(form, 'Review transfer');
    expectUi('ui.subscriber.prepaid.transfer.acknowledgement');
    expect(
      expectUi('ui.subscriber.prepaid.transfer.confirm').contains(
        expectUi('ui.subscriber.prepaid.transfer.summary'),
      ),
    ).toBe(true);
    expect(within(form).getByText(/This is final/).textContent).toContain("can't be undone here");
    expect(posts(fetchMock)).toEqual([]); // nothing is sent before the confirmation
    const primary = within(form).getByRole('button', { name: 'Transfer 30.00 USD' });
    expect(primary).toHaveProperty('disabled', true);
    fireEvent.keyDown(primary, { key: 'Enter' });
    expect(posts(fetchMock)).toEqual([]);
    fireEvent.click(within(form).getByRole('checkbox'));
    expect(primary).toHaveProperty('disabled', false);
    fireEvent.keyDown(primary, { key: 'Enter' });
    expect(posts(fetchMock)).toEqual([]);
    press(form, 'Transfer 30.00 USD');
    await screen.findByText('Transfer of 30.00 USD to 79991234001 completed');
    const [sent, ...rest] = posts(fetchMock);
    expect(rest).toEqual([]);
    expect(sent?.url).toBe(`${PREPAY}/transferBalance`);
    expect(sent?.body).toBe(
      '{"@type":"TransferBalance","reason":"Customer asked",' +
        '"channel":{"id":"admin-ui","name":"Admin UI"},' +
        `"logicalResource":[{"id":"${N1}"}],"receiverLogicalResource":{"id":"${N2}"},` +
        '"amount":{"amount":30.00,"units":"USD"},"usageType":"monetary",' +
        `"bucket":{"id":"${BUCKET}"},"receiverBucket":{"id":"${RX_BUCKET}"},` +
        '"receiverBucketUsageType":"monetary"}',
    );
    expect(sent?.key).toMatch(/^[\x21-\x7e]{1,255}$/);
  });

  it('shows a stored refusal by its description, not by the operator’s own reason', async () => {
    const { form } = await transferForm({
      [`POST ${PREPAY}/transferBalance`]: stored('failed', {
        reason: 'Customer asked',
        description: 'the receiver account is closed',
      }),
    });
    await fill(form);
    press(form, 'Review transfer');
    fireEvent.click(within(form).getByRole('checkbox'));
    press(form, 'Transfer 30.00 USD');
    expect((await within(form).findByRole('alert')).textContent).toBe(
      'Refused. the receiver account is closed',
    );
    expect(screen.queryByText(/accepted, waiting/)).toBeNull();
  });

  it('clears transfer acknowledgement after returning to Amount', async () => {
    const { form, fetchMock } = await transferForm();
    await fill(form);
    press(form, 'Review transfer');
    fireEvent.click(within(form).getByRole('checkbox'));
    expect(within(form).getByRole('button', { name: 'Transfer 30.00 USD' })).toHaveProperty(
      'disabled',
      false,
    );
    press(form, 'Back');
    type(form, 'Amount', '20');
    press(form, 'Review transfer');
    expect(within(form).getByRole('checkbox')).toHaveProperty('checked', false);
    expect(within(form).getByRole('button', { name: 'Transfer 20.00 USD' })).toHaveProperty(
      'disabled',
      true,
    );
    expect(posts(fetchMock)).toEqual([]);
  });

  it('retries an uncertain outcome with the same key', async () => {
    let calls = 0;
    const { fetchMock, form } = await transferForm({
      [`POST ${PREPAY}/transferBalance`]: () =>
        ++calls === 1 ? tmfError(503, 'Unavailable') : stored('created')(),
      [`GET ${PREPAY}/transferBalance/${TRANSFER}`]: () =>
        json({ id: TRANSFER, status: 'completed' }),
    });
    await fill(form);
    press(form, 'Review transfer');
    fireEvent.click(within(form).getByRole('checkbox'));
    press(form, 'Transfer 30.00 USD');
    expect((await within(form).findByRole('alert')).textContent).toContain(
      'Unsure whether it was recorded',
    );
    press(form, 'Retry');
    await screen.findByText('Transfer of 30.00 USD to 79991234001 completed');
    const [first, second] = posts(fetchMock);
    expect(second?.key).toBe(first?.key);
    expect(second?.body).toBe(first?.body);
  });

  it('refuses an unknown number before sending anything', async () => {
    const { fetchMock, form } = await transferForm({
      [`GET ${RESOURCES}?value=79990000000&offset=0&limit=100`]: () => json([], { total: 0 }),
    });
    type(form, 'Receiver number', '79990000000');
    press(form, 'Find');
    await within(form).findByText(/79990000000 is not in the number inventory/);
    expect(within(form).getByRole('button', { name: 'Next' })).toHaveProperty('disabled', true);
    expect(posts(fetchMock)).toEqual([]);
  });

  it('refuses a postpaid receiver', async () => {
    const { form } = await transferForm({
      [`GET ${BILLING}/${B}`]: () => json(receiverAccount({ ratingType: 'postpaid' })),
      [`GET ${PREPAY}/bucket?partyAccount.id=${B}&offset=0&limit=100`]: () =>
        json([], { total: 0 }),
    });
    await fill(form);
    await within(form).findByText(/not prepaid/);
    expect(within(form).getByRole('button', { name: 'Next' })).toHaveProperty('disabled', true);
  });

  it('refuses an amount above the available funds and needs a reason', async () => {
    const { form } = await transferForm();
    await fill(form, '100.51'); // available is the bucket's remaining 100.50
    expect(within(form).getByText(/at most the available 100\.50/)).toBeTruthy();
    expect(review(form).disabled).toBe(true);
    type(form, 'Amount', '100.50');
    expect(review(form).disabled).toBe(false);
    type(form, 'Reason', ' ');
    expect(review(form).disabled).toBe(true);
  });

  it('refuses the account’s own number and another currency', async () => {
    const { form } = await transferForm({
      [`GET ${BILLING}/${B}`]: () => json(receiverAccount({ currency: 'EUR' })),
      [`GET ${RESOURCES}?value=79991234000&offset=0&limit=100`]: () =>
        json([{ id: N1, value: '79991234000' }], { total: 1 }),
      [`GET ${PRODUCT_API}?realizingResource.id=${N1}&offset=0&limit=100`]: () =>
        json([{ id: P1, status: 'active', billingAccount: { id: A } }], { total: 1 }),
    });
    await fill(form);
    await within(form).findByText(/currency is EUR, not USD/);
    expect(within(form).getByRole('button', { name: 'Next' })).toHaveProperty('disabled', true);
    // the sender's own number resolves to the sender's account
    const own = '79991234000';
    type(form, 'Receiver number', own);
    press(form, 'Find');
    await within(form).findByText(/belongs to this account/);
    expect(within(form).getByRole('button', { name: 'Next' })).toHaveProperty('disabled', true);
  });

  // #487: a dismissed transfer watch frees Transfer again; nothing more is sent
  it('dismisses a transfer still waiting after the follow window and offers Transfer again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { fetchMock, form } = await transferForm({
      [`POST ${PREPAY}/transferBalance`]: stored('created'),
      [`GET ${PREPAY}/transferBalance/${TRANSFER}`]: () =>
        json({ id: TRANSFER, status: 'created' }),
    });
    await fill(form);
    press(form, 'Review transfer');
    fireEvent.click(within(form).getByRole('checkbox'));
    press(form, 'Transfer 30.00 USD');
    const progress = await waitFor(() => expectUi('ui.subscriber.inProgress'));
    expect(screen.getByRole('button', { name: 'Transfer' })).toHaveProperty('disabled', true);
    // Dismiss is offered once the card stops following it (POLL_CAP_MS after the submission)
    await act(async () => {
      vi.advanceTimersByTime(POLL_CAP_MS + 1);
    });
    fireEvent.click(await within(progress).findByRole('button', { name: 'Dismiss' }));
    vi.useRealTimers();
    expect(document.querySelector('[data-ui="ui.subscriber.inProgress"]')).toBeNull();
    expect(screen.getByRole('button', { name: 'Transfer' })).toHaveProperty('disabled', false);
    expect(posts(fetchMock)).toHaveLength(1);
  });

  // #499: a failed lookup, a definitive refusal (a new key next time), Escape while the
  // transfer is sent, and Back to the receiver
  it('says why the receiver lookup failed and sends nothing', async () => {
    const { fetchMock, form } = await transferForm({
      [`GET ${RESOURCES}?value=79991234001&offset=0&limit=100`]: () =>
        tmfError(500, 'Internal Server Error'),
    });
    type(form, 'Receiver number', '79991234001');
    press(form, 'Find');
    expect(
      await within(form).findByText(
        `GET ${RESOURCES}?value=79991234001&offset=0&limit=100 → 500 Internal Server Error`,
        { exact: false },
      ),
    ).toBeTruthy();
    expect(within(form).getByRole('button', { name: 'Next' })).toHaveProperty('disabled', true);
    expect(posts(fetchMock)).toEqual([]);
  });

  it('shows a definitive refusal and sends the next try under a new key', async () => {
    const { fetchMock, form } = await transferForm({
      [`POST ${PREPAY}/transferBalance`]: () => tmfError(422, 'amount exceeds the daily limit'),
    });
    await fill(form);
    press(form, 'Review transfer');
    fireEvent.click(within(form).getByRole('checkbox'));
    press(form, 'Transfer 30.00 USD');
    const refusal = await within(form).findByText(/amount exceeds the daily limit/);
    expect(refusal.closest('.bss-note')?.textContent).toContain('Refused.');
    expect(within(form).queryByRole('button', { name: 'Retry' })).toBeNull();
    press(form, 'Transfer 30.00 USD');
    await waitFor(() => expect(posts(fetchMock)).toHaveLength(2));
    const [first, second] = posts(fetchMock);
    expect(second?.body).toBe(first?.body);
    expect(second?.key).not.toBe(first?.key);
  });

  it('ignores Escape while the transfer is sent, and steps Back to the receiver', async () => {
    let answer: (response: Response) => void = () => undefined;
    const { fetchMock, form } = await transferForm({
      [`POST ${PREPAY}/transferBalance`]: () =>
        new Promise<Response>((resolve) => {
          answer = resolve;
        }),
    });
    await fill(form);
    press(form, 'Back');
    expect(within(form).getByLabelText('Receiver number')).toHaveProperty('value', '79991234001');
    press(form, 'Next');
    press(form, 'Review transfer');
    fireEvent.click(within(form).getByRole('checkbox'));
    press(form, 'Transfer 30.00 USD');
    await waitFor(() => expect(posts(fetchMock)).toHaveLength(1));
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.getByRole('dialog', { name: 'Transfer funds' })).toBe(form);
    answer(tmfError(409, 'transfer conflicts with another'));
    expect(await within(form).findByText(/transfer conflicts with another/)).toBeTruthy();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'Transfer funds' })).toBeNull();
    expect(posts(fetchMock)).toHaveLength(1);
  });
});
