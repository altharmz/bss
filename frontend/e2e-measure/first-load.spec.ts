import { test, type Browser, type Cookie, type Page } from '@playwright/test';
import { signIn } from '../e2e/auth';

// #710: the first load on Chrome DevTools' "Fast 3G" preset (562.5 ms latency, 1.44 Mbit/s
// down, 675 kbit/s up), cache off, each run in a fresh context. For each page it prints the
// median of RUNS loads: the time from navigation until the page's heading shows, and the
// JavaScript and total bytes the browser fetched (encodedBodySize: on the wire, gzipped by
// `vite preview` as by production's Caddy).
const FAST_3G = {
  offline: false,
  latency: 562.5,
  downloadThroughput: ((1.6 * 1024 * 1024) / 8) * 0.9,
  uploadThroughput: ((750 * 1024) / 8) * 0.9,
};
const RUNS = Number(process.env.FIRST_LOAD_RUNS ?? 3);

interface Load {
  ms: number;
  jsBytes: number;
  jsFiles: number;
  allBytes: number;
}

async function throttledPage(browser: Browser, cookies: Cookie[]): Promise<Page> {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  if (cookies.length) await context.addCookies(cookies);
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
  await cdp.send('Network.emulateNetworkConditions', FAST_3G);
  return page;
}

async function measure(page: Page, path: string, heading: string): Promise<Load> {
  const start = Date.now();
  await page.goto(path, { waitUntil: 'commit' });
  await page.getByRole('heading', { name: heading, exact: true }).waitFor({ timeout: 120_000 });
  const ms = Date.now() - start;
  const sizes = await page.evaluate(() =>
    (performance.getEntriesByType('resource') as PerformanceResourceTiming[]).map((entry) => ({
      js: new URL(entry.name).pathname.endsWith('.js'),
      bytes: entry.encodedBodySize,
    })),
  );
  const js = sizes.filter((entry) => entry.js);
  return {
    ms,
    jsBytes: js.reduce((sum, entry) => sum + entry.bytes, 0),
    jsFiles: js.length,
    allBytes: sizes.reduce((sum, entry) => sum + entry.bytes, 0),
  };
}

function median(loads: Load[]): Load {
  const sorted = [...loads].sort((a, b) => a.ms - b.ms);
  return sorted[Math.floor(sorted.length / 2)] as Load;
}

async function report(
  browser: Browser,
  cookies: Cookie[],
  label: string,
  path: string,
  heading: string,
) {
  const loads: Load[] = [];
  for (let run = 0; run < RUNS; run += 1) {
    const page = await throttledPage(browser, cookies);
    loads.push(await measure(page, path, heading));
    await page.context().close();
  }
  const result = median(loads);
  console.log(
    `first-load ${label}: ${result.ms} ms (runs ${loads.map((load) => load.ms).join(', ')}), ` +
      `JS ${(result.jsBytes / 1000).toFixed(1)} kB in ${result.jsFiles} file(s), ` +
      `all ${(result.allBytes / 1000).toFixed(1)} kB`,
  );
}

test('first load on Fast 3G: sign-in page and Customers', async ({ browser, page }) => {
  await report(browser, [], 'sign-in', '/sign-in', 'Sign in');
  await page.goto('/');
  await signIn(page);
  const cookies = await page.context().cookies();
  await report(browser, cookies, 'customers', '/customers', 'Customers');
});
