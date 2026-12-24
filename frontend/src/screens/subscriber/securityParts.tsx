import { useState } from 'react';
import { explain } from '../../api/client';
import { businessDate, clockTime } from '../../format/dates';

// What the Security tab's panels and dialogs share (SecurityTab.tsx).

/** A line's short id, as the product rows show it (PRD- and the first 8 characters). */
export function LineId({ id }: { id: string }) {
  return <span className="bss-mono">PRD-{id.slice(0, 8).toUpperCase()}</span>;
}

export function at(value: string, timeZone: string): string {
  return `${businessDate(value, timeZone)} ${clockTime(value, timeZone)}`;
}

/** A 4xx is a refusal (the operator may correct and retry); anything else may have been
 * saved, so the dialog stops offering the write until it is reopened. */
export function useWrite() {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const [uncertain, setUncertain] = useState(false);
  async function run<T>(write: () => Promise<T>): Promise<T | null> {
    setBusy(true);
    setProblem('');
    try {
      return await write();
    } catch (error) {
      const status = (error as { status?: number }).status;
      const known = typeof status === 'number' && status >= 400 && status < 500;
      setProblem(known ? explain(error) : `${explain(error)}. Close and check before retrying.`);
      setUncertain(!known);
      return null;
    } finally {
      setBusy(false);
    }
  }
  return { busy, problem, uncertain, run };
}

export function reasonError(reason: string, touched: boolean): string | undefined {
  const length = reason.trim().length;
  if (!touched) return undefined;
  if (length < 3) return 'Enter the reason (at least 3 characters)';
  if (length > 500) return 'At most 500 characters';
  return undefined;
}
