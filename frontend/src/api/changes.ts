import { getPage } from './client';
import type { components } from './generated/internal';

// Who changed a resource, and when (#731): GET /internal/v1/changes, admin-only like the
// System screens. One resource's recorded TMF events, newest first, kept 13 months.

export type Change = components['schemas']['Change'];
/** The resources whose cards show a History panel (#870), as the events name them. */
export type ChangedResource =
  'customer' | 'billingAccount' | 'product' | 'productOffering' | 'productOfferingPrice';

export const CHANGES_PAGE = 20;

export async function loadChanges(
  resource: ChangedResource,
  id: string,
  offset: number,
  signal: AbortSignal,
): Promise<{ items: Change[]; more: boolean; offset: number }> {
  const page = await getPage<Change>(
    `/internal/v1/changes?resource=${resource}&id=${id}&offset=${offset}&limit=${CHANGES_PAGE}`,
    signal,
  );
  return { ...page, offset };
}
