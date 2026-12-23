import { useWriteLock } from './WriteLock';
import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react';
import type { Resource } from './useResource';

// useResource for data that changes on its own (a billing run in progress): the first
// load shows loading -> ok | error, like useResource; after that, refreshes happen in the
// background and keep showing the last data. While `active(data)`, it refreshes every
// `intervalMs` (a timer armed after each answer, so requests never pile up). A failed
// refresh keeps the data, stops the polling and is reported as `refreshError` until the
// next refresh. With `until` (epoch ms) it also stops once that time has passed and reports
// `capped`: a bounded wait (a transfer the worker completes within minutes). retry() reloads from scratch; refresh() reloads in the background now.
// While the tab is hidden (`document.hidden`) no timer is armed: a background tab sends no
// polls. When it becomes visible again and polling still applies (not capped, no failed
// refresh, `active` holds), it refreshes at once and then polls on as before (#729).

export type Polled<T> = Resource<T> & {
  lastCheckedAt: string | null;
  refreshError: Error | null;
  capped: boolean; // `until` has passed: polling stopped, the data may be out of date
  retry: () => void;
  refresh: () => void;
};

interface State<T> {
  lastCheckedAt: string | null;
  id: string; // key#attempt the value belongs to
  value: Resource<T>;
  version: number; // +1 per answer, so the timer re-arms after each one
  refreshError: Error | null;
}

const asError = (error: unknown) => (error instanceof Error ? error : new Error(String(error)));

export function usePolled<T>(
  key: string,
  load: (signal: AbortSignal) => Promise<T>,
  active: (data: T) => boolean,
  intervalMs: number,
  until?: number,
): Polled<T> {
  const { locked } = useWriteLock();
  const [attempt, setAttempt] = useState(0);
  const [tick, setTick] = useState(0);
  const id = `${key}#${attempt}`;
  const idRef = useRef(id);
  const [state, setState] = useState<State<T>>({
    lastCheckedAt: null,
    id,
    value: { status: 'loading' },
    version: 0,
    refreshError: null,
  });
  const [cappedAt, setCappedAt] = useState<number | undefined>(undefined);
  const capped = until !== undefined && cappedAt === until;
  const run = useEffectEvent((signal: AbortSignal) => load(signal));
  const [hidden, setHidden] = useState(() => document.hidden);

  // the first load of a key (or a retry): from scratch
  useEffect(() => {
    idRef.current = id;
    const controller = new AbortController();
    run(controller.signal).then(
      (data) => {
        if (controller.signal.aborted) return;
        setState((s) => ({
          lastCheckedAt: new Date().toISOString(),
          id,
          value: { status: 'ok', data },
          version: s.version + 1,
          refreshError: null,
        }));
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setState((s) => ({
          lastCheckedAt: new Date().toISOString(),
          id,
          value: { status: 'error', error: asError(error) },
          version: s.version + 1,
          refreshError: null,
        }));
      },
    );
    return () => controller.abort();
  }, [id]);

  // a background refresh: never shows loading, only replaces the data of the same key
  useEffect(() => {
    if (tick === 0 || locked) return;
    const owner = idRef.current;
    const controller = new AbortController();
    run(controller.signal).then(
      (data) => {
        if (controller.signal.aborted) return;
        setState((s) =>
          s.id === owner && s.value.status === 'ok'
            ? {
                ...s,
                lastCheckedAt: new Date().toISOString(),
                value: { status: 'ok', data },
                version: s.version + 1,
                refreshError: null,
              }
            : s,
        );
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setState((s) =>
          s.id === owner && s.value.status === 'ok'
            ? {
                ...s,
                lastCheckedAt: new Date().toISOString(),
                version: s.version + 1,
                refreshError: asError(error),
              }
            : s,
        );
      },
    );
    return () => controller.abort();
  }, [tick, locked]);

  const current: State<T> =
    state.id === id
      ? state
      : { id, lastCheckedAt: null, value: { status: 'loading' }, version: 0, refreshError: null };
  const polling =
    current.value.status === 'ok' &&
    current.refreshError === null &&
    !capped &&
    active(current.value.data);

  useEffect(() => {
    if (!polling || locked || hidden) return;
    const timer = setTimeout(() => setTick((n) => n + 1), intervalMs);
    return () => clearTimeout(timer);
  }, [polling, current.version, intervalMs, locked, hidden]);

  // a hidden tab pauses the timer; visible again, one refresh at once if still polling
  const resume = useEffectEvent(() => {
    if (polling && !locked) setTick((n) => n + 1);
  });
  useEffect(() => {
    const onChange = () => {
      setHidden(document.hidden);
      if (!document.hidden) resume();
    };
    document.addEventListener('visibilitychange', onChange);
    return () => document.removeEventListener('visibilitychange', onChange);
  }, []);

  useEffect(() => {
    if (until === undefined) return;
    const timer = setTimeout(() => setCappedAt(until), Math.max(0, until - Date.now()));
    return () => clearTimeout(timer);
  }, [until]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  const refresh = useCallback(() => setTick((n) => n + 1), []);
  return {
    ...current.value,
    lastCheckedAt: current.lastCheckedAt,
    refreshError: current.refreshError,
    capped,
    retry,
    refresh,
  };
}
