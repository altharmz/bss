import { useState, type ReactNode } from 'react';
import { loadOwnerChoices, type OwnerChoice } from '../api/financial';
import {
  createRole,
  createSpecification,
  deleteRole,
  deleteSpecification,
  loadRole,
  loadRolePage,
  loadSpecification,
  loadSpecificationChoices,
  loadSpecificationPage,
  patchRole,
  patchSpecification,
  ROLE_PAGE,
  ROLE_TYPES,
  roleCreateBody,
  roleForm,
  rolePatchBody,
  specificationCreateBody,
  specificationForm,
  specificationPatchBody,
  type PartyRole,
  type RoleForm,
  type RoleSpecification,
  type SpecificationForm,
} from '../api/partyRoles';
import { explain } from '../api/client';
import { useResource } from '../api/useResource';
import { useSetCrumbs } from '../app/context';
import { hrefOf, Link } from '../app/router';
import { Combobox } from '../ui/combobox';
import {
  Button,
  Dialog,
  DialogFooter,
  Field,
  Icon,
  IconButton,
  PageHeader,
  Panel,
  Segmented,
  SelectField,
  submitDialogPrimary,
  TextInput,
  useToast,
} from '../ui/kit';
import { Note } from '../ui/Note';
import { PageFooter, usePageOffset, useSettled } from '../ui/paging';
import { ErrorBlock, ListState, SkeletonRows } from '../ui/states';
import { TableHead, TableRow, type Column } from '../ui/Table';
import { Footer, useWrite } from './FinancialForms';
import './screens.css';

// TMF669 party roles and their specifications (#649), in Customers next to Parties: a party
// in a role other than customer (a supplier, a business partner, ...) and the templates a
// role may refer to. Records only: they gate nothing. A row opens its dialog, which reads
// the record by id; Delete there asks inline. The server decides: its 400/409/422 text
// shows in the dialog and the values stay. Design: docs/ui.md.

type Tab = 'roles' | 'specifications';

const dash = <span className="bss-zero">—</span>;
const kindWord = (kind: string) => (kind === 'Individual' ? 'person' : 'organization');

export function PartyRolesScreen() {
  useSetCrumbs([{ label: 'Party roles' }], 'partyRoles');
  const [tab, setTab] = useState<Tab>('roles');
  const tabs = (
    <Segmented
      label="Party role sections"
      value={tab}
      onChange={setTab}
      options={[
        { key: 'roles', label: 'Roles', ui: 'ui.partyRoles.rolesTab' },
        { key: 'specifications', label: 'Specifications', ui: 'ui.partyRoles.specificationsTab' },
      ]}
    />
  );
  return tab === 'roles' ? <RolesTab tabs={tabs} /> : <SpecificationsTab tabs={tabs} />;
}

// --- roles ---

const ROLE_COLUMNS: Column[] = [
  { key: 'name', label: 'Name', width: 'minmax(0, 1fr)' },
  { key: 'type', label: 'Type', width: '140px' },
  { key: 'role', label: 'Role', width: 'minmax(0, 1fr)' },
  { key: 'status', label: 'Status', width: '120px' },
  { key: 'party', label: 'Engaged party', width: 'minmax(0, 1fr)' },
  { key: 'specification', label: 'Specification', width: 'minmax(0, 1fr)' },
];

/** The parties matching what is typed, for the filter and the dialog's picker. */
function usePartyChoices() {
  const [typed, setTyped] = useState('');
  const q = useSettled(typed);
  const parties = useResource(
    `party-role-parties:${q}`,
    (signal) => loadOwnerChoices(q, signal),
    true,
  );
  return { parties, setTyped };
}

function RolesTab({ tabs }: { tabs: ReactNode }) {
  const toast = useToast();
  const [version, setVersion] = useState(0);
  const [type, setType] = useState('All');
  const [statusText, setStatusText] = useState('');
  const status = useSettled(statusText);
  const [party, setParty] = useState<OwnerChoice | null>(null);
  const { parties, setTyped } = usePartyChoices();
  const [dialog, setDialog] = useState<{ kind: 'new' } | { kind: 'edit'; id: string } | null>(null);

  const filter = { type: type === 'All' ? null : type, status, partyId: party?.id ?? null };
  const filterKey = `party-roles:${filter.type}:${status}:${filter.partyId}:${version}`;
  const [offset, setOffset] = usePageOffset(filterKey);
  const filtered = type !== 'All' || statusText !== '' || party !== null;
  const reset = () => {
    setType('All');
    setStatusText('');
    setParty(null);
  };
  const resource = useResource(`${filterKey}:${offset}`, (signal) =>
    loadRolePage(filter, offset, signal),
  );
  const done = (message: string) => {
    setDialog(null);
    toast(message);
    setVersion((v) => v + 1);
  };
  const choices = [
    ...(party ? [party] : []),
    ...(parties.status === 'ok' ? parties.data.filter((p) => p.id !== party?.id) : []),
  ];

  return (
    <div className="bss-screen" data-ui="ui.partyRoles">
      <div className="bss-title-row">
        <PageHeader title="Party roles" />
        <Button
          variant="primary"
          data-ui="ui.partyRoles.new"
          onClick={() => setDialog({ kind: 'new' })}
        >
          <Icon name="plus" size={14} />
          New party role
        </Button>
      </div>
      <div className="bss-toolbar">
        {tabs}
        <Segmented
          label="Type"
          value={type}
          onChange={setType}
          options={['All', ...ROLE_TYPES].map((key) => ({ key, label: key }))}
        />
        <TextInput
          width={160}
          placeholder="Status (exact)"
          aria-label="Filter by status"
          value={statusText}
          onChange={(event) => setStatusText(event.target.value)}
        />
        <div className="party-role-party-filter">
          <Combobox
            ui="ui.partyRoles.partyFilter"
            ariaLabel="Filter by engaged party"
            placeholder="Any engaged party"
            value={party?.id ?? ''}
            options={choices.map((p) => ({
              value: p.id,
              label: `${p.name} · ${kindWord(p.kind)}`,
            }))}
            onQueryChange={setTyped}
            onChange={(id) => setParty(choices.find((p) => p.id === id) ?? null)}
          />
        </div>
        {party !== null && (
          <IconButton
            icon="x"
            small
            label="Any engaged party"
            data-ui="ui.partyRoles.partyFilterClear"
            onClick={() => setParty(null)}
          />
        )}
      </div>
      <Panel>
        <div role="table" aria-label="Party roles" data-ui="ui.partyRoles.list">
          <TableHead columns={ROLE_COLUMNS} />
          <ListState
            resource={resource}
            columns={ROLE_COLUMNS}
            errorTitle="Failed to load party roles"
            empty={{
              title: 'No party roles yet',
              text: 'A party role puts a person or organization in a role other than customer.',
            }}
            count={(d) => (filtered ? 1 : d.items.length)}
            rows={(d) => d.items}
            onResetFilters={reset}
          >
            {(rows, d) => (
              <>
                {rows.map((role) => (
                  <TableRow
                    key={role.id}
                    columns={ROLE_COLUMNS}
                    onClick={() => setDialog({ kind: 'edit', id: role.id })}
                    cells={{
                      name: <span className="bss-name ellipsis">{role.name}</span>,
                      type: <span className="ellipsis">{role.type}</span>,
                      role: role.role ? <div className="wrap-anywhere">{role.role}</div> : dash,
                      status: role.status ? (
                        <span className="ellipsis" title={role.status}>
                          {role.status}
                        </span>
                      ) : (
                        dash
                      ),
                      party: (
                        <div className="wrap-anywhere">
                          <Link
                            className="bss-link"
                            href={hrefOf({ name: 'parties' })}
                            onClick={(event) => event.stopPropagation()}
                          >
                            {role.party.name || role.party.id}
                          </Link>
                          <span className="bss-secondary"> · {kindWord(role.party.kind)}</span>
                        </div>
                      ),
                      specification: role.specification ? (
                        <div className="wrap-anywhere">{role.specification.name}</div>
                      ) : (
                        dash
                      ),
                    }}
                  />
                ))}
                <PageFooter
                  offset={d.offset}
                  shown={rows.length}
                  more={d.more}
                  size={ROLE_PAGE}
                  onOffset={setOffset}
                  ui="ui.partyRoles"
                  note="a party engaged by a role cannot be deleted"
                />
              </>
            )}
          </ListState>
        </div>
      </Panel>
      {dialog !== null && (
        <RoleModal
          id={dialog.kind === 'edit' ? dialog.id : null}
          onClose={() => setDialog(null)}
          onDone={done}
        />
      )}
    </div>
  );
}

function RoleModal({
  id,
  onClose,
  onDone,
}: {
  /** the role to edit; null = a new one */
  id: string | null;
  onClose: () => void;
  onDone: (message: string) => void;
}) {
  const role = useResource(`party-role:${id ?? 'new'}`, (signal) =>
    id === null ? Promise.resolve(null) : loadRole(id, signal),
  );
  const specifications = useResource('party-role-specification-choices', loadSpecificationChoices);
  const title =
    id === null
      ? 'New party role'
      : role.status === 'ok' && role.data
        ? role.data.name
        : 'Party role';
  return (
    <Dialog
      onSubmit={submitDialogPrimary}
      title={title}
      size="M"
      onClose={onClose}
      ui="ui.partyRoles.form"
    >
      {(role.status === 'loading' || specifications.status === 'loading') && (
        <div className="bss-modal-body">
          <SkeletonRows columns={[{ key: 'a', label: '', width: '1fr' }]} rows={5} />
        </div>
      )}
      {role.status === 'error' && (
        <div className="bss-modal-body">
          <ErrorBlock
            title="Failed to load the party role"
            error={role.error}
            onRetry={role.retry}
          />
        </div>
      )}
      {role.status === 'ok' && specifications.status === 'error' && (
        <div className="bss-modal-body">
          <ErrorBlock
            title="Failed to load the party role specifications"
            error={specifications.error}
            onRetry={specifications.retry}
          />
        </div>
      )}
      {role.status === 'ok' && specifications.status === 'ok' && (
        <RoleBody
          role={role.data}
          specifications={specifications.data}
          onClose={onClose}
          onDone={onDone}
        />
      )}
    </Dialog>
  );
}

function RoleBody({
  role,
  specifications,
  onClose,
  onDone,
}: {
  role: PartyRole | null;
  specifications: RoleSpecification[];
  onClose: () => void;
  onDone: (message: string) => void;
}) {
  const before = roleForm(role);
  const [form, setForm] = useState<RoleForm>(before);
  const [confirming, setConfirming] = useState(false);
  const { parties, setTyped } = usePartyChoices();
  const write = useWrite(onDone);
  const set = (change: Partial<RoleForm>) => setForm({ ...form, ...change });
  // the chosen party stays a choice whatever the search shows
  const choices = [
    ...(form.party ? [form.party] : []),
    ...(parties.status === 'ok' ? parties.data.filter((p) => p.id !== form.party?.id) : []),
  ];
  const valid = form.name.trim() !== '' && form.party !== null;
  const body = role ? rolePatchBody(before, form) : valid ? roleCreateBody(form) : null;
  const specificationKnown =
    form.specificationId === null || specifications.some((s) => s.id === form.specificationId);

  return (
    <>
      <div className="bss-modal-body">
        <fieldset className="bss-form bss-write-fields" disabled={write.busy}>
          <Field label="Name">
            <TextInput value={form.name} onChange={(e) => set({ name: e.target.value })} />
          </Field>
          {role ? (
            <Field label="Type (cannot change)">
              <TextInput value={form.type} readOnly />
            </Field>
          ) : (
            <Field label="Type">
              <SelectField
                data-ui="ui.partyRoles.type"
                value={form.type}
                onChange={(e) => set({ type: e.target.value })}
              >
                {ROLE_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </SelectField>
            </Field>
          )}
          <Field label="Role">
            <TextInput value={form.role} onChange={(e) => set({ role: e.target.value })} />
          </Field>
          <Field label="Status">
            <TextInput value={form.status} onChange={(e) => set({ status: e.target.value })} />
          </Field>
          <Field label="Engaged party">
            <Combobox
              ui="ui.partyRoles.party"
              placeholder="Choose a person or organization"
              value={form.party?.id ?? ''}
              options={choices.map((p) => ({
                value: p.id,
                label: `${p.name} · ${kindWord(p.kind)}`,
              }))}
              onQueryChange={setTyped}
              onChange={(id) => set({ party: choices.find((p) => p.id === id) ?? null })}
            />
          </Field>
          {parties.status === 'error' && (
            <Note tone="negative">Failed to load the parties: {explain(parties.error)}.</Note>
          )}
          <Field label="Specification">
            <SelectField
              data-ui="ui.partyRoles.specification"
              value={form.specificationId ?? ''}
              onChange={(e) => set({ specificationId: e.target.value || null })}
            >
              <option value="">None</option>
              {specifications.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
              {!specificationKnown && form.specificationId !== null && (
                <option value={form.specificationId}>
                  {role?.specification?.name || 'Current specification'}
                </option>
              )}
            </SelectField>
          </Field>
          <Field label="Description">
            <TextInput
              value={form.description}
              onChange={(e) => set({ description: e.target.value })}
            />
          </Field>
        </fieldset>
      </div>
      <DialogFooter>
        <Footer
          write={write}
          onRefresh={() => onDone('Refreshed')}
          left={
            role ? (
              <InlineDelete
                noun="party role"
                ui="ui.partyRoles.delete"
                confirming={confirming}
                setConfirming={setConfirming}
                busy={write.busy}
                onDelete={() =>
                  void write.run(async () => {
                    setConfirming(false);
                    await deleteRole(role.id);
                    return `${role.name} deleted`;
                  })
                }
              />
            ) : undefined
          }
        >
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            disabled={!valid || body === null || write.busy}
            onClick={() =>
              body !== null &&
              void write.run(async () => {
                if (role) {
                  await patchRole(role.id, body);
                  return `${form.name.trim()} saved`;
                }
                await createRole(body);
                return `${form.name.trim()} created`;
              })
            }
          >
            {role ? 'Save' : 'Create'}
          </Button>
        </Footer>
      </DialogFooter>
    </>
  );
}

/** Delete, then "Delete this <noun>? Yes / No" in its place. */
function InlineDelete({
  noun,
  ui,
  confirming,
  setConfirming,
  busy,
  onDelete,
}: {
  noun: string;
  ui: string;
  confirming: boolean;
  setConfirming: (value: boolean) => void;
  busy: boolean;
  onDelete: () => void;
}) {
  if (confirming)
    return (
      <span className="bss-confirm" data-ui={`${ui}Confirm`}>
        <span className="ask">Delete this {noun}?</span>
        <Button variant="danger" small disabled={busy} onClick={onDelete}>
          Yes
        </Button>
        <Button small disabled={busy} onClick={() => setConfirming(false)}>
          No
        </Button>
      </span>
    );
  return (
    <Button
      variant="quiet"
      tone="negative"
      data-ui={ui}
      disabled={busy}
      onClick={() => setConfirming(true)}
    >
      Delete
    </Button>
  );
}

// --- specifications ---

const SPECIFICATION_COLUMNS: Column[] = [
  { key: 'name', label: 'Name', width: 'minmax(0, 1fr)' },
  { key: 'version', label: 'Version', width: '120px' },
  { key: 'lifecycle', label: 'Lifecycle status', width: '160px' },
  { key: 'status', label: 'Status', width: '140px' },
  { key: 'description', label: 'Description', width: 'minmax(0, 1.4fr)' },
];

function SpecificationsTab({ tabs }: { tabs: ReactNode }) {
  const toast = useToast();
  const [version, setVersion] = useState(0);
  const [offset, setOffset] = usePageOffset(`party-role-specifications:${version}`);
  const resource = useResource(`party-role-specifications:${version}:${offset}`, (signal) =>
    loadSpecificationPage(offset, signal),
  );
  const [dialog, setDialog] = useState<{ kind: 'new' } | { kind: 'edit'; id: string } | null>(null);
  const done = (message: string) => {
    setDialog(null);
    toast(message);
    setVersion((v) => v + 1);
  };
  // the free text wraps: an ellipsized last column would reach the panel border (#597)
  const cell = (text: string, wrap = false) =>
    text ? <span className={wrap ? 'wrap-anywhere' : 'ellipsis'}>{text}</span> : dash;

  return (
    <div className="bss-screen" data-ui="ui.partyRoles.specifications">
      <div className="bss-title-row">
        <PageHeader title="Party roles" />
        <Button
          variant="primary"
          data-ui="ui.partyRoles.newSpecification"
          onClick={() => setDialog({ kind: 'new' })}
        >
          <Icon name="plus" size={14} />
          New specification
        </Button>
      </div>
      <div className="bss-toolbar">{tabs}</div>
      <Panel>
        <div role="table" aria-label="Party role specifications">
          <TableHead columns={SPECIFICATION_COLUMNS} />
          <ListState
            resource={resource}
            columns={SPECIFICATION_COLUMNS}
            errorTitle="Failed to load party role specifications"
            empty={{
              title: 'No party role specifications yet',
              text: 'A specification names a kind of party role; a role may refer to one.',
            }}
            count={(d) => d.items.length}
            rows={(d) => d.items}
            onResetFilters={() => {}}
          >
            {(rows, d) => (
              <>
                {rows.map((s) => (
                  <TableRow
                    key={s.id}
                    columns={SPECIFICATION_COLUMNS}
                    onClick={() => setDialog({ kind: 'edit', id: s.id })}
                    cells={{
                      name: <span className="bss-name ellipsis">{s.name}</span>,
                      version: cell(s.version),
                      lifecycle: cell(s.lifecycleStatus),
                      status: cell(s.status),
                      description: cell(s.description, true),
                    }}
                  />
                ))}
                <PageFooter
                  offset={d.offset}
                  shown={rows.length}
                  more={d.more}
                  size={ROLE_PAGE}
                  onOffset={setOffset}
                  ui="ui.partyRoles.specifications"
                  note="a specification a role refers to cannot be deleted"
                />
              </>
            )}
          </ListState>
        </div>
      </Panel>
      {dialog !== null && (
        <SpecificationModal
          id={dialog.kind === 'edit' ? dialog.id : null}
          onClose={() => setDialog(null)}
          onDone={done}
        />
      )}
    </div>
  );
}

function SpecificationModal({
  id,
  onClose,
  onDone,
}: {
  id: string | null;
  onClose: () => void;
  onDone: (message: string) => void;
}) {
  const specification = useResource(`party-role-specification:${id ?? 'new'}`, (signal) =>
    id === null ? Promise.resolve(null) : loadSpecification(id, signal),
  );
  const title =
    id === null
      ? 'New party role specification'
      : specification.status === 'ok' && specification.data
        ? specification.data.name
        : 'Party role specification';
  return (
    <Dialog
      onSubmit={submitDialogPrimary}
      title={title}
      size="M"
      onClose={onClose}
      ui="ui.partyRoles.specificationForm"
    >
      {specification.status === 'loading' && (
        <div className="bss-modal-body">
          <SkeletonRows columns={[{ key: 'a', label: '', width: '1fr' }]} rows={4} />
        </div>
      )}
      {specification.status === 'error' && (
        <div className="bss-modal-body">
          <ErrorBlock
            title="Failed to load the specification"
            error={specification.error}
            onRetry={specification.retry}
          />
        </div>
      )}
      {specification.status === 'ok' && (
        <SpecificationBody specification={specification.data} onClose={onClose} onDone={onDone} />
      )}
    </Dialog>
  );
}

function SpecificationBody({
  specification,
  onClose,
  onDone,
}: {
  specification: RoleSpecification | null;
  onClose: () => void;
  onDone: (message: string) => void;
}) {
  const before = specificationForm(specification);
  const [form, setForm] = useState<SpecificationForm>(before);
  const [confirming, setConfirming] = useState(false);
  const write = useWrite(onDone);
  const set = (change: Partial<SpecificationForm>) => setForm({ ...form, ...change });
  const valid = form.name.trim() !== '';
  const body = specification
    ? specificationPatchBody(before, form)
    : valid
      ? specificationCreateBody(form)
      : null;
  const text = (key: keyof SpecificationForm, label: string) => (
    <Field label={label}>
      <TextInput value={form[key]} onChange={(e) => set({ [key]: e.target.value })} />
    </Field>
  );

  return (
    <>
      <div className="bss-modal-body">
        <fieldset className="bss-form bss-write-fields" disabled={write.busy}>
          {text('name', 'Name')}
          {text('description', 'Description')}
          {text('version', 'Version')}
          {text('lifecycleStatus', 'Lifecycle status')}
          {text('status', 'Status')}
        </fieldset>
      </div>
      <DialogFooter>
        <Footer
          write={write}
          onRefresh={() => onDone('Refreshed')}
          left={
            specification ? (
              <InlineDelete
                noun="specification"
                ui="ui.partyRoles.deleteSpecification"
                confirming={confirming}
                setConfirming={setConfirming}
                busy={write.busy}
                onDelete={() =>
                  void write.run(async () => {
                    setConfirming(false);
                    await deleteSpecification(specification.id);
                    return `${specification.name} deleted`;
                  })
                }
              />
            ) : undefined
          }
        >
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            disabled={!valid || body === null || write.busy}
            onClick={() =>
              body !== null &&
              void write.run(async () => {
                if (specification) {
                  await patchSpecification(specification.id, body);
                  return `${form.name.trim()} saved`;
                }
                await createSpecification(body);
                return `${form.name.trim()} created`;
              })
            }
          >
            {specification ? 'Save' : 'Create'}
          </Button>
        </Footer>
      </DialogFooter>
    </>
  );
}
