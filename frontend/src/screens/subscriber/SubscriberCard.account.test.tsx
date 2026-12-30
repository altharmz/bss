import { fireEvent, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json, tmfError, type Handler } from '../../test/fetch';
import { expectUi } from '../../test/expectUi';
import { accountBody, changeBody, changesUrl } from '../../test/fixtures';
import {
  A,
  C,
  ACCOUNT,
  open,
  PARTY_ID,
  PARTY_URL,
  CUSTOMER_URL,
  ACCOUNT_URL,
  ACCOUNT_BASE,
  FINANCIAL_URL,
  FIN1,
  FIN2,
  editBackend,
  openEdit,
  patches,
} from '../../test/subscriberCardKit';

describe('edit subscriber', () => {
  it('patches only what changed: the party and the account', async () => {
    const { fetchMock } = editBackend({
      [`PATCH ${PARTY_URL}`]: () => json({ id: PARTY_ID }),
      [`PATCH ${ACCOUNT_URL}`]: () => json(ACCOUNT),
    });
    const dialog = await openEdit();
    expectUi('ui.subscriber.edit');
    const save = within(dialog).getByRole('button', { name: 'Save' }) as HTMLButtonElement;
    expect(save.disabled).toBe(true); // nothing changed yet
    expect(within(dialog).getByDisplayValue('500.00')).toBeTruthy(); // the credit limit

    fireEvent.change(within(dialog).getByLabelText('Family name'), {
      target: { value: 'Kuznetsova-Petrova' },
    });
    fireEvent.click(
      within(within(dialog).getByRole('group', { name: 'Account state' })).getByRole('button', {
        name: 'Suspended',
      }),
    );
    expect(within(dialog).getByText(/takes no new orders/)).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText('Credit limit, USD (empty = none)'), {
      target: { value: '' },
    });
    fireEvent.click(save);
    expect(await screen.findByRole('status')).toHaveProperty(
      'textContent',
      'Saved: party, billing account',
    );
    expect(patches(fetchMock)).toEqual([
      [PARTY_URL, '{"familyName":"Kuznetsova-Petrova"}'],
      [ACCOUNT_URL, '{"state":"Suspended","creditLimit":null}'],
    ]);
  });

  it('sends a new credit limit as an exact token, and the customer status', async () => {
    const { fetchMock } = editBackend({
      [`PATCH ${CUSTOMER_URL}`]: () => json({ id: C }),
      [`PATCH ${ACCOUNT_URL}`]: () => json(ACCOUNT),
    });
    const dialog = await openEdit();
    fireEvent.click(
      within(within(dialog).getByRole('group', { name: 'Customer status' })).getByRole('button', {
        name: 'Inactive',
      }),
    );
    fireEvent.change(within(dialog).getByLabelText('Credit limit, USD (empty = none)'), {
      target: { value: '2,000.1' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await screen.findByRole('status');
    expect(patches(fetchMock)).toEqual([
      [CUSTOMER_URL, '{"status":"Inactive"}'],
      [ACCOUNT_URL, '{"creditLimit":{"unit":"USD","value":2000.10}}'],
    ]);
  });

  it('says what was already saved when a later step fails', async () => {
    editBackend({
      [`PATCH ${PARTY_URL}`]: () => json({ id: PARTY_ID }),
      [`PATCH ${ACCOUNT_URL}`]: () => tmfError(422, 'Unprocessable Entity'),
    });
    const dialog = await openEdit();
    fireEvent.change(within(dialog).getByLabelText('Given name'), { target: { value: 'Olya' } });
    fireEvent.change(within(dialog).getByLabelText('Account name'), { target: { value: 'Main' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert.textContent).toContain('Saving the billing account failed');
    expect(alert.textContent).toContain('Already saved: party.');
  });

  it('cannot save an empty name or a bad credit limit', async () => {
    editBackend();
    const dialog = await openEdit();
    const save = within(dialog).getByRole('button', { name: 'Save' }) as HTMLButtonElement;
    fireEvent.change(within(dialog).getByLabelText('Customer name'), { target: { value: ' ' } });
    expect(save.disabled).toBe(true);
    fireEvent.change(within(dialog).getByLabelText('Customer name'), {
      target: { value: 'Olga K' },
    });
    fireEvent.change(within(dialog).getByLabelText('Credit limit, USD (empty = none)'), {
      target: { value: '1.234' },
    });
    expect(within(dialog).getByText('Enter a credit limit with at most 2 decimals.')).toBeTruthy();
    expect(save.disabled).toBe(true);
  });
});

describe('billing structure in the edit form', () => {
  const CY1 = 'c1000000-0000-4000-8000-000000000001';
  const BF1 = 'b1000000-0000-4000-8000-000000000001';
  const BF2 = 'b2000000-0000-4000-8000-000000000002';
  const BM1 = 'e1000000-0000-4000-8000-000000000001';
  const BM2 = 'e2000000-0000-4000-8000-000000000002';
  const LISTS: Record<string, Handler> = {
    [`GET ${ACCOUNT_BASE}/billingCycleSpecification?offset=0&limit=100`]: () =>
      json(
        [
          { id: 'monthly', name: 'Monthly billing' },
          { id: CY1, name: 'Corporate monthly' },
        ],
        { total: 2 },
      ),
    [`GET ${ACCOUNT_BASE}/billFormat?offset=0&limit=100`]: () =>
      json(
        [
          { id: BF1, name: 'JSON detailed' },
          { id: BF2, name: 'JSON summary' },
        ],
        { total: 2 },
      ),
    [`GET ${ACCOUNT_BASE}/billPresentationMedia?offset=0&limit=100`]: () =>
      json(
        [
          { id: BM1, name: 'Email' },
          { id: BM2, name: 'Post' },
        ],
        { total: 2 },
      ),
  };
  const structured = accountBody(
    A,
    { id: C, name: 'Olga Kuznetsova' },
    {
      billStructure: {
        cycleSpecification: { id: CY1, name: 'Corporate monthly' },
        format: { id: BF1, name: 'JSON detailed' },
        presentationMedia: [{ id: BM1, name: 'Email' }],
        '@type': 'BillStructure',
      },
    },
  );

  it('selects a cycle specification, a format and media: billStructure patch of the changes', async () => {
    const { fetchMock } = editBackend({ ...LISTS, [`PATCH ${ACCOUNT_URL}`]: () => json(ACCOUNT) });
    const dialog = await openEdit();
    expectUi('ui.subscriber.billingGroup');
    await within(dialog).findByRole('option', { name: 'Corporate monthly' });
    expectUi('ui.subscriber.cycleSpecification');
    expectUi('ui.subscriber.billFormat');
    expectUi('ui.subscriber.presentationMedia');
    const cycle = within(dialog).getByLabelText('Cycle specification') as HTMLSelectElement;
    expect(cycle.value).toBe('monthly');
    fireEvent.change(cycle, { target: { value: CY1 } });
    fireEvent.change(within(dialog).getByLabelText('Bill format'), { target: { value: BF2 } });
    fireEvent.click(await within(dialog).findByLabelText('Email'));
    fireEvent.click(within(dialog).getByLabelText('Post'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await screen.findByRole('status');
    expect(patches(fetchMock)).toEqual([
      [
        ACCOUNT_URL,
        JSON.stringify({
          billStructure: {
            cycleSpecification: {
              id: CY1,
              '@type': 'BillingCycleSpecificationRef',
              '@referredType': 'BillingCycleSpecification',
            },
            format: { id: BF2, '@type': 'BillFormatRef', '@referredType': 'BillFormat' },
            presentationMedia: [
              {
                id: BM1,
                '@type': 'BillPresentationMediaRef',
                '@referredType': 'BillPresentationMedia',
              },
              {
                id: BM2,
                '@type': 'BillPresentationMediaRef',
                '@referredType': 'BillPresentationMedia',
              },
            ],
          },
        }),
      ],
    ]);
  });

  it('clears: back to the built-in cycle, no format, no media', async () => {
    const { fetchMock } = editBackend(
      { ...LISTS, [`PATCH ${ACCOUNT_URL}`]: () => json(structured) },
      structured,
    );
    const dialog = await openEdit();
    await within(dialog).findByRole('option', { name: 'Corporate monthly' });
    expect((within(dialog).getByLabelText('Cycle specification') as HTMLSelectElement).value).toBe(
      CY1,
    );
    expect((within(dialog).getByLabelText('Bill format') as HTMLSelectElement).value).toBe(BF1);
    expect((within(dialog).getByLabelText('Email') as HTMLInputElement).checked).toBe(true);
    fireEvent.change(within(dialog).getByLabelText('Cycle specification'), {
      target: { value: 'monthly' },
    });
    fireEvent.change(within(dialog).getByLabelText('Bill format'), { target: { value: '' } });
    fireEvent.click(within(dialog).getByLabelText('Email'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await screen.findByRole('status');
    expect(patches(fetchMock)).toEqual([
      [
        ACCOUNT_URL,
        JSON.stringify({
          billStructure: {
            cycleSpecification: {
              id: 'monthly',
              '@type': 'BillingCycleSpecificationRef',
              '@referredType': 'BillingCycleSpecification',
            },
            format: null,
            presentationMedia: [],
          },
        }),
      ],
    ]);
  });

  it('shows the 422 of a setting that vanished and keeps the choice', async () => {
    editBackend({
      ...LISTS,
      [`PATCH ${ACCOUNT_URL}`]: () => tmfError(422, 'billStructure.format does not exist'),
    });
    const dialog = await openEdit();
    await within(dialog).findByRole('option', { name: 'JSON summary' });
    fireEvent.change(within(dialog).getByLabelText('Bill format'), { target: { value: BF2 } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert.textContent).toContain('format does not exist');
    expect((within(dialog).getByLabelText('Bill format') as HTMLSelectElement).value).toBe(BF2);
  });

  // #499: one failed list says so; Retry asks for all three again
  it('retries the billing settings lists after one fails to load', async () => {
    let formats = 0;
    const { calls } = editBackend({
      ...LISTS,
      [`GET ${ACCOUNT_BASE}/billFormat?offset=0&limit=100`]: () => {
        formats += 1;
        return formats === 1
          ? tmfError(500, 'Internal Server Error')
          : json([{ id: BF2, name: 'JSON summary' }], { total: 1 });
      },
    });
    const dialog = await openEdit();
    const note = await within(dialog).findByText(/Failed to load the billing settings/);
    const lists = (path: string) =>
      calls.filter((c) => c === `GET ${ACCOUNT_BASE}/${path}?offset=0&limit=100`).length;
    const before = ['billingCycleSpecification', 'billFormat', 'billPresentationMedia'].map(lists);
    fireEvent.click(within(note).getByRole('button', { name: 'Retry' }));

    expect(await within(dialog).findByRole('option', { name: 'JSON summary' })).toBeTruthy();
    expect(within(dialog).queryByText(/Failed to load the billing settings/)).toBeNull();
    expect(['billingCycleSpecification', 'billFormat', 'billPresentationMedia'].map(lists)).toEqual(
      before.map((n) => n + 1),
    );
  });
});

// #499: an organization's name is edited in place of the person's names
describe('edit an organization subscriber', () => {
  const ORG_URL = `/tmf-api/partyManagement/v5/organization/${PARTY_ID}`;

  it('patches the organization with its new name only', async () => {
    const { fetchMock } = editBackend({
      [`GET ${CUSTOMER_URL}`]: () =>
        json({
          id: C,
          name: 'Olga Kuznetsova',
          status: 'Active',
          engagedParty: { id: PARTY_ID, '@type': 'PartyRef', '@referredType': 'Organization' },
          '@type': 'Customer',
        }),
      [`GET ${ORG_URL}`]: () =>
        json({ id: PARTY_ID, name: 'Kuznetsova Trading', '@type': 'Organization' }),
      [`PATCH ${ORG_URL}`]: () => json({ id: PARTY_ID }),
    });
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    const dialog = await screen.findByRole('dialog', { name: 'Edit billing account' });
    const name = await within(dialog).findByLabelText('Organization name');
    expect(name).toHaveProperty('value', 'Kuznetsova Trading');
    expect(within(dialog).queryByLabelText('Family name')).toBeNull();
    fireEvent.change(name, { target: { value: '  ' } });
    expect(within(dialog).getByRole('button', { name: 'Save' })).toHaveProperty('disabled', true);
    fireEvent.change(name, { target: { value: 'Kuznetsova Trading LLC ' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(await screen.findByRole('status')).toHaveProperty('textContent', 'Saved: party');
    expect(patches(fetchMock)).toEqual([[ORG_URL, '{"name":"Kuznetsova Trading LLC"}']]);
  });
});

describe('link a financial account', () => {
  const linked = accountBody(
    A,
    { id: C, name: 'Olga Kuznetsova' },
    { financialAccount: { id: FIN1, name: 'Group receivables', '@type': 'FinancialAccountRef' } },
  );
  const LINK = {
    id: FIN2,
    '@type': 'FinancialAccountRef',
    '@referredType': 'FinancialAccount',
  };

  it('lists the owner financial accounts and links the chosen one', async () => {
    const { fetchMock, calls } = editBackend({ [`PATCH ${ACCOUNT_URL}`]: () => json(ACCOUNT) });
    const dialog = await openEdit();
    expectUi('ui.subscriber.financialLink');
    expect(calls).toContain(`GET ${FINANCIAL_URL}?relatedParty.id=${PARTY_ID}&offset=0&limit=100`);
    const select = within(dialog).getByLabelText('Financial account') as HTMLSelectElement;
    expect(select.value).toBe('');
    expect(await within(select).findByRole('option', { name: 'Old group (closed)' })).toBeTruthy();
    fireEvent.change(select, { target: { value: FIN2 } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await screen.findByRole('status');
    expect(patches(fetchMock)).toEqual([[ACCOUNT_URL, JSON.stringify({ financialAccount: LINK })]]);
  });

  it('unlinks with null', async () => {
    const { fetchMock } = editBackend({ [`PATCH ${ACCOUNT_URL}`]: () => json(ACCOUNT) }, linked);
    const dialog = await openEdit();
    const select = within(dialog).getByLabelText('Financial account') as HTMLSelectElement;
    expect(select.value).toBe(FIN1);
    fireEvent.change(select, { target: { value: '' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await screen.findByRole('status');
    expect(patches(fetchMock)).toEqual([[ACCOUNT_URL, '{"financialAccount":null}']]);
  });

  it('shows the 422 of another owner and keeps the choice', async () => {
    editBackend({
      [`PATCH ${ACCOUNT_URL}`]: () =>
        tmfError(422, 'financialAccount: must be owned by the same party as this account'),
    });
    const dialog = await openEdit();
    const select = within(dialog).getByLabelText('Financial account') as HTMLSelectElement;
    await within(select).findByRole('option', { name: 'Old group (closed)' });
    fireEvent.change(select, { target: { value: FIN2 } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert.textContent).toContain('same party');
    expect(select.value).toBe(FIN2);
  });
});

describe('who changed the billing account (#870)', () => {
  it('reads the history only when asked for', async () => {
    const changes = `GET ${changesUrl('billingAccount', A)}`;
    const { calls } = editBackend({
      [changes]: () => json([changeBody('BillingAccountStateChangeEvent')]),
    });
    await open();
    fireEvent.click(await screen.findByRole('tab', { name: 'Account' }));
    const show = await screen.findByRole('button', { name: 'Show history' });
    expect(calls).not.toContain(changes);
    fireEvent.click(show);
    const table = await screen.findByRole('table', { name: 'History' });
    expect(await within(table).findByText('Status changed')).toBeTruthy();
    expect(within(table).getByText('alice')).toBeTruthy();
  });
});
