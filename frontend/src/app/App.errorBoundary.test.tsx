import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from 'vitest';
import { expectUi } from '../test/expectUi';
import { CONTEXT, json, NAV_RUNS, noRuns, stubFetch } from '../test/fetch';
import { App } from './App';

// A render error in one screen must not blank the app (#695): the shell's boundary shows a
// fallback in the screen's place, keeps the sidebar, and a route change clears it. The
// catalog screen stands in for any screen; it throws while `broken` is set.
const broken = vi.hoisted(() => ({ value: true }));
vi.mock('../screens/Catalog', () => ({
  CatalogScreen: () => {
    if (broken.value) throw new Error('Cannot read properties of undefined (reading "id")');
    return <h1>Catalog stand-in</h1>;
  },
}));

let consoleError: MockInstance<typeof console.error>;
beforeEach(() => {
  broken.value = true;
  consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
});
afterEach(() => consoleError.mockRestore());

function start(path: string) {
  stubFetch({
    'GET /internal/v1/session': () =>
      json({ username: 'i.petrova', role: 'admin', mustChangePassword: false }),
    'GET /internal/v1/context': () => json(CONTEXT),
    [NAV_RUNS]: noRuns,
    'GET /internal/v1/subscriber?offset=0&limit=50': () => json([], { total: 0 }),
  });
  window.history.replaceState(null, '', path);
  render(<App />);
}

describe('screen error boundary', () => {
  it('shows the fallback in the shell, logs the error, and a route change renders normally', async () => {
    start('/catalog');
    const fallback = await screen.findByRole('alert');
    expect(fallback).toBe(expectUi('ui.shell.renderError'));
    expect(within(fallback).getByText('This screen failed to load')).toBeTruthy();
    expect(
      within(fallback).getByText('Cannot read properties of undefined (reading "id")'),
    ).toBeTruthy();
    expect(within(fallback).getByRole('button', { name: 'Reload screen' })).toBeTruthy();
    expect(within(fallback).getByRole('button', { name: 'Go to start' })).toBeTruthy();
    // the sidebar and the operator stay
    const nav = screen.getByRole('navigation', { name: 'Main' });
    expect(expectUi('ui.shell.operator').textContent).toContain('i.petrova');
    expect(consoleError).toHaveBeenCalledWith(
      'Render error caught by the error boundary',
      expect.objectContaining({ message: expect.stringContaining('reading "id"') }),
      expect.any(String),
    );

    fireEvent.click(within(nav).getByRole('link', { name: /Billing accounts/ }));
    await waitFor(() => expectUi('ui.subscribers.list'));
    expect(screen.queryByRole('alert')).toBeNull();

    // back to the catalog, now healthy: the old fallback does not come back with it
    broken.value = false;
    fireEvent.click(within(nav).getByRole('link', { name: 'Product catalog' }));
    expect(await screen.findByRole('heading', { name: 'Catalog stand-in' })).toBeTruthy();
  });

  it('Reload screen renders the screen again in place', async () => {
    start('/catalog');
    const fallback = await screen.findByRole('alert');
    broken.value = false;
    fireEvent.click(within(fallback).getByRole('button', { name: 'Reload screen' }));
    expect(await screen.findByRole('heading', { name: 'Catalog stand-in' })).toBeTruthy();
    expect(window.location.pathname).toBe('/catalog');
  });

  it('Go to start opens the billing accounts list', async () => {
    start('/catalog');
    const fallback = await screen.findByRole('alert');
    fireEvent.click(within(fallback).getByRole('button', { name: 'Go to start' }));
    expect(window.location.pathname).toBe('/billing-accounts');
    await waitFor(() => expectUi('ui.subscribers.list'));
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
