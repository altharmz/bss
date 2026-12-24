/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react';
import { readFileSync } from 'node:fs';
import { defineConfig } from 'vite';

// The app the dev server proxies to: `app` on the compose network (make web-dev).
const api = process.env.API_URL ?? 'http://app:8080';
// index.html's bss-build marker; deploy.sh sets the commit.
process.env.VITE_BSS_BUILD ??= 'dev';
// The headers the shared Caddy sends with the UI and its APIs in production
// (docs/decisions/infra.md, Security headers; scripts/web-smoke.sh checks them live). The preview
// sends them too, so make web-e2e runs the built UI under the production CSP.
const securityHeaders = JSON.parse(
  readFileSync(new URL('./security-headers.json', import.meta.url), 'utf8'),
) as Record<string, string>;

export default defineConfig({
  plugins: [react()],
  server: {
    // all interfaces inside the container, so the published port reaches it; compose
    // publishes it on the host's 127.0.0.1:5173 only
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    // Same origin as in production, where the shared Caddy routes these to the app.
    proxy: {
      '/tmf-api': { target: api },
      '/internal': { target: api },
      '/billing-status': { target: api },
      '/healthz': { target: api },
    },
  },
  // make web-e2e reaches the preview as http://web-preview:4173 from the Playwright
  // container; Vite refuses unknown Host headers (DNS-rebinding protection), so allow
  // exactly that name.
  preview: {
    host: '0.0.0.0',
    port: 4173,
    strictPort: true,
    allowedHosts: ['web-preview'],
    headers: securityHeaders,
  },
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
    // The screens load on demand (#710, docs/decisions/frontend.md "Screens load on demand").
    // What the entry loads statically stays one chunk; code two or more screens share goes into
    // one more chunk instead of a dozen small ones: on a slow link each request costs a round trip.
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: 'app', tags: ['$initial'], priority: 2 },
            { name: 'shared', minShareCount: 2, priority: 1 },
          ],
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: ['src/test/setup.ts'],
    // Keep local jsdom workers from oversubscribing the shared development machine.
    ...(process.env.CI ? {} : { maxWorkers: 2 }),
    // above setup.ts's asyncUtilTimeout (5 s), so a waitFor that misses fails with its
    // own error, not a bare test timeout
    testTimeout: 15000,
    // make coverage (#480) passes --coverage; the scope matches the #480 baseline
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: [
        'src/**/*.{test,spec}.{ts,tsx}',
        'src/test/**',
        'src/api/generated/**',
        '**/*.d.ts',
      ],
      reporter: ['text', 'json', 'json-summary'],
      reportsDirectory: '.coverage',
    },
    // make progress: also list the data-ui ids passing tests saw (expectUi)
    ...(process.env.UI_TESTED_OUT
      ? { reporters: ['default', './scripts/ui-tested-reporter.mjs'] }
      : {}),
  },
});
