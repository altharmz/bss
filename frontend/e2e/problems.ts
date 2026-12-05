import type { Page, Response } from '@playwright/test';

// What would mean a page is broken although it rendered: a console error, an uncaught
// page error, a 5xx answer (#618; docs/decisions/frontend.md, "Reads under the request
// bound").
//
// One exception: the app admits BSS_MAX_IN_FLIGHT requests at once and refuses the rest
// with 503 `overloaded` and Retry-After (app/overload.py). The UI client resends such a
// read after Retry-After, up to OVERLOAD_RETRIES times (src/api/client.ts), so the
// operator never sees it; the browser still logs the refused load as a console error.
// Several browsers opening cards together (parallel Playwright workers, two operators)
// reach the bound, so a refusal the client resends is not a problem. A read refused
// more times in a row than the client resends is: the panel shows the error.

/** OVERLOAD_RETRIES in src/api/client.ts: a read is sent at most this many times again. */
export const CLIENT_OVERLOAD_RETRIES = 4;

const REFUSED_LOAD = /^Failed to load resource: the server responded with a status of 503\b/;

export interface Watch {
  /** Every problem seen so far (waits for the 503 bodies still being read). */
  problems(): Promise<string[]>;
  /** The URLs the app refused as overloaded, once per refusal. */
  overloaded: string[];
}

async function isOverload(response: Response): Promise<boolean> {
  if (response.status() !== 503 || response.headers()['retry-after'] === undefined) return false;
  try {
    const body = (await response.json()) as { code?: unknown };
    return body.code === 'overloaded';
  } catch {
    return false; // not the app's TMF error body (a proxy page, a body already gone)
  }
}

export function watch(page: Page): Watch {
  const found: string[] = [];
  const overloaded: string[] = [];
  const consoleErrors: { text: string; url: string }[] = [];
  const pending: Promise<void>[] = [];
  // per URL: refusals in a row since its last answer (a burst of the same read counts too,
  // which can only report a problem early, never hide one)
  const streak = new Map<string, number>();
  page.on('console', (message) => {
    if (message.type() === 'error')
      consoleErrors.push({ text: message.text(), url: message.location().url });
  });
  page.on('pageerror', (error) => found.push(`page error: ${error.message}`));
  page.on('response', (response) => {
    const url = response.url();
    if (response.status() < 500) {
      streak.delete(url);
      return;
    }
    pending.push(
      isOverload(response).then((overload) => {
        if (!overload) {
          found.push(`${response.status()} ${url}`);
          return;
        }
        overloaded.push(url);
        const refusals = (streak.get(url) ?? 0) + 1;
        streak.set(url, refusals);
        if (refusals === CLIENT_OVERLOAD_RETRIES + 1)
          found.push(`503 overloaded ${refusals} times in a row, shown: ${url}`);
      }),
    );
  });
  return {
    overloaded,
    async problems() {
      await Promise.all(pending);
      const refused = new Set(overloaded);
      const logged = consoleErrors
        .filter(({ text, url }) => !(REFUSED_LOAD.test(text) && refused.has(url)))
        .map(({ text }) => `console: ${text}`);
      return [...found, ...logged];
    },
  };
}
