import { toCents } from '../format/money';
import {
  type Account,
  type AccountState,
  type BillingPrefs,
  type RatingMode,
  billStructurePatch,
  canonical,
} from './accounts';
import {
  AMOUNT,
  explain,
  getJson,
  getPage,
  jsonWithAmount,
  patchJson,
  postJson,
  request,
  need,
} from './client';
import type { components as Internal } from './generated/internal';
import type { components as T629 } from './generated/tmf629';
import { contactMedia, EMPTY_CONTACT } from './partyDocuments';
import { PATHS } from './paths';

// The Subscribers list and the subscriber create and edit (TMF632 party, TMF629
// customer, TMF666 account).

// --- the Subscribers list (#314): paged and searched on the server, no counts (#312) ---

type SubscriberBody = Internal['schemas']['SubscriberRow'];

/** A row of the Subscribers list: the account, its active products, how many accounts
 * its customer has and its live numbers (all computed by the server for the page). */
export interface SubscriberRow extends Account {
  activeProducts: number;
  customerAccounts: number;
  /** up to 3 numbers live today, oldest line first (#456) */
  msisdns: string[];
  /** how many live numbers the account has in all */
  msisdnCount: number;
}

export interface SubscriberFilter {
  q: string;
  state: AccountState | null;
  mode: RatingMode | null;
  /** only prepaid accounts with live lines and no service address (#207) */
  noServiceAddress?: boolean;
}

export const SUBSCRIBER_PAGE = 50;

function toSubscriber(body: SubscriberBody): SubscriberRow {
  return {
    id: body.id,
    name: body.name,
    state: body.state as AccountState,
    ratingType: body.ratingType as RatingMode,
    customerId: body.customer.id,
    customerName: body.customer.name,
    cycleDay: body.cycleDay,
    currency: body.currency,
    balanceCents: toCents(body.balance.value),
    creditLimitCents: body.creditLimit ? toCents(body.creditLimit.value) : null,
    financialAccount: body.financialAccount
      ? { id: body.financialAccount.id, name: body.financialAccount.name }
      : null,
    activeProducts: body.activeProducts,
    customerAccounts: body.customerAccounts,
    msisdns: body.msisdns,
    msisdnCount: body.msisdnCount,
  };
}

/** One page of subscribers: a prefix search over customer and account names, subscriber
 * numbers and short ids, oldest account first. */
export async function searchSubscribers(
  filter: SubscriberFilter,
  offset: number,
  signal: AbortSignal,
) {
  const query = new URLSearchParams();
  if (filter.q.trim()) query.set('q', filter.q.trim());
  if (filter.state) query.set('state', filter.state);
  if (filter.mode) query.set('ratingType', filter.mode);
  if (filter.noServiceAddress) query.set('serviceAddress', 'missing');
  query.set('offset', String(offset));
  query.set('limit', String(SUBSCRIBER_PAGE));
  const page = await getPage<SubscriberBody>(`${PATHS.subscribers}?${query}`, signal);
  return { items: page.items.map(toSubscriber), more: page.more, offset };
}

// --- subscribers: create and edit (TMF632 party, TMF629 customer, TMF666 account) ---
// A subscriber is three resources. An account with history is not deleted
// (it carries products, bills and payments); it can be Closed.

const PARTIES = '/tmf-api/partyManagement/v5';

export type PartyKind = 'Individual' | 'Organization';
export type CustomerStatus = 'Created' | 'Active' | 'Inactive';

export interface NewSubscriber {
  kind: PartyKind;
  givenName: string; // Individual
  familyName: string; // Individual
  organizationName: string; // Organization
  email: string;
  phone: string;
  accountName: string;
  cycleDay: number; // 1..28
  currency: string;
  creditLimit: string | null; // canonical decimal string, or none (always none when prepaid)
  ratingType: RatingMode;
}

export function partyName(form: {
  kind: PartyKind;
  givenName: string;
  familyName: string;
  organizationName: string;
}): string {
  return form.kind === 'Individual'
    ? `${form.givenName.trim()} ${form.familyName.trim()}`
    : form.organizationName.trim();
}

/** A record a failed create could not remove again, for the error to name. */
export interface Leftover {
  what: string;
  id: string;
}

/** Which create failed, and which records are left behind then (none after a clean rollback). */
export class SubscriberStepError extends Error {
  constructor(
    message: string,
    readonly leftovers: Leftover[] = [],
  ) {
    super(message);
  }
}

function partyBody(form: NewSubscriber | SubscriberProfile): Record<string, string> {
  return form.kind === 'Individual'
    ? { givenName: form.givenName.trim(), familyName: form.familyName.trim() }
    : { name: form.organizationName.trim() };
}

function partyPath(kind: PartyKind): string {
  return `${PARTIES}/${kind === 'Individual' ? 'individual' : 'organization'}`;
}

/** The account step of New subscriber, also used alone by Add billing account. */
export interface NewAccount {
  accountName: string;
  cycleDay: number; // 1..28
  currency: string;
  creditLimit: string | null; // canonical decimal string, or none (always none when prepaid)
  ratingType: RatingMode;
}

/** POST one billing account for a customer. Returns the account id. */
export async function createBillingAccount(
  customer: { id: string; name: string },
  form: NewAccount,
): Promise<string> {
  const body = {
    '@type': 'BssBillingAccount',
    name: form.accountName.trim(),
    billCycleDay: form.cycleDay,
    currency: form.currency,
    // sent only for prepaid: a postpaid body stays what it always was (the default)
    ...(form.ratingType === 'prepaid' ? { ratingType: 'prepaid' } : {}),
    relatedParty: [
      {
        '@type': 'RelatedPartyRefOrPartyRoleRef',
        role: 'customer',
        partyOrPartyRole: {
          id: customer.id,
          name: customer.name,
          '@type': 'PartyRoleRef',
          '@referredType': 'Customer',
        },
      },
    ],
    ...(form.creditLimit === null ? {} : { creditLimit: { unit: form.currency, value: AMOUNT } }),
  };
  const account = await postJson<{ id?: string }>(
    PATHS.accounts,
    form.creditLimit === null ? body : jsonWithAmount(body, form.creditLimit),
  );
  return need(account.id, 'account id');
}

/**
 * Three TMF calls, in the order the references require: the party, the customer engaging
 * it (Active: the operator registers a real customer), then its billing account. TMF
 * defines no composite operation, so a failure undoes what was created, newest first:
 * a failed account DELETEs the customer and then the party, a failed customer the party.
 * If an undo fails too, the error names what is left (with a link to Parties). Returns
 * the account id.
 */
export async function createSubscriber(form: NewSubscriber): Promise<string> {
  const name = partyName(form);
  const kind = form.kind.toLowerCase();
  // newest first: the order to undo in
  const created: (Leftover & { undo: () => Promise<unknown> })[] = [];
  async function step<T>(what: string, call: () => Promise<T>): Promise<T> {
    try {
      return await call();
    } catch (error) {
      const left: Leftover[] = [];
      for (const record of created) {
        if (left.length === 0) {
          try {
            await record.undo();
            continue;
          } catch {
            // falls through: this record and every older one stay
          }
        }
        left.push({ what: record.what, id: record.id });
      }
      const rest = left.length
        ? ` Could not remove: ${left.map((r) => `${r.what} ${r.id}`).join(', ')}.`
        : '';
      throw new SubscriberStepError(`Creating the ${what} failed: ${explain(error)}.${rest}`, left);
    }
  }
  const media = contactMedia({ ...EMPTY_CONTACT, email: form.email, phone: form.phone });
  const party = await step('party', () =>
    postJson<{ id?: string }>(partyPath(form.kind), {
      '@type': form.kind,
      ...partyBody(form),
      ...(media.length ? { contactMedium: media } : {}),
    }),
  );
  const partyId = need(party.id, 'party id');
  created.unshift({
    what: `${kind} ${name}`,
    id: partyId,
    undo: () => request('DELETE', `${partyPath(form.kind)}/${partyId}`),
  });
  const customer = await step('customer', () =>
    postJson<{ id?: string }>(PATHS.customers, {
      '@type': 'Customer',
      name,
      status: 'Active',
      engagedParty: { id: partyId, '@type': 'PartyRef', '@referredType': form.kind },
    }),
  );
  const customerId = need(customer.id, 'customer id');
  created.unshift({
    what: `customer ${name}`,
    id: customerId,
    undo: () => request('DELETE', `${PATHS.customers}/${customerId}`),
  });
  return step('billing account', () => createBillingAccount({ id: customerId, name }, form));
}

/** Everything the Edit dialog shows and may change. */
export interface SubscriberProfile {
  kind: PartyKind;
  partyId: string;
  givenName: string;
  familyName: string;
  organizationName: string;
  customerId: string;
  customerName: string;
  customerStatus: CustomerStatus;
  accountId: string;
  accountName: string;
  accountState: AccountState;
  creditLimit: string | null; // canonical decimal string, or none
  /** the financial account the billing account links to (slice 16), or none */
  financialAccountId: string | null;
  /** the bill structure the account prefers (slice 18) */
  billing: BillingPrefs;
}

export async function loadProfile(
  account: Account,
  signal: AbortSignal,
): Promise<SubscriberProfile> {
  const customer = await getJson<T629['schemas']['Customer']>(
    `${PATHS.customers}/${account.customerId}`,
    signal,
  );
  const engaged = need(customer.engagedParty, 'customer engagedParty');
  const kind = need(engaged['@referredType'], 'engagedParty @referredType') as PartyKind;
  const partyId = need(engaged.id, 'engagedParty id');
  const party = await getJson<{ givenName?: string; familyName?: string; name?: string }>(
    `${partyPath(kind)}/${partyId}`,
    signal,
  );
  return {
    kind,
    partyId,
    givenName: party.givenName ?? '',
    familyName: party.familyName ?? '',
    organizationName: kind === 'Organization' ? need(party.name, 'organization name') : '',
    customerId: account.customerId,
    customerName: need(customer.name, 'customer name'),
    customerStatus: need(customer.status, 'customer status') as CustomerStatus,
    accountId: account.id,
    accountName: account.name,
    accountState: account.state,
    creditLimit: canonical(account.creditLimitCents),
    financialAccountId: account.financialAccount?.id ?? null,
    billing: account.billing ?? { cycleId: null, formatId: null, mediaIds: [] },
  };
}

/**
 * Merge patches of only what changed, party then customer then account. Returns what was
 * changed ("party", "customer", "account"); a failure says what was already saved.
 */
export async function updateSubscriber(
  before: SubscriberProfile,
  after: SubscriberProfile,
  currency: string,
): Promise<string[]> {
  const saved: string[] = [];
  async function step(what: string, call: () => Promise<unknown>): Promise<void> {
    try {
      await call();
      saved.push(what);
    } catch (error) {
      const done = saved.length ? ` Already saved: ${saved.join(', ')}.` : '';
      throw new SubscriberStepError(`Saving the ${what} failed: ${explain(error)}.${done}`);
    }
  }
  const party = Object.fromEntries(
    Object.entries(partyBody(after)).filter(([k, v]) => partyBody(before)[k] !== v),
  );
  if (Object.keys(party).length) {
    await step('party', () => patchJson(`${partyPath(after.kind)}/${after.partyId}`, party));
  }
  const customer: Record<string, string> = {};
  if (after.customerName.trim() !== before.customerName) customer.name = after.customerName.trim();
  if (after.customerStatus !== before.customerStatus) customer.status = after.customerStatus;
  if (Object.keys(customer).length) {
    await step('customer', () => patchJson(`${PATHS.customers}/${after.customerId}`, customer));
  }
  const account: Record<string, unknown> = {};
  if (after.accountName.trim() !== before.accountName) account.name = after.accountName.trim();
  if (after.accountState !== before.accountState) account.state = after.accountState;
  if (after.financialAccountId !== before.financialAccountId) {
    account.financialAccount =
      after.financialAccountId === null
        ? null
        : {
            id: after.financialAccountId,
            '@type': 'FinancialAccountRef',
            '@referredType': 'FinancialAccount',
          };
  }
  const structure = billStructurePatch(before.billing, after.billing);
  if (structure !== null) account.billStructure = structure;
  const limitChanged = after.creditLimit !== before.creditLimit;
  if (limitChanged) {
    account.creditLimit = after.creditLimit === null ? null : { unit: currency, value: AMOUNT };
  }
  if (Object.keys(account).length) {
    await step('billing account', () =>
      patchJson(
        `${PATHS.accounts}/${after.accountId}`,
        limitChanged && after.creditLimit !== null
          ? jsonWithAmount(account, after.creditLimit)
          : account,
      ),
    );
  }
  return saved;
}

// --- customer (its status is shown on the card, D1) ---

export async function loadCustomerStatus(id: string, signal: AbortSignal): Promise<string> {
  const customer = await getJson<T629['schemas']['Customer']>(`${PATHS.customers}/${id}`, signal);
  return need(customer.status, 'customer status');
}
