import { useState } from 'react';
import type { AccountProduct } from '../../api/accounts';
import type { ResourceWithRetry } from '../../api/useResource';
import { Panel } from '../../ui/kit';
import { AuditLog } from './AuditLog';
import { LocksPanel } from './LocksPanel';
import { PinPanel } from './PinPanel';

// The Security tab of the subscriber card (docs/decisions/accounts.md, issue 226): the
// customer's account PIN status with Set/Reset, the SIM swap and port-out locks of each line,
// and the read-only audit log. The server decides (protected customers, lockout, which lock
// change needs the PIN); the UI shows its refusal with the operator sentence of its code.

/** The tab body. Mounted only while shown, so the card makes no security request for a
 * subscriber whose Security tab is never opened. */
export function SecurityTab({
  customerId,
  prepaid,
  products,
}: {
  customerId: string;
  prepaid: boolean;
  products: ResourceWithRetry<AccountProduct[]>;
}) {
  // a PIN or lock change writes an audit entry: show it
  const [version, setVersion] = useState(0);
  const changed = () => setVersion((v) => v + 1);
  return (
    <section data-ui="ui.subscriber.security">
      <PinPanel customerId={customerId} onChanged={changed} />
      <LocksPanel products={products} prepaid={prepaid} onChanged={changed} />
      <Panel title="Audit log" subtitle="Agent actions on this customer, newest first; read only">
        <AuditLog customerId={customerId} version={version} />
      </Panel>
    </section>
  );
}
