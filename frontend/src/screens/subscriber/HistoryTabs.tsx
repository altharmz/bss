import type { ReactNode } from 'react';
import type { Account, Charge, Transaction } from '../../api/accounts';
import type { ResourceWithRetry } from '../../api/useResource';
import { lastDay } from '../../format/dates';
import { eventTypeLabel, paymentMethodLabel } from '../../format/labels';
import { toCents } from '../../format/money';
import { Amount } from '../../ui/Amount';
import { Panel, TabPanel } from '../../ui/kit';
import { ListState } from '../../ui/states';
import { TableHead, TableRow, type Column } from '../../ui/Table';

// The subscriber card's Charges and Transactions tabs, and the movement labels the Overview's
// Recent activity shares with them.

// A first column carries the 24 px outer padding: 108 px fits a mono date without touching
// the next column (R16).
const CHARGE_COLUMNS: Column[] = [
  { key: 'date', label: 'Date', width: '108px', mono: true },
  { key: 'period', label: 'Period', width: '1fr' },
  { key: 'days', label: 'Days', width: '84px', mono: true },
  { key: 'amount', label: 'Amount', width: '110px', align: 'right', mono: true },
];
const TX_COLUMNS: Column[] = [
  { key: 'date', label: 'Date', width: '108px', mono: true },
  { key: 'type', label: 'Type', width: '1fr' },
  { key: 'amount', label: 'Amount', width: '116px', align: 'right', mono: true },
  { key: 'after', label: 'Balance after', width: '140px', align: 'right', mono: true },
];

/** A payment's note is its payment method code ("cash"): show the method label. */
export function movementNote(type: string, note: string): string {
  return type === 'payment' ? paymentMethodLabel(note) : note;
}

export const TYPE_LABEL: Record<string, string> = {
  charge: 'Charge',
  refund: 'Refund',
  payment: 'Payment',
  payout: 'Refund paid out',
  adjustment: 'Adjustment',
  reversal: 'Reversal',
  transferIn: 'Transfer in',
  transferOut: 'Transfer out',
};

export function History({
  account,
  charges,
  transactions,
  tab,
}: {
  tab: string;
  account: Account;
  charges: ResourceWithRetry<Charge[]>;
  transactions: ResourceWithRetry<Transaction[]>;
}) {
  return (
    <>
      <div hidden={tab !== 'charges'}>
        <TabPanel id="subscriber" value="charges">
          <section data-ui="ui.subscriber.charges">
            <Panel
              table="Charge history"
              title="Charge history"
              subtitle={eventTypeLabel('AppliedCustomerBillingRate')}
            >
              <TableHead columns={CHARGE_COLUMNS} />
              <SimpleList
                resource={charges}
                columns={CHARGE_COLUMNS}
                errorTitle="Failed to load charges"
                empty={{ title: 'No charges', text: 'Charges appear after the first billing run.' }}
                render={(c) => ({
                  date: c.runDate,
                  period: (
                    <div>
                      <span className="num">
                        {c.period.start} – {lastDay(c.period.end)}
                      </span>
                      <div className="bss-secondary">
                        {c.productOffering?.name ?? 'Transfer fee'}
                      </div>
                    </div>
                  ),
                  days: c.prorated ? (
                    <span className="bss-prorated">
                      {c.billableDays} of {c.periodDays}
                    </span>
                  ) : (
                    <span className="bss-dash">—</span>
                  ),
                  amount: <Amount cents={toCents(c.amount.value)} />,
                })}
              />
            </Panel>
          </section>
        </TabPanel>
      </div>
      <div hidden={tab !== 'transactions'}>
        <TabPanel id="subscriber" value="transactions">
          <section data-ui="ui.subscriber.transactions">
            <Panel
              table="Transaction history"
              title="Transaction history"
              subtitle={account.currency}
            >
              <TableHead columns={TX_COLUMNS} />
              <SimpleList
                resource={transactions}
                columns={TX_COLUMNS}
                errorTitle="Failed to load transactions"
                empty={{
                  title: 'No transactions',
                  text: 'No payments or charges on this account.',
                }}
                keyOf={(t) => `${t.type}:${t.id}`}
                render={(t) => ({
                  date: t.date,
                  type: (
                    <div>
                      {TYPE_LABEL[t.type] ?? t.type}
                      <div className="bss-secondary">{movementNote(t.type, t.note)}</div>
                    </div>
                  ),
                  amount: (
                    <span className="amount-strong">
                      <Amount cents={toCents(t.amount.value)} signed />
                    </span>
                  ),
                  after: <Amount cents={toCents(t.balanceAfter.value)} />,
                })}
              />
            </Panel>
          </section>
        </TabPanel>
      </div>
    </>
  );
}

function SimpleList<T extends { id: string }>({
  resource,
  columns,
  errorTitle,
  empty,
  render,
  keyOf = (row) => row.id,
}: {
  keyOf?: (row: T) => string;
  resource: ResourceWithRetry<T[]>;
  columns: Column[];
  errorTitle: string;
  empty: { title: string; text: string };
  render: (row: T) => Record<string, ReactNode>;
}) {
  return (
    <ListState
      resource={resource}
      columns={columns}
      errorTitle={errorTitle}
      empty={empty}
      count={(data) => data.length}
      rows={(data) => data}
      onResetFilters={() => {}}
    >
      {(rows) =>
        rows.map((row) => <TableRow key={keyOf(row)} columns={columns} cells={render(row)} />)
      }
    </ListState>
  );
}
