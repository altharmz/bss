import { lazy, type ComponentType } from 'react';

// A screen loaded on demand (#710). A deploy replaces the hashed chunks (rsync --delete), so a
// tab opened before it fails to fetch a screen it has not loaded yet: the page reloads once to
// take the new build. A second failure within RELOAD_WINDOW_MS is a real error and reaches the
// shell's error boundary instead of reloading in a loop.
export const RELOAD_KEY = 'bss.screenReload';
export const RELOAD_WINDOW_MS = 10_000;

function lastReload(): number {
  try {
    return Number(window.sessionStorage.getItem(RELOAD_KEY) ?? 0);
  } catch {
    return Date.now(); // no storage: never reload, so no loop either
  }
}

export async function loadScreen<T>(
  load: () => Promise<T>,
  reload: () => void = () => window.location.reload(),
): Promise<T> {
  try {
    return await load();
  } catch (error) {
    if (Date.now() - lastReload() < RELOAD_WINDOW_MS) throw error;
    try {
      window.sessionStorage.setItem(RELOAD_KEY, String(Date.now()));
    } catch {
      throw error;
    }
    reload();
    // the page is going away: keep the Suspense fallback until it does
    return new Promise<T>(() => {});
  }
}

/** A React.lazy screen with `preload()`: the shell starts fetching the chunk of the route it
 * opens at once, beside the session and context reads, instead of after them (#710). */
export function lazyScreen<P extends object>(load: () => Promise<ComponentType<P>>) {
  let loading: Promise<ComponentType<P>> | undefined;
  const preload = () => (loading ??= loadScreen(load));
  const Screen = lazy(async () => ({ default: await preload() }));
  return Object.assign(Screen, { preload });
}
