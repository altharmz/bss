import { useState } from 'react';
import type { Account, AccountProduct } from '../../api/accounts';
import { explain } from '../../api/client';
import type { PendingOrder } from '../../api/commands';
import { e911Text } from '../../api/e911';
import { undoDeactivation, undoPendingChange } from '../../api/orders';
import { useSystemContext } from '../../app/context';
import { hrefOf, Link } from '../../app/router';
import { plural } from '../../format/labels';
import { formatCents, toCents } from '../../format/money';
import { Amount } from '../../ui/Amount';
import { Button, Menu, StatusPill } from '../../ui/kit';
import { Note } from '../../ui/Note';
import { TableRow, type Column } from '../../ui/Table';
import { E911Line } from '../E911Address';
import {
  offeredChanges,
  ProductActionsMenu,
  productMenuExtra,
  type ProductAction,
} from '../ProductActions';
import { LivePasses, PlanFacts, RenewalHistory } from '../PrepaidPlans';

// One row of the subscriber card's Active products table: the product, its line identities,
// its status and dates, its price and its action menu, then its pending changes with Undo.

export const PRODUCT_COLUMNS: Column[] = [
  { key: 'offering', label: 'Product', width: 'minmax(0, 1fr)' },
  // the line's number, IMSI and SIM live today (#456): 15 mono digits, a 19-20 digit ICCID
  { key: 'number', label: 'Number', width: '176px', mono: true },
  { key: 'status', label: 'Status', width: '100px' },
  { key: 'activated', label: 'Since', width: '92px', mono: true },
  // a large amount and "/ mo" (#617)
  { key: 'price', label: 'Price', width: '164px', align: 'right', mono: true },
  // the 32 px menu trigger after 12 px of cell padding (#617)
  { key: 'actions', label: 'Actions', width: '44px', kind: 'actions' },
];

function statusNote(product: AccountProduct): { status: string; label: string } | null {
  switch (product.status) {
    case 'active':
      return null;
    // one short word: a dated label ran out of the 100 px Status column (#617); the start
    // and end dates are in the Since cell
    case 'created':
    case 'pendingActive':
      return { status: product.status, label: 'Pending' };
    case 'pendingTerminate':
      return { status: product.status, label: 'Ending' };
    default:
      return { status: product.status, label: product.status };
  }
}

/** The line's number, IMSI and SIM live today (#456); "—" for a product with none. */
export function LineIdentities({ product }: { product: AccountProduct }) {
  const { msisdn, imsi, iccid } = product;
  if (msisdn === null && imsi === null) return <span className="bss-dash">—</span>;
  return (
    <div data-ui="ui.subscriber.productNumber">
      <div className="ellipsis">{msisdn ?? <span className="bss-dash">—</span>}</div>
      {imsi !== null && (
        <div className="bss-secondary ellipsis" title={`IMSI ${imsi}`}>
          IMSI {imsi}
        </div>
      )}
      {iccid !== null && (
        <div className="bss-secondary ellipsis" title={`SIM (ICCID) ${iccid}`}>
          SIM {iccid}
        </div>
      )}
    </div>
  );
}

export function ProductRow({
  account,
  product,
  siblings,
  onDone,
  onTopUp,
  onPick,
  onNumber,
  onTransferPin,
  onDevice,
  onE911,
  onBuyAddOn,
}: {
  account: Account;
  product: AccountProduct;
  /** the account's products, for a plan's live passes */
  siblings: AccountProduct[];
  onDone: (message: string, accepted?: PendingOrder) => void;
  onTopUp: (amount: string) => void;
  onPick: (change: ProductAction, immediate: boolean) => void;
  onNumber: () => void;
  onTransferPin: () => void;
  onDevice: () => void;
  onE911: () => void;
  onBuyAddOn: () => void;
}) {
  const context = useSystemContext();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const note = statusNote(product);
  const ending = product.status === 'pendingTerminate';
  const name = product.productOffering.name;
  // a bundle's member (issue 531): it follows its bundle, which is listed right above it
  const member = product.bundleProduct != null;
  const bundle = member ? siblings.find((p) => p.id === product.bundleProduct?.id) : undefined;
  const memberCount = siblings.filter((p) => p.bundleProduct?.id === product.id).length;

  async function undo() {
    setBusy(true);
    setProblem(null);
    try {
      await undoDeactivation(product.id);
      onDone(`${name} stays active: the deactivation was cancelled`);
    } catch (error) {
      setProblem(explain(error));
    } finally {
      setBusy(false);
    }
  }

  async function undoChange(orderId: string) {
    setBusy(true);
    setProblem(null);
    try {
      await undoPendingChange(orderId);
      onDone(
        `${name}: the ${product.undoableStatusChange ? 'status' : 'pending'} change was cancelled`,
      );
    } catch (error) {
      setProblem(explain(error));
    } finally {
      setBusy(false);
    }
  }

  const fundingWait =
    account.ratingType === 'prepaid' &&
    product.status === 'suspended' &&
    product.suspensionCause === 'funding' &&
    product.needs_topup
      ? product.needs_topup
      : null;
  const code = [product.productOffering.code, product.productSpecification?.name]
    .filter(Boolean)
    .join(' · ');
  return (
    <div className="bss-product-row">
      <TableRow
        columns={PRODUCT_COLUMNS}
        density="compact"
        cells={{
          offering: (
            <div>
              <Link
                className="bss-name bss-link"
                data-ui="ui.subscriber.productLink"
                href={hrefOf({ name: 'product', productId: product.id })}
              >
                {name}
              </Link>
              <div className="bss-code">{code}</div>
              {member && (
                <div className="bss-secondary" data-ui="ui.subscriber.bundleMember">
                  Part of {bundle?.productOffering.name ?? 'a bundle'}: suspended, resumed and
                  deactivated with it
                </div>
              )}
              {memberCount > 0 && (
                <div className="bss-secondary" data-ui="ui.subscriber.bundle">
                  Bundle of {plural(memberCount, 'member')}: its actions include them
                </div>
              )}
              <PlanFacts product={product} />
              <E911Line product={product} prepaid={account.ratingType === 'prepaid'} />
              {account.ratingType === 'postpaid' && product.onNetwork === false && (
                <div className="bss-secondary" data-ui="ui.subscriber.notOnNetwork">
                  Not on the network: changes apply in the BSS only
                </div>
              )}
              <LivePasses plan={product} products={siblings} today={context.businessDate} />
              {product.lifecycle && (
                <div className="bss-secondary" data-ui="ui.subscriber.productLifecycle">
                  Lifecycle: {product.lifecycle.state}
                  {product.lifecycle.nextTransition && (
                    <span>
                      {' '}
                      ·{' '}
                      {product.lifecycle.nextTransition.action === 'suspend'
                        ? 'Suspend'
                        : 'Deactivate'}{' '}
                      on {product.lifecycle.nextTransition.date}
                    </span>
                  )}
                </div>
              )}
              {product.suspensionCause === 'lifecycle' && (
                <div className="bss-secondary" data-ui="ui.subscriber.lifecycleSuspension">
                  Suspension: lifecycle
                </div>
              )}
              {fundingWait !== null && (
                <div className="bss-secondary">
                  Waiting for funds: short {formatCents(toCents(fundingWait.shortfall))}
                </div>
              )}
              {problem !== null && <Note tone="negative">{problem}</Note>}
              <RenewalHistory product={product} />
            </div>
          ),
          number: <LineIdentities product={product} />,
          status: (
            <StatusPill
              kind="product"
              status={product.status}
              {...(note ? { label: note.label } : {})}
            />
          ),
          activated: (
            <>
              {product.startDate > context.businessDate ? (
                // a caption like "Next charge": "Starts" and the date take two lines in
                // the 92 px column (#617)
                <span className="subscriber-product-next">
                  Starts <span>{product.startDate}</span>
                </span>
              ) : (
                <span>{product.startDate}</span>
              )}
              {product.nextChargeDate !== null && (
                <span className="subscriber-product-next">
                  Next charge <span>{product.nextChargeDate}</span>
                </span>
              )}
              {ending && product.terminationDate != null && (
                <span className="subscriber-product-next">
                  Ends <span>{product.terminationDate}</span>
                </span>
              )}
            </>
          ),
          price:
            product.price === null ? (
              <span className="bss-dash">—</span>
            ) : (
              <>
                <Amount cents={toCents(product.price.value)} currency={product.price.unit} />{' '}
                <span className="bss-secondary">/ {product.recurringChargePeriod ?? 'mo'}</span>
              </>
            ),
          actions: !ending ? (
            <ProductActionsMenu
              undoable={member ? null : product.undoableStatusChange}
              busy={busy}
              onUndo={() => {
                if (product.undoableStatusChange)
                  void undoChange(product.undoableStatusChange.productOrder.id);
              }}
              items={offeredChanges(product, account.ratingType)}
              onPick={(change) => onPick(change, false)}
              extra={productMenuExtra(product, account.ratingType, context.businessDate, {
                onNumber,
                onTransferPin,
                onDevice,
                onE911,
                onBuyAddOn,
                onTopUp,
                onDeactivate: () => onPick('end', true),
              })}
            />
          ) : (
            <Menu
              label="Subscriber number"
              items={[{ label: 'Subscriber number', onClick: onNumber }]}
            />
          ),
        }}
      />
      {ending && (
        <div className="subscriber-pending-change" role="row">
          <span className="subscriber-pending-label">Pending change</span>
          <span>Ends on {product.terminationDate}</span>
          <Button
            small
            disabled={busy}
            data-ui="ui.subscriber.undoDeactivation"
            onClick={() => void undo()}
          >
            Undo deactivation
          </Button>
        </div>
      )}
      {product.pendingChanges.map((c) => (
        <div
          key={c.productOrder.id}
          className="subscriber-pending-change"
          role="row"
          data-ui="ui.subscriber.pendingChange"
        >
          <span className="subscriber-pending-label">Pending change</span>
          <span>
            {c.kind === 'status'
              ? c.status === 'suspended'
                ? `Suspends on ${c.date}`
                : `Resumes on ${c.date}`
              : c.kind === 'e911'
                ? `E911 address changes to ${
                    c.e911Address ? e911Text(c.e911Address) : 'a new address'
                  } when the network confirms`
                : `Changes to ${c.productOffering?.name ?? 'another offering'} on ${c.date}${
                    account.ratingType === 'prepaid' && c.date < context.businessDate
                      ? ' (waits for funds)'
                      : ''
                  }`}
          </span>{' '}
          <Button
            small
            disabled={busy}
            data-ui="ui.subscriber.undoChange"
            onClick={() => void undoChange(c.productOrder.id)}
          >
            Undo
          </Button>
        </div>
      ))}
    </div>
  );
}
