// TMF669 party roles and their specifications as the Party roles screen shows them (#649).
// A party role is a TMF632 individual or organization (its engagedParty) in a role other
// than customer; a specification is a named template a role may refer to. Both are records:
// they gate nothing (docs/decisions/tmf-api.md, "TMF669 party roles and TMF672
// permissions"). The bodies are typed by hand: only the attributes the screen edits.

import { getJson, getPage, patchJson, postJson, request } from './client';
import type { PartyKind } from './subscribers';

const BASE = '/tmf-api/partyRoleManagement/v5';
const ROLES = `${BASE}/partyRole`;
const SPECIFICATIONS = `${BASE}/partyRoleSpecification`;

/** The PartyRole discriminator's types; a Customer is TMF629's. */
export const ROLE_TYPES = ['PartyRole', 'Supplier', 'Producer', 'Consumer', 'BusinessPartner'];
export const ROLE_PAGE = 50;

interface RefBody {
  id?: string;
  name?: string;
  '@referredType'?: string;
}
interface RoleBody {
  id?: string;
  '@type'?: string;
  name?: string;
  role?: string;
  status?: string;
  description?: string;
  engagedParty?: RefBody;
  partyRoleSpecification?: RefBody;
}
interface SpecificationBody {
  id?: string;
  name?: string;
  description?: string;
  version?: string;
  lifecycleStatus?: string;
  status?: string;
}

export interface PartyRef {
  id: string;
  kind: PartyKind;
  name: string;
}

export interface PartyRole {
  id: string;
  type: string;
  name: string;
  role: string;
  status: string;
  description: string;
  party: PartyRef;
  specification: { id: string; name: string } | null;
}

export interface RoleSpecification {
  id: string;
  name: string;
  description: string;
  version: string;
  lifecycleStatus: string;
  status: string;
}

function need<T>(value: T | undefined | null, what: string): T {
  if (value === undefined || value === null) throw new Error(`The server sent no ${what}`);
  return value;
}

export function toRole(body: RoleBody): PartyRole {
  const party = need(body.engagedParty, 'engagedParty');
  const specification = body.partyRoleSpecification;
  return {
    id: need(body.id, 'party role id'),
    type: body['@type'] ?? 'PartyRole',
    name: body.name ?? '',
    role: body.role ?? '',
    status: body.status ?? '',
    description: body.description ?? '',
    party: {
      id: need(party.id, 'engagedParty id'),
      kind: party['@referredType'] === 'Organization' ? 'Organization' : 'Individual',
      name: party.name ?? '',
    },
    // a reference stored as sent before #639 may have no id: shown, not editable
    specification:
      specification?.id === undefined
        ? null
        : { id: specification.id, name: specification.name ?? '' },
  };
}

export function toSpecification(body: SpecificationBody): RoleSpecification {
  return {
    id: need(body.id, 'party role specification id'),
    name: body.name ?? '',
    description: body.description ?? '',
    version: body.version ?? '',
    lifecycleStatus: body.lifecycleStatus ?? '',
    status: body.status ?? '',
  };
}

// --- party roles ---

export interface RoleFilter {
  type: string | null;
  /** exact, as the server filters */
  status: string;
  partyId: string | null;
}

export async function loadRolePage(
  filter: RoleFilter,
  offset: number,
  signal: AbortSignal,
): Promise<{ items: PartyRole[]; more: boolean; offset: number }> {
  const query = new URLSearchParams();
  if (filter.type) query.set('@type', filter.type);
  if (filter.status.trim()) query.set('status', filter.status.trim());
  if (filter.partyId) query.set('engagedParty.id', filter.partyId);
  query.set('offset', String(offset));
  query.set('limit', String(ROLE_PAGE));
  const page = await getPage<RoleBody>(`${ROLES}?${query}`, signal);
  return { items: page.items.map(toRole), more: page.more, offset };
}

export async function loadRole(id: string, signal: AbortSignal): Promise<PartyRole> {
  return toRole(await getJson<RoleBody>(`${ROLES}/${id}`, signal));
}

export interface RoleForm {
  type: string;
  name: string;
  role: string;
  status: string;
  description: string;
  party: PartyRef | null;
  specificationId: string | null;
}

export function roleForm(role: PartyRole | null): RoleForm {
  return role
    ? {
        type: role.type,
        name: role.name,
        role: role.role,
        status: role.status,
        description: role.description,
        party: role.party,
        specificationId: role.specification?.id ?? null,
      }
    : {
        type: 'PartyRole',
        name: '',
        role: '',
        status: '',
        description: '',
        party: null,
        specificationId: null,
      };
}

const partyRef = (party: PartyRef) => ({
  id: party.id,
  '@type': 'PartyRef',
  '@referredType': party.kind,
});
const specificationRef = (id: string) => ({ id, '@type': 'PartyRoleSpecificationRef' });

/** The POST body: the empty free-text attributes are left out. */
export function roleCreateBody(form: RoleForm): Record<string, unknown> {
  const party = need(form.party, 'engaged party');
  const body: Record<string, unknown> = {
    '@type': form.type,
    name: form.name.trim(),
    engagedParty: partyRef(party),
  };
  for (const key of ['role', 'status', 'description'] as const) {
    if (form[key].trim()) body[key] = form[key].trim();
  }
  if (form.specificationId) body.partyRoleSpecification = specificationRef(form.specificationId);
  return body;
}

/** The merge patch: only what changed; a cleared attribute is null (removed). `@type`
 * cannot change and is never sent. Null when nothing changed. */
export function rolePatchBody(before: RoleForm, after: RoleForm): Record<string, unknown> | null {
  const body: Record<string, unknown> = {};
  if (after.name.trim() !== before.name) body.name = after.name.trim();
  for (const key of ['role', 'status', 'description'] as const) {
    const value = after[key].trim();
    if (value !== before[key]) body[key] = value === '' ? null : value;
  }
  if (after.party && after.party.id !== before.party?.id) body.engagedParty = partyRef(after.party);
  if (after.specificationId !== before.specificationId) {
    body.partyRoleSpecification =
      after.specificationId === null ? null : specificationRef(after.specificationId);
  }
  return Object.keys(body).length === 0 ? null : body;
}

export async function createRole(body: Record<string, unknown>): Promise<void> {
  await postJson(ROLES, body);
}

export async function patchRole(id: string, body: Record<string, unknown>): Promise<void> {
  await patchJson(`${ROLES}/${id}`, body);
}

export async function deleteRole(id: string): Promise<void> {
  await request('DELETE', `${ROLES}/${id}`);
}

// --- specifications ---

/** Every specification, for the list and the role dialog's choice (100 a page). */
export async function loadSpecificationPage(
  offset: number,
  signal: AbortSignal,
): Promise<{ items: RoleSpecification[]; more: boolean; offset: number }> {
  const page = await getPage<SpecificationBody>(
    `${SPECIFICATIONS}?offset=${offset}&limit=${ROLE_PAGE}`,
    signal,
  );
  return { items: page.items.map(toSpecification), more: page.more, offset };
}

export async function loadSpecificationChoices(signal: AbortSignal): Promise<RoleSpecification[]> {
  const page = await getPage<SpecificationBody>(
    `${SPECIFICATIONS}?fields=name&offset=0&limit=100`,
    signal,
  );
  return page.items.map(toSpecification);
}

export async function loadSpecification(
  id: string,
  signal: AbortSignal,
): Promise<RoleSpecification> {
  return toSpecification(await getJson<SpecificationBody>(`${SPECIFICATIONS}/${id}`, signal));
}

export type SpecificationForm = Omit<RoleSpecification, 'id'>;
const SPECIFICATION_FIELDS = [
  'name',
  'description',
  'version',
  'lifecycleStatus',
  'status',
] as const;

export function specificationForm(specification: RoleSpecification | null): SpecificationForm {
  return {
    name: specification?.name ?? '',
    description: specification?.description ?? '',
    version: specification?.version ?? '',
    lifecycleStatus: specification?.lifecycleStatus ?? '',
    status: specification?.status ?? '',
  };
}

export function specificationCreateBody(form: SpecificationForm): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  for (const key of SPECIFICATION_FIELDS) {
    if (form[key].trim()) body[key] = form[key].trim();
  }
  return body;
}

export function specificationPatchBody(
  before: SpecificationForm,
  after: SpecificationForm,
): Record<string, unknown> | null {
  const body: Record<string, unknown> = {};
  for (const key of SPECIFICATION_FIELDS) {
    const value = after[key].trim();
    if (value !== before[key]) body[key] = value === '' && key !== 'name' ? null : value;
  }
  return Object.keys(body).length === 0 ? null : body;
}

export async function createSpecification(body: Record<string, unknown>): Promise<void> {
  await postJson(SPECIFICATIONS, body);
}

export async function patchSpecification(id: string, body: Record<string, unknown>): Promise<void> {
  await patchJson(`${SPECIFICATIONS}/${id}`, body);
}

export async function deleteSpecification(id: string): Promise<void> {
  await request('DELETE', `${SPECIFICATIONS}/${id}`);
}
