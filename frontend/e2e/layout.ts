import type { Page } from '@playwright/test';

// Layout measurements shared by the browser checks: they read the rendered boxes, which is
// the only place a column too narrow for its text or a button row flush on a table shows.

/** "<column>: <text> by <n> px": the part of a text run or element outside its cell. */
export async function cellOverflows(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const TOLERANCE = 1; // sub-pixel rounding
    const found = new Set<string>();
    const cells = document.querySelectorAll<HTMLElement>(
      '[role="row"] > [role="cell"], [role="row"] > [role="columnheader"]',
    );
    for (const cell of cells) {
      if (cell.closest('[hidden], [aria-hidden="true"]')) continue;
      const box = cell.getBoundingClientRect();
      if (box.width === 0 || box.height === 0) continue;
      let worst = { over: TOLERANCE, what: '' };
      // what still shows of `rect`: an ancestor up to the cell that clips (an ellipsis,
      // overflow hidden) hides the rest
      const measure = (from: Element, rect: DOMRect, what: string) => {
        if (rect.width === 0 || rect.height === 0) return;
        let left = rect.left;
        let right = rect.right;
        for (let el: Element | null = from; el !== null; el = el.parentElement) {
          if (getComputedStyle(el).overflowX !== 'visible') {
            const clip = el.getBoundingClientRect();
            left = Math.max(left, clip.left);
            right = Math.min(right, clip.right);
          }
          if (el === cell) break;
        }
        if (right <= left) return;
        const over = Math.max(box.left - left, right - box.right);
        if (over > worst.over) worst = { over, what };
      };
      const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node !== null; node = walker.nextNode()) {
        const text = node.textContent?.trim() ?? '';
        if (text === '' || node.parentElement === null) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        for (const rect of range.getClientRects()) measure(node.parentElement, rect, text);
      }
      // pills, buttons, amounts: their padding and background count, not only the text
      for (const el of cell.querySelectorAll<HTMLElement>('*'))
        if (el.offsetParent !== null || getComputedStyle(el).position === 'fixed')
          measure(el, el.getBoundingClientRect(), el.innerText?.trim() || el.tagName);
      if (worst.what !== '')
        found.add(
          `${cell.dataset.col ?? '?'}: "${worst.what.replace(/\s+/g, ' ').slice(0, 60)}" by ${worst.over.toFixed(0)} px`,
        );
    }
    return [...found];
  });
}

/**
 * "<controls> → table: <n> px": a row of buttons or fields that sits less than `--space-md`
 * above the table under it (#626). The table is a header row (`.bss-row.head`); what comes
 * right before it (its previous visible sibling, or its container's when the table opens
 * it) is a control row when it holds a button, input or select. A panel or tab header bar
 * is the table's own frame.
 */
export async function flushButtonRows(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const min = parseFloat(
      getComputedStyle(document.documentElement).getPropertyValue('--space-md'),
    );
    const found: string[] = [];
    const shown = (el: Element) => {
      const box = el.getBoundingClientRect();
      return box.width > 0 && box.height > 0 && getComputedStyle(el).visibility !== 'hidden';
    };
    for (const head of document.querySelectorAll<HTMLElement>('.bss-row.head')) {
      if (!shown(head) || head.closest('[hidden], [aria-hidden="true"]')) continue;
      let prev: Element | null = null;
      for (let el: Element | null = head; el !== null && prev === null; el = el.parentElement) {
        for (let sib = el.previousElementSibling; sib !== null; sib = sib.previousElementSibling)
          if (shown(sib)) {
            prev = sib;
            break;
          }
        if (el.matches('[role="dialog"], main, .bss-panel, .bss-inspector')) break;
      }
      if (prev === null || prev.matches('.bss-panel-header, .bss-tabs, [role="tablist"]')) continue;
      const controls = [
        ...prev.querySelectorAll('button, input, select'),
        ...(prev.matches('button, input, select') ? [prev] : []),
      ];
      if (!controls.some(shown)) continue;
      const gap = head.getBoundingClientRect().top - prev.getBoundingClientRect().bottom;
      if (gap < min - 0.5) {
        const label = (prev as HTMLElement).innerText.replace(/\s+/g, ' ').trim().slice(0, 40);
        found.push(`"${label}" → table: ${gap.toFixed(0)} px`);
      }
    }
    return found;
  });
}

/**
 * KPI date values (#626) that break inside a date, spill out of their KPI cell, or use a
 * size other than `size`: "<label>: <problem>".
 */
export async function kpiDateProblems(page: Page, scope: string, size: string): Promise<string[]> {
  return page.evaluate(
    ({ scope, size }) => {
      const found: string[] = [];
      const root = document.querySelector(scope);
      if (root === null) return [`${scope} not found`];
      for (const kpi of root.querySelectorAll<HTMLElement>('.bss-kpi')) {
        const label = kpi.querySelector('.label')?.textContent?.trim() ?? '?';
        const value = kpi.querySelector<HTMLElement>('.value');
        if (value === null) continue;
        const text = value.textContent ?? '';
        if (!/\d{4}-\d{2}-\d{2}/.test(text)) continue;
        if (getComputedStyle(value).fontSize !== size)
          found.push(`${label}: font ${getComputedStyle(value).fontSize}, not ${size}`);
        // the content box: a value inside the padding touches the cell's border
        const style = getComputedStyle(kpi);
        const outer = kpi.getBoundingClientRect();
        const box = {
          left: outer.left + parseFloat(style.paddingLeft),
          right: outer.right - parseFloat(style.paddingRight),
        };
        const walker = document.createTreeWalker(value, NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node !== null; node = walker.nextNode()) {
          const content = node.textContent ?? '';
          for (const match of content.matchAll(/\d{4}-\d{2}-\d{2}/g)) {
            const range = document.createRange();
            range.setStart(node, match.index);
            range.setEnd(node, match.index + match[0].length);
            const rects = [...range.getClientRects()].filter((r) => r.width > 0);
            const tops = new Set(rects.map((r) => Math.round(r.top)));
            if (tops.size > 1) found.push(`${label}: ${match[0]} on ${tops.size} lines`);
            for (const r of rects)
              if (r.left < box.left - 1 || r.right > box.right + 1)
                found.push(`${label}: ${match[0]} outside its cell`);
          }
        }
      }
      return found;
    },
    { scope, size },
  );
}
