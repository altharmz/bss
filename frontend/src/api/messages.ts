import { getJson, getPage, patchJson, postJson } from './client';

// The Messages tab reads the TMF681 message log and TMF644 marketing consent agreements.

export const MESSAGE_PAGE = 25;
export const MESSAGES = '/tmf-api/communicationManagement/v4/communicationMessage';
const AGREEMENTS = '/tmf-api/privacyManagement/v5/partyPrivacyAgreement';
const RESEND = '/internal/v1/notification/message';

export type Channel = 'sms' | 'email';
export type Category = 'transactional' | 'marketing';

export interface ConsentEntry {
  id: string;
  channel: Channel;
  optedIn: boolean;
  source: string;
  recordedBy: string;
  recordedAt: string;
}

interface ConsentAgreement {
  id: string;
  agreementPeriod: { startDateTime: string };
  characteristic: Characteristic[];
  partyPrivacyProfileCharacteristic: {
    privacyUsagePurpose: string;
    characterisitc: Characteristic;
  }[];
}

const PURPOSE = { sms: 'marketingSms', email: 'marketingEmail' } as const;
const CONSENT_HISTORY_LIMIT = 100;

/** The sender of a message an operator writes from the card (TMF681 requires one). */
export const OPERATOR_SENDER = { '@type': 'Sender', name: 'bss admin' } as const;

/** Unsent states: a message in them can be cancelled, not resent. */
export const OPEN_STATES = ['initial', 'inProgress'];

interface Characteristic {
  name?: string;
  value?: unknown;
}

interface Contact {
  name?: string;
  email?: string;
  phoneNumber?: string;
}

interface MessageBody {
  id?: string;
  state?: string;
  messageType?: string;
  subject?: string;
  content?: string;
  description?: string;
  priority?: string;
  scheduledSendTime?: string;
  sendTime?: string;
  sendTimeComplete?: string;
  tryTimes?: number;
  characteristic?: Characteristic[];
  receiver?: Contact[];
  sender?: Contact;
}

/** One message as the tab and its detail show it. */
export interface Message {
  id: string;
  state: string;
  channel: Channel;
  category: string;
  event: string;
  template: string;
  stateReason: string | null;
  lastError: string | null;
  resendOf: string | null;
  subject: string | null;
  content: string;
  receiver: { name: string | null; address: string | null };
  sender: string | null;
  scheduledSendTime: string | null;
  sendTime: string | null;
  sendTimeComplete: string | null;
  tryTimes: number;
}

function trait(body: MessageBody, name: string): string | null {
  const value = body.characteristic?.find((c) => c.name === name)?.value;
  return typeof value === 'string' ? value : null;
}

export function toMessage(body: MessageBody): Message {
  if (typeof body.id !== 'string' || typeof body.state !== 'string') {
    throw new Error('the API sent a message without an id or a state');
  }
  if (body.messageType !== 'SMS' && body.messageType !== 'Email') {
    throw new Error(`the API sent a message of an unknown type ${String(body.messageType)}`);
  }
  const channel: Channel = body.messageType === 'SMS' ? 'sms' : 'email';
  const receiver = body.receiver?.[0];
  const sender = body.sender;
  return {
    id: body.id,
    state: body.state,
    channel,
    category: trait(body, 'category') ?? 'transactional',
    event: trait(body, 'event') ?? '',
    template: trait(body, 'template') ?? '',
    stateReason: trait(body, 'stateReason'),
    lastError: trait(body, 'lastError'),
    resendOf: trait(body, 'resendOf'),
    subject: body.subject ?? null,
    content: body.content ?? '',
    receiver: {
      name: receiver?.name ?? null,
      address: (channel === 'sms' ? receiver?.phoneNumber : receiver?.email) ?? null,
    },
    sender: sender?.name ?? sender?.email ?? sender?.phoneNumber ?? null,
    scheduledSendTime: body.scheduledSendTime ?? null,
    sendTime: body.sendTime ?? null,
    sendTimeComplete: body.sendTimeComplete ?? null,
    tryTimes: body.tryTimes ?? 0,
  };
}

/** One page of a customer's messages, newest first (the server's order). */
export async function loadMessages(customerId: string, offset: number, signal: AbortSignal) {
  const page = await getPage<MessageBody>(
    `${MESSAGES}?receiver.party.id=${encodeURIComponent(customerId)}&offset=${offset}&limit=${MESSAGE_PAGE}`,
    signal,
  );
  return { items: page.items.map(toMessage), more: page.more };
}

/** The emails that carried a bill's PDF, newest first (#386: the bill dialog's delivery
 * line). The account narrows the server's scan; the PDF's attachment id names the bill. */
export async function loadBillDelivery(
  accountId: string,
  billId: string,
  signal: AbortSignal,
): Promise<Message[]> {
  const query = new URLSearchParams({
    'billingAccount.id': accountId,
    'attachment.id': `${billId}-pdf`,
    offset: '0',
    limit: '5',
  });
  const page = await getPage<MessageBody>(`${MESSAGES}?${query}`, signal);
  return page.items.map(toMessage);
}

export async function loadMessage(id: string, signal: AbortSignal): Promise<Message> {
  return toMessage(await getJson<MessageBody>(`${MESSAGES}/${encodeURIComponent(id)}`, signal));
}

export interface NewMessage {
  channel: Channel;
  category: Category;
  subject: string;
  content: string;
}

/** The TMF681 POST body of a message to the customer: the server completes the address from
 * the customer's contact media, and cancels a marketing message without an opt-in. */
export function newMessageBody(customerId: string, message: NewMessage) {
  return {
    '@type': 'CommunicationMessage',
    messageType: message.channel === 'sms' ? 'SMS' : 'Email',
    ...(message.channel === 'email' ? { subject: message.subject } : {}),
    content: message.content,
    characteristic: [
      { '@type': 'StringCharacteristic', name: 'category', value: message.category },
    ],
    receiver: [{ '@type': 'Receiver', party: { id: customerId, '@referredType': 'Customer' } }],
    sender: OPERATOR_SENDER,
  };
}

export async function sendMessage(customerId: string, message: NewMessage): Promise<Message> {
  return toMessage(await postJson<MessageBody>(MESSAGES, newMessageBody(customerId, message)));
}

/** Cancel a message that has not been sent (409 once it has). */
export async function cancelMessage(id: string): Promise<Message> {
  return toMessage(
    await patchJson<MessageBody>(`${MESSAGES}/${encodeURIComponent(id)}`, {
      '@type': 'CommunicationMessage',
      state: 'cancelled',
    }),
  );
}

/** Queue a copy of a sent, failed or cancelled message; the answer is the copy. */
export async function resendMessage(id: string): Promise<Message> {
  return toMessage(await postJson<MessageBody>(`${RESEND}/${encodeURIComponent(id)}/resend`, {}));
}

function toConsentEntry(agreement: ConsentAgreement): ConsentEntry {
  const choice = agreement.partyPrivacyProfileCharacteristic[0];
  if (
    (choice?.privacyUsagePurpose !== PURPOSE.sms &&
      choice?.privacyUsagePurpose !== PURPOSE.email) ||
    typeof choice.characterisitc.value !== 'boolean'
  ) {
    throw new Error('The API sent an invalid marketing consent decision.');
  }
  const channel = choice.privacyUsagePurpose === PURPOSE.sms ? 'sms' : 'email';
  return {
    id: agreement.id,
    channel,
    optedIn: choice.characterisitc.value,
    source: trait(agreement, 'source') ?? '',
    recordedBy: trait(agreement, 'recordedBy') ?? '',
    recordedAt: agreement.agreementPeriod.startDateTime,
  };
}

export async function loadConsent(customerId: string, signal: AbortSignal) {
  const customer = encodeURIComponent(customerId);
  const agreements = await getJson<ConsentAgreement[]>(
    `${AGREEMENTS}?engagedParty.id=${customer}&limit=${CONSENT_HISTORY_LIMIT}`,
    signal,
  );
  const history = agreements.map(toConsentEntry);
  async function current(channel: Channel) {
    const entry = history.find((entry) => entry.channel === channel);
    if (entry || history.length < CONSENT_HISTORY_LIMIT) return entry ?? null;
    const [older] = await getJson<ConsentAgreement[]>(
      `${AGREEMENTS}?engagedParty.id=${customer}&partyPrivacyProfileCharacteristic.privacyUsagePurpose=${PURPOSE[channel]}&limit=1`,
      signal,
    );
    return older ? toConsentEntry(older) : null;
  }
  const [sms, email] = await Promise.all([current('sms'), current('email')]);
  return { marketing: { sms, email }, history };
}

export function consentBody(
  customerId: string,
  channel: Channel,
  optedIn: boolean,
  source: string,
) {
  return {
    '@type': 'PartyPrivacyAgreement',
    name: 'Marketing consent',
    agreementType: 'marketingConsent',
    engagedParty: [{ '@type': 'PartyRoleRef', '@referredType': 'Customer', id: customerId }],
    partyPrivacyProfileCharacteristic: [
      {
        '@type': 'PartyPrivacyProfileCharacteristic',
        privacyUsagePurpose: PURPOSE[channel],
        characterisitc: { '@type': 'BooleanCharacteristic', name: 'optedIn', value: optedIn },
      },
    ],
    characteristic: [{ '@type': 'StringCharacteristic', name: 'source', value: source }],
  };
}

export function recordConsent(
  customerId: string,
  channel: Channel,
  optedIn: boolean,
  source: string,
) {
  return postJson<ConsentAgreement>(AGREEMENTS, consentBody(customerId, channel, optedIn, source));
}
