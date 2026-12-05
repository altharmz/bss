import { expect, test, type Page } from '@playwright/test';
import { signIn } from './auth';

// #621: a Segmented option's label stays on one line. A toolbar with no room wraps the
// whole control onto its own row (or the control scrolls sideways); it never squeezes the
// buttons until "Deactivation candidates" takes two lines and "Second reminder" three.
// Measured at 1280 and 1600 px on every screen and subscriber card tab with one; below
// 1280 the shell keeps its 1280 px minimum and the page scrolls sideways.

/** "<group>: <label> on <n> lines" or "<group> overruns its row by <n> px". */
async function offenders(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const found: string[] = [];
    for (const seg of document.querySelectorAll<HTMLElement>('.bss-seg')) {
      if (seg.offsetParent === null) continue;
      const group = seg.getAttribute('aria-label') ?? '?';
      for (const button of seg.querySelectorAll<HTMLElement>('button')) {
        const range = document.createRange();
        range.selectNodeContents(button);
        const tops = new Set<number>();
        for (const rect of range.getClientRects())
          if (rect.width > 0 && rect.height > 0) tops.add(Math.round(rect.top));
        const label = button.innerText.replace(/\s+/g, ' ').trim();
        if (tops.size > 1) found.push(`${group}: "${label}" on ${tops.size} lines`);
        if (button.scrollWidth > button.clientWidth + 1)
          found.push(
            `${group}: "${label}" squeezed by ${button.scrollWidth - button.clientWidth} px`,
          );
      }
      // the control itself fits its row: wrapped onto its own line or scrolling inside
      const row = seg.parentElement?.getBoundingClientRect();
      const box = seg.getBoundingClientRect();
      if (row !== undefined && box.right > row.right + 1)
        found.push(`${group} overruns its row by ${(box.right - row.right).toFixed(0)} px`);
    }
    return found;
  });
}

/** Columns the header names but the layout leaves no room for. */
async function hiddenColumns(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const found: string[] = [];
    for (const header of document.querySelectorAll<HTMLElement>('[role="columnheader"]')) {
      if (header.closest('[hidden], [aria-hidden="true"]')) continue;
      const row = header.parentElement?.getBoundingClientRect();
      const box = header.getBoundingClientRect();
      const label = header.innerText.trim() || header.dataset.col || '?';
      if (row !== undefined && (box.width < 8 || box.left >= row.right - 1))
        found.push(`column "${label}" has no room`);
    }
    return found;
  });
}

async function settled(page: Page) {
  await page.waitForLoadState('networkidle');
  await expect(page.getByTestId('skeleton')).toHaveCount(0);
}

const SCREENS = [
  '/billing-accounts',
  '/customers',
  '/parties',
  '/party-roles',
  '/orders',
  '/catalog',
  '/billing-runs',
  '/bills',
  '/payments',
  '/balances',
  '/prepaid-commands',
  '/financial-accounts',
  '/dunning',
  '/reports',
  '/settings/billing',
  '/settings/prepaid-lifecycle',
  '/settings/dunning',
  '/settings/logging',
];

for (const width of [1280, 1600]) {
  test(`segmented labels stay on one line at ${width}`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/billing-accounts');
    await signIn(page);
    await expect(
      page.getByRole('heading', { name: 'Billing accounts', exact: true }),
    ).toBeVisible();
    const problems: string[] = [];
    const audit = async (where: string) => {
      await settled(page);
      for (const p of await offenders(page)) problems.push(`${where}: ${p}`);
      for (const p of await hiddenColumns(page)) problems.push(`${where}: ${p}`);
    };
    for (const path of SCREENS) {
      await page.goto(path);
      await audit(path);
    }
    // Dunning's second list, without the step filter
    await page.goto('/dunning');
    await settled(page);
    await page.getByRole('button', { name: 'Deactivation candidates' }).click();
    await audit('/dunning candidates');
    // a postpaid card's tabs (Messages has a filter)
    await page.goto('/billing-accounts');
    await page
      .getByRole('group', { name: 'Account mode' })
      .getByRole('button', { name: /^Postpaid/ })
      .click();
    const row = page.locator('[data-ui="ui.subscribers.list"] [role="row"].clickable').first();
    await row.getByRole('cell').first().click();
    if (width >= 1536) await row.press('Enter');
    const card = page.locator('[data-ui="ui.subscriber.card"]');
    await expect(card.locator('h1')).toBeVisible();
    await settled(page);
    for (const tab of await card.locator('[role="tab"]').all()) {
      const name = (await tab.innerText()).split('\n')[0]?.trim() ?? '';
      await tab.click();
      await audit(`postpaid card ${name}`);
    }
    expect(problems).toEqual([]);
  });
}
