import { useState } from 'react';
import { CHANGES_PAGE, loadChanges, type Change, type ChangedResource } from '../api/changes';
import { useResource } from '../api/useResource';
import { useSystemContext } from '../app/context';
import { useSession } from '../app/session';
import { businessDate, clockTime } from '../format/dates';
import { changeLabel } from '../format/labels';
import { Button, Panel, useToast } from '../ui/kit';
import { PageFooter, usePageOffset } from '../ui/paging';
import { ListState } from '../ui/states';
import { TableHead, TableRow, type Column } from '../ui/Table';

// The History panel of the customer, billing account, product, offering and price cards
// (#870, docs/decisions/frontend.md "History panel"): who changed it, when and in which
// request. Admin-only, as its endpoint is: a `user` sees no panel and sends no request.

const WHEN: Column = { key: 'at', label: 'When', width: '184px', mono: true };
const COLUMNS: Column[] = [
  WHEN,
  { key: 'change', label: 'Change', width: 'minmax(0, 1fr)' },
  { key: 'operator', label: 'Who', width: '180px' },
  { key: 'request', label: 'Request', width: '160px' },
];
// a dialog or the 400 px catalog inspector has no room for four columns
const NARROW_COLUMNS: Column[] = [
  WHEN,
  { key: 'change', label: 'Change', width: 'minmax(0, 1fr)' },
];

const SHOWN = 13; // a worker's whole wake-up id; the start of a request's 32 hex digits

/** The request id of the log line: its start, the whole id in the tooltip and on a click. */
function RequestId({ id }: { id: string | null }) {
  const toast = useToast();
  if (id === null) return <span className="bss-dash">—</span>;
  const shown = id.length > SHOWN ? `${id.slice(0, SHOWN)}…` : id;
  return (
    <button
      type="button"
      className="bss-id"
      aria-label={`Copy request id ${shown}`}
      title={id}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(id);
          toast('Copied');
        } catch {
          toast('Copy failed');
        }
      }}
    >
      {shown}
    </button>
  );
}

function Who({ operator }: { operator: string | null }) {
  return operator === null ? (
    <span className="bss-dash">not recorded</span>
  ) : (
    <span className="ellipsis" title={operator}>
      {operator}
    </span>
  );
}

interface Props {
  resource: ChangedResource;
  id: string;
  /** Raised by the card after a write, so an open panel reads again. */
  version?: number;
  /** Two columns, for a dialog or an inspector. */
  narrow?: boolean;
  /** Shown at once: the panel is on a tab the operator opened for it. */
  initiallyOpen?: boolean;
  /** What this resource's history cannot show. */
  note?: string;
}

export function ChangeHistory(props: Props) {
  return useSession()?.role === 'admin' ? <HistoryPanel {...props} /> : null;
}

function HistoryPanel({ initiallyOpen = false, ...props }: Props) {
  const [open, setOpen] = useState(initiallyOpen);
  return (
    <section data-ui="ui.changes">
      <Panel
        title="History"
        right={
          <Button
            small
            data-ui="ui.changes.toggle"
            aria-expanded={open}
            onClick={() => setOpen((shown) => !shown)}
          >
            {open ? 'Hide history' : 'Show history'}
          </Button>
        }
      >
        {/* read only when asked for: no request on opening the card */}
        {open && <Changes {...props} />}
      </Panel>
    </section>
  );
}

function Changes({
  resource,
  id,
  version = 0,
  narrow = false,
  note,
}: Omit<Props, 'initiallyOpen'>) {
  const { timeZone } = useSystemContext();
  const [offset, setOffset] = usePageOffset(`${resource}:${id}`);
  const changes = useResource(`changes:${resource}:${id}:${offset}:${version}`, (signal) =>
    loadChanges(resource, id, offset, signal),
  );
  const columns = narrow ? NARROW_COLUMNS : COLUMNS;
  const cells = (change: Change) => {
    const at = `${businessDate(change.occurredAt, timeZone)} ${clockTime(change.occurredAt, timeZone)}`;
    const label = <span title={change.eventType}>{changeLabel(change.eventType)}</span>;
    const who = <Who operator={change.operator} />;
    const request = <RequestId id={change.requestId} />;
    return narrow
      ? {
          at,
          change: (
            <>
              <div>{label}</div>
              <div className="bss-secondary">{who}</div>
              <div>{request}</div>
            </>
          ),
        }
      : { at, change: label, operator: who, request };
  };
  return (
    <>
      <p className="bss-secondary">
        Kept 13 months. The billing worker&apos;s own changes appear only when an event subscription
        receives them.{note !== undefined && ` ${note}`}
      </p>
      <div role="table" aria-label="History">
        <TableHead columns={columns} density="compact" />
        <ListState
          resource={changes}
          columns={columns}
          errorTitle="Failed to load the history"
          empty={{ title: 'No changes', text: 'No change is recorded.' }}
          count={(data) => data.items.length}
          rows={(data) => data.items}
          onResetFilters={() => {}}
        >
          {(rows, data) => (
            <>
              {rows.map((change) => (
                <TableRow
                  key={change.id}
                  columns={columns}
                  density="compact"
                  cells={cells(change)}
                />
              ))}
              <PageFooter
                offset={data.offset}
                shown={rows.length}
                more={data.more}
                size={CHANGES_PAGE}
                onOffset={setOffset}
                ui="ui.changes"
              />
            </>
          )}
        </ListState>
      </div>
    </>
  );
}
