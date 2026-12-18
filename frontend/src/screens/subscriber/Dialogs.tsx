import { useState } from 'react';
import type { Account, AccountProduct } from '../../api/accounts';
import type { Bill } from '../../api/bills';
import type { PendingOrder } from '../../api/commands';
import { loadBalanceAction } from '../../api/history';
import type { PrepaidBalance } from '../../api/prepaid';
import type { ResourceWithRetry } from '../../api/useResource';
import { hrefOf, useRouter } from '../../app/router';
import { useToast } from '../../ui/kit';
import { AddProductModal } from '../AddProduct';
import { BillDialog, RecordPaymentModal } from '../Bills';
import { E911Dialog } from '../E911Address';
import { ActionDialog } from '../PrepaidHistory';
import { BuyAddOnDialog } from '../PrepaidPlans';
import { PrepaidMoneyModal, type MoneyForm } from '../PrepaidMoney';
import { PrepaidTransferModal } from '../PrepaidTransfer';
import { ChangeOfferingDialog, ProductChangeDialog, type ProductAction } from '../ProductActions';
import { DeviceDialog } from '../ProductDevice';
import { NumberModal } from '../ProductNumber';
import { RemoveServiceAddressDialog, ServiceAddressDialog } from '../ServiceAddress';
import {
  AddBillingAccountModal,
  DeleteSubscriberModal,
  EditSubscriberModal,
} from '../SubscriberForms';
import { TransferPinDialog } from '../TransferPin';
import { watch, type Watched } from '../watched';

// Which of the subscriber card's dialogs are open, and the dialogs themselves. The state is
// the card's (G3: a product-change, number or balance-action dialog keeps its stable id
// across a card reload); the header, the tabs and the product rows open them through it.

export function useCardDialogs() {
  const [productDialog, setProductDialog] = useState<{
    product: AccountProduct;
    change: ProductAction;
    immediate: boolean;
  } | null>(null);
  const [addOnFor, setAddOnFor] = useState<AccountProduct | null>(null);
  const [balanceAction, setBalanceAction] = useState<string | null>(null);
  const [numberProduct, setNumberProduct] = useState<string | null>(null);
  const [pinProduct, setPinProduct] = useState<string | null>(null);
  const [deviceProduct, setDeviceProduct] = useState<AccountProduct | null>(null);
  const [e911Product, setE911Product] = useState<AccountProduct | null>(null);
  const [adding, setAdding] = useState(false);
  const [paying, setPaying] = useState(false);
  const [money, setMoney] = useState<MoneyForm | null>(null);
  const [moneyAmount, setMoneyAmount] = useState<string | undefined>(undefined);
  const [transferring, setTransferring] = useState(false);
  const [openBill, setOpenBill] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [addingAccount, setAddingAccount] = useState(false);
  const [addressDialog, setAddressDialog] = useState<'edit' | 'remove' | null>(null);
  return {
    productDialog,
    setProductDialog,
    addOnFor,
    setAddOnFor,
    balanceAction,
    setBalanceAction,
    numberProduct,
    setNumberProduct,
    pinProduct,
    setPinProduct,
    deviceProduct,
    setDeviceProduct,
    e911Product,
    setE911Product,
    adding,
    setAdding,
    paying,
    setPaying,
    money,
    moneyAmount,
    /** a money form, Top up prefilled with a shortfall when an amount is given */
    openMoney: (form: MoneyForm, amount?: string) => {
      setMoneyAmount(amount);
      setMoney(form);
    },
    closeMoney: () => setMoney(null),
    transferring,
    setTransferring,
    openBill,
    setOpenBill,
    editing,
    setEditing,
    deleting,
    setDeleting,
    addingAccount,
    setAddingAccount,
    addressDialog,
    setAddressDialog,
  };
}

export type CardDialogState = ReturnType<typeof useCardDialogs>;

export function CardDialogs({
  dialogs: d,
  account,
  bills,
  balance,
  activeOfferings,
  reload,
  onWatch,
}: {
  dialogs: CardDialogState;
  account: Account;
  bills: ResourceWithRetry<Bill[]>;
  balance: ResourceWithRetry<PrepaidBalance | null>;
  activeOfferings: Set<string>;
  reload: () => void;
  onWatch: (watched: Watched) => void;
}) {
  const toast = useToast();
  const { navigate } = useRouter();
  const { balanceAction } = d;
  /** an order was accepted: say so, follow it when the server returned its id, reload */
  const ordered = (message: string, accepted?: PendingOrder) => {
    toast(message);
    if (accepted?.id) onWatch(watch('order', accepted.id, accepted.label));
    reload();
  };
  return (
    <>
      {balanceAction !== null && (
        <ActionDialog
          id={balanceAction}
          load={(signal) => loadBalanceAction(balanceAction, account.id, signal)}
          onClose={() => d.setBalanceAction(null)}
          onChanged={() => {
            d.setBalanceAction(null);
            reload();
          }}
        />
      )}
      {d.numberProduct !== null && (
        <NumberModal
          accountId={account.id}
          productId={d.numberProduct}
          onClose={() => d.setNumberProduct(null)}
          onDone={ordered}
        />
      )}
      {d.pinProduct !== null && (
        <TransferPinDialog productId={d.pinProduct} onClose={() => d.setPinProduct(null)} />
      )}
      {d.deviceProduct !== null && (
        <DeviceDialog
          accountId={account.id}
          productId={d.deviceProduct.id}
          canChange={['active', 'suspended'].includes(d.deviceProduct.status)}
          onClose={() => d.setDeviceProduct(null)}
          onDone={ordered}
        />
      )}
      {d.e911Product !== null && (
        <E911Dialog
          accountId={account.id}
          product={d.e911Product}
          onClose={() => d.setE911Product(null)}
          onRefresh={reload}
          onDone={ordered}
        />
      )}
      {d.paying && bills.status === 'ok' && (
        <RecordPaymentModal
          account={account}
          bills={bills.data}
          onClose={() => d.setPaying(false)}
          onRecorded={(message) => {
            d.setPaying(false);
            toast(message);
            reload();
          }}
        />
      )}
      {d.money !== null && balance.status === 'ok' && balance.data !== null && (
        <PrepaidMoneyModal
          form={d.money}
          account={account}
          balance={balance.data}
          {...(d.moneyAmount === undefined ? {} : { initialAmount: d.moneyAmount })}
          onClose={d.closeMoney}
          onDone={(message) => {
            d.closeMoney();
            toast(message);
            reload();
          }}
        />
      )}
      {d.transferring && balance.status === 'ok' && balance.data !== null && (
        <PrepaidTransferModal
          account={account}
          balance={balance.data}
          onClose={() => d.setTransferring(false)}
          onAccepted={(accepted) => {
            d.setTransferring(false);
            onWatch(accepted);
            reload();
          }}
        />
      )}
      {d.deleting && (
        <DeleteSubscriberModal
          account={account}
          onClose={() => d.setDeleting(false)}
          onDeleted={(message) => {
            toast(message);
            navigate(hrefOf({ name: 'subscribers' }));
          }}
        />
      )}
      {d.addingAccount && (
        <AddBillingAccountModal
          customer={{ id: account.customerId, name: account.customerName }}
          onClose={() => d.setAddingAccount(false)}
          onCreated={(accountId) => {
            toast('Billing account created');
            navigate(hrefOf({ name: 'subscriber', accountId }));
          }}
        />
      )}
      {d.editing && (
        <EditSubscriberModal
          account={account}
          onClose={() => d.setEditing(false)}
          onSaved={(message) => {
            d.setEditing(false);
            toast(message);
            reload();
          }}
        />
      )}
      {d.openBill !== null && (
        <BillDialog
          billId={d.openBill}
          cycleId={
            bills.status === 'ok' ? bills.data.find((b) => b.id === d.openBill)?.cycleId : undefined
          }
          onClose={() => d.setOpenBill(null)}
          onChanged={(message) => {
            d.setOpenBill(null); // the card reloads as a whole, as after any change
            toast(message);
            reload();
          }}
        />
      )}

      {d.addOnFor !== null && (
        <BuyAddOnDialog
          account={account}
          product={d.addOnFor}
          onTopUp={(amount) => {
            d.setAddOnFor(null);
            d.openMoney('topup', amount);
          }}
          onClose={() => d.setAddOnFor(null)}
          onRefresh={reload}
          onDone={(message, accepted) => {
            d.setAddOnFor(null);
            ordered(message, accepted);
          }}
        />
      )}
      {d.productDialog !== null && d.productDialog.change === 'offering' && (
        <ChangeOfferingDialog
          account={account}
          product={d.productDialog.product}
          onClose={() => d.setProductDialog(null)}
          onRefresh={reload}
          onDone={(message, accepted) => {
            d.setProductDialog(null);
            ordered(message, accepted);
          }}
        />
      )}
      {d.productDialog !== null && d.productDialog.change !== 'offering' && (
        <ProductChangeDialog
          onTopUp={(amount) => {
            d.setProductDialog(null);
            d.openMoney('topup', amount);
          }}
          immediateEnd={d.productDialog.immediate}
          change={d.productDialog.change}
          account={account}
          product={d.productDialog.product}
          onClose={() => d.setProductDialog(null)}
          onRefresh={reload}
          onDone={(message, accepted) => {
            d.setProductDialog(null);
            ordered(message, accepted);
          }}
        />
      )}
      {d.addressDialog === 'edit' && (
        <ServiceAddressDialog
          account={account}
          onClose={() => d.setAddressDialog(null)}
          onDone={(message) => {
            d.setAddressDialog(null);
            toast(message);
            reload();
          }}
        />
      )}
      {d.addressDialog === 'remove' && (
        <RemoveServiceAddressDialog
          account={account}
          onClose={() => d.setAddressDialog(null)}
          onDone={(message) => {
            d.setAddressDialog(null);
            toast(message);
            reload();
          }}
        />
      )}
      {d.adding && (
        <AddProductModal
          account={account}
          activeOfferingIds={activeOfferings}
          onClose={() => d.setAdding(false)}
          onDraftSaved={() => {
            d.setAdding(false);
            reload();
          }}
          onTopUp={(amount) => {
            d.setAdding(false);
            d.openMoney('topup', amount);
          }}
          onServiceAddress={() => {
            d.setAdding(false);
            d.setAddressDialog('edit');
          }}
          onOrdered={(message, accepted) => {
            d.setAdding(false);
            ordered(message, accepted);
          }}
        />
      )}
    </>
  );
}
