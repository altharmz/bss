import { expect, test, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { signIn } from './auth';

// #617: nothing in a table cell spills past the cell's own box into the next column. A
// grid track has a fixed width, so a long name, amount, date or pill overruns it unless it
// wraps or clips; only the rendered layout shows it. Measured at the narrowest (1280) and
// the wide (1600) layout, on every screen, card tab and inspector with a grid table, on
// data that reaches the edge: `make web-e2e` prepares (tests/e2e_users.py --overflow-rows)
// an account with a long customer name, a long offering name at a large price and a large
// payment, and products that are active, not started yet and about to end.

const fixture = JSON.parse(readFileSync('/web/.e2e/overflow.json', 'utf8')) as {
  accountId: string;
  customer: string;
  offering: string;
};

/** "<column>: <text> by <n> px": the part of a text run or element outside its cell. */
async function offenders(page: Page): Promise<string[]> {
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

async function settled(page: Page) {
  await page.waitForLoadState('networkidle');
  await expect(page.getByTestId('skeleton')).toHaveCount(0);
}

/** Click every tab inside `scope` and audit each; a screen without tabs once. */
async function eachTab(
  page: Page,
  scope: string,
  where: string,
  audit: (w: string) => Promise<void>,
) {
  await settled(page);
  const tabs = await page.locator(`${scope} [role="tab"]`).all();
  if (tabs.length === 0) await audit(where);
  for (const tab of tabs) {
    const name = (await tab.innerText()).split('\n')[0]?.trim() ?? '';
    await tab.click();
    await audit(`${where} ${name}`);
  }
}

for (const width of [1280, 1600]) {
  test(`table content stays inside its cell at ${width}`, async ({ page }) => {
    test.setTimeout(240_000);
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/billing-accounts');
    await signIn(page);
    await expect(
      page.getByRole('heading', { name: 'Billing accounts', exact: true }),
    ).toBeVisible();
    const problems: string[] = [];
    // a panel that failed to load hides its rows: the check would pass on nothing
    page.on('response', (response) => {
      if (response.status() >= 500) problems.push(`${response.status()} ${response.url()}`);
    });
    const audit = async (where: string) => {
      await settled(page);
      for (const p of await offenders(page)) problems.push(`${where}: ${p}`);
    };

    // the fixture's card: pending, active and ending products of a long-named offering
    await page.goto(`/billing-accounts/${fixture.accountId}`);
    await expect(page.locator('[data-ui="ui.subscriber.card"] h1')).toContainText(
      fixture.customer.split(' ')[0] ?? '',
    );
    await eachTab(page, '[data-ui="ui.subscriber.card"]', 'fixture card', audit);
    // and one of its products
    await page.goto(`/billing-accounts/${fixture.accountId}`);
    await page.locator('[data-ui="ui.subscriber.productLink"]').first().click();
    await expect(page.getByRole('tab', { name: 'Overview', exact: true })).toBeVisible();
    await eachTab(page, 'main', 'fixture product', audit);

    // the seed's prepaid and postpaid cards
    for (const mode of ['Prepaid', 'Postpaid'] as const) {
      await page.goto('/billing-accounts');
      await page
        .getByRole('group', { name: 'Account mode' })
        .getByRole('button', { name: new RegExp(`^${mode}`) })
        .click();
      const row = page.locator('[data-ui="ui.subscribers.list"] [role="row"].clickable').first();
      await row.getByRole('cell').first().click();
      if (width >= 1536) {
        await audit(`${mode} inspector`); // a single click opens the inspector
        await row.press('Enter');
      }
      await expect(page.locator('[data-ui="ui.subscriber.card"] h1')).toBeVisible();
      await eachTab(page, '[data-ui="ui.subscriber.card"]', `${mode} card`, audit);
    }

    // the fixture's long-named account in the list and its inspector
    await page.goto('/billing-accounts');
    const search = page.getByRole('searchbox').first();
    if (await search.isVisible()) {
      await search.fill(fixture.customer.split(' ')[1] ?? '');
      await audit('billing accounts, fixture search');
      if (width >= 1536) {
        await page
          .locator('[data-ui="ui.subscribers.list"] [role="row"].clickable')
          .first()
          .getByRole('cell')
          .first()
          .click();
        await audit('fixture inspector');
      }
    }

    // the catalog's tabs, and the fixture offering's inspector with its Prices table
    await page.goto('/catalog');
    await eachTab(page, 'main', 'catalog', audit);
    await page.getByRole('tab', { name: 'Offerings', exact: true }).click();
    await page
      .locator('[role="row"].clickable', { hasText: fixture.offering })
      .first()
      .getByRole('cell')
      .first()
      .click();
    await audit('catalog offering inspector');

    for (const path of [
      '/billing-accounts',
      '/customers',
      '/parties',
      '/orders',
      '/products',
      '/numbers',
      '/sims',
      '/ports',
      '/billing-runs',
      '/bills',
      '/payments',
      '/balances',
      '/prepaid-commands',
      '/financial-accounts',
      '/dunning',
      '/reports',
      '/integrations',
      '/users',
      '/settings/billing',
      '/settings/prepaid-lifecycle',
      '/settings/dunning',
      '/settings/logging',
    ]) {
      await page.goto(path);
      await audit(path);
    }
    await page.goto('/wholesale');
    await eachTab(page, 'main', '/wholesale', audit);
    expect(problems).toEqual([]);
  });
}
