import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { App } from '../app/App';
import { expectUi } from '../test/expectUi';
import {
  CONTEXT,
  json,
  NAV_RUNS,
  noRuns,
  pending,
  stubFetch,
  tmfError,
  type Handler,
} from '../test/fetch';

// The Party roles screen (#649): TMF669 partyRole and partyRoleSpecification. The write
// bodies pinned here are replayed against the API in tests/internal/test_ui_requests.py.

const BASE = '/tmf-api/partyRoleManagement/v5';
const ROLES = `${BASE}/partyRole`;
const SPECS = `${BASE}/partyRoleSpecification`;
const LIST = `GET ${ROLES}?offset=0&limit=50`;
const SPEC_LIST = `GET ${SPECS}?offset=0&limit=50`;
const SPEC_CHOICES = `GET ${SPECS}?fields=name&offset=0&limit=100`;

const R1 = 'e0000001-0000-4000-8000-000000000001';
const R2 = 'e0000002-0000-4000-8000-000000000002';
const S1 = '5e000001-0000-4000-8000-000000000001';
const S2 = '5e000002-0000-4000-8000-000000000002';
const ROMASHKA = 'cccc3333-0000-4000-8000-000000000003';
const OLGA = 'aaaa1111-0000-4000-8000-000000000002';

const PARTIES = [
  { id: OLGA, kind: 'Individual', name: 'Olga Kuznetsova' },
  { id: ROMASHKA, kind: 'Organization', name: 'Romashka LLC' },
];

const SUPPLIER_SPEC = {
  id: S1,
  href: `${SPECS}/${S1}`,
  '@type': 'PartyRoleSpecification',
  name: 'Supplier',
  version: '1.0',
  lifecycleStatus: 'active',
  status: 'approved',
  description: 'Ships handsets',
};
const AGENT_SPEC = {
  id: S2,
  href: `${SPECS}/${S2}`,
  '@type': 'PartyRoleSpecification',
  name: 'Agent',
};

const SUPPLIER = {
  id: R1,
  href: `${ROLES}/${R1}`,
  '@type': 'Supplier',
  name: 'Handset supplier',
  role: 'handset vendor',
  status: 'approved',
  description: 'Ships the demo handsets',
  engagedParty: {
    id: ROMASHKA,
    name: 'Romashka LLC',
    '@type': 'PartyRef',
    '@referredType': 'Organization',
  },
  partyRoleSpecification: {
    id: S1,
    name: 'Supplier',
    '@type': 'PartyRoleSpecificationRef',
    '@referredType': 'PartyRoleSpecification',
  },
};
const PARTNER = {
  id: R2,
  href: `${ROLES}/${R2}`,
  '@type': 'BusinessPartner',
  name: 'Reseller',
  engagedParty: {
    id: OLGA,
    name: 'Olga Kuznetsova',
    '@type': 'PartyRef',
    '@referredType': 'Individual',
  },
};

function backend(extra: Record<string, Handler> = {}) {
  return stubFetch({
    'GET /internal/v1/context': () => json(CONTEXT),
    'GET /internal/v1/session': () =>
      json({ username: 'i.petrova', role: 'user', mustChangePassword: false }),
    [NAV_RUNS]: noRuns,
    'GET /internal/v1/party?*': (url) => {
      const q = (new URL(url ?? '', 'http://test').searchParams.get('q') ?? '').toLowerCase();
      return json(PARTIES.filter((p) => p.name.toLowerCase().startsWith(q)));
    },
    [LIST]: () => json([SUPPLIER, PARTNER]),
    [SPEC_CHOICES]: () => json([SUPPLIER_SPEC, AGENT_SPEC]),
    [SPEC_LIST]: () => json([SUPPLIER_SPEC, AGENT_SPEC]),
    [`GET ${ROLES}/${R1}`]: () => json(SUPPLIER),
    [`GET ${ROLES}/${R2}`]: () => json(PARTNER),
    [`GET ${SPECS}/${S1}`]: () => json(SUPPLIER_SPEC),
    [`GET ${SPECS}/${S2}`]: () => json(AGENT_SPEC),
    ...extra,
  });
}

async function open() {
  window.history.replaceState(null, '', '/party-roles');
  render(<App />);
  await screen.findByText('Handset supplier');
}

const writes = (fetchMock: ReturnType<typeof stubFetch>['fetchMock']) =>
  fetchMock.mock.calls
    .filter(([, init]) => init?.method && init.method !== 'GET')
    .map(([url, init]) => [init?.method, String(url), init?.body ?? null]);

const rowOf = (name: string) =>
  screen.getAllByRole('row').find((r) => within(r).queryByText(name)) as HTMLElement;

const change = (dialog: HTMLElement, label: string | RegExp, value: string) =>
  fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });

async function pick(dialog: HTMLElement, name: string, option: RegExp) {
  const input = within(dialog).getByRole('combobox', { name });
  fireEvent.focus(input);
  fireEvent.change(input, { target: { value: '' } });
  fireEvent.click(await within(dialog).findByRole('option', { name: option }));
}

describe('party roles', () => {
  it('lists type, role, status, the engaged party linked to Parties and the specification', async () => {
    backend();
    await open();
    expectUi('ui.partyRoles');
    expectUi('ui.partyRoles.list');
    const supplier = rowOf('Handset supplier');
    expect(
      within(supplier).getByText('Supplier', { selector: '[data-col="type"] *' }),
    ).toBeTruthy();
    expect(within(supplier).getByText('handset vendor')).toBeTruthy();
    expect(within(supplier).getByText('approved')).toBeTruthy();
    const link = within(supplier).getByRole('link', { name: 'Romashka LLC' });
    expect(link.getAttribute('href')).toBe('/parties');
    expect(within(supplier).getByText(/organization/)).toBeTruthy();
    const partner = rowOf('Reseller');
    expect(within(partner).getByText('BusinessPartner')).toBeTruthy();
    expect(within(partner).getByText(/person/)).toBeTruthy();
    // no role, status or specification: a dash each
    expect(within(partner).getAllByText('—')).toHaveLength(3);
  });

  it('is reachable from the sidebar, next to Parties', async () => {
    backend();
    window.history.replaceState(null, '', '/nowhere');
    render(<App />);
    const nav = await screen.findByRole('navigation', { name: 'Main' });
    const item = within(nav).getByRole('link', { name: 'Party roles' });
    expect(item.getAttribute('title')).toBe('TMF669 partyRole');
    fireEvent.click(item);
    expect(await screen.findByText('Handset supplier')).toBeTruthy();
    expect(window.location.pathname).toBe('/party-roles');
  });

  it('shows the empty state and a load error with a retry', async () => {
    let calls = 0;
    backend({
      [LIST]: () => (calls++ === 0 ? tmfError(500, 'database down') : json([])),
    });
    window.history.replaceState(null, '', '/party-roles');
    render(<App />);
    expect(await screen.findByText('Failed to load party roles')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Retry/ }));
    expect(await screen.findByText('No party roles yet')).toBeTruthy();
  });

  it('filters on the server by @type, status and engaged party', async () => {
    const { calls } = backend({
      [`GET ${ROLES}?*`]: () => json([SUPPLIER], { more: false }),
    });
    await open();
    fireEvent.click(
      within(screen.getByRole('group', { name: 'Type' })).getByRole('button', { name: 'Supplier' }),
    );
    await waitFor(() => expect(calls).toContain(`GET ${ROLES}?%40type=Supplier&offset=0&limit=50`));
    fireEvent.change(screen.getByLabelText('Filter by status'), { target: { value: 'approved' } });
    await waitFor(() =>
      expect(calls).toContain(`GET ${ROLES}?%40type=Supplier&status=approved&offset=0&limit=50`),
    );
    const party = screen.getByRole('combobox', { name: 'Filter by engaged party' });
    expectUi('ui.partyRoles.partyFilter');
    fireEvent.focus(party);
    fireEvent.click(await screen.findByRole('option', { name: /Romashka LLC/ }));
    await waitFor(() =>
      expect(calls).toContain(
        `GET ${ROLES}?%40type=Supplier&status=approved&engagedParty.id=${ROMASHKA}&offset=0&limit=50`,
      ),
    );
    // the party filter clears with its button, the others stay
    const before = calls.filter((c) => c.startsWith(`GET ${ROLES}?`)).length;
    fireEvent.click(screen.getByRole('button', { name: 'Any engaged party' }));
    expect(screen.queryByRole('button', { name: 'Any engaged party' })).toBeNull();
    await waitFor(() =>
      expect(calls.filter((c) => c.startsWith(`GET ${ROLES}?`)).length).toBeGreaterThan(before),
    );
    expect(calls.at(-1)).toBe(`GET ${ROLES}?%40type=Supplier&status=approved&offset=0&limit=50`);
  });

  it('creates a party role: POST with the type, the party ref and the specification', async () => {
    const { fetchMock } = backend({
      [`POST ${ROLES}`]: () => json({ ...SUPPLIER, id: R1 }, { status: 201 }),
    });
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'New party role' }));
    expectUi('ui.partyRoles.new');
    const dialog = await screen.findByRole('dialog', { name: 'New party role' });
    expectUi('ui.partyRoles.form');
    const create = (await within(dialog).findByRole('button', {
      name: 'Create',
    })) as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    change(dialog, 'Name', ' Handset supplier ');
    fireEvent.change(within(dialog).getByLabelText('Type'), { target: { value: 'Supplier' } });
    expectUi('ui.partyRoles.type');
    change(dialog, 'Role', 'handset vendor');
    change(dialog, 'Status', 'approved');
    expect(create.disabled).toBe(true); // no engaged party yet
    await pick(dialog, 'Engaged party', /Romashka LLC/);
    expectUi('ui.partyRoles.party');
    fireEvent.change(within(dialog).getByLabelText('Specification'), { target: { value: S1 } });
    expectUi('ui.partyRoles.specification');
    change(dialog, 'Description', 'Ships the demo handsets');
    fireEvent.click(create);
    await screen.findByText('Handset supplier created');
    expect(writes(fetchMock)).toEqual([
      [
        'POST',
        ROLES,
        JSON.stringify({
          '@type': 'Supplier',
          name: 'Handset supplier',
          engagedParty: { id: ROMASHKA, '@type': 'PartyRef', '@referredType': 'Organization' },
          role: 'handset vendor',
          status: 'approved',
          description: 'Ships the demo handsets',
          partyRoleSpecification: { id: S1, '@type': 'PartyRoleSpecificationRef' },
        }),
      ],
    ]);
  });

  it('creates the plainest role: name and party only, @type PartyRole', async () => {
    const { fetchMock } = backend({
      [`POST ${ROLES}`]: () => json({ ...PARTNER, id: R2 }, { status: 201 }),
    });
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'New party role' }));
    const dialog = await screen.findByRole('dialog', { name: 'New party role' });
    await within(dialog).findByLabelText('Name');
    change(dialog, 'Name', 'Agent');
    await pick(dialog, 'Engaged party', /Olga Kuznetsova/);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
    await screen.findByText('Agent created');
    expect(writes(fetchMock)).toEqual([
      [
        'POST',
        ROLES,
        '{"@type":"PartyRole","name":"Agent","engagedParty":{"id":"' +
          OLGA +
          '","@type":"PartyRef","@referredType":"Individual"}}',
      ],
    ]);
  });

  it('edits from the record read by id: PATCH of only the changed fields, cleared = null', async () => {
    const { fetchMock, calls } = backend({
      [`PATCH ${ROLES}/${R1}`]: () => json(SUPPLIER),
    });
    await open();
    fireEvent.click(screen.getByText('Handset supplier'));
    const dialog = await screen.findByRole('dialog', { name: 'Handset supplier' });
    expect(calls).toContain(`GET ${ROLES}/${R1}`);
    // @type cannot change: shown read-only, never sent
    const type = within(dialog).getByLabelText('Type (cannot change)') as HTMLInputElement;
    expect(type.value).toBe('Supplier');
    expect(type.readOnly).toBe(true);
    const save = within(dialog).getByRole('button', { name: 'Save' }) as HTMLButtonElement;
    expect(save.disabled).toBe(true); // nothing changed
    expect(within(dialog).getByRole('combobox', { name: 'Engaged party' })).toHaveProperty(
      'value',
      'Romashka LLC · organization',
    );
    change(dialog, 'Role', '');
    change(dialog, 'Status', 'suspended');
    fireEvent.change(within(dialog).getByLabelText('Specification'), { target: { value: '' } });
    await pick(dialog, 'Engaged party', /Olga Kuznetsova/);
    fireEvent.click(save);
    await screen.findByText('Handset supplier saved');
    expect(writes(fetchMock)).toEqual([
      [
        'PATCH',
        `${ROLES}/${R1}`,
        JSON.stringify({
          role: null,
          status: 'suspended',
          engagedParty: { id: OLGA, '@type': 'PartyRef', '@referredType': 'Individual' },
          partyRoleSpecification: null,
        }),
      ],
    ]);
  });

  it('shows a 422 in the dialog and keeps the values', async () => {
    backend({
      [`PATCH ${ROLES}/${R2}`]: () =>
        tmfError(422, 'partyRoleSpecification 5e000002 does not exist'),
    });
    await open();
    fireEvent.click(screen.getByText('Reseller'));
    const dialog = await screen.findByRole('dialog', { name: 'Reseller' });
    fireEvent.change(within(dialog).getByLabelText('Specification'), { target: { value: S2 } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert.textContent).toContain('does not exist');
    expect(within(dialog).getByLabelText('Specification')).toHaveProperty('value', S2);
  });

  it('deletes after an inline confirmation: DELETE, no body', async () => {
    const { fetchMock } = backend({
      [`DELETE ${ROLES}/${R2}`]: () => new Response(null, { status: 204 }),
    });
    await open();
    fireEvent.click(screen.getByText('Reseller'));
    const dialog = await screen.findByRole('dialog', { name: 'Reseller' });
    expectUi('ui.partyRoles.delete');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
    expectUi('ui.partyRoles.deleteConfirm');
    expect(within(dialog).getByText('Delete this party role?')).toBeTruthy();
    // No steps back
    fireEvent.click(within(dialog).getByRole('button', { name: 'No' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes' }));
    await screen.findByText('Reseller deleted');
    expect(writes(fetchMock)).toEqual([['DELETE', `${ROLES}/${R2}`, null]]);
  });

  it('shows a record that failed to load with a retry', async () => {
    let calls = 0;
    backend({
      [`GET ${ROLES}/${R2}`]: () => (calls++ === 0 ? tmfError(500, 'database down') : pending()),
    });
    await open();
    fireEvent.click(screen.getByText('Reseller'));
    expect(await screen.findByText('Failed to load the party role')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Retry/ }));
    expect(calls).toBe(2);
  });
});

describe('party role specifications', () => {
  async function specifications() {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Specifications' }));
    expectUi('ui.partyRoles.specificationsTab');
    await screen.findByText('Ships handsets');
    expectUi('ui.partyRoles.specifications');
  }

  it('lists name, version, lifecycle status and status', async () => {
    backend();
    await specifications();
    const row = rowOf('Ships handsets');
    for (const text of ['Supplier', '1.0', 'active', 'approved']) {
      expect(within(row).getByText(text)).toBeTruthy();
    }
    expect(within(rowOf('Agent')).getAllByText('—')).toHaveLength(4);
    fireEvent.click(screen.getByRole('button', { name: 'Roles' }));
    expectUi('ui.partyRoles.rolesTab');
    expect(await screen.findByText('Handset supplier')).toBeTruthy();
  });

  it('creates: POST with the name and the filled attributes only', async () => {
    const { fetchMock } = backend({
      [`POST ${SPECS}`]: () => json(SUPPLIER_SPEC, { status: 201 }),
    });
    await specifications();
    fireEvent.click(screen.getByRole('button', { name: 'New specification' }));
    expectUi('ui.partyRoles.newSpecification');
    const dialog = await screen.findByRole('dialog', { name: 'New party role specification' });
    expectUi('ui.partyRoles.specificationForm');
    const create = within(dialog).getByRole('button', { name: 'Create' }) as HTMLButtonElement;
    expect(create.disabled).toBe(true); // the name is required
    change(dialog, 'Name', 'Distributor');
    change(dialog, 'Version', '2');
    change(dialog, 'Lifecycle status', 'draft');
    fireEvent.click(create);
    await screen.findByText('Distributor created');
    expect(writes(fetchMock)).toEqual([
      ['POST', SPECS, '{"name":"Distributor","version":"2","lifecycleStatus":"draft"}'],
    ]);
  });

  it('edits: PATCH of the changed attributes, a cleared one is null', async () => {
    const { fetchMock, calls } = backend({
      [`PATCH ${SPECS}/${S1}`]: () => json(SUPPLIER_SPEC),
    });
    await specifications();
    fireEvent.click(screen.getByText('Ships handsets'));
    const dialog = await screen.findByRole('dialog', { name: 'Supplier' });
    expect(calls).toContain(`GET ${SPECS}/${S1}`);
    change(dialog, 'Description', '');
    change(dialog, 'Lifecycle status', 'retired');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await screen.findByText('Supplier saved');
    expect(writes(fetchMock)).toEqual([
      ['PATCH', `${SPECS}/${S1}`, '{"description":null,"lifecycleStatus":"retired"}'],
    ]);
  });

  it('shows the server 409 while a role refers to it, then deletes another', async () => {
    const { fetchMock } = backend({
      [`DELETE ${SPECS}/${S1}`]: () =>
        tmfError(409, 'partyRoleSpecification is referenced by 1 partyRole'),
      [`DELETE ${SPECS}/${S2}`]: () => new Response(null, { status: 204 }),
    });
    await specifications();
    fireEvent.click(screen.getByText('Ships handsets'));
    let dialog = await screen.findByRole('dialog', { name: 'Supplier' });
    expectUi('ui.partyRoles.deleteSpecification');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert.textContent).toContain('1 partyRole');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    fireEvent.click(await screen.findByText('Agent'));
    dialog = await screen.findByRole('dialog', { name: 'Agent' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes' }));
    await screen.findByText('Agent deleted');
    expect(writes(fetchMock)).toEqual([
      ['DELETE', `${SPECS}/${S1}`, null],
      ['DELETE', `${SPECS}/${S2}`, null],
    ]);
  });
});
