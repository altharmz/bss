import type { AccountProduct } from '../../api/accounts';
import type { PrepaidBalance } from '../../api/prepaid';
import type { ResourceWithRetry } from '../../api/useResource';
import { Link } from '../../app/router';
import { ErrorBlock, SkeletonRows } from '../../ui/states';
import { BalanceActions } from '../PrepaidHistory';
import { FailedCommands } from '../PrepaidOrderWatch';
import { UsageTab } from '../UsageTab';
import type { CardDialogState } from './Dialogs';
import { PRODUCT_COLUMNS } from './ProductRow';

// The prepaid-only tabs of the subscriber card: Usage, Balance actions and Commands.

export function CommandsTab({
  accountId,
  version,
  onRetried,
  onCount,
}: {
  accountId: string;
  version: number;
  onRetried: () => void;
  onCount: (count: number | undefined) => void;
}) {
  return (
    <>
      <FailedCommands
        accountId={accountId}
        version={version}
        onRetried={onRetried}
        onCount={onCount}
      />
      <Link className="bss-link" href={`/prepaid-commands?account=${accountId}`}>
        Prepaid commands
      </Link>
    </>
  );
}

/** Usage needs the products; the card mounts it only while shown, so no usage request is
 * made until the tab is opened. */
export function PrepaidUsageTab({
  products,
  version,
}: {
  products: ResourceWithRetry<AccountProduct[]>;
  version: number;
}) {
  return products.status === 'ok' ? (
    <UsageTab products={products.data} version={version} />
  ) : products.status === 'error' ? (
    <ErrorBlock title="Failed to load products" error={products.error} onRetry={products.retry} />
  ) : (
    <SkeletonRows columns={PRODUCT_COLUMNS} rows={2} />
  );
}

export function BalanceTab({
  balance,
  accountId,
  version,
  dialogs,
}: {
  balance: ResourceWithRetry<PrepaidBalance | null>;
  accountId: string;
  version: number;
  dialogs: CardDialogState;
}) {
  return (
    <BalanceActions
      balance={balance}
      accountId={accountId}
      version={version}
      onOpen={dialogs.setBalanceAction}
    />
  );
}
