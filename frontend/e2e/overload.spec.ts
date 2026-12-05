import { expect, test, type Browser, type Page, type Route } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { signIn } from './auth';
import { CLIENT_OVERLOAD_RETRIES, watch } from './problems';

// #618: a card opening under the app's request bound (BSS_MAX_IN_FLIGHT, 503 `overloaded`
// with Retry-After) shows no error for a read the server asked to retry: the client resends
// it (src/api/client.ts), and the e2e watcher (e2e/problems.ts) does not count that refusal
// as a broken page. A read refused more often than the client resends still shows, and
// still counts. Read-only.

const fixture = JSON.parse(readFileSync('/web/.e2e/overflow.json', 'utf8')) as {
  accountId: string;
  customer: string;
};
const CARD = `/billing-accounts/${fixture.accountId}`;

function overloaded(route: Route) {
  return route.fulfill({
    status: 503,
    headers: { 'Retry-After': '1', 'Content-Type': 'application/json' },
    body: JSON.stringify({
      code: 'overloaded',
      reason: 'Service Unavailable',
      message: 'the server is at capacity; retry shortly',
    }),
  });
}

async function cardLoaded(page: Page) {
  await expect(page.locator('[data-ui="ui.subscriber.card"] h1')).toContainText(
    fixture.customer.split(' ')[0] ?? '',
    { timeout: 30_000 },
  );
  await expect(page.getByTestId('skeleton')).toHaveCount(0, { timeout: 30_000 });
  await page.waitForLoadState('networkidle');
  await expect(page.getByRole('alert')).toHaveCount(0);
}

async function signedIn(browser: Browser): Promise<Page> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto('/billing-accounts');
  await signIn(page);
  await expect(page.getByRole('heading', { name: 'Billing accounts', exact: true })).toBeVisible();
  return page;
}

test('every card read refused once as overloaded: the card loads, nothing shown', async ({
  page,
}) => {
  test.setTimeout(90_000);
  await page.goto('/billing-accounts');
  await signIn(page);
  await expect(page.getByRole('heading', { name: 'Billing accounts', exact: true })).toBeVisible();
  const refused = new Set<string>();
  await page.route('**/{tmf-api,internal}/**', async (route) => {
    const url = route.request().url();
    if (route.request().method() !== 'GET' || refused.has(url)) return route.fallback();
    refused.add(url);
    return overloaded(route);
  });
  const watched = watch(page);
  await page.goto(CARD);
  await cardLoaded(page);
  expect(watched.overloaded.length).toBeGreaterThan(5);
  expect(await watched.problems()).toEqual([]);
});

test('a read refused every time: the error shows and the watcher reports it', async ({ page }) => {
  test.setTimeout(90_000);
  await page.goto('/billing-accounts');
  await signIn(page);
  await expect(page.getByRole('heading', { name: 'Billing accounts', exact: true })).toBeVisible();
  await page.route('**/tmf-api/productOrderingManagement/**', (route) =>
    route.request().method() === 'GET' ? overloaded(route) : route.fallback(),
  );
  const watched = watch(page);
  await page.goto(CARD);
  // the client resends 4 times, 1 s doubled with jitter: about 15-23 s before it gives up
  await expect(page.getByRole('alert').filter({ hasText: '503' }).first()).toBeVisible({
    timeout: 45_000,
  });
  const problems = await watched.problems();
  expect(problems.some((p) => p.includes(`overloaded ${CLIENT_OVERLOAD_RETRIES + 1} times`))).toBe(
    true,
  );
});

test('four operators open the same card at the same moment: no error shown', async ({
  browser,
}) => {
  test.setTimeout(120_000);
  const pages = await Promise.all([0, 1, 2, 3].map(() => signedIn(browser)));
  const watches = pages.map((p) => watch(p));
  await Promise.all(pages.map((p) => p.goto(CARD)));
  await Promise.all(pages.map((p) => cardLoaded(p)));
  for (const w of watches) expect(await w.problems()).toEqual([]);
  await Promise.all(pages.map((p) => p.context().close()));
});
