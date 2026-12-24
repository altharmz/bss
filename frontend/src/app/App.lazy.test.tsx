import { render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from 'vitest';
import { expectUi } from '../test/expectUi';
import { CONTEXT, json, NAV_RUNS, noRuns, stubFetch } from '../test/fetch';
import { App } from './App';
import { RELOAD_KEY } from './lazyScreen';

// The screens load on demand (#710). Orders stands in for a screen whose chunk is still on
// the way (it resolves when `gate` opens); Reports for one whose chunk fails to load.
const gate = vi.hoisted(() => {
  let open = () => {};
  const opened = new Promise<void>((resolve) => (open = resolve));
  return { opened, open: () => open() };
});
vi.mock('../screens/Orders', async () => {
  await gate.opened;
  return { OrdersScreen: () => <h1>Orders stand-in</h1> };
});
vi.mock('../screens/Reports', () => {
  throw new TypeError('Failed to fetch dynamically imported module: /assets/Reports-x.js');
});

let consoleError: MockInstance<typeof console.error>;
beforeEach(() => {
  consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
});
afterEach(() => {
  consoleError.mockRestore();
  window.sessionStorage.clear();
});

function start(path: string) {
  stubFetch({
    'GET /internal/v1/session': () =>
      json({ username: 'i.petrova', role: 'admin', mustChangePassword: false }),
    'GET /internal/v1/context': () => json(CONTEXT),
    [NAV_RUNS]: noRuns,
  });
  window.history.replaceState(null, '', path);
  render(<App />);
}

describe('screens loaded on demand', () => {
  it('shows the shell and a loading skeleton until the screen chunk arrives', async () => {
    start('/orders');
    const main = await screen.findByRole('main');
    expect(await within(main).findByRole('progressbar', { name: 'Loading' })).toBeTruthy();
    expect(screen.getByRole('navigation', { name: 'Main' })).toBeTruthy();
    gate.open();
    expect(await screen.findByRole('heading', { name: 'Orders stand-in' })).toBeTruthy();
    expect(within(main).queryByRole('progressbar')).toBeNull();
  });

  it('a chunk that fails again right after a reload shows the screen fallback in the shell', async () => {
    window.sessionStorage.setItem(RELOAD_KEY, String(Date.now()));
    start('/reports');
    const fallback = await screen.findByRole('alert');
    expect(fallback).toBe(expectUi('ui.shell.renderError'));
    expect(within(fallback).getByText('This screen failed to load')).toBeTruthy();
    await waitFor(() => expect(screen.getByRole('navigation', { name: 'Main' })).toBeTruthy());
  });
});
