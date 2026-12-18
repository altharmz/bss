import { percentText } from '../api/catalog';
import { formatCents, toCents } from '../format/money';

// A recurring price's percentage discount as TMF622 itemPrice and TMF637 productPrice carry it
// (docs/decisions/catalog.md, "Percentage discounts"): priceAlteration [{name, priceType:
// discount, recurringChargePeriod, productOfferingPrice, price {percentage, dutyFreeAmount}}].
// The price itself stays the full price; the amounts are the server's, nothing is computed.

/** The part of a TMF622/637 PriceAlteration the UI reads. */
export interface Alteration {
  name?: string;
  priceType?: string;
  recurringChargePeriod?: string;
  productOfferingPrice?: { id?: string; name?: string };
  price?: { percentage?: number; dutyFreeAmount?: { value?: number; unit?: string } };
}

/** The percentage discounts among a price's alterations. */
export function percentageAlterations(
  price: { priceAlteration?: Alteration[] } | undefined,
): Alteration[] {
  return (price?.priceAlteration ?? []).filter(
    (a) => a.priceType === 'discount' && a.price?.percentage !== undefined,
  );
}

/** "10% discount −3.00 USD / month". */
export function alterationText(a: Alteration): string {
  const percent = `${percentText(a.price?.percentage ?? 0)}% discount`;
  const off = a.price?.dutyFreeAmount;
  const amount =
    off?.value === undefined
      ? ''
      : ` −${formatCents(toCents(off.value))}${off.unit === undefined ? '' : ` ${off.unit}`}`;
  const period = a.recurringChargePeriod === undefined ? '' : ` / ${a.recurringChargePeriod}`;
  return `${percent}${amount}${amount === '' ? '' : period}`;
}

/** The discounts of a price as secondary lines, each naming its catalog price. */
export function PriceAlterations({ alterations, ui }: { alterations: Alteration[]; ui: string }) {
  if (alterations.length === 0) return null;
  return (
    <span className="bss-secondary" data-ui={ui}>
      {alterations.map((a, i) => (
        <span key={a.productOfferingPrice?.id ?? i}>
          {i > 0 ? '; ' : ''}
          {alterationText(a)}
          {a.name === undefined ? '' : ` (${a.name})`}
        </span>
      ))}
    </span>
  );
}
