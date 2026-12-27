import { submitDialogPrimary } from '../ui/kit';
import { Note } from '../ui/Note';
import { useState } from 'react';
import { percentText, type Specification } from '../api/catalog';
import {
  declaredProfile,
  deletePrice,
  endPrice,
  loadCategories,
  loadPriceDetail,
  offeringChanges,
  offeringEditFields,
  patchOffering,
  patchPrice,
  priceChanges,
  type OfferingDetail,
  type OfferingEditFields,
  type PriceDetail,
  type PriceEditFields,
} from '../api/offeringDetail';
import {
  KIND_LABEL,
  MAX_PASS_DAYS,
  OFFERING_KINDS,
  validPassDays,
  ZONE_LABEL,
  type OfferingKind,
} from '../api/offerings';
import { NETWORK_PROFILE } from '../api/specifications';
import { ApiError, explain } from '../api/client';
import { useResource } from '../api/useResource';
import { useSystemContext } from '../app/context';
import { addDays, businessDate } from '../format/dates';
import { formatCents, parseAmount } from '../format/money';
import { SelectField, Button, Checkbox, Dialog, DateField, TextInput } from '../ui/kit';
import { ChangeHistory } from './ChangeHistory';

// Edit offering, and the price dialog (edit, end, delete) opened from the offering
// detail. The server decides what is allowed: a refusal is shown with the entered values
// kept. Design: docs/ui.md.

const CODE = /^[A-Z0-9][A-Z0-9_-]{0,31}$/;

export function OfferingEditModal({
  detail,
  specifications,
  onClose,
  onSaved,
}: {
  detail: OfferingDetail;
  specifications: Specification[];
  onClose: () => void;
  onSaved: (message: string) => void;
}) {
  const context = useSystemContext();
  const categories = useResource('categories', loadCategories);
  const [form, setForm] = useState<OfferingEditFields>(
    offeringEditFields(detail, context.timeZone),
  );
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const set = <K extends keyof OfferingEditFields>(key: K, value: OfferingEditFields[K]) =>
    setForm((f) => ({ ...f, [key]: value }));

  const changes = offeringChanges(detail, form, context.timeZone);
  const code = form.code.trim().toUpperCase();
  let error: string | null = null;
  if (form.name.trim() === '') error = 'Name is required';
  else if (code !== '' && !CODE.test(code))
    error = 'Code may use A-Z, 0-9, "-" and "_" (up to 32 characters)';
  else if (form.validFrom && form.validTo && form.validTo < form.validFrom)
    error = 'End date is before start date';
  else if (form.kind === 'addOn' && !validPassDays(form.passDays))
    error = `Pass length must be a whole number of days from 1 to ${MAX_PASS_DAYS}`;
  const ready = error === null && changes !== null;

  async function save() {
    if (changes === null || !ready) return;
    setBusy(true);
    setProblem(null);
    try {
      await patchOffering(detail.id, changes);
      onSaved(`Offering ${code || form.name.trim()} saved`);
    } catch (failure) {
      setProblem(explain(failure));
    } finally {
      setBusy(false);
    }
  }

  const declared = declaredProfile(specifications.find((s) => s.id === form.specificationId));
  const message = problem ?? error;
  const toggle = (id: string) =>
    set(
      'categoryIds',
      form.categoryIds.includes(id)
        ? form.categoryIds.filter((c) => c !== id)
        : [...form.categoryIds, id],
    );
  return (
    <Dialog
      onSubmit={submitDialogPrimary}
      title={`Edit ${detail.name}`}
      size="M"
      onClose={onClose}
      ui="ui.catalog.editOffering"
      footer={
        <>
          {message !== null && (
            <Note tone="negative" className="footer-push">
              {message}
            </Note>
          )}
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!ready || busy} onClick={() => void save()}>
            Save
          </Button>
        </>
      }
    >
      <div className="bss-modal-body bss-form">
        <label>
          Name
          <TextInput value={form.name} onChange={(e) => set('name', e.target.value)} />
        </label>
        <label>
          Description
          <TextInput
            value={form.description}
            onChange={(e) => set('description', e.target.value)}
          />
        </label>
        <label>
          Code
          <TextInput
            className="uppercase"
            mono
            value={form.code}

            onChange={(e) => set('code', e.target.value)}
          />
        </label>
        <label>
          Specification
          <SelectField
            value={form.specificationId}
            onChange={(e) =>
              setForm((f) => {
                const declared = declaredProfile(
                  specifications.find((x) => x.id === e.target.value),
                );
                return {
                  ...f,
                  specificationId: e.target.value,
                  // a narrowing the new specification does not declare would be refused
                  network: Object.fromEntries(
                    Object.entries(f.network).filter(
                      ([name, value]) => declared[name]?.includes(value) ?? false,
                    ),
                  ),
                };
              })
            }
          >
            {form.specificationId === '' && <option value="">—</option>}
            {specifications.map((spec) => (
              <option key={spec.id} value={spec.id}>
                {spec.name}
              </option>
            ))}
          </SelectField>
          <span className="bss-secondary">
            The server refuses it once the offering was ordered.
          </span>
        </label>
        <label>
          Offering kind
          <SelectField
            data-ui="ui.catalog.offeringKind"
            value={form.kind}
            onChange={(e) => set('kind', e.target.value as OfferingKind)}
          >
            {OFFERING_KINDS.map((k) => (
              <option key={k} value={k}>
                {KIND_LABEL[k]}
              </option>
            ))}
          </SelectField>
          <span className="bss-secondary">
            Only a plan has a recurring price. A pay-as-you-go line uses usage prices; an add-on
            uses its one-time price.
          </span>
        </label>
        {form.kind === 'addOn' && (
          <label>
            Pass length (days)
            <TextInput
              data-ui="ui.catalog.passDays"
              inputMode="numeric"
              mono
              value={form.passDays}
              onChange={(e) => set('passDays', e.target.value)}
            />
            <span className="bss-secondary">
              A pass ends this many days after its purchase, or with its plan&apos;s paid period if
              that comes first. Empty: the add-on lasts the rest of the plan&apos;s period.
            </span>
          </label>
        )}
        {Object.keys(declared).length > 0 && (
          <section className="bss-form" data-ui="ui.catalog.offeringNetworkProfile">
            <h3>Network profile</h3>
            <p className="bss-secondary">
              The network is sent the specification&apos;s default of each value unless you narrow
              it here to one of its listed values.
            </p>
            {NETWORK_PROFILE.filter((p) => declared[p.name] !== undefined).map(
              ({ name, label }) => (
                <label key={name}>
                  {label}
                  <SelectField
                    aria-label={`Network ${name}`}
                    value={form.network[name] ?? ''}
                    onChange={(e) => set('network', { ...form.network, [name]: e.target.value })}
                  >
                    <option value="">Default ({declared[name]?.[0]})</option>
                    {(declared[name] ?? []).map((value) => (
                      <option key={value} value={value}>
                        {value}
                      </option>
                    ))}
                  </SelectField>
                </label>
              ),
            )}
          </section>
        )}
        <Checkbox
          checked={form.isSellable}
          onChange={(e) => set('isSellable', e.target.checked)}
          label="Sellable"
        />
        <div className="bss-form-pair">
          <label>
            Valid from
            <DateField value={form.validFrom} onChange={(e) => set('validFrom', e.target.value)} />
          </label>
          <label>
            Valid to (empty = open-ended)
            <DateField value={form.validTo} onChange={(e) => set('validTo', e.target.value)} />
          </label>
        </div>
        <fieldset aria-label="Categories">
          <legend>Categories</legend>
          {categories.status === 'loading' && <Note tone="info">Loading…</Note>}
          {categories.status === 'error' && <Note tone="negative">{categories.error.message}</Note>}
          {categories.status === 'ok' && categories.data.length === 0 && (
            <Note tone="info">No categories yet.</Note>
          )}
          {categories.status === 'ok' &&
            categories.data.map((c) => (
              <div key={c.id}>
                <Checkbox
                  checked={form.categoryIds.includes(c.id)}
                  onChange={() => toggle(c.id)}
                  label={c.name}
                />
              </div>
            ))}
        </fieldset>
      </div>
    </Dialog>
  );
}

// --- a price of the offering ---

export function PriceModal({
  priceId,
  onClose,
  onChanged,
}: {
  priceId: string;
  onClose: () => void;
  onChanged: (message: string) => void;
}) {
  const price = useResource(`price:${priceId}`, (signal) => loadPriceDetail(priceId, signal));
  if (price.status !== 'ok') {
    return (
      <Dialog
        onSubmit={submitDialogPrimary}
        title="Price"
        size="M"
        onClose={onClose}
        ui="ui.catalog.priceDetail"
        footer={<Button onClick={onClose}>Close</Button>}
      >
        <div className="bss-modal-body">
          {price.status === 'loading' ? (
            <Note tone="info">Loading…</Note>
          ) : (
            <Note tone="negative">{price.error.message}</Note>
          )}
        </div>
      </Dialog>
    );
  }
  return <PriceBody price={price.data} onClose={onClose} onChanged={onChanged} />;
}

function PriceBody({
  price,
  onClose,
  onChanged,
}: {
  price: PriceDetail;
  onClose: () => void;
  onChanged: (message: string) => void;
}) {
  const context = useSystemContext();
  const tomorrow = addDays(context.businessDate, 1);
  const [form, setForm] = useState<PriceEditFields>({
    name: price.name,
    description: price.description ?? '',
    amount:
      price.percentage !== null
        ? price.percentage.toFixed(2)
        : price.cents === null
          ? ''
          : (price.cents / 100).toFixed(2),
  });
  // a percentage discount (docs/decisions/catalog.md, "Percentage discounts"): its field is
  // the percentage, and the price it alters is shown beside it
  const percentage = price.percentage !== null;
  const altered = useResource(`altered:${price.id}:${price.relyOn.join(',')}`, (signal) =>
    Promise.all(price.relyOn.map((id) => loadPriceDetail(id, signal))),
  );
  const [endDay, setEndDay] = useState(tomorrow);
  const [ending, setEnding] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [hint, setHint] = useState(false);
  const set = (key: keyof PriceEditFields) => (value: string) =>
    setForm((f) => ({ ...f, [key]: value }));

  const parsed = form.amount.trim() ? parseAmount(form.amount) : null;
  const amount =
    parsed !== null && parsed !== '0.00' && (!percentage || Number(parsed) <= 100) ? parsed : null;
  const change = priceChanges(price, form, amount);
  let error: string | null = null;
  if (form.name.trim() === '') error = 'Name is required';
  else if (form.amount.trim() && amount === null)
    error = percentage
      ? 'Percentage must be more than 0 and at most 100, with at most 2 decimals'
      : 'Price must be a positive number';
  const ready = error === null && change !== null;
  const endError = endDay < tomorrow ? `The price can end ${tomorrow} at the earliest` : null;

  async function run(action: () => Promise<string>, charge = false) {
    setBusy(true);
    setProblem(null);
    setHint(false);
    try {
      onChanged(await action());
    } catch (failure) {
      setProblem(explain(failure));
      setHint(charge && failure instanceof ApiError && failure.status === 409);
      setEnding(false);
      setDeleting(false);
    } finally {
      setBusy(false);
    }
  }

  const save = () =>
    run(
      async () => {
        if (change === null) throw new Error('nothing changed');
        await patchPrice(price.id, change);
        return `Price ${form.name.trim()} saved`;
      },
      change?.amount != null || change?.body.percentage !== undefined,
    );
  const end = () =>
    run(async () => {
      await endPrice(price, endDay, context.timeZone);
      return `Price ${price.name} ends on ${endDay}`;
    });
  const remove = () =>
    run(async () => {
      await deletePrice(price.id);
      return `Price ${price.name} deleted`;
    });

  const message = problem ?? error ?? (ending ? endError : null);
  // a multi-line tier: its N is fixed, so a new N is a new tier (docs/decisions/prepaid.md)
  const tier = price.priceType === 'discount' && price.unitOfMeasure?.units === 'lines';
  return (
    <Dialog
      onSubmit={ending || deleting ? undefined : submitDialogPrimary}
      title={price.name}
      context={price.priceType ?? undefined}
      size="M"
      onClose={onClose}
      ui="ui.catalog.priceDetail"
      footer={
        <>
          {message !== null && (
            <Note tone="negative" className="footer-push">
              {message}
              {hint &&
                (percentage
                  ? ' This discount has priced a charge: end it and add a new discount.'
                  : ' Use Change price in the offering to replace the price of a live offering.')}
            </Note>
          )}
          {deleting ? (
            <span className="bss-confirm">
              <span className="ask">Delete this price?</span>
              <Button variant="danger" small disabled={busy} onClick={() => void remove()}>
                Yes
              </Button>
              <Button small disabled={busy} onClick={() => setDeleting(false)}>
                No
              </Button>
            </span>
          ) : (
            <Button
              variant="quiet"
              tone="negative"
              data-ui="ui.catalog.deletePrice"
              onClick={() => setDeleting(true)}
            >
              Delete
            </Button>
          )}
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            data-ui="ui.catalog.editPrice"
            disabled={!ready || busy}
            onClick={() => void save()}
          >
            Save
          </Button>
        </>
      }
    >
      <div className="bss-modal-body bss-form">
        <dl className="bss-details">
          {percentage && (
            <>
              <dt>Discount</dt>
              <dd className="num" data-ui="ui.catalog.percentageDiscounts.percentage">
                {percentText(price.percentage ?? 0)}% off
              </dd>
              <dt>Discounted price</dt>
              <dd className="num" data-ui="ui.catalog.percentageDiscounts.alters">
                {altered.status === 'loading' && <span className="bss-secondary">Loading…</span>}
                {altered.status === 'error' && <Note tone="negative">{altered.error.message}</Note>}
                {altered.status === 'ok' && altered.data.length === 0 && (
                  <span className="bss-secondary">named by a recurring price (discountedBy)</span>
                )}
                {altered.status === 'ok' &&
                  altered.data.map((r) => (
                    <div key={r.id}>
                      {r.name} · {r.cents === null ? '—' : formatCents(r.cents)} {r.currency ?? ''}{' '}
                      / {r.interval}
                    </div>
                  ))}
              </dd>
              <dt>Changes</dt>
              <dd data-ui="ui.catalog.percentageDiscounts.frozen">
                Frozen once it has priced a charge: the server then refuses a change of its
                percentage or link (409). End it and add a new discount.
              </dd>
            </>
          )}
          {!percentage && (
            <>
              <dt>Charge</dt>
              <dd className="num">
                {tier ? '−' : ''}
                {price.cents === null ? '—' : formatCents(price.cents)} {price.currency ?? ''}
                {tier ? ' per line' : ''} /{' '}
                {price.priceType === 'usage'
                  ? `${price.unitOfMeasure?.amount ?? 1} ${price.unitOfMeasure?.units ?? ''}`
                  : price.interval}
              </dd>
            </>
          )}
          {tier && (
            <>
              <dt>Minimum lines</dt>
              <dd className="num" data-ui="ui.catalog.multiLineTiers.lines">
                {price.unitOfMeasure?.amount ?? '—'} live plan lines
              </dd>
            </>
          )}
          {price.priceType === 'usage' && (
            <>
              <dt>Rounding unit</dt>
              <dd className="num" data-ui="ui.catalog.usageUnit">
                {price.unitOfMeasure?.amount ?? 1} {price.unitOfMeasure?.units ?? ''}
              </dd>
              <dt>Zone</dt>
              <dd data-ui="ui.catalog.usageZone">{ZONE_LABEL[price.zone]}</dd>
            </>
          )}
          <dt>Validity</dt>
          <dd className="num">
            {price.validFrom === null
              ? 'any time'
              : businessDate(price.validFrom, context.timeZone)}{' '}
            –{' '}
            {price.validTo === null
              ? 'open-ended'
              : `ends ${businessDate(price.validTo, context.timeZone)}`}
          </dd>
        </dl>
        <label>
          Name
          <TextInput value={form.name} onChange={(e) => set('name')(e.target.value)} />
        </label>
        <label>
          Description
          <TextInput
            value={form.description}
            onChange={(e) => set('description')(e.target.value)}
          />
        </label>
        <label>
          {percentage
            ? 'Percentage off, %'
            : `${
                price.priceType === 'usage'
                  ? 'Price per block'
                  : tier
                    ? 'Price (amount off per line)'
                    : 'Price'
              }, ${price.currency ?? ''}`}
          <TextInput
            mono
            inputMode="decimal"
            value={form.amount}
            onChange={(e) => set('amount')(e.target.value)}
          />
          {!percentage && (
            <span className="bss-secondary">
              The server refuses a charge change once the offering was ordered.
            </span>
          )}
        </label>
        {price.validTo === null &&
          (ending ? (
            <div className="bss-confirm">
              <DateField
                aria-label="Price ends on"
                min={tomorrow}
                value={endDay}
                onChange={(e) => setEndDay(e.target.value)}
              />
              <Button
                variant="danger"
                small
                disabled={busy || endError !== null}
                onClick={() => void end()}
              >
                End on this date
              </Button>
              <Button small disabled={busy} onClick={() => setEnding(false)}>
                No
              </Button>
            </div>
          ) : (
            <div>
              <Button data-ui="ui.catalog.endPrice" onClick={() => setEnding(true)}>
                End price
              </Button>
            </div>
          ))}
        <ChangeHistory
          resource="productOfferingPrice"
          id={price.id}
          narrow
          note="Change price is not recorded here."
        />
      </div>
    </Dialog>
  );
}
