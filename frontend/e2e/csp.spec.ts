import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { signIn } from './auth';

// #587: the built UI works under the security headers the shared Caddy sends in
// production. The preview sends the same headers (vite.config.ts reads
// security-headers.json), so a screen that needs an inline script, a style element, a
// foreign origin or anything else the CSP refuses reports a violation here.

const expected = JSON.parse(readFileSync('/web/security-headers.json', 'utf8')) as Record<
  string,
  string
>;

test('every screen loads under the production CSP without a violation', async ({ page }) => {
  const violations: string[] = [];
  await page.exposeFunction('reportCspViolation', (text: string) => violations.push(text));
  await page.addInitScript(() => {
    document.addEventListener('securitypolicyviolation', (event) => {
      const report = (window as unknown as { reportCspViolation: (t: string) => void })
        .reportCspViolation;
      report(`${event.violatedDirective} blocked ${event.blockedURI} on ${location.pathname}`);
    });
  });

  const first = await page.goto('/');
  expect(first?.status()).toBe(200);
  const headers = first?.headers() ?? {};
  for (const [name, value] of Object.entries(expected)) {
    expect(headers[name.toLowerCase()], name).toBe(value);
  }

  // the saved theme is applied by /theme-init.js, which the CSP allows (an inline script
  // would be refused)
  await page.evaluate(() => localStorage.setItem('bss.theme', 'dark'));
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.evaluate(() => localStorage.removeItem('bss.theme'));

  await signIn(page);
  await expect(page).toHaveURL(/\/billing-accounts$/);
  const nav = page.getByRole('navigation', { name: 'Main' });
  const hrefs = await nav
    .getByRole('link')
    .evaluateAll((links) => links.map((link) => link.getAttribute('href') ?? ''));
  expect(hrefs.length).toBeGreaterThan(10);
  for (const href of hrefs) {
    await page.goto(href);
    await expect(nav).toBeVisible();
    await page.waitForLoadState('networkidle');
  }
  expect(violations).toEqual([]);
});
