import { render, screen } from '@testing-library/react';
import { Suspense } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { RELOAD_KEY, RELOAD_WINDOW_MS, lazyScreen, loadScreen } from './lazyScreen';

afterEach(() => {
  window.sessionStorage.clear();
  vi.useRealTimers();
});

describe('lazyScreen (#710)', () => {
  it('renders the screen its chunk exports', async () => {
    const Hello = lazyScreen(async () => ({ name }: { name: string }) => <h1>Hello {name}</h1>);
    render(
      <Suspense fallback={<p>loading</p>}>
        <Hello name="Ada" />
      </Suspense>,
    );
    expect(screen.getByText('loading')).toBeTruthy();
    expect(await screen.findByRole('heading', { name: 'Hello Ada' })).toBeTruthy();
  });

  it('reloads the page once when a chunk fails to load (a deploy replaced it)', async () => {
    const reload = vi.fn();
    const pending = loadScreen(() => Promise.reject(new TypeError('Failed to fetch')), reload);
    let settled = false;
    void pending.then(
      () => (settled = true),
      () => (settled = true),
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(reload).toHaveBeenCalledTimes(1);
    expect(settled).toBe(false); // the fallback stays while the page reloads
    expect(Number(window.sessionStorage.getItem(RELOAD_KEY))).toBeGreaterThan(0);
  });

  it('fails instead of reloading again within the reload window', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-24T10:00:00Z'));
    window.sessionStorage.setItem(RELOAD_KEY, String(Date.now() - RELOAD_WINDOW_MS + 1000));
    const reload = vi.fn();
    const error = new TypeError('Failed to fetch');
    await expect(loadScreen(() => Promise.reject(error), reload)).rejects.toBe(error);
    expect(reload).not.toHaveBeenCalled();
  });

  it('reloads again once the window has passed', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-24T10:00:00Z'));
    window.sessionStorage.setItem(RELOAD_KEY, String(Date.now() - RELOAD_WINDOW_MS - 1));
    const reload = vi.fn();
    void loadScreen(() => Promise.reject(new TypeError('Failed to fetch')), reload);
    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  });
});
