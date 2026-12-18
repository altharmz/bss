import { useCallback, useEffect, useState, type ReactNode } from 'react';
import {
  loadAccount,
  loadCharges,
  loadProducts,
  loadTransactions,
  type Account,
} from '../../api/accounts';
import { writeLock } from '../../api/WriteLock';
import { loadSettlement } from '../../api/bills';
import { loadPrepaidBalance } from '../../api/prepaid';
import { loadCustomerStatus } from '../../api/subscribers';
import { useResource, type ResourceWithRetry } from '../../api/useResource';
import { useSetCrumbs, useSystemContext } from '../../app/context';
import { hrefOf, Link } from '../../app/router';
import { accountLabel } from '../../format/ids';
import { Badge, Button, Icon, Panel, TabPanel, Tabs, useToast } from '../../ui/kit';
import { ErrorBlock, SkeletonRows } from '../../ui/states';
import type { Column } from '../../ui/Table';
import { useBills } from '../Bills';
import { MessagesTab } from '../MessagesTab';
import { OrderWatch } from '../PrepaidOrderWatch';
import { TransferWatch } from '../PrepaidTransfer';
import { SecurityTab } from '../SecurityTab';
import type { Watched } from '../watched';
import { AccountTab } from './AccountTab';
import { BillsTab, PaymentsTab } from './BillsTab';
import { CardDialogs, useCardDialogs } from './Dialogs';
import { SubscriberHeader } from './Header';
import { History } from './HistoryTabs';
import { MoneyActions, SubscriberMoneyStrip } from './MoneyStrip';
import { OverviewTab } from './OverviewTab';
import { BalanceTab, CommandsTab, PrepaidUsageTab } from './PrepaidTabs';
import '../screens.css';

// Screen 2. Everything about one billing account. Products change only through TMF622
// orders: Add product posts an add item, Deactivate a delete item; both reload the card.
// Bills: Record payment (TMF676) and a bill's hold/release (TMF678 PATCH) reload it too.
// This file loads the data and lays out the header, money strip and tabs; each tab, the
// header and the dialogs are in their own files of this folder.

const KPI_SKELETON: Column[] = ['1.3fr', '.7fr', '1fr', '1fr', '1fr'].map((width, i) => ({
  key: `kpi${i}`,
  label: '',
  width,
}));

export function SubscriberCardScreen({ accountId }: { accountId: string }) {
  const [version, setVersion] = useState(0); // bumped after an order: reload everything
  const toast = useToast();
  // Accepted transfers and prepaid orders are followed independently of card refreshes.
  const [watches, setWatches] = useState<Watched[]>([]);
  const reload = useCallback(() => writeLock.afterWrites(() => setVersion((v) => v + 1)), []);
  const follow = useCallback((added: Watched) => setWatches((all) => [...all, added]), []);
  const dismiss = useCallback(
    (id: string) => setWatches((all) => all.filter((w) => w.id !== id)),
    [],
  );
  const settled = useCallback(
    (id: string, message: string) => {
      dismiss(id);
      toast(message);
      reload();
    },
    [toast, reload, dismiss],
  );
  const account = useResource(
    `account:${accountId}:${version}`,
    (signal) => loadAccount(accountId, signal),
    true,
  );
  const crumb = account.status === 'ok' ? account.data.customerName : accountLabel(accountId);
  useSetCrumbs(
    [{ label: 'Billing accounts', href: hrefOf({ name: 'subscribers' }) }, { label: crumb }],
    `subscriber:${accountId}:${crumb}`,
  );

  return (
    <div className="bss-screen" data-ui="ui.subscriber.card">
      <Link className="bss-link bss-back" href={hrefOf({ name: 'subscribers' })}>
        <Icon name="arrow-left" size={14} />
        Back to billing accounts
      </Link>
      {account.status === 'loading' && (
        <Panel title="Billing account">
          {/* skeleton KPI blocks, laid out like the KPI grid */}
          <SkeletonRows columns={KPI_SKELETON} rows={2} />
        </Panel>
      )}
      {account.status === 'error' && (
        <Panel>
          <ErrorBlock
            title="Failed to load the billing account"
            error={account.error}
            onRetry={account.retry}
          />
        </Panel>
      )}
      {account.refreshError && (
        <ErrorBlock
          title="Failed to refresh the billing account"
          error={account.refreshError}
          onRetry={account.retry}
        />
      )}
      {account.status === 'ok' && (
        <Card
          account={account.data}
          version={version}
          reload={reload}
          transferWatched={watches.some((w) => w.kind === 'transfer')}
          onWatch={follow}
          progress={(onTopUp) =>
            watches.length > 0 ? (
              <div data-ui="ui.subscriber.inProgress">
                <Panel title="In progress">
                  {watches.map((w) =>
                    w.kind === 'transfer' ? (
                      <TransferWatch
                        key={w.id}
                        watched={w}
                        accountId={accountId}
                        onSettled={(message) => settled(w.id, message)}
                        onDismiss={() => dismiss(w.id)}
                      />
                    ) : (
                      <OrderWatch
                        key={w.id}
                        watched={w}
                        accountId={accountId}
                        onTopUp={onTopUp}
                        onSettled={(message) => settled(w.id, message)}
                        onDismiss={() => dismiss(w.id)}
                      />
                    ),
                  )}
                </Panel>
              </div>
            ) : null
          }
        />
      )}
    </div>
  );
}

function Card({
  account,
  version,
  reload,
  transferWatched,
  onWatch,
  progress,
}: {
  account: Account;
  version: number;
  reload: () => void;
  transferWatched: boolean;
  onWatch: (watched: Watched) => void;
  progress: (onTopUp: (amount: string) => void) => ReactNode;
}) {
  const context = useSystemContext();
  const dialogs = useCardDialogs();
  const customerStatus = useResource(`customer:${account.customerId}:${version}`, (signal) =>
    loadCustomerStatus(account.customerId, signal),
  );
  const products = useResource(`products:${account.id}:${version}`, (signal) =>
    loadProducts(account.id, signal),
  );
  const settlement = useResource(`settlement:${account.id}:${version}`, (signal) =>
    loadSettlement(account.id, signal),
  );
  const balance = useResource(
    `prepaid:${account.id}:${version}`,
    (signal) =>
      account.ratingType === 'prepaid'
        ? loadPrepaidBalance(account.id, signal)
        : Promise.resolve(null),
    true,
  );
  const bills = useBills(account, version);
  const charges = useResource(`charges:${account.id}:${version}`, (signal) =>
    loadCharges(account.id, signal),
  );
  const transactions = useResource(`transactions:${account.id}:${version}`, (signal) =>
    loadTransactions(account.id, signal),
  );
  // Delete is offered only when everything the card loaded is empty (a postpaid account:
  // a prepaid bucket is history). The server still decides (409: close it instead).
  const deletable =
    account.ratingType === 'postpaid' &&
    products.status === 'ok' &&
    products.data.length === 0 &&
    charges.status === 'ok' &&
    charges.data.length === 0 &&
    transactions.status === 'ok' &&
    transactions.data.length === 0 &&
    bills.status === 'ok' &&
    bills.data.length === 0;
  const [hash, setHash] = useState(() => window.location.hash.slice(1));
  const [paymentCount, setPaymentCount] = useState<number>();
  const [refundCount, setRefundCount] = useState<number>();
  const [failedCount, setFailedCount] = useState<number>();
  useEffect(() => {
    const changed = () => setHash(window.location.hash.slice(1));
    window.addEventListener('hashchange', changed);
    window.addEventListener('popstate', changed);
    return () => {
      window.removeEventListener('hashchange', changed);
      window.removeEventListener('popstate', changed);
    };
  }, []);
  const loadedCount = (resource: ResourceWithRetry<unknown[]>) =>
    resource.status === 'ok' ? (
      <span className="count">{resource.data.length === 20 ? '20+' : resource.data.length}</span>
    ) : undefined;
  const options = [
    { key: 'overview', label: 'Overview' },
    {
      key: 'bills',
      label: 'Bills',
      ...(bills.status === 'ok' ? { count: bills.data.length } : {}),
    },
    {
      key: 'payments',
      label: 'Payments',
      ...(paymentCount !== undefined && refundCount !== undefined
        ? { count: paymentCount + refundCount }
        : {}),
    },
    { key: 'charges', label: 'Charges', badge: loadedCount(charges) },
    { key: 'transactions', label: 'Transactions', badge: loadedCount(transactions) },
    ...(account.ratingType === 'prepaid'
      ? [
          { key: 'usage', label: 'Usage' },
          { key: 'balance', label: 'Balance actions' },
          {
            key: 'commands',
            label: 'Commands',
            badge: failedCount ? <Badge kind="info">{failedCount}</Badge> : undefined,
          },
        ]
      : []),
    { key: 'messages', label: 'Messages' },
    { key: 'security', label: 'Security' },
    { key: 'account', label: 'Account' },
  ];
  const tab = options.some((option) => option.key === hash) ? hash : 'overview';
  const selectTab = (key: string) => {
    window.history.pushState(
      null,
      '',
      `${window.location.pathname}${window.location.search}#${key}`,
    );
    setHash(key);
  };
  const pane = (key: string, children: ReactNode) => (
    <div hidden={tab !== key}>
      <TabPanel id="subscriber" value={key}>
        {children}
      </TabPanel>
    </div>
  );
  const canAdd = account.state === 'Active';
  const activeOfferings = new Set(
    products.status === 'ok' ? products.data.map((p) => p.productOffering.id) : [],
  );
  const addButton = (
    <Button variant="secondary" disabled={!canAdd} onClick={() => dialogs.setAdding(true)}>
      Add product
    </Button>
  );
  const settled = settlement.status === 'ok' ? settlement.data : null;
  const prepaid = account.ratingType === 'prepaid';

  return (
    <>
      <SubscriberHeader
        account={account}
        customerStatus={customerStatus}
        addButton={addButton}
        canAdd={canAdd}
        billsLoaded={bills.status === 'ok'}
        deletable={deletable}
        billingRunAt={context.billingRunAt}
        dialogs={dialogs}
      />
      <SubscriberMoneyStrip
        account={account}
        today={context.businessDate}
        settlement={settled}
        balance={balance}
        products={products}
        actions={
          <MoneyActions
            account={account}
            balance={balance}
            billsLoaded={bills.status === 'ok'}
            transferWatched={transferWatched}
            dialogs={dialogs}
          />
        }
      />
      <div data-ui="ui.subscriber.tabs">
        <Tabs
          id="subscriber"
          label="Subscriber sections"
          options={options}
          value={tab}
          onChange={selectTab}
        />
      </div>
      {pane(
        'account',
        <AccountTab
          account={account}
          today={context.businessDate}
          settlement={settled}
          version={version}
          dialogs={dialogs}
          onChanged={reload}
        />,
      )}
      {pane(
        'overview',
        <OverviewTab
          account={account}
          version={version}
          products={products}
          transactions={transactions}
          canAdd={canAdd}
          addButton={addButton}
          dialogs={dialogs}
          reload={reload}
          onWatch={onWatch}
          progress={progress}
          onAllTransactions={() => selectTab('transactions')}
        />,
      )}
      {prepaid &&
        pane(
          'commands',
          <CommandsTab
            accountId={account.id}
            version={version}
            onRetried={reload}
            onCount={setFailedCount}
          />,
        )}
      {pane(
        'bills',
        <BillsTab
          account={account}
          version={version}
          bills={bills}
          dialogs={dialogs}
          onChanged={reload}
        />,
      )}
      {pane(
        'payments',
        <PaymentsTab
          account={account}
          version={version}
          settlement={settled}
          onPaymentCount={setPaymentCount}
          onRefundCount={setRefundCount}
          onChanged={reload}
        />,
      )}
      {prepaid &&
        pane(
          'usage',
          // mounted only while shown: no usage request until the tab is opened
          tab === 'usage' && <PrepaidUsageTab products={products} version={version} />,
        )}
      {prepaid &&
        pane(
          'balance',
          <BalanceTab
            balance={balance}
            accountId={account.id}
            version={version}
            dialogs={dialogs}
          />,
        )}
      {pane(
        'messages',
        // mounted only while shown: no message or consent request until the tab is opened
        tab === 'messages' && (
          <MessagesTab customerId={account.customerId} customerName={account.customerName} />
        ),
      )}
      {pane(
        'security',
        // mounted only while shown: no PIN, lock or audit request until the tab is opened
        tab === 'security' && (
          <SecurityTab customerId={account.customerId} prepaid={prepaid} products={products} />
        ),
      )}
      <History account={account} charges={charges} transactions={transactions} tab={tab} />

      <CardDialogs
        dialogs={dialogs}
        account={account}
        bills={bills}
        balance={balance}
        activeOfferings={activeOfferings}
        reload={reload}
        onWatch={onWatch}
      />
    </>
  );
}
