import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';
import { explain, getJson, postJson } from '../api/client';
import { json, stubFetch, tmfError } from '../test/fetch';
import { expectUi } from '../test/expectUi';
import { Button, Dialog, TextInput } from '../ui/kit';
import { RouterProvider } from './router';
import { SessionGate } from './session';

// Issue #728: an expired session signs in again over the screen, keeping an open dialog.

const SESSION = '/internal/v1/session';
const REFUND = '/tmf-api/payment/v4/refund';
const ACCOUNTS = '/tmf-api/accountManagement/v5/billingAccount';
const alice = { username: 'alice', role: 'admin', mustChangePassword: false };

function RefundDialog() {
  const [open, setOpen] = useState(true);
  const [amount, setAmount] = useState('');
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState('');
  if (!open) return <p>Dialog closed</p>;
  return (
    <>
      <Button onClick={() => getJson<{ name: string }>(ACCOUNTS).then((v) => setLoaded(v.name))}>
        Load
      </Button>
      {loaded && <p>Loaded {loaded}</p>}
      <Dialog title="Refund" size="S" onClose={() => setOpen(false)}>
        <label>
          Amount
          <TextInput value={amount} onChange={(e) => setAmount(e.target.value)} />
        </label>
        {error && <p role="alert">{error}</p>}
        <Button
          onClick={() =>
            postJson(REFUND, { amount }).then(
              () => setError(''),
              (e: unknown) => setError(explain(e)),
            )
          }
        >
          Submit refund
        </Button>
      </Dialog>
    </>
  );
}

function start() {
  window.history.replaceState(null, '', '/payments');
  render(
    <RouterProvider>
      <SessionGate>
        <RefundDialog />
      </SessionGate>
    </RouterProvider>,
  );
}

function renewal() {
  return within(screen.getByRole('dialog', { name: 'Sign in again' }));
}

describe('expired session', () => {
  it('signs in again over an open dialog, keeps its values and does not resend the write', async () => {
    const { calls } = stubFetch({
      [`GET ${SESSION}`]: () => json(alice),
      [`POST ${REFUND}`]: () => tmfError(401, 'Unauthorized'),
      [`POST ${SESSION}`]: () => json(alice),
    });
    start();
    fireEvent.change(await screen.findByLabelText('Amount'), { target: { value: '12.50' } });
    fireEvent.click(screen.getByRole('button', { name: 'Submit refund' }));
    await screen.findByRole('dialog', { name: 'Sign in again' });
    expectUi('ui.session.renew');
    const username = renewal().getByLabelText('Username') as HTMLInputElement;
    expect(username.value).toBe('alice');
    expect(username.readOnly).toBe(true);
    expect(screen.queryByText('Dialog closed')).toBeNull();
    // Escape stays with the sign-in dialog: the refund dialog underneath stays open
    fireEvent.keyDown(renewal().getByLabelText('Password'), { key: 'Escape' });
    expect(screen.queryByText('Dialog closed')).toBeNull();
    fireEvent.change(renewal().getByLabelText('Password'), { target: { value: 'secret-pass' } });
    fireEvent.click(renewal().getByRole('button', { name: 'Sign in' }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Sign in again' })).toBeNull());
    expect((screen.getByLabelText('Amount') as HTMLInputElement).value).toBe('12.50');
    expect(screen.getByRole('alert').textContent).toBe(
      'Your session expired; your changes were not saved - submit again.',
    );
    expect(window.location.pathname).toBe('/payments');
    expect(calls.filter((call) => call === `POST ${REFUND}`)).toHaveLength(1);
  });

  it('sends a failed read once more after signing in again', async () => {
    let reads = 0;
    const { calls } = stubFetch({
      [`GET ${SESSION}`]: () => json(alice),
      [`GET ${ACCOUNTS}`]: () =>
        ++reads === 1 ? tmfError(401, 'Unauthorized') : json({ name: 'Acme' }),
      [`POST ${SESSION}`]: () => json(alice),
    });
    start();
    fireEvent.click(await screen.findByRole('button', { name: 'Load' }));
    await screen.findByRole('dialog', { name: 'Sign in again' });
    fireEvent.change(renewal().getByLabelText('Password'), { target: { value: 'secret-pass' } });
    fireEvent.click(renewal().getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('Loaded Acme')).toBeTruthy();
    expect(calls.filter((call) => call === `GET ${ACCOUNTS}`)).toHaveLength(2);
  });

  it('sends another operator to the sign-in page as before', async () => {
    stubFetch({
      [`GET ${SESSION}`]: () => json(alice),
      [`POST ${REFUND}`]: () => tmfError(401, 'Unauthorized'),
    });
    start();
    fireEvent.change(await screen.findByLabelText('Amount'), { target: { value: '12.50' } });
    fireEvent.click(screen.getByRole('button', { name: 'Submit refund' }));
    await screen.findByRole('dialog', { name: 'Sign in again' });
    fireEvent.click(renewal().getByRole('button', { name: 'Sign in as another user' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeTruthy();
    expect(screen.queryByLabelText('Amount')).toBeNull();
    expect(screen.queryByRole('dialog', { name: 'Sign in again' })).toBeNull();
    expect(window.location.pathname + window.location.search).toBe('/sign-in?next=%2Fpayments');
    expect((screen.getByLabelText('Username') as HTMLInputElement).readOnly).toBe(false);
  });

  it('treats a sign-in that answers for another operator as a sign-out', async () => {
    stubFetch({
      [`GET ${SESSION}`]: () => json(alice),
      [`POST ${REFUND}`]: () => tmfError(401, 'Unauthorized'),
      [`POST ${SESSION}`]: () => json({ ...alice, username: 'bob' }),
    });
    start();
    fireEvent.click(await screen.findByRole('button', { name: 'Submit refund' }));
    await screen.findByRole('dialog', { name: 'Sign in again' });
    fireEvent.change(renewal().getByLabelText('Password'), { target: { value: 'secret-pass' } });
    fireEvent.click(renewal().getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeTruthy();
    expect(screen.queryByLabelText('Amount')).toBeNull();
  });
});
