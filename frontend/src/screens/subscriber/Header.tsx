import type { ReactNode } from 'react';
import type { Account } from '../../api/accounts';
import type { ResourceWithRetry } from '../../api/useResource';
import { hrefOf, Link } from '../../app/router';
import { shortId } from '../../format/ids';
import { Button, Menu, StatusPill, Tag } from '../../ui/kit';
import { Id } from '../../ui/Id';
import { MissingServiceAddress } from '../ServiceAddress';
import type { CardDialogState } from './Dialogs';

// The subscriber card's header: the name, state and rating type, Add product, Edit and More
// actions, and the account's identifiers and links.

export function SubscriberHeader({
  account,
  customerStatus,
  addButton,
  canAdd,
  billsLoaded,
  deletable,
  billingRunAt,
  dialogs,
}: {
  account: Account;
  customerStatus: ResourceWithRetry<string>;
  addButton: ReactNode;
  canAdd: boolean;
  billsLoaded: boolean;
  deletable: boolean;
  billingRunAt: string;
  dialogs: CardDialogState;
}) {
  return (
    <header className="subscriber-header">
      <div className="subscriber-heading-row">
        <h1>{account.customerName}</h1>
        <StatusPill kind="account" status={account.state} />
        <Tag>{account.ratingType.toUpperCase()}</Tag>
        <div className="subscriber-header-actions">
          {addButton}
          <Button onClick={() => dialogs.setEditing(true)}>Edit</Button>
          <Menu
            label="More actions"
            ui="ui.subscriber.moreActions"
            items={[
              ...(account.ratingType === 'postpaid'
                ? [
                    {
                      label: 'Record payment',
                      disabled: !billsLoaded,
                      onClick: () => dialogs.setPaying(true),
                    },
                  ]
                : []),
              {
                label: 'Add billing account',
                ui: 'ui.subscriber.addAccount',
                onClick: () => dialogs.setAddingAccount(true),
              },
              ...(deletable
                ? [
                    {
                      label: 'Delete…',
                      tone: 'negative' as const,
                      ui: 'ui.subscriber.delete',
                      onClick: () => dialogs.setDeleting(true),
                    },
                  ]
                : []),
            ]}
          />
        </div>
      </div>
      {!canAdd && (
        <div className="subscriber-add-unavailable">
          Unavailable for {account.state.toLowerCase()} accounts
        </div>
      )}
      <div className="subscriber-meta">
        <Id prefix="BA-" id={account.id} />
        <span>
          Customer no. <span className="num">{shortId(account.customerId)}</span>
        </span>
        <span>
          Customer{' '}
          {customerStatus.status === 'ok' ? (
            <StatusPill kind="customer" status={customerStatus.data} />
          ) : (
            '…'
          )}
        </span>
        {account.financialAccount !== null && (
          <span data-ui="ui.subscriber.financialAccount">
            Financial account{' '}
            <Link className="bss-link" href={hrefOf({ name: 'financialAccounts' })}>
              {account.financialAccount.name}
            </Link>
          </span>
        )}
        <Link
          className="bss-link"
          data-ui="ui.subscriber.orders"
          href={`/orders?account=${account.id}&state=all`}
        >
          Orders
        </Link>
        {account.ratingType === 'prepaid' && <span>Charged daily at {billingRunAt}</span>}
      </div>
      {account.ratingType === 'prepaid' && account.serviceAddress === null && (
        <MissingServiceAddress onEdit={() => dialogs.setAddressDialog('edit')} />
      )}
    </header>
  );
}
