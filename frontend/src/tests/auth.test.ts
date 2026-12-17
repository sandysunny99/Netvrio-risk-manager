import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  base64Url,
  beginSignIn,
  completeSignIn,
  getAccessToken,
  navigation,
  pkceChallenge,
  signOutLocally,
  setAuthConfig,
  storeToken,
} from '../services/auth';
import { authHeaders, DEMO_TENANT, openLiveStreamUrl } from '../services/api';

const ISSUER = 'https://idp.test/realms/netvrio';
const discovery = {
  issuer: ISSUER,
  authorization_endpoint: `${ISSUER}/auth`,
  token_endpoint: `${ISSUER}/token`,
};

function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const body = handler(String(input), init);
    return new Response(JSON.stringify(body), { status: body === undefined ? 400 : 200 });
  });
}

beforeEach(() => {
  // Some Node versions shadow jsdom's localStorage with an undefined global.
  // Use a same-origin browser storage object and keep the no-token assertion.
  if (typeof localStorage === 'undefined') {
    const frame = document.createElement('iframe');
    document.body.appendChild(frame);
    vi.stubGlobal('localStorage', frame.contentWindow!.localStorage);
    frame.remove();
  }
  localStorage.clear();
  sessionStorage.clear();
  signOutLocally();
  setAuthConfig({ mode: 'oidc', issuer: ISSUER, client_id: 'netvrio-console', scope: 'openid' });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  setAuthConfig({ mode: 'test_header' });
});

describe('PKCE', () => {
  it('matches the RFC 7636 appendix B example', async () => {
    expect(await pkceChallenge('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk')).toBe(
      'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM',
    );
  });
  it('base64url has no padding or unsafe characters', () => {
    expect(base64Url(new Uint8Array([251, 255, 191]))).toBe('-_-_');
  });
});

describe('token storage', () => {
  it('drops tokens that are about to expire', () => {
    storeToken('abc', 20, 1_000_000);
    expect(getAccessToken(1_000_000)).toBeNull(); // within the 30 s safety margin
    storeToken('abc', 300, 1_000_000);
    expect(getAccessToken(1_000_000)).toBe('abc');
  });
});

describe('request identity', () => {
  it('sends the demo header only in test mode', () => {
    setAuthConfig({ mode: 'test_header' });
    expect(authHeaders()).toEqual({ 'x-tenant-id': DEMO_TENANT });
  });
  it('sends a bearer token after sign-in and nothing before', () => {
    expect(authHeaders()).toEqual({});
    storeToken('tok123', 300);
    expect(authHeaders()).toEqual({ Authorization: 'Bearer tok123' });
  });
});

describe('authorization-code flow', () => {
  it('redirects with S256 PKCE and exchanges the code with the stored verifier', async () => {
    let redirected = '';
    vi.spyOn(navigation, 'assign').mockImplementation((url) => {
      redirected = String(url);
    });
    mockFetch((url) => (url.endsWith('/.well-known/openid-configuration') ? discovery : undefined));
    await beginSignIn('/ledger');

    const auth = new URL(redirected);
    expect(auth.origin + auth.pathname).toBe(discovery.authorization_endpoint);
    expect(auth.searchParams.get('code_challenge_method')).toBe('S256');
    expect(auth.searchParams.get('client_id')).toBe('netvrio-console');
    const state = auth.searchParams.get('state')!;

    let tokenBody = '';
    vi.restoreAllMocks();
    mockFetch((url, init) => {
      if (url.endsWith('/.well-known/openid-configuration')) return discovery;
      if (url === discovery.token_endpoint) {
        tokenBody = String(init?.body);
        return { access_token: 'at-1', expires_in: 600 };
      }
      return undefined;
    });
    const next = await completeSignIn(`?code=c-1&state=${state}`);
    expect(next).toBe('/ledger');
    const form = new URLSearchParams(tokenBody);
    expect(form.get('grant_type')).toBe('authorization_code');
    expect(await pkceChallenge(form.get('code_verifier')!)).toBe(auth.searchParams.get('code_challenge'));
    expect(getAccessToken()).toBe('at-1');
    // The PKCE transaction is gone and the token was never written to browser storage.
    expect(sessionStorage.length).toBe(0);
    expect(localStorage.length).toBe(0);
  });

  it('rejects a callback whose state does not match', async () => {
    sessionStorage.setItem('netvrio.auth.pending', JSON.stringify({ verifier: 'v', state: 's1', returnTo: '/' }));
    await expect(completeSignIn('?code=c&state=other')).rejects.toThrow('did not match');
    expect(getAccessToken()).toBeNull();
  });

  it('never returns to an off-site path', async () => {
    sessionStorage.setItem('netvrio.auth.pending', JSON.stringify({ verifier: 'v', state: 's', returnTo: '//evil.example' }));
    mockFetch((url) => (url.endsWith('openid-configuration') ? discovery : { access_token: 'x', expires_in: 600 }));
    expect(await completeSignIn('?code=c&state=s')).toBe('/');
  });

  it('refuses discovery from a different issuer', async () => {
    mockFetch(() => ({ ...discovery, issuer: 'https://evil.example' }));
    await expect(beginSignIn()).rejects.toThrow('issuer mismatch');
  });
});

describe('live stream URL', () => {
  it('uses the demo tenant query only in test mode', async () => {
    setAuthConfig({ mode: 'test_header' });
    expect(await openLiveStreamUrl()).toContain(`tenant=${DEMO_TENANT}`);
  });
});
