import type { Account } from '../../api/accounts';
import type { AccountSettlement, Bill } from '../../api/bills';
import type { ResourceWithRetry } from '../../api/useResource';
import { Button } from '../../ui/kit';
import { AccountBills, RefundAction, RefundsPanel } from '../AccountActions';
import { SubscriberDunningPanel } from '../Dunning';
import { PaymentsPanel } from '../Payments';
import type { CardDialogState } from './Dialogs';

// The subscriber card's Bills and Payments tabs.

export function BillsTab({
  account,
  version,
  bills,
  dialogs,
  onChanged,
}: {
  account: Account;
  version: number;
  bills: ResourceWithRetry<Bill[]>;
  dialogs: CardDialogState;
  onChanged: () => void;
}) {
  return (
    <>
      {account.ratingType === 'postpaid' && (
        <SubscriberDunningPanel accountId={account.id} version={version} />
      )}
      <Button onClick={() => dialogs.setPaying(true)} disabled={bills.status !== 'ok'}>
        Record payment
      </Button>
      <AccountBills
        account={account}
        version={version}
        bills={bills}
        onOpen={dialogs.setOpenBill}
        onCompleted={onChanged}
      />
    </>
  );
}

export function PaymentsTab({
  account,
  version,
  settlement,
  onPaymentCount,
  onRefundCount,
  onChanged,
}: {
  account: Account;
  version: number;
  settlement: AccountSettlement | null;
  onPaymentCount: (count: number | undefined) => void;
  onRefundCount: (count: number | undefined) => void;
  onChanged: () => void;
}) {
  return (
    <>
      <PaymentsPanel
        accountId={account.id}
        version={version}
        onCount={onPaymentCount}
        onChanged={onChanged}
        refundAction={
          <RefundAction
            account={account}
            settlement={settlement}
            onChanged={onChanged}
            label="Record refund"
            ui="ui.subscriber.payments.recordRefund"
          />
        }
      />
      <RefundsPanel accountId={account.id} version={version} onCount={onRefundCount} />
    </>
  );
}
