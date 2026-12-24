import { useState } from 'react';
import { loadConsent, recordConsent, type Channel, type ConsentEntry } from '../../api/messages';
import { useResource } from '../../api/useResource';
import { useSystemContext } from '../../app/context';
import {
  Button,
  Dialog,
  Field,
  Panel,
  TextInput,
  submitDialogPrimary,
  useToast,
} from '../../ui/kit';
import { Note } from '../../ui/Note';
import { ErrorBlock, SkeletonRows } from '../../ui/states';
import { TableHead, TableRow, type Column } from '../../ui/Table';
import { at, CHANNEL, useWrite } from './messageParts';

// The Messages tab's marketing consent (MessagesTab.tsx): the customer's choice per channel
// with its history, and the dialog that records a new one.

const HISTORY_COLUMNS: Column[] = [
  { key: 'time', label: 'Recorded', width: '180px', mono: true },
  { key: 'channel', label: 'Channel', width: '80px' },
  { key: 'choice', label: 'Choice', width: '110px' },
  { key: 'source', label: 'Source', width: '1fr' },
  { key: 'by', label: 'By', width: '140px' },
];

function ConsentDialog({
  customerId,
  channel,
  optedIn,
  onClose,
  onDone,
}: {
  customerId: string;
  channel: Channel;
  optedIn: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const toast = useToast();
  const [source, setSource] = useState('');
  const [touched, setTouched] = useState(false);
  const write = useWrite('Refresh the consent before recording it again.');
  const trimmed = source.trim();
  const invalid = trimmed.length === 0 || trimmed.length > 200;
  const title = `${optedIn ? 'Opt in to' : 'Opt out of'} marketing ${CHANNEL[channel]}`;
  async function save() {
    setTouched(true);
    if (invalid) return;
    const done = await write.run(() => recordConsent(customerId, channel, optedIn, trimmed));
    if (done !== null) {
      toast(`Marketing ${CHANNEL[channel]}: ${optedIn ? 'opted in' : 'opted out'}`);
      onDone();
    }
  }
  return (
    <Dialog
      title={title}
      size="S"
      onClose={onClose}
      onSubmit={submitDialogPrimary}
      ui="ui.subscriber.consent.record"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            data-dialog-primary
            disabled={write.busy || write.uncertain}
            onClick={() => void save()}
          >
            {optedIn ? 'Record opt-in' : 'Record opt-out'}
          </Button>
        </>
      }
    >
      <p>
        {optedIn
          ? `Marketing ${CHANNEL[channel]} messages may be sent to this customer from now on.`
          : `No marketing ${CHANNEL[channel]} message is sent to this customer from now on; transactional messages still are.`}
      </p>
      <Field
        label="Source"
        help="Where the customer gave this choice, e.g. a call, the signup form (up to 200 characters)."
        error={
          touched && trimmed.length === 0
            ? 'Enter the source'
            : trimmed.length > 200
              ? 'At most 200 characters'
              : undefined
        }
      >
        <TextInput aria-label="Source" value={source} onChange={(e) => setSource(e.target.value)} />
      </Field>
      {write.problem && <Note tone="negative">{write.problem}</Note>}
    </Dialog>
  );
}

export function ConsentPanel({ customerId }: { customerId: string }) {
  const { timeZone } = useSystemContext();
  const [version, setVersion] = useState(0);
  const consent = useResource(`consent:${customerId}:${version}`, (signal) =>
    loadConsent(customerId, signal),
  );
  const [recording, setRecording] = useState<{ channel: Channel; optedIn: boolean } | null>(null);
  const describe = (entry: ConsentEntry | null | undefined) =>
    entry === null || entry === undefined
      ? 'Not opted in (no choice recorded)'
      : `${entry.optedIn ? 'Opted in' : 'Opted out'} · ${at(entry.recordedAt, timeZone)} · ${entry.source} · by ${entry.recordedBy}`;
  return (
    <Panel
      title="Marketing consent"
      subtitle="The customer's choice for all its accounts; transactional messages need none"
    >
      <div data-ui="ui.subscriber.consent">
        {consent.status === 'loading' && <SkeletonRows columns={HISTORY_COLUMNS} rows={2} />}
        {consent.status === 'error' && (
          <ErrorBlock
            title="Failed to load the consent"
            error={consent.error}
            onRetry={consent.retry}
          />
        )}
        {consent.status === 'ok' && (
          <>
            {(['sms', 'email'] as const).map((channel) => {
              const current = consent.data.marketing[channel];
              const optedIn = current?.optedIn === true;
              return (
                <div
                  key={channel}
                  className="consent-row"
                  data-ui={`ui.subscriber.consent.${channel}`}
                >
                  <strong>{CHANNEL[channel]}</strong>
                  <span>{describe(current)}</span>
                  <Button small onClick={() => setRecording({ channel, optedIn: !optedIn })}>
                    {optedIn ? 'Opt out' : 'Opt in'}
                  </Button>
                </div>
              );
            })}
            <h4 className="consent-history-title">History</h4>
            <div role="table" aria-label="Consent history">
              <TableHead columns={HISTORY_COLUMNS} />
              {consent.data.history.length === 0 ? (
                <p className="bss-secondary">No choice recorded yet.</p>
              ) : (
                consent.data.history.map((entry) => (
                  <TableRow
                    key={entry.id}
                    columns={HISTORY_COLUMNS}
                    cells={{
                      time: at(entry.recordedAt, timeZone),
                      channel: CHANNEL[entry.channel],
                      choice: entry.optedIn ? 'Opted in' : 'Opted out',
                      source: entry.source,
                      by: entry.recordedBy,
                    }}
                  />
                ))
              )}
            </div>
          </>
        )}
      </div>
      {recording !== null && (
        <ConsentDialog
          customerId={customerId}
          channel={recording.channel}
          optedIn={recording.optedIn}
          onClose={() => setRecording(null)}
          onDone={() => {
            setRecording(null);
            setVersion((v) => v + 1);
          }}
        />
      )}
    </Panel>
  );
}
