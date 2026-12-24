import { useState } from 'react';
import { explain } from '../../api/client';
import type { Channel, Message } from '../../api/messages';
import { businessDate, clockTime } from '../../format/dates';
import { StatusPill } from '../../ui/kit';

// What the Messages tab's panels and dialogs share (MessagesTab.tsx).

export const CHANNEL: Record<Channel, string> = { sms: 'SMS', email: 'Email' };
export const REASON: Record<string, string> = {
  noConsent: 'no marketing consent',
  noRecipient: 'no address',
  operator: 'cancelled by an operator',
};

export function at(value: string, timeZone: string): string {
  return `${businessDate(value, timeZone)} ${clockTime(value, timeZone)}`;
}

/** The time a row shows: sent, last tried, or when it is due; a queued message has none. */
export function messageTime(message: Message, timeZone: string): string {
  if (message.sendTimeComplete) return `${at(message.sendTimeComplete, timeZone)}`;
  if (message.sendTime) return `tried ${at(message.sendTime, timeZone)}`;
  if (message.scheduledSendTime) return `due ${at(message.scheduledSendTime, timeZone)}`;
  return '—';
}

export function eventLabel(message: Message): string {
  return message.event === 'operator' ? 'Operator message' : message.event.replaceAll('_', ' ');
}

export function StateCell({ message }: { message: Message }) {
  return (
    <span>
      <StatusPill kind="message" status={message.state} />
      {message.stateReason && (
        <span className="bss-secondary"> {REASON[message.stateReason] ?? message.stateReason}</span>
      )}
    </span>
  );
}

/** A write's refusal (4xx) is shown as the server's reason; anything else may have happened,
 * so the dialog stops offering the write and asks the operator to check first. */
export function useWrite<T>(check: string) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const [uncertain, setUncertain] = useState(false);
  async function run(write: () => Promise<T>): Promise<T | null> {
    setBusy(true);
    setProblem('');
    try {
      return await write();
    } catch (error) {
      const status = (error as { status?: number }).status;
      const known = typeof status === 'number' && status >= 400 && status < 500;
      setProblem(known ? explain(error) : `${explain(error)}. ${check}`);
      setUncertain(!known);
      return null;
    } finally {
      setBusy(false);
    }
  }
  return { busy, problem, uncertain, run };
}
