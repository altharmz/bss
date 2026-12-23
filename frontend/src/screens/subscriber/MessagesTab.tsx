import { useState } from 'react';
import { loadMessages, MESSAGE_PAGE, type Message } from '../../api/messages';
import { useResource } from '../../api/useResource';
import { useSystemContext } from '../../app/context';
import { formatInt } from '../../format/money';
import { Button, Panel, Tag } from '../../ui/kit';
import { ListState } from '../../ui/states';
import { TableFooter, TableHead, TableRow, type Column } from '../../ui/Table';
import { ConsentPanel } from './ConsentPanel';
import { MessageDialog, NewMessageDialog } from './MessageDialogs';
import { CHANNEL, eventLabel, messageTime, StateCell } from './messageParts';

// The Messages tab of the subscriber card (docs/decisions/notifications.md, issue 192b): the
// customer's marketing consent per channel with its history, and the TMF681 message log with
// a detail, Resend, Cancel and New message. The server decides everything (consent, quiet
// hours, retries, what may be resent or cancelled); the UI offers an action only in the
// state the server accepts it in, and still shows the server's refusal.

const MESSAGE_COLUMNS: Column[] = [
  // "due 2026-12-04 08:00:00" of a scheduled message (#617)
  { key: 'time', label: 'Time', width: '216px', mono: true },
  { key: 'channel', label: 'Channel', width: '80px' },
  { key: 'event', label: 'Event', width: '1fr' },
  { key: 'to', label: 'To', width: '180px', mono: true },
  { key: 'state', label: 'State', width: '170px' },
  { key: 'error', label: 'Error', width: '1fr' },
];

function MessagesPanel({ customerId, customerName }: { customerId: string; customerName: string }) {
  const { timeZone } = useSystemContext();
  const [offset, setOffset] = useState(0);
  const [version, setVersion] = useState(0);
  const [opened, setOpened] = useState<string | null>(null);
  const [writing, setWriting] = useState(false);
  const messages = useResource(`messages:${customerId}:${offset}:${version}`, (signal) =>
    loadMessages(customerId, offset, signal),
  );
  const reload = () => {
    setOffset(0);
    setVersion((v) => v + 1);
  };
  return (
    <Panel
      title="Messages"
      subtitle="SMS and email to the customer, newest first"
      right={
        <Button small data-ui="ui.subscriber.messages.newItem" onClick={() => setWriting(true)}>
          New message
        </Button>
      }
    >
      <div role="table" aria-label="Messages">
        <TableHead columns={MESSAGE_COLUMNS} />
        <ListState
          resource={messages}
          columns={MESSAGE_COLUMNS}
          errorTitle="Failed to load messages"
          empty={{ title: 'No messages', text: 'Nothing has been sent to this customer.' }}
          count={(data) => data.items.length}
          rows={(data) => data.items}
          onResetFilters={() => {}}
        >
          {(rows: Message[]) => (
            <>
              {rows.map((m) => (
                <TableRow
                  key={m.id}
                  columns={MESSAGE_COLUMNS}
                  onClick={() => setOpened(m.id)}
                  cells={{
                    time: messageTime(m, timeZone),
                    channel: CHANNEL[m.channel],
                    event: (
                      <span>
                        {eventLabel(m)} {m.category === 'marketing' && <Tag>Marketing</Tag>}
                      </span>
                    ),
                    to: m.receiver.address ?? <span className="bss-dash">—</span>,
                    state: <StateCell message={m} />,
                    error: m.lastError ?? <span className="bss-dash">—</span>,
                  }}
                />
              ))}
              {messages.status === 'ok' && (
                <TableFooter
                  left={`Showing ${formatInt(offset + 1)}–${formatInt(offset + rows.length)}`}
                  right={
                    <span className="bss-table-pager">
                      <Button
                        small
                        data-ui="ui.subscriber.messages.previous"
                        disabled={offset === 0}
                        onClick={() => setOffset(Math.max(0, offset - MESSAGE_PAGE))}
                      >
                        Previous
                      </Button>
                      <Button
                        small
                        data-ui="ui.subscriber.messages.next"
                        disabled={!messages.data.more}
                        onClick={() => setOffset(offset + MESSAGE_PAGE)}
                      >
                        Next
                      </Button>
                    </span>
                  }
                />
              )}
            </>
          )}
        </ListState>
      </div>
      {opened !== null && (
        <MessageDialog
          id={opened}
          onClose={() => setOpened(null)}
          onChanged={() => {
            setOpened(null);
            reload();
          }}
        />
      )}
      {writing && (
        <NewMessageDialog
          customerId={customerId}
          customerName={customerName}
          onClose={() => setWriting(false)}
          onDone={() => {
            setWriting(false);
            reload();
          }}
        />
      )}
    </Panel>
  );
}

/** The tab body. Mounted only while shown, so the card makes no message request for a
 * subscriber whose Messages tab is never opened. */
export function MessagesTab({
  customerId,
  customerName,
}: {
  customerId: string;
  customerName: string;
}) {
  return (
    <section data-ui="ui.subscriber.messages">
      <ConsentPanel customerId={customerId} />
      <MessagesPanel customerId={customerId} customerName={customerName} />
    </section>
  );
}
