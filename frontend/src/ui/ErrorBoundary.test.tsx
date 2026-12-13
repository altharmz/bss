import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from 'vitest';
import { expectUi } from '../test/expectUi';
import { AppErrorBoundary, ErrorBoundary } from './ErrorBoundary';

function Broken({ thrown }: { thrown: unknown }): never {
  throw thrown;
}

let consoleError: MockInstance<typeof console.error>;
beforeEach(() => {
  consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
});
afterEach(() => consoleError.mockRestore());

describe('ErrorBoundary', () => {
  it('renders its children while nothing throws', () => {
    render(
      <ErrorBoundary fallback={() => <p>fallback</p>}>
        <p>healthy</p>
      </ErrorBoundary>,
    );
    expect(screen.getByText('healthy')).toBeTruthy();
    expect(screen.queryByText('fallback')).toBeNull();
    expect(consoleError).not.toHaveBeenCalled();
  });

  it('turns a thrown non-Error into an Error for the fallback', () => {
    render(
      <ErrorBoundary fallback={(error) => <p>{`fallback: ${error.message}`}</p>}>
        <Broken thrown="plain string" />
      </ErrorBoundary>,
    );
    expect(screen.getByText('fallback: plain string')).toBeTruthy();
  });
});

describe('the outer boundary (main.tsx)', () => {
  it('replaces a blank page with the fallback, and both ways out load the page again', () => {
    const reload = vi.fn();
    const assign = vi.fn();
    vi.stubGlobal('location', { ...window.location, reload, assign });
    render(
      <AppErrorBoundary>
        <Broken thrown={new Error('useRouter outside RouterProvider')} />
      </AppErrorBoundary>,
    );
    const fallback = expectUi('ui.shell.renderError');
    expect(within(fallback).getByText('The admin app failed to load')).toBeTruthy();
    expect(within(fallback).getByText('useRouter outside RouterProvider')).toBeTruthy();
    expect(consoleError).toHaveBeenCalledWith(
      'Render error caught by the error boundary',
      expect.objectContaining({ message: 'useRouter outside RouterProvider' }),
      expect.any(String),
    );
    fireEvent.click(within(fallback).getByRole('button', { name: 'Reload page' }));
    expect(reload).toHaveBeenCalledOnce();
    fireEvent.click(within(fallback).getByRole('button', { name: 'Go to start' }));
    expect(assign).toHaveBeenCalledWith('/');
  });
});
