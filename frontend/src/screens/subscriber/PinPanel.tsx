import { useState, type ReactNode } from 'react';
import { loadPin, PIN_PATTERN, setPin } from '../../api/security';
import { useResource } from '../../api/useResource';
import { useSystemContext } from '../../app/context';
import { formatInt } from '../../format/money';
import {
  Button,
  Dialog,
  Field,
  KeyValue,
  Panel,
  Tag,
  TextInput,
  submitDialogPrimary,
  useToast,
} from '../../ui/kit';
import { Note } from '../../ui/Note';
import { ErrorBlock } from '../../ui/states';
import { at, reasonError, useWrite } from './securityParts';

// The Security tab's account PIN (SecurityTab.tsx): its status and the Set/Reset dialog.

function PinDialog({
  customerId,
  reset,
  onClose,
  onDone,
}: {
  customerId: string;
  reset: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const toast = useToast();
  const write = useWrite();
  const [pin, setPinValue] = useState('');
  const [reason, setReason] = useState('');
  const [touched, setTouched] = useState(false);
  const pinBad = !PIN_PATTERN.test(pin);
  const reasonBad = reasonError(reason, true) !== undefined;
  async function save() {
    setTouched(true);
    if (pinBad || reasonBad) return;
    const done = await write.run(() => setPin(customerId, pin, reason));
    if (done !== null) {
      toast(reset ? 'Account PIN reset' : 'Account PIN set');
      onDone();
    }
  }
  return (
    <Dialog
      title={reset ? 'Reset account PIN' : 'Set account PIN'}
      size="S"
      onClose={onClose}
      onSubmit={submitDialogPrimary}
      ui="ui.subscriber.security.pinDialog"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            data-dialog-primary
            disabled={write.busy || write.uncertain}
            onClick={() => void save()}
          >
            {reset ? 'Reset PIN' : 'Set PIN'}
          </Button>
        </>
      }
    >
      <p>
        The customer chooses the PIN and gives it to you; it is stored hashed and never shown again.
        {reset ? ' A reset also ends a lockout.' : ''} The customer is told of the change.
      </p>
      <Field
        label="New PIN"
        help="6 to 8 digits."
        error={touched && pinBad ? 'Enter 6 to 8 digits' : undefined}
      >
        <TextInput
          type="password"
          inputMode="numeric"
          aria-label="New PIN"
          autoComplete="new-password"
          value={pin}
          onChange={(e) => setPinValue(e.target.value)}
        />
      </Field>
      <Field
        label="Reason"
        help="Recorded in the audit log, e.g. identity checked at the counter."
        error={reasonError(reason, touched)}
      >
        <TextInput aria-label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      {write.problem && <Note tone="negative">{write.problem}</Note>}
    </Dialog>
  );
}

export function PinPanel({ customerId, onChanged }: { customerId: string; onChanged: () => void }) {
  const { timeZone } = useSystemContext();
  const [version, setVersion] = useState(0);
  const status = useResource(`security-pin:${customerId}:${version}`, (signal) =>
    loadPin(customerId, signal),
  );
  const [editing, setEditing] = useState(false);
  const loaded = status.status === 'ok' ? status.data : null;
  return (
    <Panel
      title="Account PIN"
      subtitle="Asked before a SIM swap, number change, Number Transfer PIN, contact change or clearing a lock on a prepaid line"
      right={
        loaded !== null ? (
          <Button small data-ui="ui.subscriber.security.setPin" onClick={() => setEditing(true)}>
            {loaded.set ? 'Reset PIN' : 'Set PIN'}
          </Button>
        ) : undefined
      }
    >
      <div data-ui="ui.subscriber.security.pin">
        {status.status === 'loading' && <p className="bss-secondary">Loading the PIN status…</p>}
        {status.status === 'error' && (
          <ErrorBlock
            title="Failed to load the PIN status"
            error={status.error}
            onRetry={status.retry}
          />
        )}
        {loaded !== null && (
          <KeyValue
            items={[
              ['Status', loaded.set ? <Tag key="s">Set</Tag> : 'Not set'],
              ...(loaded.set
                ? ([
                    [
                      'Set at',
                      loaded.setAt ? `${at(loaded.setAt, timeZone)} by ${loaded.setBy}` : '—',
                    ],
                    ['Reason', loaded.reason ?? '—'],
                    ['Wrong attempts', formatInt(loaded.failedAttempts)],
                  ] as [string, string][])
                : []),
              ...(loaded.lockedUntil
                ? ([
                    [
                      'Locked until',
                      <span key="l" className="security-negative">
                        {at(loaded.lockedUntil, timeZone)}
                      </span>,
                    ],
                  ] as [string, ReactNode][])
                : []),
            ]}
          />
        )}
        {loaded !== null && !loaded.set && (
          <Note tone="info">
            A prepaid customer with a live line needs a PIN before any of these actions.
          </Note>
        )}
      </div>
      {editing && loaded !== null && (
        <PinDialog
          customerId={customerId}
          reset={loaded.set}
          onClose={() => setEditing(false)}
          onDone={() => {
            setEditing(false);
            setVersion((v) => v + 1);
            onChanged();
          }}
        />
      )}
    </Panel>
  );
}
