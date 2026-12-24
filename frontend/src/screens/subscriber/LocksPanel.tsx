import { useState } from 'react';
import type { AccountProduct } from '../../api/accounts';
import { loadLock, setLock, type LineLock } from '../../api/security';
import { useResource, type ResourceWithRetry } from '../../api/useResource';
import { useSystemContext } from '../../app/context';
import {
  Button,
  Checkbox,
  Dialog,
  Field,
  Panel,
  Tag,
  TextInput,
  submitDialogPrimary,
  useToast,
} from '../../ui/kit';
import { Note } from '../../ui/Note';
import { ErrorBlock, ListState } from '../../ui/states';
import { FullRow, TableHead, TableRow, type Column } from '../../ui/Table';
import { AccountPinField } from '../AccountPinField';
import { at, LineId, reasonError, useWrite } from './securityParts';

// The Security tab's line locks (SecurityTab.tsx): SIM swap and port-out per line.

const LOCK_COLUMNS: Column[] = [
  { key: 'product', label: 'Line', width: 'minmax(0, 1fr)' },
  { key: 'simSwap', label: 'SIM swap', width: '110px' },
  { key: 'portOut', label: 'Port-out', width: '110px' },
  { key: 'updated', label: 'Changed', width: 'minmax(0, 1fr)' },
  // the Change locks button plus the cell's 12 + 24 px padding: at 120 px it overflowed
  // onto the panel's right border (#597)
  { key: 'action', label: '', width: '144px', align: 'right' },
];
const LOCKABLE = ['created', 'pendingActive', 'active', 'suspended', 'pendingTerminate'];

function LockDialog({
  product,
  current,
  prepaid,
  onClose,
  onDone,
}: {
  product: AccountProduct;
  current: LineLock;
  prepaid: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const toast = useToast();
  const write = useWrite();
  const [simSwap, setSimSwap] = useState(current.simSwap);
  const [portOut, setPortOut] = useState(current.portOut);
  const [reason, setReason] = useState('');
  const [accountPin, setAccountPin] = useState('');
  const [touched, setTouched] = useState(false);
  const clearing = (current.simSwap && !simSwap) || (current.portOut && !portOut);
  const unchanged = simSwap === current.simSwap && portOut === current.portOut;
  async function save() {
    setTouched(true);
    if (reasonError(reason, true) !== undefined) return;
    const done = await write.run(() =>
      setLock(product.id, { simSwap, portOut, reason }, clearing ? accountPin : ''),
    );
    if (done !== null) {
      setAccountPin('');
      toast(clearing ? 'Line lock cleared' : 'Line locks saved');
      onDone();
    }
  }
  return (
    <Dialog
      title="Line locks"
      context={product.productOffering.name}
      size="M"
      onClose={onClose}
      onSubmit={submitDialogPrimary}
      ui="ui.subscriber.security.lockDialog"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            data-dialog-primary
            disabled={write.busy || write.uncertain || unchanged}
            onClick={() => void save()}
          >
            Save locks
          </Button>
        </>
      }
    >
      <Checkbox
        label="SIM swap lock: refuse every SIM swap order"
        checked={simSwap}
        onChange={(e) => setSimSwap(e.target.checked)}
      />
      <Checkbox
        label="Port-out lock: issue no Number Transfer PIN, refuse the carrier's port-out"
        checked={portOut}
        onChange={(e) => setPortOut(e.target.checked)}
      />
      <p className="bss-secondary">
        A lock holds whatever PIN is given. Setting one needs no PIN; clearing one
        {prepaid ? ' needs the customer’s account PIN.' : ' is recorded like any change.'}
      </p>
      <Field
        label="Reason"
        help="Recorded with the locks and in the audit log."
        error={reasonError(reason, touched)}
      >
        <TextInput aria-label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      {clearing && <AccountPinField value={accountPin} onChange={setAccountPin} />}
      {write.problem && <Note tone="negative">{write.problem}</Note>}
    </Dialog>
  );
}

function LockRow({
  product,
  prepaid,
  onChanged,
}: {
  product: AccountProduct;
  prepaid: boolean;
  onChanged: () => void;
}) {
  const { timeZone } = useSystemContext();
  const [version, setVersion] = useState(0);
  const lock = useResource(`security-lock:${product.id}:${version}`, (signal) =>
    loadLock(product.id, signal),
  );
  const [editing, setEditing] = useState(false);
  const flag = (on: boolean) => (on ? <Tag>Locked</Tag> : <span className="bss-dash">Off</span>);
  const loaded = lock.status === 'ok' ? lock.data : null;
  return (
    <>
      <TableRow
        columns={LOCK_COLUMNS}
        density="compact"
        cells={{
          product: (
            <span>
              {product.productOffering.name} <LineId id={product.id} />
            </span>
          ),
          simSwap: loaded ? flag(loaded.simSwap) : lock.status === 'error' ? '!' : '…',
          portOut: loaded ? flag(loaded.portOut) : lock.status === 'error' ? '!' : '…',
          updated:
            loaded?.updatedAt != null ? (
              <span className="bss-secondary">
                {at(loaded.updatedAt, timeZone)} by {loaded.updatedBy}
                {loaded.reason ? ` · ${loaded.reason}` : ''}
              </span>
            ) : (
              <span className="bss-dash">—</span>
            ),
          action: (
            <Button
              small
              data-ui="ui.subscriber.security.changeLocks"
              disabled={loaded === null}
              onClick={() => setEditing(true)}
            >
              Change locks
            </Button>
          ),
        }}
      />
      {lock.status === 'error' && (
        <FullRow>
          <ErrorBlock title="Failed to load the locks" error={lock.error} onRetry={lock.retry} />
        </FullRow>
      )}
      {editing && loaded !== null && (
        <FullRow>
          <LockDialog
            product={product}
            current={loaded}
            prepaid={prepaid}
            onClose={() => setEditing(false)}
            onDone={() => {
              setEditing(false);
              setVersion((v) => v + 1);
              onChanged();
            }}
          />
        </FullRow>
      )}
    </>
  );
}

export function LocksPanel({
  products,
  prepaid,
  onChanged,
}: {
  products: ResourceWithRetry<AccountProduct[]>;
  prepaid: boolean;
  onChanged: () => void;
}) {
  return (
    <Panel
      title="Line locks"
      subtitle="Per line: refuse a SIM swap or a port-out, whatever the PIN"
    >
      <div data-ui="ui.subscriber.security.locks" role="table" aria-label="Line locks">
        <TableHead columns={LOCK_COLUMNS} density="compact" />
        <ListState
          resource={products}
          columns={LOCK_COLUMNS}
          errorTitle="Failed to load products"
          empty={{ title: 'No lines', text: 'Locks apply to the account’s live products.' }}
          count={(data) => data.filter((p) => LOCKABLE.includes(p.status)).length}
          rows={(data) => data.filter((p) => LOCKABLE.includes(p.status))}
          onResetFilters={() => {}}
        >
          {(rows: AccountProduct[]) =>
            rows.map((product) => (
              <LockRow key={product.id} product={product} prepaid={prepaid} onChanged={onChanged} />
            ))
          }
        </ListState>
      </div>
    </Panel>
  );
}
