import { Component, type ErrorInfo, type ReactNode } from 'react';
import { Button } from './kit';
import { Icon } from './Icon';

// A render error unmounts the whole React tree (React 19), leaving a white page. The shell
// wraps the screen in a boundary keyed by the route, so the sidebar and the session stay and
// navigating away clears it; main.tsx wraps the app in a last-resort one (#695). The error
// goes to console.error only: there is no remote error reporting.

interface BoundaryProps {
  children: ReactNode;
  fallback: (error: Error, reset: () => void) => ReactNode;
}

export class ErrorBoundary extends Component<BoundaryProps, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(thrown: unknown) {
    return { error: thrown instanceof Error ? thrown : new Error(String(thrown)) };
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    console.error('Render error caught by the error boundary', error, info.componentStack);
  }

  reset = () => this.setState({ error: null });

  render() {
    return this.state.error === null
      ? this.props.children
      : this.props.fallback(this.state.error, this.reset);
  }
}

/** The fallback in the Tidewell empty-state look: what failed and the two ways out. */
export function RenderFailed({
  title,
  error,
  reloadLabel,
  onReload,
  onStart,
}: {
  title: string;
  error: Error;
  reloadLabel: string;
  onReload: () => void;
  onStart: () => void;
}) {
  return (
    <div className="bss-state" role="alert" data-ui="ui.shell.renderError">
      <Icon name="octagon-alert" size={20} className="icon" />
      <div className="title">{title}</div>
      <div className="call">{error.message}</div>
      <div className="actions">
        <Button variant="primary" onClick={onReload}>
          {reloadLabel}
        </Button>
        <Button onClick={onStart}>Go to start</Button>
      </div>
    </div>
  );
}

/** The last resort around the whole app (main.tsx): without a router, both ways out load
 * the page again. */
export function AppErrorBoundary({ children }: { children: ReactNode }) {
  return (
    <ErrorBoundary
      fallback={(error) => (
        <RenderFailed
          title="The admin app failed to load"
          error={error}
          reloadLabel="Reload page"
          onReload={() => window.location.reload()}
          onStart={() => window.location.assign('/')}
        />
      )}
    >
      {children}
    </ErrorBoundary>
  );
}
