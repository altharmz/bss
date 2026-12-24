import { defineConfig } from '@playwright/test';

// make web-first-load (#710): the first load of the sign-in page and of one screen on a
// throttled (DevTools "Fast 3G") profile, against the BUILT UI served by `vite preview` and
// the seeded local stack. A measurement, not a test: it prints the figures and fails only
// when a page does not load. Read-only.
export default defineConfig({
  testDir: 'e2e-measure',
  globalSetup: './e2e/wait-for-preview.ts',
  outputDir: '/tmp/e2e-results', // nothing is written into frontend/
  timeout: 180_000,
  retries: 0,
  workers: 1, // one throttled browser at a time, so runs do not share the host
  reporter: 'list',
  use: { baseURL: process.env.E2E_BASE_URL ?? 'http://web-preview:4173' },
  projects: [{ name: 'chromium' }],
});
