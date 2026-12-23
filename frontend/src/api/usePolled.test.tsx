import { act, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { usePolled } from './usePolled';

// #729: a hidden tab sends no polls; visible again, one refresh at once (unless capped).

let hidden = false;
Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });

function setHidden(value: boolean) {
  hidden = value;
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

afterEach(() => {
  hidden = false;
  vi.useRealTimers();
});

function Probe({ load, until }: { load: () => Promise<string>; until?: number }) {
  const resource = usePolled('poll', load, () => true, 100, until);
  return (
    <span>
      {resource.status}
      {resource.capped ? ' capped' : ''}
    </span>
  );
}

async function start(until?: number) {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  const load = vi.fn(async () => 'ready');
  render(<Probe load={load} {...(until === undefined ? {} : { until })} />);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(screen.getByText(/^ok/)).toBeTruthy();
  expect(load).toHaveBeenCalledTimes(1);
  return load;
}

it('polls while visible', async () => {
  const load = await start();
  await advance(100);
  expect(load).toHaveBeenCalledTimes(2);
  await advance(100);
  expect(load).toHaveBeenCalledTimes(3);
});

it('sends no request while the tab is hidden, and one at once when it is visible again', async () => {
  const load = await start();
  setHidden(true);
  await advance(10_000);
  expect(load).toHaveBeenCalledTimes(1); // hidden: no poll at all

  setHidden(false);
  await advance(0);
  expect(load).toHaveBeenCalledTimes(2); // at once, not after the interval
  await advance(99);
  expect(load).toHaveBeenCalledTimes(2);
  await advance(1);
  expect(load).toHaveBeenCalledTimes(3); // then on the interval as before
});

it('stays quiet when the tab becomes visible after the cap', async () => {
  const load = await start(Date.now() + 250);
  setHidden(true);
  await advance(1_000);
  expect(screen.getByText('ok capped')).toBeTruthy();
  setHidden(false);
  await advance(1_000);
  expect(load).toHaveBeenCalledTimes(1);
});
