import type { components as T634 } from './generated/tmf634';
import type { components as T639 } from './generated/tmf639';
import type { components as T637 } from './generated/tmf637';
import {
  accountPinHeader,
  ApiError,
  getAll,
  getJson,
  getPage,
  patchJson,
  postJson,
  request,
} from './client';
import { PATHS } from './paths';

export const NUMBERS = '/tmf-api/resourceInventory/v5/resource';
type NumberBody = T639['schemas']['LogicalResource'];
export type InventoryNumber = NumberBody & { id: string };
export type SubscriberNumber = InventoryNumber & { value: string };

function toInventoryNumber(body: NumberBody): InventoryNumber {
  if (!body.id) throw new Error('The API sent a number without an id');
  return { ...body, id: body.id };
}

function toNumber(body: NumberBody): SubscriberNumber {
  if (!body.id || !body.value) throw new Error('The API sent a number without id or value');
  return { ...body, id: body.id, value: body.value };
}

export type ResourceKind = 'msisdn' | 'imsi';

export function kindOf(n: { resourceSpecification?: { id?: string } }): ResourceKind {
  return n.resourceSpecification?.id === 'imsi' ? 'imsi' : 'msisdn';
}

export const RESOURCE_SPECIFICATIONS = '/tmf-api/resourceCatalog/v5/resourceSpecification';
export type ResourceSpecification = T634['schemas']['ResourceSpecification'];

/** The TMF634 specification of a resource kind (read-only, built in; #644). */
export function loadResourceSpecification(
  kind: ResourceKind,
  signal: AbortSignal,
): Promise<ResourceSpecification> {
  return getJson<ResourceSpecification>(`${RESOURCE_SPECIFICATIONS}/${kind}`, signal);
}

/** "IMSI 1.0 (Active)" and the characteristics it declares, for the number detail. */
export function describeSpecification(spec: ResourceSpecification): [string, string][] {
  const names = (spec.resourceSpecCharacteristic ?? []).map((c) => c.name).filter(Boolean);
  return [
    [
      'Specification',
      `${spec.name ?? spec.id ?? ''} ${spec.version ?? ''}${
        spec.lifecycleStatus ? ` (${spec.lifecycleStatus})` : ''
      }`.trim(),
    ],
    ...(names.length ? [['Declared characteristics', names.join(', ')] as [string, string]] : []),
  ];
}

export function iccidOf(n: NumberBody): string | undefined {
  return (n.resourceCharacteristic as { name?: string; value?: unknown }[] | undefined)?.find(
    (c) => c.name === 'iccid',
  )?.value as string | undefined;
}

/** What a specification asks of a new line: the resources it needs and the default of its
 * wifiCalling profile flag (the first declared value; undefined = not a profile name of it),
 * which an offering may narrow (issue 384). */
export async function requirements(
  specificationId: string,
  signal: AbortSignal,
): Promise<{ msisdn: boolean; imsi: boolean; wifiCalling?: number | undefined }> {
  const spec = await getJson<{
    resourceSpecification?: { id?: string }[];
    productSpecCharacteristic?: {
      name?: string;
      characteristicValueSpecification?: { value?: unknown }[];
    }[];
  }>(`/tmf-api/productCatalogManagement/v5/productSpecification/${specificationId}`, signal);
  const ids = (spec.resourceSpecification ?? []).map((ref) => ref.id);
  const wifi = (spec.productSpecCharacteristic ?? []).find((c) => c.name === 'wifiCalling')
    ?.characteristicValueSpecification?.[0]?.value;
  return {
    msisdn: ids.includes('msisdn'),
    imsi: ids.includes('imsi'),
    ...(typeof wifi === 'number' ? { wifiCalling: wifi } : {}),
  };
}

export async function requiresNumber(specificationId: string, signal: AbortSignal) {
  return (await requirements(specificationId, signal)).msisdn;
}

export const NUMBER_PAGE = 50;

/** The digits of a typed number: E.164 is stored without `+`, spaces or dashes. */
export function numberDigits(text: string): string {
  return text.replace(/\D/g, '');
}

/**
 * One page of the inventory, oldest first (#314). `value` is an exact server filter (the
 * API has no partial match), `kind` the resource specification.
 */
export async function loadNumberPage(
  filter: { value: string | null; kind: ResourceKind | null },
  offset: number,
  signal: AbortSignal,
): Promise<{ items: InventoryNumber[]; more: boolean; offset: number }> {
  const query = new URLSearchParams();
  if (filter.value) query.set('value', filter.value);
  if (filter.kind) query.set('resourceSpecification.id', filter.kind);
  query.set('offset', String(offset));
  query.set('limit', String(NUMBER_PAGE));
  const page = await getPage<NumberBody>(`${NUMBERS}?${query}`, signal);
  return { items: page.items.map(toInventoryNumber), more: page.more, offset };
}

/**
 * Numbers a picker offers: the first page of unlocked, available numbers of `kind`, and
 * the typed number when it is one of them (exact value), wherever it is in the inventory.
 */
export async function loadAvailableNumbers(
  kind: ResourceKind,
  value: string,
  signal: AbortSignal,
): Promise<SubscriberNumber[]> {
  const available = `resourceSpecification.id=${kind}&administrativeState=unlocked&allocationStatus=available`;
  const [first, typed] = await Promise.all([
    getPage<NumberBody>(`${NUMBERS}?${available}&offset=0&limit=${NUMBER_PAGE}`, signal),
    value
      ? getPage<NumberBody>(
          `${NUMBERS}?${available}&value=${encodeURIComponent(value)}&limit=1`,
          signal,
        )
      : Promise.resolve({ items: [], more: false }),
  ]);
  const numbers = [...typed.items, ...first.items].map(toNumber);
  return numbers.filter((n, i) => numbers.findIndex((m) => m.id === n.id) === i);
}

/** These numbers, one read each (a product's realizing resources). */
export async function loadNumbersById(
  ids: string[],
  signal: AbortSignal,
): Promise<SubscriberNumber[]> {
  const bodies = await Promise.all(
    [...new Set(ids)].map((id) => getJson<NumberBody>(`${NUMBERS}/${id}`, signal)),
  );
  return bodies.map(toNumber);
}

/** A product's realizing resources by id: the subscriber numbers and IMSIs among them, null
 * for a reference that is not one (an ordinary resource document, a 404). */
export async function loadRealizingNumbers(
  ids: string[],
  signal: AbortSignal,
): Promise<Record<string, SubscriberNumber | null>> {
  const unique = [...new Set(ids)];
  const found = await Promise.all(
    unique.map(async (id) => {
      try {
        return toNumber(await getJson<NumberBody>(`${NUMBERS}/${id}`, signal));
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
    }),
  );
  return Object.fromEntries(unique.map((id, i) => [id, found[i] ?? null]));
}

/** The Numbers list filtered to one number (Numbers reads `value` and `kind`, #477). */
export function numberHref(n: SubscriberNumber): string {
  return `/numbers?${new URLSearchParams({ value: n.value, kind: kindOf(n) })}`;
}

export function createNumber(
  value: string,
  kind: ResourceKind = 'msisdn',
  iccid = '',
): Promise<SubscriberNumber> {
  return postJson<NumberBody>(NUMBERS, {
    '@type': 'LogicalResource',
    name: `${kind === 'imsi' ? 'IMSI' : 'MSISDN'} ${value}`,
    value,
    administrativeState: 'unlocked',
    resourceSpecification: { id: kind, '@type': 'ResourceSpecificationRef' },
    ...(kind === 'imsi' && iccid
      ? {
          resourceCharacteristic: [
            { '@type': 'StringCharacteristic', name: 'iccid', valueType: 'string', value: iccid },
          ],
        }
      : {}),
  }).then(toNumber);
}

export function lockNumber(id: string, locked: boolean): Promise<InventoryNumber> {
  return patchJson<NumberBody>(`${NUMBERS}/${id}`, {
    administrativeState: locked ? 'locked' : 'unlocked',
  }).then(toInventoryNumber);
}

export function loadNumber(id: string, signal: AbortSignal): Promise<InventoryNumber> {
  return getJson<NumberBody>(`${NUMBERS}/${id}`, signal).then(toInventoryNumber);
}

/** Deletes a number that was never assigned; the server refuses one with history (409). */
export async function deleteNumber(id: string): Promise<void> {
  await request('DELETE', `${NUMBERS}/${id}`);
}

/** One reference per resource kind: the complete set the product realizes. */
export function numberProduct(ids: string | string[]) {
  return {
    '@type': 'ProductRefOrValue',
    realizingResource: [ids].flat().map((id) => ({
      id,
      '@type': 'ResourceRef',
      '@referredType': 'LogicalResource',
    })),
  };
}

export function loadNumberProducts(id: string, signal: AbortSignal) {
  return getAll<T637['schemas']['Product']>(
    `${PATHS.products}?realizingResource.id=${encodeURIComponent(id)}`,
    signal,
  );
}

/** A number change or SIM swap order. On a prepaid line the server asks for the customer's
 * account PIN (`X-Account-Pin`, sent only when typed) and rejects the order without it. */
export async function changeNumber(
  accountId: string,
  productId: string,
  numberId: string | string[],
  accountPin = '',
) {
  return postJson<{
    id: string;
    state: string;
    productOrderErrorMessage?: { code?: string; reason?: string }[];
  }>(
    PATHS.orders,
    {
      '@type': 'ProductOrder',
      billingAccount: { id: accountId, '@type': 'BillingAccountRef' },
      productOrderItem: [
        {
          '@type': 'ProductOrderItem',
          id: '1',
          action: 'modify',
          product: { ...numberProduct(numberId), id: productId },
        },
      ],
    },
    accountPinHeader(accountPin),
  );
}
