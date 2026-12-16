import type { ReactNode } from 'react';

/** Render option for a row-level primitive: rows sit in a table, as on every screen
 * (src/test/tableRoles.ts). */
export const inTable = {
  wrapper: ({ children }: { children: ReactNode }) => (
    <div role="table" aria-label="Test table">
      {children}
    </div>
  ),
};
