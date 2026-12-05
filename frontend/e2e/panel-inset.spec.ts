import { expect, test, type Page } from '@playwright/test';
import { signIn } from './auth';

// #597: inside a bordered Panel, no text and no control sits on the left or right border.
// The panel insets its body like its header; table rows keep their own 24 px cell padding.
// Measured on the rendered text runs, at the narrowest (1280) and the wide (1600) layout.

const MIN_INSET = 12;

/** Text runs and controls closer than MIN_INSET px to a bordered panel's side. */
async function offenders(page: Page): Promise<string[]> {
  return page.evaluate((min) => {
    const found: string[] = [];
    for (const panel of document.querySelectorAll<HTMLElement>('.bss-panel')) {
      const style = getComputedStyle(panel);
      if (parseFloat(style.borderLeftWidth) === 0) continue; // a borderless section panel
      const box = panel.getBoundingClientRect();
      if (box.width === 0) continue;
      const check = (rect: DOMRect, what: string) => {
        if (rect.width === 0 || rect.height === 0) return;
        const left = rect.left - box.left;
        const right = box.right - rect.right;
        if (left < min || right < min)
          found.push(`${what.slice(0, 40)} (left ${left.toFixed(0)}, right ${right.toFixed(0)})`);
      };
      const walker = document.createTreeWalker(panel, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node !== null; node = walker.nextNode()) {
        const text = node.textContent?.trim() ?? '';
        const parent = node.parentElement;
        if (text === '' || parent === null || parent.closest('[hidden], [aria-hidden="true"]'))
          continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        // a clipped (ellipsized) cell shows only what fits its own box
        const clip = parent.closest('.cell')?.getBoundingClientRect();
        for (const rect of range.getClientRects()) {
          const r = clip
            ? new DOMRect(
                Math.max(rect.left, clip.left),
                rect.top,
                Math.min(rect.right, clip.right) - Math.max(rect.left, clip.left),
                rect.height,
              )
            : rect;
          check(r, text);
        }
      }
      for (const control of panel.querySelectorAll<HTMLElement>('button, input, select'))
        if (control.offsetParent !== null)
          check(control.getBoundingClientRect(), control.textContent?.trim() || control.tagName);
    }
    return found;
  }, MIN_INSET);
}

async function openCard(page: Page, mode: 'Prepaid' | 'Postpaid') {
  await page.goto('/billing-accounts');
  await page
    .getByRole('group', { name: 'Account mode' })
    .getByRole('button', { name: new RegExp(`^${mode}`) })
    .click();
  const row = page.locator('[data-ui="ui.subscribers.list"] [role="row"].clickable').first();
  await row.getByRole('cell').first().click();
  if ((page.viewportSize()?.width ?? 0) >= 1536) await row.press('Enter');
  await expect(page.locator('[data-ui="ui.subscriber.card"] h1')).toBeVisible();
}

async function settled(page: Page) {
  await page.waitForLoadState('networkidle');
  await expect(page.getByTestId('skeleton')).toHaveCount(0);
}

for (const width of [1280, 1600]) {
  test(`panel content keeps clear of the panel border at ${width}`, async ({ page }) => {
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
    };

    // the product of #597: Product facts and the Number and SIM card
    await page.goto('/products');
    // a mobile line: its row shows the number; the first cell is a copy button, not a link
    await page
      .locator('[role="row"].clickable', { hasText: /\b\d{11}\b/ })
      .first()
      .getByRole('cell')
      .nth(1)
      .click();
    await expect(page.locator('[data-ui="ui.products.resource"] dt')).not.toHaveCount(0);
    for (const tab of ['Overview', 'Charges', 'Usage', 'History']) {
      await page.getByRole('tab', { name: tab, exact: true }).click();
      await audit(`product ${tab}`);
    }
    for (const mode of ['Prepaid', 'Postpaid'] as const) {
      await openCard(page, mode);
      const tabs = await page.locator('[data-ui="ui.subscriber.card"] [role="tab"]').all();
      for (const tab of tabs) {
        const name = (await tab.innerText()).split('\n')[0]?.trim() ?? '';
        await tab.click();
        await audit(`${mode} card ${name}`);
      }
    }
    for (const path of [
      '/settings/billing',
      '/settings/prepaid-lifecycle',
      '/settings/dunning',
      '/settings/logging',
      '/integrations',
      '/billing-runs',
      '/bills',
      '/payments',
      '/balances',
      '/prepaid-commands',
      '/financial-accounts',
      '/party-roles',
      '/dunning',
      '/reports',
      '/wholesale',
    ]) {
      await page.goto(path);
      await audit(path);
    }
    expect(problems).toEqual([]);
  });
}
