/**
 * Console sign-in: OpenID Connect authorization-code flow with PKCE (RFC 7636), no client secret.
 *
 * The API tells the console which mode it runs in (`GET /auth/config`):
 *   test_header   local/test mode; requests carry the demo `x-tenant-id` header
 *   oidc          sign in at the identity provider; requests carry `Authorization: Bearer <access token>`
 *   unconfigured  production without NETVRIO_OIDC_CLIENT_ID; the console cannot sign in
 *
 * The access token lives in memory only (this project keeps no credentials in browser storage), so a
 * reload means a new sign-in, which is a quick redirect while the identity provider session lasts.
 * The one thing written to sessionStorage is the in-flight PKCE transaction (verifier, state, return
 * path): it has to survive the redirect, is single-use and is deleted as soon as the callback runs.
 * There is no refresh-token handling: when the access token expires the analyst signs in again.
 */

export type AuthMode = 'test_header' | 'oidc' | 'unconfigured';

export interface AuthConfig {
  mode: AuthMode;
  issuer?: string;
  client_id?: string;
  scope?: string;
}

interface StoredToken {
  access_token: string;
  expires_at: number; // epoch ms
}

let memoryToken: StoredToken | null = null;
const PENDING_KEY = 'netvrio.auth.pending';
export const CALLBACK_PATH = '/signin/callback';

let config: AuthConfig = { mode: 'test_header' };

export const getAuthConfig = (): AuthConfig => config;
export const setAuthConfig = (next: AuthConfig): void => {
  config = next;
};

export async function loadAuthConfig(apiBase: string): Promise<AuthConfig> {
  try {
    const res = await fetch(`${apiBase}/auth/config`);
    if (res.ok) setAuthConfig((await res.json()) as AuthConfig);
    else setAuthConfig({ mode: 'unconfigured' });
  } catch {
    setAuthConfig({ mode: 'unconfigured' });
  }
  return config;
}

// ── PKCE helpers ─────────────────────────────────────────────────────────────

export function base64Url(bytes: Uint8Array): string {
  let binary = '';
  bytes.forEach((b) => {
    binary += String.fromCharCode(b);
  });
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function randomString(byteLength = 32): string {
  const bytes = new Uint8Array(byteLength);
  crypto.getRandomValues(bytes);
  return base64Url(bytes);
}

export async function pkceChallenge(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
  return base64Url(new Uint8Array(digest));
}

// ── Token storage ────────────────────────────────────────────────────────────

export function getAccessToken(now = Date.now()): string | null {
  // Treat a token as expired 30 s early so a request never races the expiry.
  if (memoryToken && memoryToken.expires_at - 30_000 > now) return memoryToken.access_token;
  memoryToken = null;
  return null;
}

export function storeToken(accessToken: string, expiresInSeconds: number, now = Date.now()): void {
  memoryToken = { access_token: accessToken, expires_at: now + expiresInSeconds * 1000 };
}

export function signOutLocally(): void {
  memoryToken = null;
}

export const isSignedIn = (): boolean => config.mode !== 'oidc' || getAccessToken() !== null;

// ── Authorization-code flow ──────────────────────────────────────────────────

interface Discovery {
  authorization_endpoint: string;
  token_endpoint: string;
  end_session_endpoint?: string;
}

async function discover(): Promise<Discovery> {
  const res = await fetch(`${config.issuer}/.well-known/openid-configuration`);
  if (!res.ok) throw new Error('OIDC discovery failed');
  const doc = (await res.json()) as Discovery & { issuer?: string };
  if (doc.issuer && doc.issuer.replace(/\/$/, '') !== config.issuer) throw new Error('OIDC issuer mismatch');
  return doc;
}

const redirectUri = (): string => `${window.location.origin}${CALLBACK_PATH}`;

/** Redirect seam, replaceable in tests (jsdom's location.assign cannot be spied on). */
export const navigation = { assign: (url: string): void => window.location.assign(url) };

export async function beginSignIn(returnTo = '/'): Promise<void> {
  if (config.mode !== 'oidc' || !config.client_id) throw new Error('Sign-in is not configured');
  const { authorization_endpoint } = await discover();
  const verifier = randomString(48);
  const state = randomString(16);
  sessionStorage.setItem(PENDING_KEY, JSON.stringify({ verifier, state, returnTo })); // PKCE transaction only
  const url = new URL(authorization_endpoint);
  url.search = new URLSearchParams({
    response_type: 'code',
    client_id: config.client_id,
    redirect_uri: redirectUri(),
    scope: config.scope || 'openid',
    state,
    code_challenge: await pkceChallenge(verifier),
    code_challenge_method: 'S256',
  }).toString();
  navigation.assign(url.toString());
}

/** Handles the identity provider's redirect. Returns the path to continue to. */
export async function completeSignIn(search: string): Promise<string> {
  const params = new URLSearchParams(search);
  const pendingRaw = sessionStorage.getItem(PENDING_KEY);
  sessionStorage.removeItem(PENDING_KEY);
  if (params.get('error')) throw new Error(`Sign-in was refused: ${params.get('error')}`);
  if (!pendingRaw) throw new Error('No sign-in in progress');
  const pending = JSON.parse(pendingRaw) as { verifier: string; state: string; returnTo: string };
  const code = params.get('code');
  if (!code || params.get('state') !== pending.state) throw new Error('Sign-in response did not match');

  const { token_endpoint } = await discover();
  const res = await fetch(token_endpoint, {
    method: 'POST',
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({
      grant_type: 'authorization_code',
      code,
      redirect_uri: redirectUri(),
      client_id: config.client_id ?? '',
      code_verifier: pending.verifier,
    }).toString(),
  });
  if (!res.ok) throw new Error('Token exchange failed');
  const body = (await res.json()) as { access_token?: string; expires_in?: number };
  if (!body.access_token) throw new Error('No access token returned');
  storeToken(body.access_token, body.expires_in ?? 300);
  // Only same-site paths: never follow an absolute URL out of the console.
  return pending.returnTo.startsWith('/') && !pending.returnTo.startsWith('//') ? pending.returnTo : '/';
}

export async function signOut(): Promise<void> {
  signOutLocally();
  if (config.mode !== 'oidc') return;
  try {
    const { end_session_endpoint } = await discover();
    if (end_session_endpoint) {
      const url = new URL(end_session_endpoint);
      url.search = new URLSearchParams({
        client_id: config.client_id ?? '',
        post_logout_redirect_uri: window.location.origin,
      }).toString();
      navigation.assign(url.toString());
    }
  } catch {
    /* local sign-out already done */
  }
}
