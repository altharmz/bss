import { expect, test, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { signIn } from './auth';
import { cellOverflows } from './layout';
import { watch } from './problems';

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
    // a panel that failed to load hides its rows: the check would pass on nothing (a read
    // the client resends after an overload 503 is not a failure: e2e/problems.ts)
    const watched = watch(page);
    const audit = async (where: string) => {
      await settled(page);
      for (const p of await cellOverflows(page)) problems.push(`${where}: ${p}`);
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
    // the History panel in the narrow layouts (#870): the offering's, then its price's dialog
    const offering = page.locator(
      '[data-ui="ui.catalog.inspector"], [data-ui="ui.catalog.offeringDetail"]',
    );
    await offering.getByRole('button', { name: 'Show history' }).click();
    await expect(offering.getByRole('table', { name: 'History' })).toContainText('Created');
    await audit('catalog offering history');
    await offering
      .getByRole('button', { name: /^Open price/ })
      .first()
      .click();
    const price = page.locator('[data-ui="ui.catalog.priceDetail"]');
    await price.getByRole('button', { name: 'Show history' }).click();
    await expect(price.getByRole('table', { name: 'History' })).toContainText('Created');
    await audit('catalog price history');

    for (const path of [
      '/billing-accounts',
      '/customers',
      '/parties',
      '/party-roles',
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
    problems.push(...(await watched.problems()).filter((p) => !p.startsWith('console:')));
    expect(problems).toEqual([]);
  });
}
