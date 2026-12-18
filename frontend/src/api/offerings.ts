import { toCents } from '../format/money';
import type { CatalogPrice } from './catalog';
import { getAll, need } from './client';
import type { components as T620 } from './generated/tmf620';
import { PATHS } from './paths';

// Product offerings as the order dialogs sell them (TMF620): kinds, passes, usage prices,
// bundles, commitment terms.

// --- offerings for Add product ---

export type OfferingBody = T620['schemas']['ProductOffering'];
export type PriceBody = T620['schemas']['ProductOfferingPrice'];

/** The kind of a prepaid offering: a TMF620 productOfferingCharacteristic `offeringKind`
 * (docs/decisions/prepaid.md); a plan when the characteristic is absent. */
export type OfferingKind = 'plan' | 'addOn' | 'payAsYouGo';
export const OFFERING_KINDS: OfferingKind[] = ['plan', 'addOn', 'payAsYouGo'];
export const KIND_LABEL: Record<OfferingKind, string> = {
  plan: 'Plan',
  addOn: 'Add-on',
  payAsYouGo: 'Pay as you go',
};
const KIND_NAME = 'offeringKind';
const PASS_DAYS = 'passDays';

export type Characteristic = { name?: string; [key: string]: unknown };

export function kindOf(body: { productOfferingCharacteristic?: unknown }): OfferingKind {
  const list = (body.productOfferingCharacteristic ?? []) as {
    name?: string;
    characteristicValueSpecification?: { value?: unknown }[];
  }[];
  const value = list.find((c) => c.name === KIND_NAME)?.characteristicValueSpecification?.[0]
    ?.value;
  return OFFERING_KINDS.find((k) => k === value) ?? 'plan';
}

/** The characteristics of an offering after its kind is set to `kind`: every other entry as
 * loaded; a plan is the default and carries no entry. */
export function withKind(others: Characteristic[], kind: OfferingKind): Characteristic[] {
  const rest = others.filter((c) => c.name !== KIND_NAME);
  if (kind === 'plan') return rest;
  return [
    ...rest,
    {
      '@type': 'CharacteristicSpecification',
      name: KIND_NAME,
      valueType: 'string',
      characteristicValueSpecification: [
        {
          '@type': 'StringCharacteristicValueSpecification',
          valueType: 'string',
          isDefault: true,
          value: kind,
        },
      ],
    },
  ];
}

/** An add-on pass's length (TMF620 productOfferingCharacteristic passDays, issue 200);
 * null when the offering has none. */
export function passDaysOf(body: { productOfferingCharacteristic?: unknown }): number | null {
  const list = (body.productOfferingCharacteristic ?? []) as {
    name?: string;
    characteristicValueSpecification?: { value?: unknown }[];
  }[];
  const value = list.find((c) => c.name === PASS_DAYS)?.characteristicValueSpecification?.[0]
    ?.value;
  return typeof value === 'number' && Number.isInteger(value) ? value : null;
}

/** The characteristics with passDays set to `days` (null removes it); every other entry as
 * given. */
export function withPassDays(others: Characteristic[], days: number | null): Characteristic[] {
  const rest = others.filter((c) => c.name !== PASS_DAYS);
  if (days === null) return rest;
  return [
    ...rest,
    {
      '@type': 'CharacteristicSpecification',
      name: PASS_DAYS,
      valueType: 'integer',
      characteristicValueSpecification: [
        {
          '@type': 'IntegerCharacteristicValueSpecification',
          valueType: 'integer',
          isDefault: true,
          value: days,
        },
      ],
    },
  ];
}

/** "7-day" / "1-day": a pass length as the screens say it. */
export function passLength(days: number): string {
  return `${days}-day`;
}

/** passDays: a whole number from 1 to 30 (app/network/kind.py MAX_PASS_DAYS), or empty. */
export const MAX_PASS_DAYS = 30;
export function validPassDays(text: string): boolean {
  const t = text.trim();
  return t === '' || (/^\d+$/.test(t) && Number(t) >= 1 && Number(t) <= MAX_PASS_DAYS);
}

/** The usage zones of a usage price (app/network/usage_price.py). */
export const USAGE_ZONES = ['domestic', 'roaming', 'international'] as const;
export type UsageZone = (typeof USAGE_ZONES)[number];
export const ZONE_LABEL: Record<UsageZone, string> = {
  domestic: 'Domestic',
  roaming: 'Roaming',
  international: 'International',
};
const ZONE_NAME = 'usageZone';

export function usageZoneOf(price: { prodSpecCharValueUse?: unknown }): UsageZone {
  const uses = (price.prodSpecCharValueUse ?? []) as {
    name?: string;
    productSpecCharacteristicValue?: { value?: unknown }[];
  }[];
  const value = uses.find((u) => u.name === ZONE_NAME)?.productSpecCharacteristicValue?.[0]?.value;
  return USAGE_ZONES.find((z) => z === value) ?? 'domestic';
}

export function zoneUse(zone: UsageZone) {
  return {
    '@type': 'ProductSpecCharacteristicValueUse',
    name: ZONE_NAME,
    valueType: 'string',
    productSpecCharacteristicValue: [
      { '@type': 'StringCharacteristicValueSpecification', valueType: 'string', value: zone },
    ],
  };
}

export interface Offering {
  id: string;
  specificationId?: string | undefined;
  name: string;
  code: string | null;
  specification: string;
  kind: OfferingKind;
  prices: CatalogPrice[]; // display only; the charge itself comes from the preview
  /** the offering's narrowed wifiCalling profile value (0 or 1); undefined = the
   * specification's default (issue 384) */
  wifiCalling?: number | undefined;
  /** its commitment terms (TMF620 productOfferingTerm with a duration, issue 430) */
  terms?: CommitmentTerm[];
  /** a bundle's member offerings with their limits (TMF620 isBundle, issue 531) */
  bundle?: BundleMember[] | undefined;
}

/** A member offering of a bundle: how many members of it the bundle takes. */
export interface BundleMember {
  offeringId: string;
  name: string;
  lower: number;
  default: number;
  upper: number;
}

/** A bundle offering's members, as the server reads them (app/ordering/bundles.py): each
 * bundledProductOffering's option gives the lower limit, default and upper limit; a
 * missing value falls back to the default, a missing default to the lower limit, then 1.
 * Undefined when the offering is no bundle. Names come from `names` (the loaded catalog). */
export function bundleOf(
  body: { isBundle?: boolean; bundledProductOffering?: unknown },
  names: Map<string, string>,
): BundleMember[] | undefined {
  if (body.isBundle !== true) return undefined;
  const entries = (body.bundledProductOffering ?? []) as {
    id?: string;
    name?: string;
    bundledProductOfferingOption?: {
      numberRelOfferLowerLimit?: number;
      numberRelOfferDefault?: number;
      numberRelOfferUpperLimit?: number;
    };
  }[];
  return entries.flatMap((entry) => {
    if (entry.id === undefined) return [];
    const option = entry.bundledProductOfferingOption ?? {};
    const lowerSent = option.numberRelOfferLowerLimit;
    const fallback = option.numberRelOfferDefault ?? lowerSent ?? 1;
    return [
      {
        offeringId: entry.id,
        name: names.get(entry.id) ?? entry.name ?? entry.id,
        lower: lowerSent ?? fallback,
        default: fallback,
        upper: option.numberRelOfferUpperLimit ?? fallback,
      },
    ];
  });
}

/** A commitment term of an offering: an add item names it in itemTerm when there are
 * several; the server checks it (termRequired, termUnknown). */
export interface CommitmentTerm {
  name: string | null;
  label: string;
}

const TERM_UNITS = new Set(['day', 'days', 'week', 'weeks', 'month', 'months', 'year', 'years']);

/** The offering's commitment terms: productOfferingTerm entries with a duration in days,
 * weeks, months or years (the others are records only). */
export function termsOf(body: { productOfferingTerm?: unknown }): CommitmentTerm[] {
  const entries = (body.productOfferingTerm ?? []) as {
    name?: string;
    duration?: { amount?: number; units?: string };
  }[];
  return entries.flatMap((term) => {
    const amount = term.duration?.amount;
    const units = term.duration?.units?.trim().toLowerCase();
    if (amount === undefined || amount < 1 || units === undefined || !TERM_UNITS.has(units))
      return [];
    const length = `${amount} ${units.replace(/s$/, '')}${amount === 1 ? '' : 's'}`;
    return [{ name: term.name ?? null, label: term.name ? `${term.name} (${length})` : length }];
  });
}

/** The value an offering body narrows a network profile name to, or undefined. */
function narrowedValue(body: { prodSpecCharValueUse?: unknown }, name: string): unknown {
  const uses = (body.prodSpecCharValueUse ?? []) as {
    name?: string;
    productSpecCharacteristicValue?: { value?: unknown }[];
  }[];
  return uses.find((u) => u.name === name)?.productSpecCharacteristicValue?.[0]?.value;
}

export function chargeInterval(type = 'monthly', length = 1): string {
  const unit: Record<string, string> = {
    daily: 'day',
    weekly: 'week',
    monthly: 'month',
    yearly: 'year',
  };
  const name = unit[type] ?? type;
  return length === 1 ? name : `${length} ${name}s`;
}

export const USAGE_UNITS = ['KB', 'MB', 'GB', 'second', 'minute', 'message'] as const;
export type UsageUnit = (typeof USAGE_UNITS)[number];
export const USAGE_UNIT_KIND: Record<UsageUnit, 'data' | 'voice' | 'sms'> = {
  KB: 'data',
  MB: 'data',
  GB: 'data',
  second: 'voice',
  minute: 'voice',
  message: 'sms',
};
const USAGE_BLOCK_SIZE: Record<UsageUnit, number> = {
  KB: 1024,
  MB: 1024 ** 2,
  GB: 1024 ** 3,
  second: 1,
  minute: 60,
  message: 1,
};

export function validUsageBlock(amount: number, units: UsageUnit): boolean {
  const block = amount * USAGE_BLOCK_SIZE[units];
  return Number.isFinite(amount) && amount > 0 && Number.isInteger(block);
}

export function toCatalogPrice(price: PriceBody): CatalogPrice {
  return {
    id: need(price.id, 'price id'),
    cents: toCents(need(price.price?.value, 'price value')),
    currency: need(price.price?.unit, 'price unit'),
    interval: chargeInterval(price.recurringChargePeriodType, price.recurringChargePeriodLength),
    periodType: price.recurringChargePeriodType ?? null,
    unitOfMeasure: price.unitOfMeasure ?? null,
    zone: usageZoneOf(price),
    from: need(price.validFor?.startDateTime, 'price validFor.startDateTime'),
    to: price.validFor?.endDateTime ?? null,
    ...discountedByOf(price),
  };
}

/** The ids a price's popRelationship names with `type` (docs/decisions/catalog.md,
 * "Percentage discounts": a discount relies on a recurring price, which is discountedBy it). */
export function relatedPrices(price: Pick<PriceBody, 'popRelationship'>, type: string): string[] {
  return (price.popRelationship ?? [])
    .filter((r) => r.relationshipType === type && r.id !== undefined)
    .map((r) => r.id as string);
}

function discountedByOf(price: PriceBody): { discountedBy?: string[] } {
  const ids = relatedPrices(price, 'discountedBy');
  return ids.length === 0 ? {} : { discountedBy: ids };
}

/** The offering code: the externalIdentifier entry of type offeringCode. */
export function offeringCode(offering: Pick<OfferingBody, 'externalIdentifier'>): string | null {
  const entry = (offering.externalIdentifier ?? []).find(
    (e) => e.externalIdentifierType === 'offeringCode',
  );
  return entry?.id ?? null;
}

export async function loadSellableOfferings(
  currency: string,
  signal: AbortSignal,
): Promise<Offering[]> {
  const [offerings, prices] = await Promise.all([
    getAll<OfferingBody>(`${PATHS.offerings}?lifecycleStatus=Active&isSellable=true`, signal),
    getAll<PriceBody>(`${PATHS.prices}?priceType=recurring`, signal),
  ]);
  const byId = new Map(prices.map((price) => [need(price.id, 'price id'), price]));
  const names = new Map(offerings.map((o) => [need(o.id, 'offering id'), need(o.name, 'name')]));
  return offerings.map((offering) => ({
    id: need(offering.id, 'offering id'),
    name: need(offering.name, 'offering name'),
    code: offeringCode(offering),
    specification: offering.productSpecification?.name ?? '',
    specificationId: offering.productSpecification?.id,
    kind: kindOf(offering),
    wifiCalling: (narrowedValue(offering, 'wifiCalling') as number | undefined) ?? undefined,
    terms: termsOf(offering),
    bundle: bundleOf(offering, names),
    prices: (offering.productOfferingPrice ?? []).flatMap((ref) => {
      const price = ref.id === undefined ? undefined : byId.get(ref.id);
      return price === undefined || price.price?.unit !== currency ? [] : [toCatalogPrice(price)];
    }),
  }));
}

/** The sellable add-on offerings (kind addOn), for Buy add-on. They have no recurring
 * price; the quote with its fees comes from the preview. */
export async function loadAddOnOfferings(signal: AbortSignal): Promise<Offering[]> {
  const offerings = await getAll<OfferingBody>(
    `${PATHS.offerings}?lifecycleStatus=Active&isSellable=true`,
    signal,
  );
  return offerings.flatMap((offering) =>
    kindOf(offering) !== 'addOn'
      ? []
      : [
          {
            id: need(offering.id, 'offering id'),
            name: need(offering.name, 'offering name'),
            code: offeringCode(offering),
            specification: offering.productSpecification?.name ?? '',
            specificationId: offering.productSpecification?.id,
            kind: 'addOn' as const,
            prices: [],
          },
        ],
  );
}
