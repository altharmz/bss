import type { ReactNode } from 'react';
import type { Account, AccountProduct } from '../../api/accounts';
import type { AccountSettlement } from '../../api/bills';
import type { PrepaidBalance } from '../../api/prepaid';
import type { ResourceWithRetry } from '../../api/useResource';
import { Link } from '../../app/router';
import { nextCycleDate } from '../../format/dates';
import { plural } from '../../format/labels';
import { formatCents, toCents } from '../../format/money';
import { Amount } from '../../ui/Amount';
import { Button, MoneyStrip } from '../../ui/kit';
import { Note } from '../../ui/Note';
import type { CardDialogState } from './Dialogs';

// The subscriber card's money strip under the header: the prepaid ledger, holds, paid-through
// date and shortfall, or the postpaid balance, credit limit, cycle and dues; with its actions.

export function DueOnBills({ settlement }: { settlement: AccountSettlement | null }) {
  return (
    <>{settlement === null ? '…' : <Amount cents={toCents(settlement.outstanding.value)} />}</>
  );
}

export function DueCaption({ settlement }: { settlement: AccountSettlement | null }) {
  return settlement !== null && settlement.overdue.count > 0 ? (
    <span className="subscriber-overdue">
      {settlement.overdue.count} overdue · {formatCents(toCents(settlement.overdue.amount.value))}
    </span>
  ) : settlement !== null && settlement.onHold.count > 0 ? (
    <>{settlement.onHold.count} on hold</>
  ) : null;
}

const CAUSE_LABEL: Record<string, string> = {
  funding: 'funding ran out',
  manual: 'suspended by the operator',
  account: 'the account is not active',
};

export function SubscriberMoneyStrip({
  account,
  today,
  settlement,
  balance,
  products,
  actions,
}: {
  account: Account;
  today: string;
  settlement: AccountSettlement | null;
  balance: ResourceWithRetry<PrepaidBalance | null>;
  products: ResourceWithRetry<AccountProduct[]>;
  actions: ReactNode;
}) {
  const figures = balance.status === 'ok' ? balance.data : null;
  const rows = products.status === 'ok' ? products.data : null;
  const dates = (rows ?? []).flatMap((p) => (p.paidThrough ? [p.paidThrough] : [])).sort();
  const paid = dates[0];
  const days = paid ? Math.round((Date.parse(paid) - Date.parse(today)) / 86400000) : null;
  const short = (rows ?? []).filter((p) => p.needs_topup);
  const worst = short.reduce<AccountProduct | null>(
    (best, p) =>
      best === null ||
      toCents(p.needs_topup?.shortfall ?? 0) > toCents(best.needs_topup?.shortfall ?? 0)
        ? p
        : best,
    null,
  );
  const causes = [
    ...new Set((rows ?? []).flatMap((p) => (p.suspensionCause ? [p.suspensionCause] : []))),
  ];
  const value = (cents: number | undefined) =>
    balance.status === 'error' ? '—' : cents === undefined ? '…' : <Amount cents={cents} />;
  const over =
    account.creditLimitCents !== null && account.balanceCents < -account.creditLimitCents
      ? -account.balanceCents - account.creditLimitCents
      : 0;
  return (
    <div className="subscriber-money" data-ui="ui.subscriber.moneyStrip">
      <MoneyStrip
        actions={actions}
        operators={account.ratingType === 'prepaid' ? ['−', '='] : []}
        divider={account.ratingType === 'prepaid' ? [3] : [1]}
        figures={
          account.ratingType === 'prepaid'
            ? [
                {
                  label: 'Ledger',
                  value: <Amount cents={account.balanceCents} />,
                  emphasis: 'figure',
                  sub: account.balanceCents < 0 ? 'Below zero' : undefined,
                },
                {
                  label: 'Reserved',
                  ui: 'ui.subscriber.prepaid.reserved',
                  value: value(figures?.reservedCents),
                  emphasis: 'figure',
                  sub: 'holds not spent yet',
                },
                {
                  label: 'Available',
                  ui: 'ui.subscriber.prepaid.available',
                  value: value(figures?.availableCents),
                  emphasis: 'answer',
                  sub: 'ledger less holds',
                },
                {
                  label: 'Paid through',
                  ui: 'ui.subscriber.prepaid.paidThrough',
                  value: rows === null ? '…' : (paid ?? '—'),
                  sub: (
                    <>
                      {days === null
                        ? null
                        : days >= 0
                          ? `in ${plural(days, 'day')}`
                          : `${plural(-days, 'day')} ago`}
                      <div>earliest of its products, service ends here</div>
                    </>
                  ),
                },
                {
                  label: 'Shortfall',
                  ui: 'ui.subscriber.prepaid.shortfall',
                  value: (
                    <>
                      {rows === null ? (
                        '…'
                      ) : worst?.needs_topup ? (
                        <Amount cents={toCents(worst.needs_topup.shortfall)} />
                      ) : (
                        '—'
                      )}
                    </>
                  ),
                  tone: worst ? 'negative' : 'muted',
                  sub: (
                    <>
                      {worst?.needs_topup ? (
                        <>
                          renewal needs {formatCents(toCents(worst.needs_topup.required))},
                          available {formatCents(toCents(worst.needs_topup.available))}
                          {short.length > 1 ? ` · ${plural(short.length, 'product')}` : ''}
                        </>
                      ) : rows === null ? null : (
                        'none'
                      )}
                      {causes.length > 0 && (
                        <div>Suspension: {causes.map((c) => CAUSE_LABEL[c] ?? c).join(', ')}</div>
                      )}
                      <div>
                        <Link
                          className="bss-link"
                          data-ui="ui.subscriber.prepaid.commands"
                          href={`/prepaid-commands?account=${account.id}`}
                        >
                          Commands
                        </Link>
                      </div>
                    </>
                  ),
                },
              ]
            : [
                {
                  label: 'Balance',
                  value: <Amount cents={account.balanceCents} />,
                  emphasis: 'answer',
                  sub: account.balanceCents < 0 ? 'In arrears' : undefined,
                },
                {
                  label: 'Credit limit',
                  value:
                    account.creditLimitCents === null ? (
                      '—'
                    ) : (
                      <Amount cents={account.creditLimitCents} />
                    ),
                  sub:
                    over > 0 ? (
                      <span className="subscriber-over-limit">Over by {formatCents(over)}</span>
                    ) : undefined,
                },
                {
                  label: 'Cycle day',
                  value: `Day ${account.cycleDay}`,
                  sub: `next bill ${nextCycleDate(today, account.cycleDay)}`,
                },
                {
                  label: 'Due on bills',
                  value: <DueOnBills settlement={settlement} />,
                  sub: <DueCaption settlement={settlement} />,
                },
              ]
        }
      />
      {account.ratingType === 'prepaid' && balance.status === 'error' && (
        <Note tone="negative">
          Failed to load the prepaid balance ({balance.error.message}).{' '}
          <button type="button" className="bss-link" onClick={balance.retry}>
            Retry
          </button>
        </Note>
      )}
    </div>
  );
}

/** The money strip's buttons: Top up, Adjust, Hold, Transfer and Record payment on a prepaid
 * account, Record payment on a postpaid one. */
export function MoneyActions({
  account,
  balance,
  billsLoaded,
  transferWatched,
  dialogs,
}: {
  account: Account;
  balance: ResourceWithRetry<PrepaidBalance | null>;
  billsLoaded: boolean;
  transferWatched: boolean;
  dialogs: CardDialogState;
}) {
  const noBalance = balance.status !== 'ok' || balance.data === null;
  return account.ratingType === 'prepaid' ? (
    <>
      <Button variant="primary" onClick={() => dialogs.openMoney('topup')} disabled={noBalance}>
        Top up
      </Button>
      <Button onClick={() => dialogs.openMoney('adjust')} disabled={noBalance}>
        Adjust
      </Button>
      <Button onClick={() => dialogs.openMoney('hold')} disabled={noBalance}>
        Hold
      </Button>
      <Button onClick={() => dialogs.setTransferring(true)} disabled={noBalance || transferWatched}>
        Transfer
      </Button>
      <Button onClick={() => dialogs.setPaying(true)} disabled={!billsLoaded}>
        Record payment
      </Button>
    </>
  ) : (
    <Button variant="primary" onClick={() => dialogs.setPaying(true)} disabled={!billsLoaded}>
      Record payment
    </Button>
  );
}
