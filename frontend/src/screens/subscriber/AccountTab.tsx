import type { ReactNode } from 'react';
import type { Account } from '../../api/accounts';
import type { AccountSettlement } from '../../api/bills';
import { hrefOf, Link } from '../../app/router';
import { nextCycleDate } from '../../format/dates';
import { toCents } from '../../format/money';
import { Amount } from '../../ui/Amount';
import { KeyValue } from '../../ui/kit';
import { RefundAction } from '../AccountActions';
import { ChangeHistory } from '../ChangeHistory';
import { PaymentMethodsPanel } from '../PaymentMethods';
import { ServiceAddressPanel } from '../ServiceAddress';
import type { CardDialogState } from './Dialogs';
import { DueCaption, DueOnBills } from './MoneyStrip';

// The subscriber card's Account tab: the account's terms and dues, its service address and
// its saved payment methods.

export function AccountTab({
  account,
  today,
  settlement,
  version,
  dialogs,
  onChanged,
}: {
  account: Account;
  today: string;
  settlement: AccountSettlement | null;
  version: number;
  dialogs: CardDialogState;
  onChanged: () => void;
}) {
  return (
    <>
      {' '}
      <AccountSummary
        account={account}
        today={today}
        settlement={settlement}
        onChanged={onChanged}
      />
      <ServiceAddressPanel
        account={account}
        onEdit={() => dialogs.setAddressDialog('edit')}
        onRemove={() => dialogs.setAddressDialog('remove')}
      />
      <PaymentMethodsPanel account={account} version={version} onChanged={onChanged} />
      <ChangeHistory resource="billingAccount" id={account.id} version={version} />
    </>
  );
}

function AccountSummary({
  account,
  today,
  settlement,
  onChanged,
}: {
  account: Account;
  today: string;
  settlement: AccountSettlement | null;
  onChanged: () => void;
}) {
  const available =
    account.creditLimitCents === null ? null : account.balanceCents + account.creditLimitCents;
  const items: [ReactNode, ReactNode][] = [
    ['Currency', account.currency],
    ['Billing cycle day', `Day ${account.cycleDay}`],
    ['Next cycle', nextCycleDate(today, account.cycleDay)],
    ...(account.ratingType === 'postpaid'
      ? ([
          [
            'Credit limit',
            account.creditLimitCents === null ? '—' : <Amount cents={account.creditLimitCents} />,
          ],
          ['Available incl. credit', available === null ? '—' : <Amount cents={available} />],
        ] as [ReactNode, ReactNode][])
      : []),
    [
      'Due on bills',
      <>
        <DueOnBills settlement={settlement} />
        <div>
          <DueCaption settlement={settlement} />
        </div>
      </>,
    ],
    [
      'Unused credit',
      <>
        {settlement === null ? '…' : <Amount cents={toCents(settlement.unallocatedCredit.value)} />}{' '}
        <RefundAction account={account} settlement={settlement} onChanged={onChanged} />
      </>,
    ],
    ...(account.financialAccount === null
      ? []
      : ([
          [
            'Financial account',
            <Link className="bss-link" href={hrefOf({ name: 'financialAccounts' })}>
              {account.financialAccount.name}
            </Link>,
          ],
        ] as [ReactNode, ReactNode][])),
  ];
  return (
    <section className="subscriber-account" data-ui="ui.subscriber.account">
      <h2>Account</h2>
      <KeyValue items={items} />
    </section>
  );
}
