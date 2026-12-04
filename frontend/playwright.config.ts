import { defineConfig, devices } from '@playwright/test';

// The e2e smoke (make web-e2e): Playwright runs in the official image of the same version
// as @playwright/test, against the BUILT UI served by `vite preview` (the `web-preview`
// service, which proxies /tmf-api and /internal to the local app) and the seeded local
// stack (make seed). Read-only, so it can run any number of times.
export default defineConfig({
  testDir: 'e2e',
  globalSetup: './e2e/wait-for-preview.ts',
  outputDir: '/tmp/e2e-results', // nothing is written into frontend/
  timeout: 30_000,
  retries: 0,
  // The local app admits BSS_MAX_IN_FLIGHT (the DB pool, 10) requests at once and answers
  // more with 503; a card opens with ~15 parallel reads, so browsers opening cards together
  // tripped it (six workers, then four; #617). Two keep the run near 3.5 min: the
  // numbered transfer (~3 min, mostly waiting for the worker) on one, the rest on the other.
  workers: 2,
  reporter: 'list',
  use: { baseURL: process.env.E2E_BASE_URL ?? 'http://web-preview:4173' },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 900 } },
    },
  ],
});
