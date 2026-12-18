import { zonedDateTime } from '../format/dates';
import { getAll, getPage, getJson, patchJson, postJson, request, need } from './client';
import type { PrepaidCommand } from './commands';
import { deviceWarning, imeiCharacteristic } from './devices';
import type { components as T622 } from './generated/tmf622';
import type { components as T637 } from './generated/tmf637';
import type { components as T679 } from './generated/tmf679';
import { numberProduct } from './numbers';
import { orderRefusal, type OrderError } from './orderErrors';
import { PATHS } from './paths';
import type { SimType } from './sims';

// The global Orders screen (docs/decisions/frontend.md, docs/ui.md):
// TMF622 reads only. The server serves orders newest first; there is no sort parameter.

export type Order = T622['schemas']['ProductOrder'];
export type OrderItem = T622['schemas']['ProductOrderItem'];
export type OrderState = NonNullable<Order['state']>;
export type Cancellation = T622['schemas']['CancelProductOrder'];

/** The states this service reaches (app/ordering/states.py); the filter offers these. */
export const ORDER_STATES: OrderState[] = [
  'draft',
  'acknowledged',
  'inProgress',
  'completed',
  'rejected',
  'cancelled',
  'failed',
];
/** The Orders screen's default (#455): orders someone may still have to act on. `failed`
 * counts: it needs a person. The API takes them as one comma-separated `state` (OR). */
export const UNFINISHED_STATES: readonly OrderState[] = [
  'draft',
  'acknowledged',
  'inProgress',
  'failed',
];
export const ORDER_PAGE = 50;

type StateQuery = OrderState | readonly OrderState[] | null;

/** One page of orders, newest first; `more` says whether older ones follow. */
export function loadOrderPage(
  filter: { state: StateQuery; account: string | null },
  offset: number,
  signal: AbortSignal,
) {
  const query = [
    ...(filter.account !== null ? [`billingAccount.id=${filter.account}`] : []),
    ...(filter.state !== null
      ? [`state=${typeof filter.state === 'string' ? filter.state : filter.state.join(',')}`]
      : []),
    `offset=${offset}`,
    `limit=${ORDER_PAGE}`,
  ];
  return getPage<Order>(`${PATHS.orders}?${query.join('&')}`, signal);
}

/** The API serves orders newest first (#312), so the newest page is the first page. */
export function loadNewestOrderPage(
  filter: { state: StateQuery; account: string | null },
  offset: number,
  signal: AbortSignal,
) {
  return loadOrderPage(filter, offset, signal);
}

export function loadOrder(id: string) {
  return getJson<Order>(`${PATHS.orders}/${id}`);
}

/** The order's cancellations (TMF622 cancelProductOrder), for its dialog. */
export function loadCancellations(orderId: string, signal: AbortSignal) {
  return getAll<Cancellation>(`${PATHS.cancellations}?productOrder.id=${orderId}`, signal);
}

/** The prepaid command of an in-progress order, if the account has one: the journal is
 * asked by account and matched on the command's order link. */
export async function findOrderCommand(
  orderId: string,
  accountId: string,
  signal: AbortSignal,
): Promise<PrepaidCommand | null> {
  const commands = await getAll<PrepaidCommand>(
    `/internal/v1/prepaid/command?billingAccount.id=${accountId}`,
    signal,
  );
  return commands.find((c) => c.productOrder?.id === orderId) ?? null;
}

// --- orders (TMF622): the only way to add or end a product ---

type OrderBody = T622['schemas']['ProductOrder'];

export interface OrderOutcome {
  id: string;
  state: string; // completed | inProgress (prepaid: the worker finishes it) | rejected
  errors: OrderError[];
  refusal: ReturnType<typeof orderRefusal>;
  /** The network could not confirm the ordered device works (accepted with a warning). */
  deviceWarning: string | null;
}

function outcome(order: OrderBody): OrderOutcome {
  return {
    id: order.id ?? '', // always sent; only an inProgress order is followed by it
    state: need(order.state, 'order state'),
    errors: order.productOrderErrorMessage ?? [],
    refusal: orderRefusal(order.productOrderErrorMessage ?? [], order.state),
    deviceWarning: deviceWarning(order.productOrderItem),
  };
}

/** The requested date as noon of that day in BILLING_TZ, with BILLING_TZ's offset on that
 * date: the backend takes the calendar date in BILLING_TZ. Never the browser's zone. */
export function requestedDate(day: string, timeZone: string): string {
  return zonedDateTime(day, '12:00', timeZone);
}

/** What an add item may carry besides its resources: the SIM kind (instead of an IMSI, the
 * server picks a SIM of that type from stock), the device IMEI and the line's E911 address
 * (`product.place`, built by api/e911.ts placeOf; issue 384). */
export interface AddCharacteristics {
  simType?: SimType;
  imei?: string;
  place?: unknown[];
  /** the commitment term's name (itemTerm), for an offering with several (issue 430) */
  term?: string;
  /** a bundle's members: how many of each member offering (nested add items, issue 531) */
  members?: { offeringId: string; count: number }[];
}

/** The product part of an add item: the chosen resources, the `simType` and `imei`
 * characteristics and the E911 `place`. */
function addProduct(numberId: string | string[] | undefined, chosen: AddCharacteristics) {
  const characteristics = [
    ...(chosen.simType
      ? [
          {
            '@type': 'StringCharacteristic',
            name: 'simType',
            valueType: 'string',
            value: chosen.simType,
          },
        ]
      : []),
    ...(chosen.imei ? [imeiCharacteristic(chosen.imei)] : []),
  ];
  if (!numberId && characteristics.length === 0 && !chosen.place) return {};
  return {
    product: {
      ...(numberId ? numberProduct(numberId) : { '@type': 'ProductRefOrValue' }),
      ...(characteristics.length ? { productCharacteristic: characteristics } : {}),
      ...(chosen.place ? { place: chosen.place } : {}),
    },
  };
}

function addItem(
  offeringId: string,
  numberId: string | string[] | undefined,
  id = '1',
  chosen: AddCharacteristics = {},
) {
  return {
    '@type': 'ProductOrderItem',
    id,
    action: 'add',
    productOffering: { id: offeringId, '@type': 'ProductOfferingRef' },
    ...addProduct(numberId, chosen),
    ...(chosen.term !== undefined
      ? { itemTerm: [{ '@type': 'OrderTerm', name: chosen.term }] }
      : {}),
    ...(chosen.members !== undefined ? { productOrderItem: memberItems(id, chosen.members) } : {}),
  };
}

/** A bundle's members as add items nested under its item `parent` (ids parent.1, ...). */
function memberItems(parent: string, members: { offeringId: string; count: number }[]) {
  return members
    .flatMap((member) => Array.from({ length: member.count }, () => member.offeringId))
    .map((offeringId, index) => ({
      '@type': 'ProductOrderItem',
      id: `${parent}.${index + 1}`,
      action: 'add',
      productOffering: { id: offeringId, '@type': 'ProductOfferingRef' },
    }));
}

/** Place an add order. With `draftKey` it is saved as a draft instead (TMF622
 * requestedInitialState "draft", under that Idempotency-Key): nothing is processed. */
export async function orderAdd(
  accountId: string,
  offeringId: string,
  startDate: string,
  timeZone: string,
  numberId?: string | string[],
  draftKey?: string,
  chosen: AddCharacteristics = {},
): Promise<OrderOutcome> {
  const order = await postJson<OrderBody>(
    PATHS.orders,
    {
      '@type': 'ProductOrder',
      billingAccount: { id: accountId, '@type': 'BillingAccountRef' },
      requestedStartDate: requestedDate(startDate, timeZone),
      ...(draftKey !== undefined ? { requestedInitialState: 'draft' } : {}),
      productOrderItem: [addItem(offeringId, numberId, '1', chosen)],
    },
    draftKey !== undefined ? { 'Idempotency-Key': draftKey } : {},
  );
  return outcome(order);
}

export const QUALIFICATION_CHECK =
  '/tmf-api/productOfferingQualification/v5/checkProductOfferingQualification';

type Qualification = T679['schemas']['CheckProductOfferingQualification'];
export type QualificationItem = T679['schemas']['CheckProductOfferingQualificationItem'];

/** The TMF679 check uses the same product data and start date as the add order. */
export function addQualificationBody(
  accountId: string,
  offeringId: string,
  startDate: string,
  timeZone: string,
  resources: string[] | undefined,
  chosen: AddCharacteristics,
): string {
  const { id, action, productOffering, product } = addItem(offeringId, resources, '1', chosen);
  return JSON.stringify({
    '@type': 'CheckProductOfferingQualification',
    provideResultReason: true,
    checkProductOfferingQualificationItem: [
      {
        '@type': 'CheckProductOfferingQualificationItem',
        id,
        action,
        productOffering,
        expectedActivationDate: requestedDate(startDate, timeZone),
        product: {
          ...product,
          '@type': 'Product',
          billingAccount: { id: accountId, '@type': 'BillingAccountRef' },
        },
      },
    ],
  });
}

export async function checkAddQualification(
  body: string,
  signal: AbortSignal,
): Promise<QualificationItem[]> {
  const response = await request('POST', QUALIFICATION_CHECK, {
    body,
    headers: { 'Content-Type': 'application/json' },
    signal,
  });
  const answer = (await response.json()) as Qualification;
  const items = answer.checkProductOfferingQualificationItem;
  if (!items?.length || items.some((item) => !item.qualificationItemResult)) {
    throw new Error('The API sent no qualification result');
  }
  return items;
}

/** Buy an add-on for a plan product (TMF622 add item with a `productRelationship` of type
 * addOn). Add-ons start today; the server decides every rule and answers with its codes. */
export async function orderAddOn(
  accountId: string,
  offeringId: string,
  planProductId: string,
  day: string,
  timeZone: string,
): Promise<OrderOutcome> {
  const order = await postJson<OrderBody>(PATHS.orders, {
    '@type': 'ProductOrder',
    billingAccount: { id: accountId, '@type': 'BillingAccountRef' },
    requestedStartDate: requestedDate(day, timeZone),
    productOrderItem: [
      {
        '@type': 'ProductOrderItem',
        id: '1',
        action: 'add',
        productOffering: { id: offeringId, '@type': 'ProductOfferingRef' },
        product: {
          '@type': 'ProductRefOrValue',
          productRelationship: [
            { '@type': 'ProductRelationship', relationshipType: 'addOn', id: planProductId },
          ],
        },
      },
    ],
  });
  return outcome(order);
}

/** Replace a draft's item and start date (TMF622 PATCH, each replaced whole). */
export async function replaceDraft(
  orderId: string,
  offeringId: string,
  startDate: string,
  timeZone: string,
  numberId: string | string[] | undefined,
  itemId: string,
  chosen: AddCharacteristics = {},
): Promise<OrderOutcome> {
  const order = await patchJson<OrderBody>(`${PATHS.orders}/${orderId}`, {
    productOrderItem: [addItem(offeringId, numberId, itemId, chosen)],
    requestedStartDate: requestedDate(startDate, timeZone),
  });
  return outcome(order);
}

/** Submit a draft: it is processed as an order placed now (completed, inProgress or rejected). */
export async function submitDraft(orderId: string): Promise<OrderOutcome> {
  return outcome(
    await patchJson<OrderBody>(`${PATHS.orders}/${orderId}`, { state: 'acknowledged' }),
  );
}

/** Delete a draft or rejected order (nothing refers to it). */
export async function removeOrder(orderId: string): Promise<void> {
  await request('DELETE', `${PATHS.orders}/${orderId}`);
}

/** Only the changed descriptive attributes; null removes one (JSON Merge Patch). */
export interface OrderDetails {
  description?: string | null;
  priority?: string | null;
  category?: string | null;
}

export async function patchOrderDetails(orderId: string, changes: OrderDetails): Promise<void> {
  await patchJson(`${PATHS.orders}/${orderId}`, changes);
}

/** Cancel an order (TMF622 cancelProductOrder), with an optional reason. The server decides
 * whether it can be cancelled (409 with its reasons). */
export async function cancelOrder(orderId: string, reason?: string): Promise<void> {
  await postJson(PATHS.cancellations, {
    '@type': 'CancelProductOrder',
    productOrder: { id: orderId, '@type': 'ProductOrderRef' },
    ...(reason ? { cancellationReason: reason } : {}),
  });
}

/** Deactivate = a delete item, effective today (no requestedStartDate). A started
 * product ends today (not billed from today); one not started yet is cancelled. */
export async function orderDelete(accountId: string, productId: string): Promise<OrderOutcome> {
  const order = await postJson<OrderBody>(PATHS.orders, {
    '@type': 'ProductOrder',
    billingAccount: { id: accountId, '@type': 'BillingAccountRef' },
    productOrderItem: [
      {
        '@type': 'ProductOrderItem',
        id: '1',
        action: 'delete',
        product: { id: productId, '@type': 'ProductRef' },
      },
    ],
  });
  return outcome(order);
}

export type ProductChange = 'suspend' | 'resume' | 'end';

/** Suspend, resume or end a product on `day` (a business date): one TMF622 item,
 * `requestedStartDate` as noon of that day in BILLING_TZ, like the add order. A status
 * change is a modify item with product.status; ending is a delete item. */
export async function orderProductChange(
  accountId: string,
  productId: string,
  change: ProductChange,
  day: string,
  timeZone: string,
): Promise<OrderOutcome> {
  const ref = { id: productId, '@type': 'ProductRef' };
  const order = await postJson<OrderBody>(PATHS.orders, {
    '@type': 'ProductOrder',
    billingAccount: { id: accountId, '@type': 'BillingAccountRef' },
    requestedStartDate: requestedDate(day, timeZone),
    productOrderItem: [
      change === 'end'
        ? { '@type': 'ProductOrderItem', id: '1', action: 'delete', product: ref }
        : {
            '@type': 'ProductOrderItem',
            id: '1',
            action: 'modify',
            product: { ...ref, status: change === 'suspend' ? 'suspended' : 'active' },
          },
    ],
  });
  return outcome(order);
}

/** Change a product's offering on `day`: one modify item with the new offering and no status
 * (a status in the same item is a 422 by rule). The offering ref carries its catalog href. */
export async function orderOfferingChange(
  accountId: string,
  productId: string,
  offeringId: string,
  day: string,
  timeZone: string,
): Promise<OrderOutcome> {
  const order = await postJson<OrderBody>(PATHS.orders, {
    '@type': 'ProductOrder',
    billingAccount: { id: accountId, '@type': 'BillingAccountRef' },
    requestedStartDate: requestedDate(day, timeZone),
    productOrderItem: [
      {
        '@type': 'ProductOrderItem',
        id: '1',
        action: 'modify',
        product: { id: productId, '@type': 'ProductRef' },
        productOffering: {
          id: offeringId,
          href: `${PATHS.offerings}/${offeringId}`,
          '@type': 'ProductOfferingRef',
        },
      },
    ],
  });
  return outcome(order);
}

/** Undo a pending change: cancel (TMF622 cancelProductOrder) the order that holds it. */
export async function undoPendingChange(orderId: string): Promise<void> {
  await postJson(PATHS.cancellations, {
    '@type': 'CancelProductOrder',
    productOrder: { id: orderId, '@type': 'ProductOrderRef' },
  });
}

type ProductBody = T637['schemas']['Product'];

/** Undo a pending deactivation: cancel (TMF622 cancelProductOrder) the order whose delete
 * item will end the product. The backend refuses (409) once the termination happened or
 * billing charged its period; the product is open-ended again otherwise. */
export async function undoDeactivation(productId: string): Promise<void> {
  const product = await getJson<ProductBody>(`${PATHS.products}/${productId}`);
  const ending = (product.productOrderItem ?? []).find((item) => item.role === 'termination');
  await postJson(PATHS.cancellations, {
    '@type': 'CancelProductOrder',
    productOrder: {
      id: need(ending?.orderId, 'terminating order'),
      '@type': 'ProductOrderRef',
    },
  });
}
