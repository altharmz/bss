import { useState } from 'react';
import {
  AUDIT_ACTIONS,
  AUDIT_PAGE,
  loadAudit,
  VERIFICATION,
  type AuditAction,
  type AuditEntry,
  type AuditOutcome,
} from '../../api/security';
import { useResource } from '../../api/useResource';
import { useSystemContext } from '../../app/context';
import { formatInt } from '../../format/money';
import { Button, Field, SelectField } from '../../ui/kit';
import { ListState } from '../../ui/states';
import { TableFooter, TableHead, TableRow, type Column } from '../../ui/Table';
import { at, LineId } from './securityParts';

// The security audit log (SecurityTab.tsx and the Parties customer dialog).

const AUDIT_COLUMNS: Column[] = [
  { key: 'at', label: 'When', width: '150px', mono: true },
  { key: 'operator', label: 'Who', width: '120px' },
  { key: 'action', label: 'Action', width: '160px' },
  { key: 'outcome', label: 'Outcome', width: '170px' },
  { key: 'reason', label: 'Reason', width: 'minmax(0, 1fr)' },
  { key: 'verification', label: 'Verification', width: '110px' },
  { key: 'product', label: 'Line', width: '110px' },
];

function OutcomeCell({ entry }: { entry: AuditEntry }) {
  return entry.outcome === 'done' ? (
    <span>Done</span>
  ) : (
    <span className="security-negative">
      Refused
      {entry.reason && !entry.action.startsWith('pin_') && !entry.action.startsWith('lock_') ? (
        <span className="bss-mono"> {entry.reason}</span>
      ) : null}
    </span>
  );
}

/** A refusal's `reason` is its code (shown with the outcome); a PIN or lock change's is the
 * agent's own words. */
function reasonText(entry: AuditEntry): string | null {
  if (entry.outcome === 'refused' && !/^(pin|lock)_/.test(entry.action)) return null;
  return entry.reason;
}

/** The read-only audit log of one customer (newest first, paged), with action and outcome
 * filters. Used on the subscriber card and the Parties customer dialog. */
export function AuditLog({ customerId, version = 0 }: { customerId: string; version?: number }) {
  const { timeZone } = useSystemContext();
  const [action, setAction] = useState<AuditAction | ''>('');
  const [outcome, setOutcome] = useState<AuditOutcome | ''>('');
  const [offset, setOffset] = useState(0);
  const filter = { customerId, action, outcome };
  const audit = useResource(
    `security-audit:${customerId}:${action}:${outcome}:${offset}:${version}`,
    (signal) => loadAudit(filter, offset, signal),
  );
  const filters = [
    ...(action ? [{ label: 'Action', value: AUDIT_ACTIONS[action] }] : []),
    ...(outcome ? [{ label: 'Outcome', value: outcome === 'done' ? 'Done' : 'Refused' }] : []),
  ];
  return (
    <div data-ui="ui.security.audit">
      <div className="security-audit-filters">
        <Field label="Action">
          <SelectField
            aria-label="Action"
            data-ui="ui.security.audit.action"
            value={action}
            onChange={(e) => {
              setAction(e.target.value as AuditAction | '');
              setOffset(0);
            }}
          >
            <option value="">All actions</option>
            {Object.entries(AUDIT_ACTIONS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </SelectField>
        </Field>
        <Field label="Outcome">
          <SelectField
            aria-label="Outcome"
            data-ui="ui.security.audit.outcome"
            value={outcome}
            onChange={(e) => {
              setOutcome(e.target.value as AuditOutcome | '');
              setOffset(0);
            }}
          >
            <option value="">All outcomes</option>
            <option value="done">Done</option>
            <option value="refused">Refused</option>
          </SelectField>
        </Field>
      </div>
      <div role="table" aria-label="Security audit">
        <TableHead columns={AUDIT_COLUMNS} density="compact" />
        <ListState
          resource={audit}
          columns={AUDIT_COLUMNS}
          errorTitle="Failed to load the audit log"
          empty={{ title: 'No entries', text: 'No agent action on this customer is recorded yet.' }}
          filters={filters}
          // an empty filtered page is "no matches" (with Reset), not "nothing recorded"
          count={(data) => data.items.length || filters.length}
          rows={(data) => data.items}
          onResetFilters={() => {
            setAction('');
            setOutcome('');
            setOffset(0);
          }}
        >
          {(rows: AuditEntry[]) => (
            <>
              {rows.map((entry) => (
                <TableRow
                  key={entry.id}
                  columns={AUDIT_COLUMNS}
                  density="compact"
                  cells={{
                    at: at(entry.at, timeZone),
                    operator: entry.operator,
                    action: AUDIT_ACTIONS[entry.action] ?? entry.action,
                    outcome: <OutcomeCell entry={entry} />,
                    reason: reasonText(entry) ?? <span className="bss-dash">—</span>,
                    verification: VERIFICATION[entry.verification] ?? entry.verification,
                    product: entry.product ? (
                      <LineId id={entry.product.id} />
                    ) : (
                      <span className="bss-dash">—</span>
                    ),
                  }}
                />
              ))}
              {audit.status === 'ok' && (
                <TableFooter
                  left={`Showing ${formatInt(offset + 1)}–${formatInt(offset + rows.length)}`}
                  right={
                    <span className="bss-table-pager">
                      <Button
                        small
                        data-ui="ui.security.audit.previous"
                        disabled={offset === 0}
                        onClick={() => setOffset(Math.max(0, offset - AUDIT_PAGE))}
                      >
                        Previous
                      </Button>
                      <Button
                        small
                        data-ui="ui.security.audit.next"
                        disabled={!audit.data.more}
                        onClick={() => setOffset(offset + AUDIT_PAGE)}
                      >
                        Next
                      </Button>
                    </span>
                  }
                />
              )}
            </>
          )}
        </ListState>
      </div>
    </div>
  );
}
