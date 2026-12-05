import { expect, test, type Page } from '@playwright/test';
import { signIn } from './auth';
import { cellOverflows, flushButtonRows, kpiDateProblems } from './layout';

// #626: the bill drawer at its normal width. Its Period and Due KPIs are dates at the size
// of the Charges dates (not the large KPI value size), and a date never breaks across
// lines or spills over the cell border; the Rates table keeps the period inside its column,
// apart from the Product; and the Related buttons sit a spacing token above the table they
// open. The same button-row rule is measured on every screen, card tab and detail dialog
// with a table. Measured at the narrowest (1280) and the wide (1600) layout.

async function settled(page: Page) {
  await page.waitForLoadState('networkidle');
  await expect(page.getByTestId('skeleton')).toHaveCount(0);
}

/** Open the first row of the list on `path` (clicking its `col` cell); its detail dialog. */
async function openFirst(
  page: Page,
  path: string,
  list: string,
  col: string,
  dialog: RegExp,
  all = false,
) {
  await page.goto(path);
  await settled(page);
  if (all) {
    await page.getByRole('group', { name: 'State' }).getByRole('button', { name: /^All/ }).click();
    await settled(page);
  }
  await page.locator(`${list} [role="row"].clickable [data-col="${col}"]`).first().click();
  const opened = page.getByRole('dialog', { name: dialog });
  await expect(opened).toBeVisible();
  await settled(page);
  return opened;
}

// every screen with a table, its tabs included
const SCREENS = [
  '/billing-accounts',
  '/customers',
  '/parties',
  '/party-roles',
  '/orders',
  '/products',
  '/numbers',
  '/sims',
  '/ports',
  '/catalog',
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
  '/wholesale',
  '/settings/billing',
  '/settings/prepaid-lifecycle',
  '/settings/dunning',
  '/settings/logging',
];

for (const width of [1280, 1600]) {
  test(`bill drawer dates, rates and button rows at ${width}`, async ({ page }) => {
    test.setTimeout(60_000);
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/bills');
    await signIn(page);
    await expect(page.getByRole('heading', { name: 'Bills', exact: true })).toBeVisible();
    const problems: string[] = [];

    const bill = await openFirst(page, '/bills', '[data-ui="ui.bills"]', 'no', /^Bill BL-/);
    // the Charges line's date is the reference size
    const size = await bill
      .locator('.bss-line .bss-secondary.num')
      .first()
      .evaluate((el) => getComputedStyle(el).fontSize);
    for (const p of await kpiDateProblems(page, '[data-ui="ui.subscriber.billDetail"]', size))
      problems.push(`bill KPIs: ${p}`);
    await bill.getByRole('button', { name: 'Rates', exact: true }).click();
    await settled(page);
    await expect(bill.locator('[role="row"].clickable').first()).toBeVisible();
    for (const p of await cellOverflows(page)) problems.push(`bill rates: ${p}`);
    for (const p of await flushButtonRows(page)) problems.push(`bill rates: ${p}`);
    // the period and the product are apart: the product starts at its header's left edge
    const misaligned = await bill.evaluate((root) => {
      const head = root.querySelector('.bss-row.head [data-col="product"]');
      const cell = root.querySelector('.bss-row.clickable [data-col="product"]');
      if (head === null || cell === null) return 'no product column';
      const off = cell.getBoundingClientRect().left - head.getBoundingClientRect().left;
      return Math.abs(off) > 1 ? `product cell ${off.toFixed(0)} px off its header` : null;
    });
    if (misaligned !== null) problems.push(`bill rates: ${misaligned}`);
    expect(problems).toEqual([]);
  });

  test(`no button row sits flush on a table at ${width}`, async ({ page }) => {
    test.setTimeout(240_000);
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/bills');
    await signIn(page);
    await expect(page.getByRole('heading', { name: 'Bills', exact: true })).toBeVisible();
    const problems: string[] = [];

    // the other detail dialogs with a table
    for (const [path, list, col, name, all] of [
      ['/orders', '[data-ui="ui.orders"]', 'state', /^Order /, true],
      ['/payments', '[data-ui="ui.payments"]', 'date', /^Payment /, false],
    ] as const) {
      await openFirst(page, path, list, col, name, all);
      for (const p of await cellOverflows(page)) problems.push(`${path} dialog: ${p}`);
      for (const p of await flushButtonRows(page)) problems.push(`${path} dialog: ${p}`);
    }

    for (const path of SCREENS) {
      await page.goto(path);
      await settled(page);
      const tabs = await page.locator('main [role="tab"]').all();
      for (const tab of tabs.length === 0 ? [null] : tabs) {
        const name = tab === null ? '' : ` ${(await tab.innerText()).split('\n')[0]?.trim()}`;
        if (tab !== null) {
          await tab.click();
          await settled(page);
        }
        for (const p of await flushButtonRows(page)) problems.push(`${path}${name}: ${p}`);
      }
    }

    // the seed's prepaid and postpaid cards, every tab
    for (const mode of ['Prepaid', 'Postpaid'] as const) {
      await page.goto('/billing-accounts');
      await page
        .getByRole('group', { name: 'Account mode' })
        .getByRole('button', { name: new RegExp(`^${mode}`) })
        .click();
      const row = page.locator('[data-ui="ui.subscribers.list"] [role="row"].clickable').first();
      await row.getByRole('cell').first().click();
      if (width >= 1536) await row.press('Enter'); // a single click opens the inspector
      await expect(page.locator('[data-ui="ui.subscriber.card"] h1')).toBeVisible();
      await settled(page);
      for (const tab of await page.locator('[data-ui="ui.subscriber.card"] [role="tab"]').all()) {
        const name = (await tab.innerText()).split('\n')[0]?.trim() ?? '';
        await tab.click();
        await settled(page);
        for (const p of await flushButtonRows(page)) problems.push(`${mode} card ${name}: ${p}`);
      }
    }
    expect(problems).toEqual([]);
  });
}
