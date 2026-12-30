import { afterEach, describe, expect, it, vi } from 'vitest';
import { json, stubFetch } from './fetch';

// make web-test-late (#890): the switch that makes every stubbed answer late.
describe('STUB_DELAY_MS', () => {
  afterEach(() => vi.unstubAllEnvs());

  /** Whether the answer is there after the microtasks of one macrotask. */
  async function answersAtOnce() {
    stubFetch({ 'GET /x': () => json([]) });
    let answered = false;
    const request = fetch('/x').then(() => (answered = true));
    await new Promise((resolve) => setImmediate(resolve));
    const atOnce = answered;
    if (!vi.isFakeTimers()) await request; // late, never lost
    return atOnce;
  }

  it('delays every answer', async () => {
    vi.stubEnv('STUB_DELAY_MS', '40');
    expect(await answersAtOnce()).toBe(false);
  });

  it('answers at once under fake timers, whose clock the test counts on', async () => {
    vi.stubEnv('STUB_DELAY_MS', '40');
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    expect(await answersAtOnce()).toBe(true);
  });
});
