import type { ReactNode } from 'react';
import type { Account, AccountProduct, Transaction } from '../../api/accounts';
import type { ResourceWithRetry } from '../../api/useResource';
import { toCents } from '../../format/money';
import { Amount } from '../../ui/Amount';
import { Panel, useToast } from '../../ui/kit';
import { ErrorBlock, ListState } from '../../ui/states';
import { TableHead } from '../../ui/Table';
import { bundleOrder } from '../ProductActions';
import { SubscriberOrders } from '../SubscriberOrders';
import { watch, type Watched } from '../watched';
import type { CardDialogState } from './Dialogs';
import { movementNote, TYPE_LABEL } from './HistoryTabs';
import { PRODUCT_COLUMNS, ProductRow } from './ProductRow';

// The subscriber card's Overview tab: open orders and the active products, what is in
// progress, and a rail with the latest movements.

export function OverviewTab({
  account,
  version,
  products,
  transactions,
  canAdd,
  addButton,
  dialogs,
  reload,
  onWatch,
  progress,
  onAllTransactions,
}: {
  account: Account;
  version: number;
  products: ResourceWithRetry<AccountProduct[]>;
  transactions: ResourceWithRetry<Transaction[]>;
  canAdd: boolean;
  addButton: ReactNode;
  dialogs: CardDialogState;
  reload: () => void;
  onWatch: (watched: Watched) => void;
  progress: (onTopUp: (amount: string) => void) => ReactNode;
  onAllTransactions: () => void;
}) {
  const toast = useToast();
  return (
    <div className="subscriber-overview">
      <div className="subscriber-overview-main">
        <SubscriberOrders
          account={account}
          version={version}
          onChanged={reload}
          onWatch={(id, label) => onWatch(watch('order', id, label))}
        />
        <Panel
          table="Active products"
          title="Active products"
          right={
            products.status === 'ok' ? (
              <span className="bss-panel-count">{products.data.length}</span>
            ) : undefined
          }
        >
          <TableHead
            columns={PRODUCT_COLUMNS.map((column) =>
              column.key === 'price' ? { ...column, label: `Price ${account.currency}` } : column,
            )}
            density="compact"
          />
          <ListState
            resource={products}
            columns={PRODUCT_COLUMNS}
            errorTitle="Failed to load products"
            empty={{
              title: 'No active products',
              text: 'Add an offering from the catalog to start charging.',
              ...(canAdd ? { action: addButton } : {}),
            }}
            count={(data) => data.length}
            rows={(data) => bundleOrder(data)}
            onResetFilters={() => {}}
          >
            {(rows) =>
              rows.map((product) => (
                <ProductRow
                  key={product.id}
                  account={account}
                  product={product}
                  siblings={rows}
                  onNumber={() => dialogs.setNumberProduct(product.id)}
                  onTransferPin={() => dialogs.setPinProduct(product.id)}
                  onDevice={() => dialogs.setDeviceProduct(product)}
                  onE911={() => dialogs.setE911Product(product)}
                  onBuyAddOn={() => dialogs.setAddOnFor(product)}
                  onPick={(change, immediate) =>
                    dialogs.setProductDialog({ product, change, immediate })
                  }
                  onTopUp={(amount) => dialogs.openMoney('topup', amount)}
                  onDone={(message, accepted) => {
                    toast(message);
                    if (accepted?.id) onWatch(watch('order', accepted.id, accepted.label));
                    reload();
                  }}
                />
              ))
            }
          </ListState>
        </Panel>
        {progress((amount) => dialogs.openMoney('topup', amount))}
      </div>
      <aside
        className="subscriber-overview-rail"
        data-ui="ui.subscriber.activity"
        aria-labelledby="subscriber-activity-title"
      >
        <div className="subscriber-activity-heading">
          <h2 id="subscriber-activity-title">Recent activity</h2>
          <a
            className="bss-link"
            href="#transactions"
            onClick={(event) => {
              event.preventDefault();
              onAllTransactions();
            }}
          >
            All transactions
          </a>
        </div>
        {transactions.status === 'loading' && <p className="bss-secondary">Loading movements…</p>}
        {transactions.status === 'error' && (
          <ErrorBlock
            title="Failed to load movements"
            error={transactions.error}
            onRetry={transactions.retry}
          />
        )}
        {transactions.status === 'ok' &&
          (transactions.data.length === 0 ? (
            <p className="subscriber-activity-empty">No movements yet.</p>
          ) : (
            <ol className="subscriber-activity-list">
              {transactions.data.slice(0, 8).map((movement) => (
                <li key={`${movement.type}:${movement.id}`}>
                  <span className="subscriber-activity-description">
                    {movementNote(movement.type, movement.note)}{' '}
                    <span className="subscriber-activity-type">
                      {TYPE_LABEL[movement.type] ?? movement.type}
                    </span>
                  </span>
                  <span className="subscriber-activity-amount">
                    <Amount signed cents={toCents(movement.amount.value)} />
                  </span>
                  <span className="subscriber-activity-date">{movement.date}</span>
                  <span className="subscriber-activity-after">
                    <Amount cents={toCents(movement.balanceAfter.value)} />
                  </span>
                </li>
              ))}
            </ol>
          ))}
        {account.ratingType === 'prepaid' && (
          <p className="subscriber-activity-footnote">
            Ledger balance after each movement. Holds change Reserved, not Ledger.
          </p>
        )}
      </aside>
    </div>
  );
}
