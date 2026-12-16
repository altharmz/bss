import { readFileSync } from 'node:fs';
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { NAV } from '../src/app/nav';
import { signIn } from './auth';

// #681: axe-core on every screen the sidebar lists, the New offering dialog and the Bill
// drawer, in the light and the dark theme. WCAG 2.0/2.1 A and AA rules. A `serious` or
// `critical` violation fails unless a11y-accepted.json lists it for that view (rule id,
// selector, reason), and an accepted entry that no longer occurs fails too, so the list
// only shrinks. `moderate` and `minor` ones are printed, not counted
// (docs/decisions/frontend.md, "Accessibility check").

test.describe.configure({ mode: 'parallel' });

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];
const FAILING = new Set(['serious', 'critical']);
const THEMES = ['light', 'dark'] as const;
type Theme = (typeof THEMES)[number];

interface Accepted {
  rule: string;
  selector: string;
  /** The views it occurs on, as "<theme> <view>", e.g. "dark /bills". */
  where: string[];
  reason: string;
}

const ACCEPTED = JSON.parse(
  readFileSync(new URL('./a11y-accepted.json', import.meta.url), 'utf8'),
) as Accepted[];

async function settled(page: Page) {
  await page.waitForLoadState('networkidle');
  await expect(page.getByTestId('skeleton')).toHaveCount(0);
}

/** Sign in on `path` in `theme`, without motion (a fade would be measured mid-way). */
async function open(page: Page, theme: Theme, path: string) {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.addInitScript((value) => window.localStorage.setItem('bss.theme', value), theme);
  await page.goto(path);
  await signIn(page);
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
  await settled(page);
}

/** The failing violations on the page as it is now, and accepted entries gone stale. */
async function audit(page: Page, where: string): Promise<string[]> {
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  const accepted = ACCEPTED.filter((entry) => entry.where.includes(where));
  const seen = new Set<Accepted>();
  const problems: string[] = [];
  for (const violation of result.violations) {
    for (const node of violation.nodes) {
      const impact = node.impact ?? violation.impact ?? 'unknown';
      const selector = node.target.map((part) => [part].flat().join(' >>> ')).join(' ');
      const why = (node.failureSummary ?? '').replace(/\s*\n\s*/g, ' ');
      const line = `${impact} ${violation.id} ${selector}: ${violation.help} (${why})`;
      if (!FAILING.has(impact)) {
        console.log(`a11y ${where} (reported only): ${line}`);
        continue;
      }
      const entry = accepted.find((e) => e.rule === violation.id && e.selector === selector);
      if (entry === undefined) problems.push(line);
      else seen.add(entry);
    }
  }
  for (const entry of accepted)
    if (!seen.has(entry))
      problems.push(`accepted ${entry.rule} ${entry.selector} no longer occurs on ${where}`);
  return problems;
}

const SCREENS = NAV.flatMap((section) => section.items.map((item) => item.href));

for (const theme of THEMES) {
  for (const path of SCREENS) {
    test(`a11y ${theme} ${path}`, async ({ page }) => {
      await open(page, theme, path);
      expect(await audit(page, `${theme} ${path}`)).toEqual([]);
    });
  }

  test(`a11y ${theme} new offering dialog`, async ({ page }) => {
    await open(page, theme, '/catalog');
    await page.getByRole('button', { name: 'New offering' }).click();
    await expect(page.getByRole('dialog', { name: 'New product offering' })).toBeVisible();
    await settled(page);
    expect(await audit(page, `${theme} new offering dialog`)).toEqual([]);
  });

  test(`a11y ${theme} bill drawer`, async ({ page }) => {
    await open(page, theme, '/bills');
    await page
      .locator('[data-ui="ui.bills"] [role="row"].clickable [data-col="no"]')
      .first()
      .click();
    await expect(page.getByRole('dialog', { name: /^Bill BL-/ })).toBeVisible();
    await settled(page);
    expect(await audit(page, `${theme} bill drawer`)).toEqual([]);
  });
}

// The check itself: a button without a name on an otherwise audited screen fails it.
test('a11y check fails on an unlabeled button', async ({ page }) => {
  await open(page, 'light', '/bills');
  await page.locator('main').evaluate((main) => {
    const button = document.createElement('button');
    button.className = 'a11y-probe';
    main.append(button);
  });
  expect(await audit(page, 'probe')).toContainEqual(
    expect.stringMatching(/^critical button-name \.a11y-probe: /),
  );
});
