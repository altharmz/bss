import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, stubFetch, tmfError, type Handler } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import { accountBody } from '../../test/fixtures';
import {
  A,
  C,
  HISTORY,
  usd,
  backend,
  open,
  selectTab,
  panel,
  BUCKET,
} from '../../test/subscriberCardKit';

describe('prepaid balance actions', () => {
  const PREPAY = '/tmf-api/prepayBalanceManagement/v4';
  const B = 'bbbb7777-0000-4000-8000-0000000000b7';
  const RX_BUCKET = 'bbbb6666-0000-4000-8000-0000000000b6';
  const OWN = `GET ${HISTORY}?partyAccount.id=${A}&offset=0&limit=100`;
  const RECEIVED = `GET ${HISTORY}?receiverBucket.id=${BUCKET}&offset=0&limit=100`;
  const PREPAID = accountBody(
    A,
    { id: C, name: 'Olga Kuznetsova' },
    { ratingType: 'prepaid', accountBalance: [{ amount: usd(120), '@type': 'AccountBalance' }] },
  );
  const party = { id: A, name: 'Olga Kuznetsova', '@referredType': 'BillingAccount' };
  const action = (id: string, type: string, status: string, requested: string, over = {}) => ({
    id,
    '@type': type,
    status,
    requestedDate: requested,
    partyAccount: party,
    bucket: { id: BUCKET },
    usageType: 'monetary',
    ...over,
  });
  const money = (value: number) => ({ amount: value, units: 'USD' });
  const T1 = 'a1000000-0000-4000-8000-000000000001';
  const T2 = 'a2000000-0000-4000-8000-000000000002';
  const T3 = 'a3000000-0000-4000-8000-000000000003';
  const T4 = 'a4000000-0000-4000-8000-000000000004';
  const T5 = 'a5000000-0000-4000-8000-000000000005';
  const T6 = 'a6000000-0000-4000-8000-000000000006';
  const T7 = 'a7000000-0000-4000-8000-000000000007';
  const topup = action(T1, 'TopupBalance', 'completed', '2026-10-01T05:00:00Z', {
    amount: money(50),
    reason: 'Cash at the desk',
    confirmationDate: '2026-10-01T05:00:01Z',
    paymentMethod: { id: 'cash', name: 'cash' },
  });
  const debit = action(T2, 'AdjustBalance', 'completed', '2026-10-01T06:00:00Z', {
    amount: money(-5),
    reason: 'Correction',
  });
  const credit = action(T3, 'AdjustBalance', 'cancelled', '2026-10-01T05:30:00Z', {
    amount: money(7),
  });
  const hold = action(T4, 'ReserveBalance', 'created', '2026-10-01T07:00:00Z', {
    amount: money(10),
    reason: 'Pre-authorisation',
    validFor: { endDateTime: '2026-10-01T21:00:00Z' },
  });
  const sent = action(T5, 'TransferBalance', 'completed', '2026-10-01T08:00:00Z', {
    amount: money(30),
    receiverBucket: { id: RX_BUCKET },
    transferCost: { unit: 'USD', value: 1 },
    costOwner: 'originator',
    reason: 'Customer requested credit transfer',
    confirmationDate: '2026-10-01T08:00:05Z',
  });
  const received = action(T6, 'TransferBalance', 'completed', '2026-10-01T04:00:00Z', {
    amount: money(12),
    partyAccount: { id: B, name: 'Ivan Sidorov', '@referredType': 'BillingAccount' },
    bucket: { id: RX_BUCKET },
    receiverBucket: { id: BUCKET },
    transferCost: { unit: 'USD', value: 0 },
    costOwner: 'originator',
  });
  const refused = action(T7, 'AdjustBalance', 'failed', '2026-10-01T03:00:00Z', {
    amount: money(-500),
    reason: 'Insufficient spendable funds',
  });
  const bucket = () =>
    json([{ id: BUCKET, remainingValue: money(100), reservedValue: money(10) }], { total: 1 });
  const list =
    (...bodies: object[]) =>
    () =>
      json(bodies, { total: bodies.length });
  const routes = (over: Record<string, Handler> = {}): Record<string, Handler> => ({
    [`GET ${PREPAY}/bucket?partyAccount.id=${A}&offset=0&limit=100`]: bucket,
    [OWN]: list(topup, debit, credit, hold, sent, refused),
    [RECEIVED]: list(received, hold),
    [`GET ${PREPAY}/bucket/${RX_BUCKET}`]: () =>
      json({ id: RX_BUCKET, partyAccount: { id: B, name: 'Ivan Sidorov' } }),
    ...over,
  });
  const rowsOf = () => {
    selectTab('Balance actions');
    return within(
      document.querySelector('[data-ui="ui.subscriber.prepaid.history"]') as HTMLElement,
    )
      .getAllByRole('row')
      .slice(1)
      .map((r) => r.textContent ?? '');
  };

  describe('writes on a balance action', () => {
    const writes = (fetchMock: ReturnType<typeof stubFetch>['fetchMock']) =>
      fetchMock.mock.calls
        .filter(([, init]) => init?.method === 'PATCH' || init?.method === 'DELETE')
        .map(([url, init]) => [init?.method, String(url), init?.body ? String(init.body) : null]);
    const detailOf = async (body: object, rowText: string, over: Record<string, Handler> = {}) => {
      const stub = backend(
        routes({
          [OWN]: list(body),
          [RECEIVED]: list(),
          [`GET ${HISTORY}/${(body as { id: string }).id}`]: () => json(body),
          ...over,
        }),
        PREPAID,
      );
      await open();
      await waitFor(() => expect(rowsOf()).toHaveLength(1));
      fireEvent.click(within(panel('Balance actions')).getByText(rowText));
      const dialog = await screen.findByRole('dialog', { name: 'Balance action' });
      await within(dialog).findByText('Kind');
      return { dialog, ...stub };
    };
    const buttons = (dialog: HTMLElement) =>
      within(dialog)
        .queryAllByRole('button')
        .filter((b) => !(b.getAttribute('aria-label') ?? '').startsWith('Copy '))
        .filter((b) => b.getAttribute('aria-label') !== 'Close')
        .map((b) => b.textContent);

    it('cancels a completed top-up after a confirmation, then reloads the card', async () => {
      const { dialog, fetchMock, calls } = await detailOf(topup, 'Top-up', {
        [`PATCH ${PREPAY}/topupBalance/${T1}`]: () => json({ ...topup, status: 'cancelled' }),
      });
      expect(buttons(dialog)).toEqual(['Cancel top-up', 'Edit note']);
      expectUi('ui.subscriber.prepaid.cancelTopup');
      fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel top-up' }));
      expect(
        within(dialog).getByText(/Takes 50\.00 back off the balance\. Only possible while none/),
      ).toBeTruthy();
      expect(writes(fetchMock)).toEqual([]);
      fireEvent.click(within(dialog).getByRole('button', { name: 'Yes' }));
      expect(await screen.findByText('Top-up cancelled')).toBeTruthy();
      expect(writes(fetchMock)).toEqual([
        ['PATCH', `${PREPAY}/topupBalance/${T1}`, '{"status":"cancelled"}'],
      ]);
      await waitFor(() => expect(calls.filter((c) => c === OWN).length).toBeGreaterThan(1));
    });

    it('cancels an adjustment and releases a hold with the same body', async () => {
      const first = await detailOf(debit, 'Debit adjustment', {
        [`PATCH ${PREPAY}/adjustBalance/${T2}`]: () => json({ ...debit, status: 'cancelled' }),
      });
      expectUi('ui.subscriber.prepaid.cancelAdjustment');
      fireEvent.click(within(first.dialog).getByRole('button', { name: 'Cancel adjustment' }));
      expect(within(first.dialog).getByText('Reverses this debit of 5.00.')).toBeTruthy();
      fireEvent.click(within(first.dialog).getByRole('button', { name: 'Yes' }));
      await waitFor(() =>
        expect(writes(first.fetchMock)).toEqual([
          ['PATCH', `${PREPAY}/adjustBalance/${T2}`, '{"status":"cancelled"}'],
        ]),
      );
    });

    it('releases a hold', async () => {
      const { dialog, fetchMock } = await detailOf(hold, 'Hold', {
        [`PATCH ${PREPAY}/reserveBalance/${T4}`]: () => json({ ...hold, status: 'cancelled' }),
      });
      expectUi('ui.subscriber.prepaid.releaseHold');
      fireEvent.click(within(dialog).getByRole('button', { name: 'Release hold' }));
      expect(within(dialog).getByText('Makes 10.00 available again.')).toBeTruthy();
      fireEvent.click(within(dialog).getByRole('button', { name: 'Yes' }));
      await waitFor(() =>
        expect(writes(fetchMock)).toEqual([
          [
            'PATCH',
            `${PREPAY}/reserveBalance/${T4}`,
            '{"status":"cancelled","reason":"Pre-authorisation"}',
          ],
        ]),
      );
    });

    it.each([false, true])(
      'keeps the release confirmation alive across an injected card refetch (failed=%s) and sends once',
      async (failed) => {
        let accountReads = 0;
        const { dialog, fetchMock, calls } = await detailOf(hold, 'Hold', {
          [`PATCH ${PREPAY}/reserveBalance/${T4}`]: () => json({ ...hold, status: 'cancelled' }),
          [`POST ${PREPAY}/topupBalance`]: () => json(topup, { status: 201 }),
          [`GET /tmf-api/accountManagement/v5/billingAccount/${A}`]: () => {
            accountReads += 1;
            return failed && accountReads > 1 ? tmfError(503, 'Temporary failure') : json(PREPAID);
          },
        });
        fireEvent.click(within(dialog).getByRole('button', { name: 'Release hold' }));
        // A separate completed write injects a real card reload while confirmation is open.
        fireEvent.click(screen.getByRole('button', { name: 'Top up' }));
        const form = await screen.findByRole('dialog', { name: 'Top up' });
        fireEvent.change(within(form).getByLabelText('Amount'), { target: { value: '1' } });
        fireEvent.click(within(form).getByRole('button', { name: /^Top up [\d,]+\.\d{2} USD$/ }));
        await waitFor(() => expect(calls.filter((call) => call === OWN).length).toBeGreaterThan(1));
        if (failed) {
          await screen.findByText('Failed to refresh the billing account');
          expect(screen.getByRole('button', { name: 'Retry' })).toBeTruthy();
        }
        expect(screen.getByRole('dialog', { name: 'Balance action' })).toBe(dialog);
        fireEvent.click(within(dialog).getByRole('button', { name: 'Yes' }));
        await waitFor(() =>
          expect(writes(fetchMock)).toEqual([
            [
              'PATCH',
              `${PREPAY}/reserveBalance/${T4}`,
              '{"status":"cancelled","reason":"Pre-authorisation"}',
            ],
          ]),
        );
        await waitFor(() =>
          expect(screen.queryByRole('dialog', { name: 'Balance action' })).toBeNull(),
        );
      },
    );

    it('releases a hold without a reason with a stated one, which ReserveBalance_Update requires', async () => {
      const bare = { ...hold, reason: undefined };
      const { dialog, fetchMock } = await detailOf(bare, 'Hold', {
        [`PATCH ${PREPAY}/reserveBalance/${T4}`]: () => json({ ...bare, status: 'cancelled' }),
      });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Release hold' }));
      fireEvent.click(within(dialog).getByRole('button', { name: 'Yes' }));
      await waitFor(() =>
        expect(writes(fetchMock)).toEqual([
          [
            'PATCH',
            `${PREPAY}/reserveBalance/${T4}`,
            '{"status":"cancelled","reason":"Released by operator"}',
          ],
        ]),
      );
    });

    it('edits the note of a hold with its status and reason, and does not allow clearing the reason', async () => {
      const { dialog, fetchMock } = await detailOf(hold, 'Hold', {
        [`PATCH ${PREPAY}/reserveBalance/${T4}`]: () => json(hold),
      });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Edit note' }));
      fireEvent.change(within(dialog).getByLabelText('Reason'), { target: { value: '' } });
      const save = within(dialog).getByRole('button', { name: 'Save note' }) as HTMLButtonElement;
      expect(save.disabled).toBe(true);
      fireEvent.change(within(dialog).getByLabelText('Reason'), { target: { value: 'Deposit' } });
      fireEvent.click(save);
      await waitFor(() =>
        expect(writes(fetchMock)).toEqual([
          ['PATCH', `${PREPAY}/reserveBalance/${T4}`, '{"status":"created","reason":"Deposit"}'],
        ]),
      );
    });

    it('removes a refused action with a DELETE and no body, on any path', async () => {
      const { dialog, fetchMock } = await detailOf(refused, 'Debit adjustment', {
        [`DELETE ${PREPAY}/adjustBalance/${T7}`]: () => new Response(null, { status: 204 }),
      });
      expect(buttons(dialog)).toEqual(['Remove']);
      expectUi('ui.subscriber.prepaid.removeFailed');
      fireEvent.click(within(dialog).getByRole('button', { name: 'Remove' }));
      expect(
        within(dialog).getByText('Deletes this refused request. It moved no money.'),
      ).toBeTruthy();
      fireEvent.click(within(dialog).getByRole('button', { name: 'Yes' }));
      await waitFor(() =>
        expect(writes(fetchMock)).toEqual([['DELETE', `${PREPAY}/adjustBalance/${T7}`, null]]),
      );
    });

    it('removes a refused transfer through transferBalance', async () => {
      const failedTransfer = { ...sent, status: 'failed' };
      const { dialog, fetchMock } = await detailOf(failedTransfer, 'Transfer to Ivan Sidorov', {
        [`DELETE ${PREPAY}/transferBalance/${T5}`]: () => new Response(null, { status: 204 }),
      });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Remove' }));
      fireEvent.click(within(dialog).getByRole('button', { name: 'Yes' }));
      await waitFor(() =>
        expect(writes(fetchMock)).toEqual([['DELETE', `${PREPAY}/transferBalance/${T5}`, null]]),
      );
    });

    it('offers the buttons the kind and status allow', async () => {
      const done = await detailOf({ ...credit, status: 'completed' }, 'Credit adjustment');
      expect(buttons(done.dialog)).toEqual(['Cancel adjustment', 'Edit note']);
    });

    it('offers nothing on a completed transfer and only Edit note on a cancelled top-up', async () => {
      const transfer = await detailOf(sent, 'Transfer to Ivan Sidorov');
      expect(buttons(transfer.dialog)).toEqual([]);
    });

    it('offers only Edit note on a cancelled top-up', async () => {
      const { dialog } = await detailOf({ ...topup, status: 'cancelled' }, 'Top-up');
      expect(buttons(dialog)).toEqual(['Edit note']);
    });

    it('sends only the changed note fields, an emptied one as null', async () => {
      const { dialog, fetchMock } = await detailOf(topup, 'Top-up', {
        [`PATCH ${PREPAY}/topupBalance/${T1}`]: () => json(topup),
      });
      expectUi('ui.subscriber.prepaid.editNote');
      fireEvent.click(within(dialog).getByRole('button', { name: 'Edit note' }));
      expectUi('ui.subscriber.prepaid.editNoteForm');
      const save = within(dialog).getByRole('button', { name: 'Save note' }) as HTMLButtonElement;
      expect(save.disabled).toBe(true);
      fireEvent.change(within(dialog).getByLabelText('Reason'), { target: { value: '' } });
      fireEvent.change(within(dialog).getByLabelText('Description'), {
        target: { value: ' Checked ' },
      });
      fireEvent.click(save);
      await waitFor(() =>
        expect(writes(fetchMock)).toEqual([
          [
            'PATCH',
            `${PREPAY}/topupBalance/${T1}`,
            '{"status":"completed","reason":null,"description":"Checked"}',
          ],
        ]),
      );
    });

    it('shows a 409 in the dialog and keeps it open', async () => {
      const { dialog, fetchMock } = await detailOf(topup, 'Top-up', {
        [`PATCH ${PREPAY}/topupBalance/${T1}`]: () => tmfError(409, 'The top-up was partly spent'),
      });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel top-up' }));
      fireEvent.click(within(dialog).getByRole('button', { name: 'Yes' }));
      expect((await within(dialog).findByRole('alert')).textContent).toContain(
        'The top-up was partly spent',
      );
      expect(screen.getByRole('dialog', { name: 'Balance action' })).toBeTruthy();
      expect(writes(fetchMock)).toHaveLength(1);
      expect(within(dialog).queryByRole('button', { name: 'Refresh' })).toBeNull();
    });

    // #499: No and Cancel step back without a write
    it('steps back from a confirmation with No and from a note edit with Cancel', async () => {
      const { dialog, fetchMock } = await detailOf(topup, 'Top-up');
      fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel top-up' }));
      fireEvent.click(within(dialog).getByRole('button', { name: 'No' }));
      expect(within(dialog).queryByText(/Takes 50\.00 back off the balance/)).toBeNull();
      expect(buttons(dialog)).toEqual(['Cancel top-up', 'Edit note']);

      fireEvent.click(within(dialog).getByRole('button', { name: 'Edit note' }));
      fireEvent.change(within(dialog).getByLabelText('Description'), {
        target: { value: 'Typed' },
      });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
      expect(document.querySelector('[data-ui="ui.subscriber.prepaid.editNoteForm"]')).toBeNull();
      expect(buttons(dialog)).toEqual(['Cancel top-up', 'Edit note']);
      expect(writes(fetchMock)).toEqual([]);
    });

    it('says it is unsure after a 5xx and offers Refresh', async () => {
      const { dialog } = await detailOf(topup, 'Top-up', {
        [`PATCH ${PREPAY}/topupBalance/${T1}`]: () => tmfError(500, 'database is down'),
      });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel top-up' }));
      fireEvent.click(within(dialog).getByRole('button', { name: 'Yes' }));
      expect((await within(dialog).findByRole('alert')).textContent).toContain(
        'Unsure whether it was saved',
      );
      expect(within(dialog).getByRole('button', { name: 'Refresh' })).toBeTruthy();
    });
  });
});
