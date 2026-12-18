import { addDays, zonedDateTime } from '../format/dates';
import { AMOUNT, getAll, jsonWithAmount, patchJson, postJson, need } from './client';
import type { components as T620 } from './generated/tmf620';
import {
  type OfferingBody,
  type PriceBody,
  USAGE_UNIT_KIND,
  type UsageUnit,
  type UsageZone,
  offeringCode,
  toCatalogPrice,
  zoneUse,
} from './offerings';
import { PATHS } from './paths';

// The catalog screen (TMF620): offerings, prices, lifecycle.

// --- the catalog (TMF620) ---

export type Lifecycle = 'In Design' | 'Active' | 'Retired';
export type SpecBody = T620['schemas']['ProductSpecification'];

export interface CatalogPrice {
  id: string;
  cents: number;
  currency: string;
  interval?: string;
  /** recurringChargePeriodType as stored ('monthly', ...); a tier takes its plan's */
  periodType?: string | null;
  unitOfMeasure: PriceBody['unitOfMeasure'] | null;
  /** a usage price's zone (TMF620 prodSpecCharValueUse usageZone); domestic without one */
  zone?: UsageZone;
  from: string; // instant
  to: string | null; // instant, exclusive; null = open-ended
  /** the percentage discounts a recurring price names as discountedBy (absent without one) */
  discountedBy?: string[];
}

export interface CatalogOffering {
  id: string;
  name: string;
  code: string | null;
  status: Lifecycle;
  isSellable: boolean;
  specification: string;
  specificationId?: string | undefined;
  validFrom: string | null; // instant; null = no validFor (valid at any time)
  validTo: string | null; // instant, exclusive
  prices: CatalogPrice[]; // recurring, attached to this offering
}

export interface Specification {
  id: string;
  name: string;
  description: string | null;
  status: Lifecycle | null;
  brand: string | null;
  version: string | null;
  productNumber: string | null;
  updated: string | null; // lastUpdate, an instant
  resourceSpecification?: SpecBody['resourceSpecification'];
  productSpecCharacteristic?: SpecBody['productSpecCharacteristic'];
}

export function toSpecification(spec: SpecBody): Specification {
  return {
    id: need(spec.id, 'spec id'),
    name: need(spec.name, 'spec name'),
    description: spec.description ?? null,
    status: (spec.lifecycleStatus as Lifecycle | undefined) ?? null,
    brand: spec.brand ?? null,
    version: spec.version ?? null,
    productNumber: spec.productNumber ?? null,
    updated: spec.lastUpdate ?? null,
    resourceSpecification: spec.resourceSpecification,
    productSpecCharacteristic: spec.productSpecCharacteristic,
  };
}

export interface Catalog {
  offerings: CatalogOffering[];
  specifications: Specification[];
}

export async function loadCatalog(signal: AbortSignal): Promise<Catalog> {
  const [offerings, specs, prices] = await Promise.all([
    getAll<OfferingBody>(PATHS.offerings, signal),
    getAll<SpecBody>(PATHS.specifications, signal),
    getAll<PriceBody>(`${PATHS.prices}?priceType=recurring`, signal),
  ]);
  const priceById = new Map(prices.map((price) => [need(price.id, 'price id'), price]));
  return {
    specifications: specs.map(toSpecification),
    offerings: offerings.map((offering) => ({
      id: need(offering.id, 'offering id'),
      name: need(offering.name, 'offering name'),
      code: offeringCode(offering),
      status: need(offering.lifecycleStatus, 'lifecycleStatus') as Lifecycle,
      isSellable: offering.isSellable ?? true,
      specification: offering.productSpecification?.name ?? '',
      specificationId: offering.productSpecification?.id,
      validFrom: offering.validFor?.startDateTime ?? null,
      validTo: offering.validFor?.endDateTime ?? null,
      prices: (offering.productOfferingPrice ?? []).flatMap((ref) => {
        const price = ref.id === undefined ? undefined : priceById.get(ref.id);
        return price === undefined ? [] : [toCatalogPrice(price)];
      }),
    })),
  };
}

/** The price the catalog shows: the one valid at `now` in `currency`, else the next one
 * that starts later (shown with its start). Display only. */
export function shownPrice(
  prices: CatalogPrice[],
  now: string,
  currency: string,
): { cents: number; from: string | null; interval?: string } | null {
  const at = Date.parse(now);
  const mine = prices.filter((p) => p.currency === currency);
  const current = mine.find(
    (p) => Date.parse(p.from) <= at && (p.to === null || at < Date.parse(p.to)),
  );
  if (current) return { cents: current.cents, from: null, interval: current.interval ?? 'month' };
  const next = mine
    .filter((p) => Date.parse(p.from) > at)
    .sort((a, b) => Date.parse(a.from) - Date.parse(b.from))[0];
  return next ? { cents: next.cents, from: next.from, interval: next.interval ?? 'month' } : null;
}

export interface NewOffering {
  code: string; // upper case, validated
  name: string;
  description: string;
  isSellable: boolean;
  categoryIds: string[];
  specificationId: string;
  amount: string; // canonical decimal string, e.g. "1290.50"
  currency: string;
  recurringPeriodType?: string;
  recurringPeriodLength?: number;
  validFrom: string; // business date: the price and the offering start at its midnight
  validTo: string | null; // business date, inclusive (last valid day); null = open-ended
}

/** Midnight of a business date in BILLING_TZ, as a TMF date-time. */
export function midnightOf(day: string, timeZone: string): string {
  return zonedDateTime(day, '00:00', timeZone);
}

/**
 * The design's single "create" is two TMF620 calls, as the spec models it: the price
 * first, then the offering that references it (prices attach through the offering). If
 * the second call fails, the price stays unattached - it can never price anything - and
 * the error is shown; nothing is rolled back behind the operator's back.
 */
export async function createOffering(form: NewOffering, timeZone: string): Promise<string> {
  const validFor = {
    startDateTime: midnightOf(form.validFrom, timeZone),
    // the UI's "Valid to" is the last valid day; TMF validFor ends exclusively
    ...(form.validTo === null
      ? {}
      : { endDateTime: midnightOf(addDays(form.validTo, 1), timeZone) }),
  };
  const price = await postJson<PriceBody>(
    PATHS.prices,
    jsonWithAmount(
      {
        '@type': 'ProductOfferingPrice',
        name: `${form.name} ${form.recurringPeriodType ?? 'monthly'}`,
        lifecycleStatus: 'Active',
        priceType: 'recurring',
        recurringChargePeriodType: form.recurringPeriodType ?? 'monthly',
        ...((form.recurringPeriodLength ?? 1) !== 1 ||
        (form.recurringPeriodType ?? 'monthly') !== 'monthly'
          ? { recurringChargePeriodLength: form.recurringPeriodLength ?? 1 }
          : {}),
        price: { unit: form.currency, value: AMOUNT },
        validFor,
      },
      form.amount,
    ),
  );
  const offering = await postJson<OfferingBody>(PATHS.offerings, {
    '@type': 'ProductOffering',
    name: form.name,
    ...(form.description.trim() === '' ? {} : { description: form.description.trim() }),
    isSellable: form.isSellable,
    category: form.categoryIds.map((id) => ({ id, '@type': 'CategoryRef' })),
    lifecycleStatus: 'In Design', // every new offering starts in In Design
    validFor,
    productSpecification: { id: form.specificationId, '@type': 'ProductSpecificationRef' },
    productOfferingPrice: [{ id: need(price.id, 'price id'), '@type': 'ProductOfferingPriceRef' }],
    externalIdentifier: [
      { id: form.code, externalIdentifierType: 'offeringCode', '@type': 'ExternalIdentifier' },
    ],
  });
  return need(offering.id, 'offering id');
}

export interface NewPrice {
  offeringId: string;
  offeringName: string;
  priceType: 'oneTime' | 'recurring' | 'usage' | 'discount';
  amount: string;
  currency: string;
  validFrom: string;
  existingPriceIds: string[];
  unitOfMeasure?: { amount: number; units: UsageUnit };
  /** A usage price's zone; domestic is the server's default and is not sent (issue 200). */
  zone?: UsageZone;
  /** A multi-line tier (priceType discount): the minimum number of live plan lines and the
   * plan's recurringChargePeriodType (docs/decisions/prepaid.md, "Multi-line discounts"). */
  tier?: { lines: number; periodType: string };
  /** A percentage discount (priceType discount, docs/decisions/catalog.md "Percentage
   * discounts"): the canonical percentage ("10.00") and the recurring price it relies on. */
  percentage?: { value: string; relyOn: string };
  /** The current business date. A price valid from today starts at creation. */
  today: string;
}

/** "10", "12.5", "12.25": a percentage without trailing zeros. */
export function percentText(value: number | string): string {
  return String(Number(value));
}

export async function addPrice(form: NewPrice, timeZone: string): Promise<void> {
  if (form.percentage !== undefined) return addPercentageDiscount(form, form.percentage, timeZone);
  const usage = form.priceType === 'usage' ? need(form.unitOfMeasure, 'usage unit') : undefined;
  const tier = form.priceType === 'discount' ? need(form.tier, 'tier') : undefined;
  const suffix =
    form.priceType === 'recurring'
      ? 'monthly'
      : tier !== undefined
        ? `${tier.lines}+ lines`
        : usage === undefined
          ? 'oneTime'
          : `${USAGE_UNIT_KIND[usage.units]} usage`;
  const zone = usage !== undefined && form.zone !== undefined && form.zone !== 'domestic';
  const body = {
    '@type': 'ProductOfferingPrice',
    name: `${form.offeringName} ${zone ? `${form.zone} ` : ''}${suffix}`,
    lifecycleStatus: 'Active',
    priceType: form.priceType,
    ...(form.priceType === 'recurring' ? { recurringChargePeriodType: 'monthly' } : {}),
    ...(usage === undefined ? {} : { unitOfMeasure: usage }),
    ...(zone ? { prodSpecCharValueUse: [zoneUse(form.zone as UsageZone)] } : {}),
    ...(tier === undefined
      ? {}
      : {
          recurringChargePeriodType: tier.periodType,
          unitOfMeasure: { amount: tier.lines, units: 'lines' },
        }),
    price: { unit: form.currency, value: AMOUNT },
  };
  const offeringPath = `${PATHS.offerings}/${form.offeringId}`;
  const refs = form.existingPriceIds.map((id) => ({ id, '@type': 'ProductOfferingPriceRef' }));
  if (form.validFrom === form.today) {
    // Create and attach at the same instant, when the price takes effect.
    await patchJson(
      offeringPath,
      jsonWithAmount({ productOfferingPrice: [...refs, body] }, form.amount),
    );
    return;
  }
  const price = await postJson<PriceBody>(
    PATHS.prices,
    jsonWithAmount(
      { ...body, validFor: { startDateTime: midnightOf(form.validFrom, timeZone) } },
      form.amount,
    ),
  );
  await patchJson(offeringPath, {
    productOfferingPrice: [
      ...refs,
      { id: need(price.id, 'price id'), '@type': 'ProductOfferingPriceRef' },
    ],
  });
}

/** A percentage discount: no price of its own, no period (it follows the price it alters),
 * linked by TMF620's own relyOn; the offering PATCH that attaches it checks the link. */
async function addPercentageDiscount(
  form: NewPrice,
  percentage: { value: string; relyOn: string },
  timeZone: string,
): Promise<void> {
  const price = await postJson<PriceBody>(
    PATHS.prices,
    jsonWithAmount(
      {
        '@type': 'ProductOfferingPrice',
        name: `${form.offeringName} ${percentText(percentage.value)}% discount`,
        lifecycleStatus: 'Active',
        priceType: 'discount',
        percentage: AMOUNT,
        popRelationship: [
          {
            id: percentage.relyOn,
            relationshipType: 'relyOn',
            '@type': 'ProductOfferingPriceRelationship',
          },
        ],
        // a price takes effect from now on: one valid from today starts now (no validFor)
        ...(form.validFrom === form.today
          ? {}
          : { validFor: { startDateTime: midnightOf(form.validFrom, timeZone) } }),
      },
      percentage.value,
    ),
  );
  await patchJson(`${PATHS.offerings}/${form.offeringId}`, {
    productOfferingPrice: [...form.existingPriceIds, need(price.id, 'price id')].map((id) => ({
      id,
      '@type': 'ProductOfferingPriceRef',
    })),
  });
}

/**
 * Change an offering's recurring price from `validFrom` (a business date, from tomorrow):
 * one internal operation that ends the open price at that midnight and attaches the new
 * one - atomic, because TMF620's two steps cannot work while a product is live (D-W21).
 */
export async function changePrice(
  offeringId: string,
  amount: string,
  currency: string,
  validFrom: string,
): Promise<void> {
  await postJson(
    `/internal/v1/productOffering/${offeringId}/priceChange`,
    jsonWithAmount({ amount: AMOUNT, currency, validFrom }, amount),
  );
}

/** Whether the offering has an open-ended recurring price in `currency` - what a price
 * change replaces. */
export function hasOpenPrice(offering: CatalogOffering, currency: string): boolean {
  return offering.prices.some((p) => p.currency === currency && p.to === null);
}

/** The only lifecycle steps the UI offers: In Design -> Active -> Retired. */
export const NEXT_LIFECYCLE: Record<Lifecycle, Lifecycle | null> = {
  'In Design': 'Active',
  Active: 'Retired',
  Retired: null,
};

export async function setLifecycle(offeringId: string, status: Lifecycle): Promise<void> {
  await patchJson(`${PATHS.offerings}/${offeringId}`, { lifecycleStatus: status });
}
