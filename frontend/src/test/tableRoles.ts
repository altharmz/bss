// #681: the ARIA table structure axe checks in the browser (aria-required-parent,
// aria-required-children), checked on every rendered component test so card tabs and
// dialogs the e2e audit never opens follow it too. Elements without a role attribute are
// transparent, as they are to assistive technology; a native control or link counts.

const TABLE_ROLES = new Set(['table', 'grid', 'treegrid']);
const GROUP_ROLES = new Set([...TABLE_ROLES, 'rowgroup']);
const INTERACTIVE = 'button, a[href], input, select, textarea, h1, h2, h3, h4, h5, h6';

function describe(element: Element): string {
  return element.outerHTML.slice(0, 120);
}

/** Rows outside a table, and table content outside a row. */
export function tableRoleProblems(root: ParentNode = document): string[] {
  const problems: string[] = [];
  for (const row of Array.from(root.querySelectorAll('[role="row"], [role="rowgroup"]'))) {
    const parent = row.parentElement?.closest('[role]')?.getAttribute('role') ?? '';
    const allowed = row.getAttribute('role') === 'row' ? GROUP_ROLES : TABLE_ROLES;
    if (!allowed.has(parent)) problems.push(`row outside a table: ${describe(row)}`);
  }
  for (const group of Array.from(root.querySelectorAll('[role]'))) {
    if (!GROUP_ROLES.has(group.getAttribute('role') ?? '')) continue;
    const walk = (element: Element) => {
      for (const child of Array.from(element.children)) {
        const role = child.getAttribute('role');
        if (role === 'row' || role === 'rowgroup') continue;
        if (
          (role !== null && role !== 'none' && role !== 'presentation') ||
          child.matches(INTERACTIVE)
        )
          problems.push(`not in a row of a ${group.getAttribute('role')}: ${describe(child)}`);
        else walk(child);
      }
    };
    walk(group);
  }
  return problems;
}
