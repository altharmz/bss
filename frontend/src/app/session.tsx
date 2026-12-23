import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import type { components } from '../api/generated/internal';
import { ApiError, explain, getJson, postJson, request, setSessionRenewal } from '../api/client';
import { Button, Panel, TextInput } from '../ui/kit';
import { useRouter } from './router';

export type Session = components['schemas']['Session'];
const PATH = '/internal/v1/session';
const SessionContext = createContext<Session | null>(null);
export function useSession() {
  return useContext(SessionContext);
}

function returnPath() {
  const path = new URLSearchParams(window.location.search).get('next');
  return path &&
    path.startsWith('/') &&
    !path.startsWith('//') &&
    !/[\\\s]/.test(path) &&
    !/^\/(sign-in|change-password)([/?#]|$)/.test(path)
    ? path
    : '/billing-accounts';
}

function signInPath() {
  const next =
    window.location.pathname === '/sign-in'
      ? returnPath()
      : window.location.pathname + window.location.search;
  return `/sign-in?next=${encodeURIComponent(next)}`;
}

export function SessionGate({ children }: { children: ReactNode }) {
  const { route, navigate } = useRouter();
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  // the reads waiting for Sign in again (true: the same operator is back)
  const [expired, setExpired] = useState(false);
  const waiting = useRef<((renewed: boolean) => void)[]>([]);
  const settle = useCallback((renewed: boolean) => {
    const resolvers = waiting.current.splice(0);
    setExpired(false);
    resolvers.forEach((resolve) => resolve(renewed));
  }, []);
  const signOut = useCallback(() => {
    const path = signInPath();
    settle(false);
    setSession(null);
    navigate(path);
  }, [navigate, settle]);
  const screenShown = !!session && !session.mustChangePassword && route.name !== 'password';
  useEffect(() => {
    if (!screenShown) return;
    setSessionRenewal(
      () =>
        new Promise<boolean>((resolve) => {
          waiting.current.push(resolve);
          setExpired(true);
        }),
    );
    return () => setSessionRenewal(null);
  }, [screenShown]);
  useEffect(() => {
    let active = true;
    getJson<Session>(PATH)
      .then((value) => {
        if (active) setSession(value);
      })
      .catch((e: unknown) => {
        if (!active) return;
        if (e instanceof ApiError && e.status === 401) signOut();
        else setError(explain(e));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [signOut, attempt]);
  useEffect(() => {
    const expired = () => signOut();
    window.addEventListener('bss:unauthorized', expired);
    return () => window.removeEventListener('bss:unauthorized', expired);
  }, [signOut]);
  useEffect(() => {
    if (session && route.name === 'signIn') navigate(returnPath());
    if (!loading && !error && !session && route.name !== 'signIn') navigate(signInPath());
  }, [session, loading, error, route.name, navigate]);
  if (loading) return <p role="status">Checking session…</p>;
  if (error)
    return (
      <Panel>
        <p role="alert">{error}</p>
        <Button
          onClick={() => {
            setError('');
            setLoading(true);
            setAttempt((n) => n + 1);
          }}
        >
          Retry
        </Button>
      </Panel>
    );
  if (!session)
    return (
      <CredentialForm
        kind="signIn"
        onSuccess={(value) => {
          if (value) setSession(value);
        }}
      />
    );
  if (route.name === 'signIn') return <p role="status">Opening your session…</p>;
  return (
    <SessionContext.Provider value={session}>
      {session.mustChangePassword || route.name === 'password' ? (
        <CredentialForm
          kind="password"
          onSuccess={() => signOut()}
          actions={
            <>
              {!session.mustChangePassword && (
                <Button onClick={() => navigate('/billing-accounts')}>Cancel</Button>
              )}
              <SignOut />
            </>
          }
        />
      ) : (
        <>
          {children}
          {expired && (
            <SignInAgain
              username={session.username}
              onSignedIn={(value) => {
                setSession(value);
                settle(true);
              }}
              onOtherUser={signOut}
            />
          )}
        </>
      )}
    </SessionContext.Provider>
  );
}

export function SignOut() {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  return (
    <>
      <Button
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          setError('');
          try {
            await request('DELETE', PATH);
            window.dispatchEvent(new Event('bss:unauthorized'));
          } catch (e) {
            setError(explain(e));
          } finally {
            setBusy(false);
          }
        }}
      >
        Sign out
      </Button>
      {error && <p role="alert">{error}</p>}
    </>
  );
}

/** Sign in again over the open screen (#728): the expired operator's username is fixed, so
 * nobody else inherits the screen; another operator signs out to the sign-in page. Escape
 * is held here, so it cannot close the screen's dialog underneath. */
function SignInAgain({
  username,
  onSignedIn,
  onOtherUser,
}: {
  username: string;
  onSignedIn: (value: Session) => void;
  onOtherUser: () => void;
}) {
  useLayoutEffect(() => {
    const hold = (event: KeyboardEvent) => {
      if (event.key === 'Escape') event.stopImmediatePropagation();
    };
    window.addEventListener('keydown', hold, true);
    return () => window.removeEventListener('keydown', hold, true);
  }, []); // a layout effect: held from the commit that shows the dialog, not a frame later
  return createPortal(
    <div className="bss-overlay bss-session-overlay">
      <div className="bss-modal bss-dialog-S" role="dialog" aria-modal aria-label="Sign in again">
        <CredentialForm
          kind="renew"
          fixedUsername={username}
          onSuccess={(value) => {
            if (!value) return;
            if (value.username === username) onSignedIn(value);
            else onOtherUser();
          }}
          actions={<Button onClick={onOtherUser}>Sign in as another user</Button>}
        />
      </div>
    </div>,
    document.body,
  );
}

function CredentialForm({
  kind,
  onSuccess,
  actions,
  fixedUsername,
}: {
  kind: 'signIn' | 'renew' | 'password';
  onSuccess: (value?: Session) => void;
  actions?: ReactNode;
  fixedUsername?: string;
}) {
  const [username, setUsername] = useState(fixedUsername ?? '');
  const [password, setPassword] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const changing = kind === 'password';
  const form = (
    <form
      className="bss-auth-form"
      onSubmit={async (event) => {
        event.preventDefault();
        setError('');
        if (changing && next !== confirm) {
          setError('Passwords do not match');
          return;
        }
        setBusy(true);
        try {
          if (changing) {
            await request('POST', PATH + '/password', {
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ currentPassword: password, newPassword: next }),
            });
            onSuccess();
          } else onSuccess(await postJson<Session>(PATH, { username, password }));
        } catch (e) {
          setError(explain(e));
          setPassword('');
          setNext('');
          setConfirm('');
        } finally {
          setBusy(false);
        }
      }}
    >
      {changing ? (
        <h1 data-ui="ui.session.password">Change password</h1>
      ) : kind === 'renew' ? (
        <h1 data-ui="ui.session.renew">Sign in again</h1>
      ) : (
        <h1 data-ui="ui.session.signIn">Sign in</h1>
      )}
      {kind === 'renew' && <p>Your session expired. Sign in again to carry on where you were.</p>}
      {changing && (
        <p>
          Use at least 12 characters, different from your username. Sign in again after changing
          your password.
        </p>
      )}
      {!changing && (
        <label>
          Username
          <TextInput
            required
            autoComplete="username"
            maxLength={64}
            readOnly={fixedUsername !== undefined}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
        </label>
      )}
      <label>
        {changing ? 'Current password' : 'Password'}
        <TextInput
          required
          type="password"
          autoComplete="current-password"
          autoFocus={kind === 'renew'}
          maxLength={1024}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </label>
      {changing && (
        <>
          <label>
            New password
            <TextInput
              required
              type="password"
              autoComplete="new-password"
              minLength={12}
              maxLength={1024}
              value={next}
              onChange={(e) => setNext(e.target.value)}
            />
          </label>
          <label>
            Confirm password
            <TextInput
              required
              type="password"
              autoComplete="new-password"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
            />
          </label>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      <Button type="submit" variant="primary" disabled={busy}>
        {changing ? 'Change password' : 'Sign in'}
      </Button>
      {actions}
    </form>
  );
  if (kind === 'renew') return form;
  return (
    <main className="bss-auth">
      <Panel>{form}</Panel>
    </main>
  );
}
