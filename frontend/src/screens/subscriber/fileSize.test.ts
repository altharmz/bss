import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

// The subscriber card is split per tab (#707, #767): every file of screens/subscriber/, its
// tests included, stays under 500 lines, and the card's tests live in this folder. A file
// that grows past the limit is split along its tab, not allowed to grow.
const LIMIT = 500;
const screens = join(process.cwd(), 'src/screens');
const folder = join(screens, 'subscriber');

const lines = (path: string) => readFileSync(path, 'utf8').trimEnd().split('\n').length;

describe('subscriber card file size', () => {
  it(`keeps every file of screens/subscriber/ at ${LIMIT} lines or fewer`, () => {
    const files = readdirSync(folder);
    expect(files.length).toBeGreaterThan(0);
    const over = files
      .filter((name) => lines(join(folder, name)) > LIMIT)
      .map((name) => `${name}: ${lines(join(folder, name))} lines`);
    expect(over).toEqual([]);
  });

  it('keeps the subscriber card tests and tabs in screens/subscriber/', () => {
    const outside = readdirSync(screens).filter((name) =>
      /^(SubscriberCard\b.*\.test\.tsx|MessagesTab\.tsx|SecurityTab\.tsx)$/.test(name),
    );
    expect(outside).toEqual([]);
  });
});
