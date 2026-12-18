import { businessDate } from '../format/dates';
import { toCents } from '../format/money';
import type { Account } from './accounts';
import {
  getAll,
  getJson,
  getPage,
  AMOUNT,
  amountSlot,
  jsonWithAmount,
  jsonWithAmounts,
  patchJson,
  postJson,
  need,
} from './client';
import type { components as Internal } from './generated/internal';
import type { components as Documents } from './generated/tmf667';
import type { components as T678 } from './generated/tmf678';
import { PATHS } from './paths';

// Global bills, bill cycles and rates (docs/ui.md): TMF678 reads
// only. The bill list filters on the server by state and billingAccount.id; the billing date
// is applied client side to the loaded rows (the API has no billingDate filter on bills).

export const BASE = '/tmf-api/customerBillManagement/v5';
export const BILL_CYCLES = `${BASE}/billCycle`;
export const RATES = `${BASE}/appliedCustomerBillingRate`;

export const BILL_STATES = [
  'new',
  'onHold',
  'validated',
  'sent',
  'partiallyPaid',
  'settled',
] as const;
export type BillStateFilter = (typeof BILL_STATES)[number];

interface Money {
  value: number;
  unit: string;
}

export interface BillRow {
  id: string;
  billNo: string;
  billDate: string;
  state: string;
  runType?: string;
  category?: string;
  amountDue: Money;
  billingAccount: { id: string; name?: string };
  billCycle?: { id: string };
}

export interface CycleRow {
  id: string;
  name: string;
  billingDate: string;
  paymentDueDate?: string;
  description?: string;
}

export interface RateRow {
  id: string;
  name?: string;
  description?: string;
  date?: string;
  appliedBillingRateType?: string;
  taxExcludedAmount?: Money;
  taxIncludedAmount?: Money;
  appliedTax?: { taxCategory?: string; taxRate?: number; taxAmount?: Money }[];
  periodCoverage?: { startDateTime?: string; endDateTime?: string };
  product?: { id: string; name?: string };
  bill?: { id: string; name?: string };
}

export interface BillFilter {
  account: string | null;
  state: BillStateFilter | null;
}

export const BILL_PAGE = 50;

/** One page of bills, newest first on the server (#314); state and account filter there. */
export async function loadBillPage(
  filter: BillFilter,
  offset: number,
  signal?: AbortSignal,
): Promise<{ items: BillRow[]; more: boolean; offset: number }> {
  const query = new URLSearchParams();
  if (filter.account !== null) query.set('billingAccount.id', filter.account);
  if (filter.state !== null) query.set('state', filter.state);
  query.set('offset', String(offset));
  query.set('limit', String(BILL_PAGE));
  return { ...(await getPage<BillRow>(`${BILLS}?${query}`, signal)), offset };
}

export function loadBillCycles(signal?: AbortSignal) {
  return getAll<CycleRow>(BILL_CYCLES, signal);
}

export function loadBillCycle(id: string, signal?: AbortSignal) {
  return getJson<Record<string, unknown>>(`${BILL_CYCLES}/${id}`, signal);
}

export function loadRates(billId: string, signal?: AbortSignal) {
  return getAll<RateRow>(`${RATES}?bill.id=${encodeURIComponent(billId)}`, signal);
}

/** One product's applied rates (#458), newest first: a product's own rows, read whole and
 * paged on its page (the list is oldest first on the server). */
export async function loadProductRates(productId: string, signal?: AbortSignal) {
  const rows = await getAll<RateRow>(
    `${RATES}?product.id=${encodeURIComponent(productId)}`,
    signal,
  );
  return rows.reverse();
}

export function loadRate(id: string, signal?: AbortSignal) {
  return getJson<Record<string, unknown>>(`${RATES}/${id}`, signal);
}

export async function loadBillPdf(href: string, signal: AbortSignal): Promise<string> {
  // parity: GET /tmf-api/document/v5/document/{document_id}
  const document = await getJson<Documents['schemas']['Document_RES']>(href, signal);
  for (const attachment of document.attachment ?? []) {
    if ('mimeType' in attachment && attachment.mimeType === 'application/pdf' && attachment.url) {
      return attachment.url;
    }
  }
  throw new Error('The bill document has no PDF download URL.');
}

// --- bills and payments (bill lifecycle, docs/archive/bill-lifecycle-design.md section 6) ---

export const BILLS = '/tmf-api/customerBillManagement/v5/customerBill';
export const PAYMENTS = '/tmf-api/payment/v4/payment';

export type BillState = T678['schemas']['CustomerBillStateType'];
export type AccountSettlement = Internal['schemas']['AccountSettlement'];
export type BillDetail = Internal['schemas']['BillDetail'];

export interface Bill {
  id: string;
  billNo: string;
  billDate: string; // business date
  periodEnd: string; // business date, exclusive
  dueDate: string; // business date
  amountDueCents: number;
  remainingCents: number;
  state: BillState;
  creditNote: boolean;
  cycleId?: string | undefined; // the bill cycle (daily run) that issued it
}

export function toBill(body: T678['schemas']['CustomerBill'], timeZone: string): Bill {
  return {
    id: need(body.id, 'id'),
    billNo: need(body.billNo, 'billNo'),
    billDate: businessDate(need(body.billDate, 'billDate'), timeZone),
    periodEnd: businessDate(need(body.billingPeriod?.endDateTime, 'billingPeriod'), timeZone),
    dueDate: businessDate(need(body.paymentDueDate, 'paymentDueDate'), timeZone),
    amountDueCents: toCents(need(body.amountDue?.value, 'amountDue')),
    remainingCents: toCents(need(body.remainingAmount?.value, 'remainingAmount')),
    state: need(body.state, 'state'),
    creditNote: body.category === 'creditNote',
    cycleId: body.billCycle?.id,
  };
}

/** The account's bills, newest first. */
export async function loadBills(
  accountId: string,
  timeZone: string,
  signal: AbortSignal,
): Promise<Bill[]> {
  const bodies = await getAll<T678['schemas']['CustomerBill']>(
    `${BILLS}?billingAccount.id=${accountId}`,
    signal,
  );
  return bodies
    .map((b) => toBill(b, timeZone))
    .sort((a, b) => b.billDate.localeCompare(a.billDate));
}

export function loadSettlement(accountId: string, signal: AbortSignal): Promise<AccountSettlement> {
  return getJson<AccountSettlement>(`${PATHS.internal}/${accountId}/settlement`, signal);
}

export function loadBillDetail(billId: string, signal: AbortSignal): Promise<BillDetail> {
  return getJson<BillDetail>(`/internal/v1/customerBill/${billId}`, signal);
}

/** Hold or release a bill: TMF678 PATCH of its state only. The backend decides whether
 * the change is allowed (the dialog offers only BillDetail.allowedStates). */
export async function setBillState(billId: string, state: BillState): Promise<void> {
  await patchJson(`${BILLS}/${billId}`, { state });
}

export interface PaymentForm {
  amount: string; // canonical decimal string
  currency: string;
  method: string; // stored as the payment method's name
  items: { billId: string; amount: string }[]; // explicit lettering; empty = oldest first
  correlatorId?: string;
  description?: string;
}

/** TMF676 POST /payment with exact amount tokens. Returns how many bills it paid now. */
export async function recordPayment(accountId: string, form: PaymentForm): Promise<number> {
  const body = {
    '@type': 'Payment',
    account: { id: accountId, '@referredType': 'BillingAccount' },
    totalAmount: { unit: form.currency, value: amountSlot(0) },
    paymentMethod: { name: form.method },
    ...(form.correlatorId?.trim() ? { correlatorId: form.correlatorId.trim() } : {}),
    ...(form.description?.trim() ? { description: form.description.trim() } : {}),
    ...(form.items.length === 0
      ? {}
      : {
          paymentItem: form.items.map((item, i) => ({
            '@type': 'PaymentItem',
            item: { id: item.billId, '@referredType': 'CustomerBill' },
            amount: { unit: form.currency, value: amountSlot(i + 1) },
          })),
        }),
  };
  const created = await postJson<{ paymentItem?: unknown[] }>(
    PAYMENTS,
    jsonWithAmounts(body, [form.amount, ...form.items.map((i) => i.amount)]),
  );
  return created.paymentItem?.length ?? 0;
}

// --- recorded payouts and asynchronous on-demand bills ---

export const REFUNDS = '/tmf-api/payment/v4/refund';
export const BILL_DEMANDS = '/tmf-api/customerBillManagement/v5/customerBillOnDemand';

export interface RecordedRefund {
  id: string;
  refundDate: string;
  totalAmount: { value: number; unit: string };
  paymentMethod: { name: string };
  description?: string;
}

export type BillDemand = T678['schemas']['CustomerBillOnDemand'];

export function loadRefunds(accountId: string, signal?: AbortSignal) {
  return getAll<RecordedRefund>(`${REFUNDS}?account.id=${encodeURIComponent(accountId)}`, signal);
}

export function loadBillDemands(accountId: string, signal?: AbortSignal) {
  return getAll<BillDemand>(
    `${BILL_DEMANDS}?billingAccount.id=${encodeURIComponent(accountId)}`,
    signal,
  );
}

export function recordRefund(
  account: Account,
  amount: string,
  method: string,
  description: string,
) {
  return postJson<RecordedRefund>(
    REFUNDS,
    jsonWithAmount(
      {
        '@type': 'Refund',
        account: { id: account.id, '@referredType': 'BillingAccount' },
        totalAmount: { unit: account.currency, value: AMOUNT },
        paymentMethod: { name: method },
        ...(description.trim() ? { description: description.trim() } : {}),
      },
      amount,
    ),
  );
}

export function requestBill(accountId: string) {
  return postJson<BillDemand>(BILL_DEMANDS, {
    '@type': 'CustomerBillOnDemand',
    billingAccount: { id: accountId, '@referredType': 'BillingAccount' },
  });
}
