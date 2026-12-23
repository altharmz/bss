import { useState } from 'react';
import {
  cancelMessage,
  loadMessage,
  OPEN_STATES,
  resendMessage,
  sendMessage,
  type Category,
  type Channel,
  type Message,
} from '../../api/messages';
import { useResource } from '../../api/useResource';
import { useSystemContext } from '../../app/context';
import { formatInt } from '../../format/money';
import { Button, Dialog, Field, KeyValue, Segmented, TextInput, useToast } from '../../ui/kit';
import { Note } from '../../ui/Note';
import { ErrorBlock } from '../../ui/states';
import { CHANNEL, eventLabel, messageTime, REASON, StateCell, useWrite } from './messageParts';

// The Messages tab's dialogs (MessagesTab.tsx): one message's detail with Resend and Cancel,
// and New message.

export function MessageDialog({
  id,
  onClose,
  onChanged,
}: {
  id: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const toast = useToast();
  const { timeZone } = useSystemContext();
  const message = useResource(`message:${id}`, (signal) => loadMessage(id, signal));
  const write = useWrite<Message>('Refresh the message list before trying again.');
  async function act(kind: 'resend' | 'cancel') {
    const done = await write.run(() => (kind === 'resend' ? resendMessage(id) : cancelMessage(id)));
    if (done !== null) {
      toast(kind === 'resend' ? 'Message queued again' : 'Message cancelled');
      onChanged();
    }
  }
  const loaded = message.status === 'ok' ? message.data : null;
  const open = loaded !== null && OPEN_STATES.includes(loaded.state);
  return (
    <Dialog
      title="Message"
      size="M"
      onClose={onClose}
      ui="ui.subscriber.messages.detail"
      footer={
        <>
          <Button onClick={onClose}>Close</Button>
          {loaded !== null && open && (
            <Button
              data-ui="ui.subscriber.messages.cancel"
              disabled={write.busy || write.uncertain}
              onClick={() => void act('cancel')}
            >
              Cancel message
            </Button>
          )}
          {loaded !== null && !open && (
            <Button
              data-ui="ui.subscriber.messages.resend"
              disabled={write.busy || write.uncertain || loaded.receiver.address === null}
              onClick={() => void act('resend')}
            >
              Resend
            </Button>
          )}
        </>
      }
    >
      {message.status === 'loading' && <p className="bss-secondary">Loading the message…</p>}
      {message.status === 'error' && (
        <ErrorBlock
          title="Failed to load the message"
          error={message.error}
          onRetry={message.retry}
        />
      )}
      {loaded !== null && (
        <>
          <KeyValue
            items={[
              ['State', <StateCell key="state" message={loaded} />],
              ['Channel', CHANNEL[loaded.channel]],
              ['Event', `${eventLabel(loaded)} (template ${loaded.template})`],
              ['Category', loaded.category === 'marketing' ? 'Marketing' : 'Transactional'],
              [
                'To',
                [loaded.receiver.name, loaded.receiver.address ?? 'no address']
                  .filter(Boolean)
                  .join(' · '),
              ],
              ['From', loaded.sender ?? '—'],
              ['Time', messageTime(loaded, timeZone)],
              ['Attempts', formatInt(loaded.tryTimes)],
              ...(loaded.lastError ? [['Last error', loaded.lastError] as [string, string]] : []),
              ...(loaded.resendOf ? [['Resend of', loaded.resendOf] as [string, string]] : []),
            ]}
          />
          {loaded.subject && (
            <p>
              <strong>{loaded.subject}</strong>
            </p>
          )}
          <pre className="message-content" data-testid="message-content">
            {loaded.content}
          </pre>
          {!open && loaded.receiver.address === null && (
            <Note tone="info">The message had no address, so it cannot be sent again.</Note>
          )}
          {!open && loaded.receiver.address !== null && (
            <Note tone="info">
              Resend queues a copy; consent and the SMS quiet hours apply to it again.
            </Note>
          )}
        </>
      )}
      {write.problem && <Note tone="negative">{write.problem}</Note>}
    </Dialog>
  );
}

export function NewMessageDialog({
  customerId,
  customerName,
  onClose,
  onDone,
}: {
  customerId: string;
  customerName: string;
  onClose: () => void;
  onDone: () => void;
}) {
  const toast = useToast();
  const [channel, setChannel] = useState<Channel>('sms');
  const [category, setCategory] = useState<Category>('transactional');
  const [subject, setSubject] = useState('');
  const [content, setContent] = useState('');
  const [touched, setTouched] = useState(false);
  const write = useWrite<Message>('Check the message list before sending again.');
  const needsSubject = channel === 'email' && subject.trim() === '';
  const needsContent = content.trim() === '';
  async function send() {
    setTouched(true);
    if (needsSubject || needsContent) return;
    const sent = await write.run(() =>
      sendMessage(customerId, {
        channel,
        category,
        subject: subject.trim(),
        content: content.trim(),
      }),
    );
    if (sent === null) return;
    toast(
      sent.state === 'cancelled'
        ? `Not sent: ${REASON[sent.stateReason ?? ''] ?? sent.stateReason ?? 'cancelled'}`
        : 'Message queued',
    );
    onDone();
  }
  return (
    <Dialog
      title="New message"
      context={customerName}
      size="M"
      onClose={onClose}
      ui="ui.subscriber.messages.new"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            data-dialog-primary
            disabled={write.busy || write.uncertain}
            onClick={() => void send()}
          >
            Send
          </Button>
        </>
      }
    >
      <Field label="Channel">
        <Segmented
          as="radio"
          label="Channel"
          value={channel}
          onChange={setChannel}
          options={[
            { key: 'sms', label: 'SMS' },
            { key: 'email', label: 'Email' },
          ]}
        />
      </Field>
      <Field
        label="Category"
        help="Marketing is sent only with the customer's opt-in for the channel."
      >
        <Segmented
          as="radio"
          label="Category"
          value={category}
          onChange={setCategory}
          options={[
            { key: 'transactional', label: 'Transactional' },
            { key: 'marketing', label: 'Marketing' },
          ]}
        />
      </Field>
      {channel === 'email' && (
        <Field label="Subject" error={touched && needsSubject ? 'Enter a subject' : undefined}>
          <TextInput
            aria-label="Subject"
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
          />
        </Field>
      )}
      <Field label="Text" error={touched && needsContent ? 'Enter the text' : undefined}>
        <textarea
          className="bss-input message-text"
          aria-label="Text"
          rows={5}
          value={content}
          onChange={(e) => setContent(e.target.value)}
        />
      </Field>
      <Note tone="info">
        Sent to the customer&apos;s {channel === 'sms' ? 'phone' : 'email'} contact. An SMS inside
        the quiet hours waits for their end.
      </Note>
      {write.problem && <Note tone="negative">{write.problem}</Note>}
    </Dialog>
  );
}
