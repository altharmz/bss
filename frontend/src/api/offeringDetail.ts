import { addDays, businessDate } from '../format/dates';
import { toCents } from '../format/money';
import { type CatalogPrice, type Lifecycle, type Specification, midnightOf } from './catalog';
import { AMOUNT, getAll, getJson, jsonWithAmount, patchJson, request, need } from './client';
import {
  type Characteristic,
  type OfferingBody,
  type OfferingKind,
  type PriceBody,
  type UsageZone,
  chargeInterval,
  kindOf,
  offeringCode,
  passDaysOf,
  relatedPrices,
  toCatalogPrice,
  usageZoneOf,
  withKind,
  withPassDays,
} from './offerings';
import { PATHS } from './paths';
import { PROFILE_NAMES, networkFields } from './specifications';

// One offering or price (TMF620): detail, edit and delete.

// --- offering and price detail, edit and delete (TMF620) ---

interface Identifier {
  id?: string;
  externalIdentifierType?: string;
  [key: string]: unknown;
}

export interface OfferingDetail {
  id: string;
  name: string;
  description: string | null;
  status: Lifecycle;
  isSellable: boolean;
  validFrom: string | null; // instant
  validTo: string | null; // instant, exclusive
  code: string | null;
  identifiers: Identifier[]; // every externalIdentifier entry, as loaded
  specification: { id: string; name: string } | null;
  categories: { id: string; name: string }[];
  priceRefs: { id: string; name: string }[]; // every attached price, of any type
  kind: OfferingKind;
  /** an add-on pass's length in days (characteristic passDays, issue 200); null = none */
  passDays: number | null;
  characteristics: Characteristic[]; // every productOfferingCharacteristic, as loaded
  valueUse: { name?: string; [key: string]: unknown }[]; // every prodSpecCharValueUse, as loaded
}

export async function loadOfferingDetail(id: string, signal: AbortSignal): Promise<OfferingDetail> {
  const body = await getJson<OfferingBody>(`${PATHS.offerings}/${id}`, signal);
  const spec = body.productSpecification;
  return {
    id: need(body.id, 'offering id'),
    name: need(body.name, 'offering name'),
    description: body.description ?? null,
    status: need(body.lifecycleStatus, 'lifecycleStatus') as Lifecycle,
    isSellable: body.isSellable ?? true,
    validFrom: body.validFor?.startDateTime ?? null,
    validTo: body.validFor?.endDateTime ?? null,
    code: offeringCode(body),
    identifiers: (body.externalIdentifier ?? []) as Identifier[],
    specification: spec?.id === undefined ? null : { id: spec.id, name: spec.name ?? spec.id },
    categories: (body.category ?? []).flatMap((c) =>
      c.id === undefined ? [] : [{ id: c.id, name: c.name ?? c.id }],
    ),
    priceRefs: (body.productOfferingPrice ?? []).flatMap((p) =>
      p.id === undefined ? [] : [{ id: p.id, name: p.name ?? p.id }],
    ),
    kind: kindOf(body),
    passDays: passDaysOf(body),
    characteristics: (body.productOfferingCharacteristic ?? []) as Characteristic[],
    valueUse: (body.prodSpecCharValueUse ?? []) as OfferingDetail['valueUse'],
  };
}

/** The value an offering narrows a network profile name to ('' = the specification's
 * default), by name. */
export function narrowedProfile(o: Pick<OfferingDetail, 'valueUse'>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const use of o.valueUse) {
    if (!PROFILE_NAMES.includes(use.name ?? '')) continue;
    const first = (use.productSpecCharacteristicValue as { value?: unknown }[] | undefined)?.[0];
    if (first?.value !== undefined) out[use.name as string] = String(first.value);
  }
  return out;
}

/** The values a specification declares for a profile name, the default first. */
export function declaredProfile(spec: Specification | undefined): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const [name, text] of Object.entries(networkFields(spec ?? null)))
    if (text !== '') out[name] = text.split(',').map((v) => v.trim());
  return out;
}

async function loadAttachedPrices(
  priceIds: string[],
  priceType: 'oneTime' | 'usage',
  signal: AbortSignal,
): Promise<CatalogPrice[]> {
  if (priceIds.length === 0) return [];
  const prices = await getAll<PriceBody>(`${PATHS.prices}?priceType=${priceType}`, signal);
  return prices.filter((p) => p.id !== undefined && priceIds.includes(p.id)).map(toCatalogPrice);
}

/** The one-time prices (activation fees) among an offering's attached prices. */
export function loadOneTimePrices(priceIds: string[], signal: AbortSignal) {
  return loadAttachedPrices(priceIds, 'oneTime', signal);
}

/** The usage prices among a pay-as-you-go offering's attached prices. */
export function loadUsagePrices(priceIds: string[], signal: AbortSignal) {
  return loadAttachedPrices(priceIds, 'usage', signal);
}

/** A multi-line tier: a discount price with unitOfMeasure {amount: N, units: 'lines'}. */
export function isMultiLineTier(price: Pick<CatalogPrice, 'unitOfMeasure'>): boolean {
  return price.unitOfMeasure?.units === 'lines';
}

/** A percentage discount among an offering's prices: the recurring prices it relies on. */
export interface PercentageDiscount {
  id: string;
  name: string;
  percentage: number;
  relyOn: string[];
  from: string; // instant
  to: string | null; // instant, exclusive
}

export interface DiscountPrices {
  /** multi-line tiers, by minimum lines then start */
  tiers: CatalogPrice[];
  /** percentage discounts, by start */
  percentages: PercentageDiscount[];
}

/** The discount prices among an offering's attached prices: its multi-line tiers and its
 * percentage discounts (one read). A percentage discount has no amount of its own. */
export async function loadDiscountPrices(
  priceIds: string[],
  signal: AbortSignal,
): Promise<DiscountPrices> {
  if (priceIds.length === 0) return { tiers: [], percentages: [] };
  const all = await getAll<PriceBody>(`${PATHS.prices}?priceType=discount`, signal);
  const prices = all.filter((p) => p.id !== undefined && priceIds.includes(p.id));
  const tiers = prices
    .filter((p) => p.unitOfMeasure?.units === 'lines')
    .map(toCatalogPrice)
    .sort(
      (a, b) =>
        (a.unitOfMeasure?.amount ?? 0) - (b.unitOfMeasure?.amount ?? 0) ||
        a.from.localeCompare(b.from),
    );
  const percentages = prices
    .filter((p) => p.percentage !== undefined && p.unitOfMeasure?.units !== 'lines')
    .map((p) => ({
      id: need(p.id, 'price id'),
      name: p.name ?? need(p.id, 'price id'),
      percentage: need(p.percentage, 'percentage'),
      relyOn: relatedPrices(p, 'relyOn'),
      from: need(p.validFor?.startDateTime, 'price validFor.startDateTime'),
      to: p.validFor?.endDateTime ?? null,
    }))
    .sort((a, b) => a.from.localeCompare(b.from));
  return { tiers, percentages };
}

/** The multi-line tiers among a plan's attached prices, by minimum lines then start. */
export async function loadMultiLineTiers(
  priceIds: string[],
  signal: AbortSignal,
): Promise<CatalogPrice[]> {
  return (await loadDiscountPrices(priceIds, signal)).tiers;
}

export interface CategoryChoice {
  id: string;
  name: string;
}

export async function loadCategories(signal: AbortSignal): Promise<CategoryChoice[]> {
  const rows = await getAll<{ id?: string; name?: string }>(PATHS.categories, signal);
  return rows.map((c) => ({ id: need(c.id, 'category id'), name: c.name ?? need(c.id, 'id') }));
}

export interface OfferingEditFields {
  name: string;
  description: string;
  isSellable: boolean;
  validFrom: string; // business date, '' = none
  validTo: string; // business date, inclusive last valid day, '' = open-ended
  code: string;
  specificationId: string;
  categoryIds: string[];
  kind: OfferingKind;
  /** an add-on's pass length in whole days, 1 to 30; '' = it lasts the plan period */
  passDays: string;
  /** narrowed network profile values by name; a name left out uses the default */
  network: Record<string, string>;
}

/** The last valid day of an exclusive end instant, as a business date. */
export function lastValidDate(endExclusive: string, timeZone: string): string {
  return businessDate(new Date(Date.parse(endExclusive) - 1).toISOString(), timeZone);
}

export function offeringEditFields(o: OfferingDetail, timeZone: string): OfferingEditFields {
  return {
    name: o.name,
    description: o.description ?? '',
    isSellable: o.isSellable,
    validFrom: o.validFrom === null ? '' : businessDate(o.validFrom, timeZone),
    validTo: o.validTo === null ? '' : lastValidDate(o.validTo, timeZone),
    code: o.code ?? '',
    specificationId: o.specification?.id ?? '',
    categoryIds: o.categories.map((c) => c.id),
    kind: o.kind,
    passDays: o.passDays === null ? '' : String(o.passDays),
    network: narrowedProfile(o),
  };
}

/** Only the fields that differ from the loaded offering; null = nothing changed. The
 * code replaces the offeringCode entry and keeps every other identifier as loaded. */
export function offeringChanges(
  before: OfferingDetail,
  form: OfferingEditFields,
  timeZone: string,
): Record<string, unknown> | null {
  const was = offeringEditFields(before, timeZone);
  const changes: Record<string, unknown> = {};
  if (form.name.trim() !== was.name) changes.name = form.name.trim();
  if (form.description.trim() !== was.description)
    changes.description = form.description.trim() === '' ? null : form.description.trim();
  if (form.isSellable !== was.isSellable) changes.isSellable = form.isSellable;
  if (form.validFrom !== was.validFrom || form.validTo !== was.validTo) {
    if (form.validFrom === '' && form.validTo === '') changes.validFor = null;
    else {
      changes.validFor = {
        // an unchanged start is sent as loaded: recomputing it could "move" it
        ...(form.validFrom === ''
          ? {}
          : {
              startDateTime:
                form.validFrom === was.validFrom && before.validFrom !== null
                  ? before.validFrom
                  : midnightOf(form.validFrom, timeZone),
            }),
        ...(form.validTo === ''
          ? {}
          : { endDateTime: midnightOf(addDays(form.validTo, 1), timeZone) }),
      };
    }
  }
  const code = form.code.trim().toUpperCase();
  if (code !== was.code && code !== '') {
    const entry = {
      id: code,
      externalIdentifierType: 'offeringCode',
      '@type': 'ExternalIdentifier',
    };
    const has = before.identifiers.some((i) => i.externalIdentifierType === 'offeringCode');
    changes.externalIdentifier = has
      ? before.identifiers.map((i) =>
          i.externalIdentifierType === 'offeringCode' ? { ...i, id: code } : i,
        )
      : [...before.identifiers, entry];
  }
  if (form.specificationId !== was.specificationId && form.specificationId !== '')
    changes.productSpecification = {
      id: form.specificationId,
      '@type': 'ProductSpecificationRef',
    };
  if ([...form.categoryIds].sort().join() !== [...was.categoryIds].sort().join())
    changes.category = form.categoryIds.map((id) => ({ id, '@type': 'CategoryRef' }));
  const narrowed = (network: Record<string, string>) =>
    JSON.stringify(
      Object.entries(network)
        .filter(([, v]) => v !== '')
        .sort(),
    );
  if (narrowed(form.network) !== narrowed(was.network))
    changes.prodSpecCharValueUse = [
      ...before.valueUse.filter((use) => !PROFILE_NAMES.includes(use.name ?? '')),
      ...Object.entries(form.network)
        .filter(([, value]) => value !== '')
        .sort(([a], [b]) => PROFILE_NAMES.indexOf(a) - PROFILE_NAMES.indexOf(b))
        .map(([name, value]) => ({
          '@type': 'ProductSpecificationCharacteristicValueUse',
          name,
          valueType: 'integer',
          productSpecCharacteristicValue: [
            {
              '@type': 'IntegerCharacteristicValueSpecification',
              valueType: 'integer',
              value: Number(value),
            },
          ],
        })),
    ];
  // passDays is only for an add-on (the server refuses it elsewhere): another kind drops it
  const days = form.kind === 'addOn' ? form.passDays.trim() : '';
  if (form.kind !== was.kind || days !== was.passDays)
    changes.productOfferingCharacteristic = withPassDays(
      form.kind !== was.kind ? withKind(before.characteristics, form.kind) : before.characteristics,
      days === '' ? null : Number(days),
    );
  return Object.keys(changes).length === 0 ? null : changes;
}

export async function patchOffering(id: string, changes: Record<string, unknown>): Promise<void> {
  await patchJson(`${PATHS.offerings}/${id}`, changes);
}

export async function deleteOffering(id: string): Promise<void> {
  await request('DELETE', `${PATHS.offerings}/${id}`);
}

export interface PriceDetail {
  id: string;
  name: string;
  description: string | null;
  priceType: string | null;
  cents: number | null;
  currency: string | null;
  interval: string;
  unitOfMeasure: PriceBody['unitOfMeasure'] | null;
  zone: UsageZone; // a usage price's zone; domestic for any other
  validFrom: string | null; // instant
  validTo: string | null; // instant, exclusive
  /** a percentage discount's percentage (priceType discount); null for any other price */
  percentage: number | null;
  /** the recurring prices a percentage discount relies on (popRelationship relyOn) */
  relyOn: string[];
}

export async function loadPriceDetail(id: string, signal: AbortSignal): Promise<PriceDetail> {
  const p = await getJson<PriceBody>(`${PATHS.prices}/${id}`, signal);
  return {
    id: need(p.id, 'price id'),
    name: need(p.name, 'price name'),
    description: p.description ?? null,
    priceType: p.priceType ?? null,
    cents: p.price?.value === undefined ? null : toCents(p.price.value),
    currency: p.price?.unit ?? null,
    interval: chargeInterval(p.recurringChargePeriodType, p.recurringChargePeriodLength),
    unitOfMeasure: p.unitOfMeasure ?? null,
    zone: usageZoneOf(p),
    validFrom: p.validFor?.startDateTime ?? null,
    validTo: p.validFor?.endDateTime ?? null,
    percentage: p.priceType === 'discount' && p.percentage !== undefined ? p.percentage : null,
    relyOn: relatedPrices(p, 'relyOn'),
  };
}

export interface PriceEditFields {
  name: string;
  description: string;
  amount: string; // as typed
}

export interface PriceChange {
  body: Record<string, unknown>;
  amount: string | null; // canonical; goes out as an exact number token
}

/** A merge patch of the changed name, description and amount; null = nothing changed. */
export function priceChanges(
  before: PriceDetail,
  form: PriceEditFields,
  amount: string | null,
): PriceChange | null {
  const body: Record<string, unknown> = {};
  if (form.name.trim() !== before.name) body.name = form.name.trim();
  if (form.description.trim() !== (before.description ?? ''))
    body.description = form.description.trim() === '' ? null : form.description.trim();
  // a percentage discount's field is its percentage (frozen once it priced a charge: 409)
  const changedAmount =
    before.percentage !== null
      ? amount !== null && Number(amount) !== before.percentage
      : amount !== null &&
        before.currency !== null &&
        Number(amount.replace('.', '')) !== before.cents;
  if (changedAmount && before.percentage !== null) body.percentage = AMOUNT;
  else if (changedAmount) body.price = { unit: before.currency, value: AMOUNT };
  return Object.keys(body).length === 0 ? null : { body, amount: changedAmount ? amount : null };
}

export async function patchPrice(id: string, change: PriceChange): Promise<void> {
  await patchJson(
    `${PATHS.prices}/${id}`,
    change.amount === null ? change.body : jsonWithAmount(change.body, change.amount),
  );
}

/** End a price: validFor keeps its start as loaded and gets `endDay`'s midnight as the
 * exclusive end. */
export async function endPrice(price: PriceDetail, endDay: string, timeZone: string) {
  await patchJson(`${PATHS.prices}/${price.id}`, {
    validFor: {
      startDateTime: need(price.validFrom, 'price validFor.startDateTime'),
      endDateTime: midnightOf(endDay, timeZone),
    },
  });
}

export async function deletePrice(id: string): Promise<void> {
  await request('DELETE', `${PATHS.prices}/${id}`);
}
