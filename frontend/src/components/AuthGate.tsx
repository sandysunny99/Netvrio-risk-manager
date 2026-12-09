import { ReactNode, useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import PlateButton from './PlateButton';
import { API_BASE_URL, AUTH_REQUIRED_EVENT } from '../services/api';
import { AuthConfig, beginSignIn, CALLBACK_PATH, completeSignIn, isSignedIn, loadAuthConfig } from '../services/auth';

function Screen({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-canvas px-4">
      <div className="w-full max-w-sm rounded-md border border-line bg-surface p-6">
        <p className="font-mono text-xs uppercase tracking-widest text-ink-subtle">Netvrio</p>
        <h1 className="mt-1 text-lg font-semibold text-ink">{title}</h1>
        <div className="mt-3 text-sm text-ink-muted">{children}</div>
      </div>
    </main>
  );
}

/**
 * Loads the API's sign-in mode and keeps the console behind it. In test mode it renders the app
 * straight away (demo tenant header); in OIDC mode it shows a sign-in screen until a token exists.
 */
export default function AuthGate({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const [signedIn, setSignedIn] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();

  useEffect(() => {
    loadAuthConfig(API_BASE_URL).then((cfg) => {
      setConfig(cfg);
      setSignedIn(isSignedIn());
    });
    const onAuthRequired = () => setSignedIn(false);
    window.addEventListener(AUTH_REQUIRED_EVENT, onAuthRequired);
    return () => window.removeEventListener(AUTH_REQUIRED_EVENT, onAuthRequired);
  }, []);

  useEffect(() => {
    if (config?.mode !== 'oidc' || location.pathname !== CALLBACK_PATH) return;
    completeSignIn(location.search)
      .then((next) => {
        setSignedIn(true);
        navigate(next, { replace: true });
      })
      .catch((e: Error) => setError(e.message));
  }, [config, location.pathname, location.search, navigate]);

  if (!config) return <Screen title="Loading">Checking sign-in settings…</Screen>;

  if (config.mode === 'unconfigured') {
    return (
      <Screen title="Sign-in is not configured">
        The API runs in production mode but has no OIDC client configured. Set{' '}
        <code className="font-mono">NETVRIO_JWT_ISSUER</code> and <code className="font-mono">NETVRIO_OIDC_CLIENT_ID</code>.
      </Screen>
    );
  }

  if (config.mode === 'oidc' && !signedIn) {
    if (location.pathname === CALLBACK_PATH && !error) return <Screen title="Signing in">Finishing sign-in…</Screen>;
    const start = async () => {
      setBusy(true);
      setError(null);
      try {
        await beginSignIn(location.pathname === CALLBACK_PATH ? '/' : location.pathname + location.search);
      } catch (e) {
        setError((e as Error).message);
        setBusy(false);
      }
    };
    return (
      <Screen title="Sign in">
        <p>Use your organisation account. Access and tenant come from your identity provider.</p>
        {error && (
          <p role="alert" className="mt-3 text-block">
            {error}
          </p>
        )}
        <div className="mt-4">
          <PlateButton onClick={start} disabled={busy}>
            {busy ? 'Redirecting…' : 'Sign in'}
          </PlateButton>
        </div>
      </Screen>
    );
  }

  return <>{children}</>;
}
