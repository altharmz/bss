// make web-build (#710): the JavaScript the first page load fetches stays under a recorded
// ceiling. That is the entry script dist/index.html names plus the chunks it preloads; the
// screens load on demand (React.lazy in src/app/App.tsx). A new eager import of a screen, or
// a dependency that lands in the entry, fails the build here. The ceiling and the measured
// figures are in docs/decisions/frontend.md (Screens load on demand); raise it there and here
// only for a reason recorded there.
import { readFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';

// gzipped bytes (what the browser fetches; Caddy and vite preview both compress)
export const FIRST_LOAD_CEILING = 110_000;

export function firstLoadScripts(html) {
  const sources = [];
  for (const tag of html.match(/<(?:script|link)\b[^>]*>/g) ?? []) {
    const module = /type="module"/.test(tag) && /^<script/.test(tag);
    const preload = /rel="modulepreload"/.test(tag);
    if (!module && !preload) continue;
    const src = /(?:src|href)="([^"]+)"/.exec(tag)?.[1];
    if (src) sources.push(src);
  }
  return sources;
}

export function firstLoadBytes(dist) {
  const html = readFileSync(`${dist}/index.html`, 'utf8');
  const files = firstLoadScripts(html);
  if (files.length === 0) throw new Error(`${dist}/index.html names no module script`);
  return files.map((src) => ({
    src,
    gzip: gzipSync(readFileSync(`${dist}${src}`)).length,
  }));
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const dist = process.argv[2] ?? 'dist';
  const files = firstLoadBytes(dist);
  const total = files.reduce((sum, file) => sum + file.gzip, 0);
  const list = files.map((file) => `${file.src} ${(file.gzip / 1000).toFixed(1)} kB`).join(', ');
  if (total > FIRST_LOAD_CEILING) {
    console.error(
      `first-load JavaScript is ${(total / 1000).toFixed(1)} kB gzipped, over the ` +
        `${FIRST_LOAD_CEILING / 1000} kB ceiling (${list}); see docs/decisions/frontend.md`,
    );
    process.exit(1);
  }
  console.log(
    `first-load JavaScript ${(total / 1000).toFixed(1)} kB gzipped ` +
      `(ceiling ${FIRST_LOAD_CEILING / 1000} kB): ${list}`,
  );
}
