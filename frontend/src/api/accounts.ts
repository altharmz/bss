import { toCents } from '../format/money';
import { accountPinHeader, getAll, getJson, patchJson, need } from './client';
import type { components as Internal } from './generated/internal';
import type { components as T666 } from './generated/tmf666';
import { PATHS } from './paths';
import { serviceAddressOf, type ServiceAddress } from './serviceAddress';

// Billing, financial, party and settlement accounts (TMF666) and the subscriber card's
// internal views of one account (docs/decisions/accounts.md).

export type AccountProduct = Internal['schemas']['AccountProduct'];
export type PendingChange = AccountProduct['pendingChanges'][number];
export type Charge = Internal['schemas']['Charge'];
export type Transaction = Internal['schemas']['Transaction'];
export type FirstCharge = Internal['schemas']['FirstCharge'];
// --- billing accounts (a subscriber row is a billing account, D1) ---

/** TMF666 BillingAccount plus the BssBillingAccount extension this service sends. */
type BillingAccountBody = T666['schemas']['BillingAccount'] & {
  billCycleDay?: number;
  currency?: string;
  ratingType?: string;
};

/** Save the account's whole `contact` array (the service address replaced or removed,
 * #207); the account PIN goes in X-Account-Pin when typed. */
export async function saveAccountContacts(
  accountId: string,
  contacts: unknown[],
  accountPin: string,
): Promise<void> {
  await patchJson(
    `${PATHS.accounts}/${accountId}`,
    { contact: contacts },
    accountPinHeader(accountPin),
  );
}

/** The account's rating mode (docs/decisions/prepaid.md); chosen at creation. */
export type RatingMode = 'postpaid' | 'prepaid';

export type AccountState = 'Active' | 'Suspended' | 'Closed';

export interface Account {
  id: string;
  name: string;
  state: AccountState;
  ratingType: RatingMode;
  customerId: string;
  customerName: string;
  cycleDay: number;
  currency: string;
  balanceCents: number; // positive = in credit
  creditLimitCents: number | null;
  financialAccount: { id: string; name: string } | null;
  /** the bill structure the account prefers (slice 18); absent = the defaults */
  billing?: BillingPrefs | undefined;
  /** the TMF666 `contact` array as loaded (sent back whole when the service address
   * changes, #207); absent on a Subscribers row */
  contact?: unknown[] | undefined;
  /** the contact of type serviceAddress; absent on a Subscribers row */
  serviceAddress?: ServiceAddress | null | undefined;
}

/** The ids of the cycle specification (null = the built-in monthly), bill format and
 * presentation media a billing account names. */
export interface BillingPrefs {
  cycleId: string | null;
  formatId: string | null;
  mediaIds: string[];
}

export const BUILT_IN_CYCLE = 'monthly';

function toBilling(structure: T666['schemas']['BillingAccount']['billStructure']): BillingPrefs {
  const cycle = structure?.cycleSpecification?.id;
  return {
    cycleId: cycle === undefined || cycle === BUILT_IN_CYCLE ? null : cycle,
    formatId: structure?.format?.id ?? null,
    mediaIds: (structure?.presentationMedia ?? []).flatMap((m) => (m.id ? [m.id] : [])),
  };
}

const BILLING_REF = {
  cycle: { '@type': 'BillingCycleSpecificationRef', '@referredType': 'BillingCycleSpecification' },
  format: { '@type': 'BillFormatRef', '@referredType': 'BillFormat' },
  media: { '@type': 'BillPresentationMediaRef', '@referredType': 'BillPresentationMedia' },
} as const;

/** The billStructure of the billing account merge patch: only the parts that changed. The
 * media list is replaced as a whole (as the API defines it); the built-in cycle is sent as
 * the id `monthly`. null = nothing changed. */
export function billStructurePatch(
  before: BillingPrefs,
  after: BillingPrefs,
): Record<string, unknown> | null {
  const body: Record<string, unknown> = {};
  if (after.cycleId !== before.cycleId) {
    body.cycleSpecification = { id: after.cycleId ?? BUILT_IN_CYCLE, ...BILLING_REF.cycle };
  }
  if (after.formatId !== before.formatId) {
    body.format = after.formatId === null ? null : { id: after.formatId, ...BILLING_REF.format };
  }
  if (JSON.stringify(after.mediaIds) !== JSON.stringify(before.mediaIds)) {
    body.presentationMedia = after.mediaIds.map((id) => ({ id, ...BILLING_REF.media }));
  }
  return Object.keys(body).length === 0 ? null : body;
}

/** Cents as a canonical decimal string ("12.50"); null stays null. */
export function canonical(cents: number | null): string | null {
  if (cents === null) return null;
  return `${Math.floor(cents / 100)}.${String(cents % 100).padStart(2, '0')}`;
}

export function toAccount(body: BillingAccountBody): Account {
  // relatedParty may hold other roles too (bill receiver, contact): find the customer
  const customer = need(
    body.relatedParty?.find((party) => party.role === 'customer')?.partyOrPartyRole,
    'relatedParty customer',
  );
  const balance = need(body.accountBalance?.[0]?.amount?.value, 'accountBalance');
  const limit = body.creditLimit?.value;
  const financial = body.financialAccount;
  const contact: unknown[] = body.contact ?? [];
  return {
    contact,
    serviceAddress: serviceAddressOf(contact),
    financialAccount: financial
      ? { id: need(financial.id, 'financialAccount id'), name: financial.name ?? '' }
      : null,
    billing: toBilling(body.billStructure),
    id: need(body.id, 'id'),
    name: need(body.name, 'name'),
    state: need(body.state, 'state') as AccountState,
    ratingType: need(body.ratingType, 'ratingType') as RatingMode,
    customerId: need(customer.id, 'customer id'),
    customerName: need(customer.name, 'customer name'),
    cycleDay: need(body.billCycleDay, 'billCycleDay'),
    currency: need(body.currency, 'currency'),
    balanceCents: toCents(balance),
    creditLimitCents: limit === undefined ? null : toCents(limit),
  };
}

export async function loadAccount(id: string, signal: AbortSignal): Promise<Account> {
  return toAccount(await getJson<BillingAccountBody>(`${PATHS.accounts}/${id}`, signal));
}

// --- financial accounts (TMF666): list, create, edit, delete, link (docs/decisions/accounts.md) ---

export type ContainedKind = 'BillingAccount' | 'PartyAccount' | 'SettlementAccount';

/** What the financial, party and settlement accounts share. */
export interface AccountRecord {
  id: string;
  name: string;
  state: AccountState;
  accountType: string | null;
  ownerName: string;
  ownerKind: string; // Individual | Organization
  description: string | null;
  /** the informational credit limit: canonical decimal string and currency */
  creditLimit: { value: string; unit: string } | null;
  ownerId: string;
  /** relatedParty entries in other roles, sent back unchanged when the owner changes */
  otherParties: unknown[];
}

export interface FinancialAccount extends AccountRecord {
  balances: { currency: string; cents: number }[]; // positive = in credit
  contains: { id: string; name: string; kind: ContainedKind }[];
}

type AccountBody = Pick<
  T666['schemas']['FinancialAccount'],
  'id' | 'name' | 'state' | 'accountType' | 'description' | 'creditLimit' | 'relatedParty'
>;

/** What the financial, party and settlement account bodies share (the owner is its role). */
function accountCore(body: AccountBody) {
  const owner = need(
    body.relatedParty?.find((party) => party.role === 'owner')?.partyOrPartyRole,
    'relatedParty owner',
  );
  return {
    id: need(body.id, 'id'),
    name: need(body.name, 'name'),
    state: need(body.state, 'state') as AccountState,
    accountType: body.accountType ?? null,
    ownerName: need(owner.name, 'owner name'),
    ownerKind: need(owner['@referredType'], 'owner @referredType'),
    ownerId: need(owner.id, 'owner id'),
    description: body.description ?? null,
    creditLimit:
      body.creditLimit?.value === undefined
        ? null
        : {
            value: canonical(toCents(body.creditLimit.value)) ?? '',
            unit: need(body.creditLimit.unit, 'creditLimit unit'),
          },
    otherParties: (body.relatedParty ?? []).filter((party) => party.role !== 'owner'),
  };
}

export function toFinancialAccount(body: T666['schemas']['FinancialAccount']): FinancialAccount {
  return {
    ...accountCore(body),
    balances: need(body.accountBalance, 'accountBalance').map((balance) => ({
      currency: need(balance.amount?.unit, 'balance unit'),
      cents: toCents(need(balance.amount?.value, 'balance value')),
    })),
    contains: need(body.accountRelationship, 'accountRelationship').map((relation) => {
      const account = need(relation.account, 'accountRelationship account');
      return {
        id: need(account.id, 'contained account id'),
        name: account.name ?? '',
        kind: need(account['@referredType'], 'contained @referredType') as ContainedKind,
      };
    }),
  };
}

/** A party or settlement account: the same record, no balance, one optional financial account. */
export type PartyAccountKind = 'PartyAccount' | 'SettlementAccount';

export interface PartyAccount extends AccountRecord {
  kind: PartyAccountKind;
  financial: { id: string; name: string } | null;
}

export function toPartyAccount(
  body: T666['schemas']['PartyAccount'],
  kind: PartyAccountKind,
): PartyAccount {
  return {
    ...accountCore(body),
    kind,
    financial: body.financialAccount
      ? {
          id: need(body.financialAccount.id, 'financialAccount id'),
          name: body.financialAccount.name ?? '',
        }
      : null,
  };
}

export async function loadPartyAccounts(
  kind: PartyAccountKind,
  signal: AbortSignal,
): Promise<PartyAccount[]> {
  const path = kind === 'PartyAccount' ? PATHS.partyAccounts : PATHS.settlementAccounts;
  return (await getAll<T666['schemas']['PartyAccount']>(path, signal)).map((body) =>
    toPartyAccount(body, kind),
  );
}

export async function loadFinancialAccounts(signal: AbortSignal): Promise<FinancialAccount[]> {
  type Body = T666['schemas']['FinancialAccount'];
  return (await getAll<Body>(PATHS.financialAccounts, signal)).map(toFinancialAccount);
}

// --- the card's internal views ---

export function loadProducts(accountId: string, signal: AbortSignal): Promise<AccountProduct[]> {
  return getJson<AccountProduct[]>(`${PATHS.internal}/${accountId}/products`, signal);
}

export function loadCharges(accountId: string, signal: AbortSignal): Promise<Charge[]> {
  return getJson<Charge[]>(`${PATHS.internal}/${accountId}/charges?limit=20`, signal);
}

export function loadTransactions(accountId: string, signal: AbortSignal): Promise<Transaction[]> {
  return getJson<Transaction[]>(`${PATHS.internal}/${accountId}/transactions?limit=20`, signal);
}

export function loadFirstCharge(
  accountId: string,
  offeringId: string,
  startDate: string,
  signal: AbortSignal,
  productId?: string,
  /** an add-on's plan product: the quote then gives the add-on's pass length and end */
  parentProductId?: string,
): Promise<FirstCharge> {
  const query =
    `productOffering.id=${encodeURIComponent(offeringId)}&startDate=${startDate}` +
    (productId === undefined ? '' : `&product.id=${encodeURIComponent(productId)}`) +
    (parentProductId === undefined
      ? ''
      : `&parentProduct.id=${encodeURIComponent(parentProductId)}`);
  return getJson<FirstCharge>(`${PATHS.internal}/${accountId}/firstCharge?${query}`, signal);
}
