import { defineConfig } from '@playwright/test';

// The launch film (make promo-video, #624; e2e-promo/README.md): Playwright drives the BUILT
// UI on web-preview and makes real MCP calls to the task's local connector. The capture
// (frames and timeline) lands in the ignored frontend/.promo/; e2e-promo/post/render.py
// turns it into the film.
export default defineConfig({
  testDir: 'e2e-promo',
  globalSetup: './e2e/wait-for-preview.ts',
  outputDir: '/tmp/e2e-promo-results', // nothing but the capture is written into frontend/
  timeout: 40 * 60_000,
  retries: 0,
  reporter: 'list',
  // a missing element fails in seconds instead of hanging the 40 minutes of a recording
  use: { baseURL: process.env.E2E_BASE_URL ?? 'http://web-preview:4173', actionTimeout: 30_000 },
  projects: [{ name: 'chromium' }],
});
