# API authentication and roles

Applies to the served app, `backend.api.app:app`. Added for NRM-05 in [BASELINE_AUDIT.md](BASELINE_AUDIT.md).
The legacy `backend/app` auth (`backend/app/core/auth.py`) is not imported by the served app and is unchanged.

## Modes

| `NETVRIO_ENV` | `NETVRIO_TENANT_AUTH_MODE` | How a caller is identified |
|---|---|---|
| `test` | `TEST` (default) | Demo `x-tenant-id` header (or `?tenant=` on stream endpoints). The demo principal `demo_user` holds every role. |
| anything else | any | `Authorization: Bearer <JWT>`. `x-tenant-id` and `?tenant=` are ignored. |

Missing JWT settings outside test mode return **503 Authentication not configured** on every protected route.

## Token validation (`backend/auth/jwt_validator.py`)

- Key source: exactly one of `NETVRIO_JWT_JWKS_URL` (HTTPS only; RS256/384/512, ES256/384, PS256; keys
  cached 5 minutes by PyJWT's `PyJWKClient`) or `NETVRIO_JWT_HS256_SECRET` (HS256, at least 32 bytes).
  Asymmetric and symmetric algorithms are never accepted together, so an HS256 token signed with a public key
  is refused.
- Required claims: `iss` (exact match), `aud` (must contain the configured audience), `exp`, `iat`, `sub`.
  30 seconds of clock leeway. `alg: none` is refused.
- Tenant: the `NETVRIO_JWT_TENANT_CLAIM` claim (default `tenant_id`). A token without it gets 403.
- Roles: the `NETVRIO_JWT_ROLES_CLAIM` claim (default `roles`; dotted paths like `realm_access.roles` for
  Keycloak; a space-separated string also works). Unknown role names are ignored.

## Roles

| Role | Can do |
|---|---|
| `analyst` | Read live feed, intel and audit; resolve REVIEW decisions; cases and risk routes |
| `auditor` | Read live feed and audit ledger, run chain verification; cannot resolve |
| `ingest` | `POST /webhooks/payment` (still needs the HMAC signature) |
| `policy_admin` | Reserved; no policy-write route exists yet |
| `admin` | Everything above, plus demo generator and intel refresh (which also need demo mode) |

Analyst resolutions now record the token's `sub` as `actor` and `actor_auth` (`jwt` or `test_header`) in the
hash-chained ledger, instead of the fixed `demo_analyst`.

## Live stream tickets (`backend/auth/stream_tickets.py`)

`EventSource` cannot send headers. A client calls `POST /live/stream-ticket` with its bearer token and opens
`GET /live/events?ticket=...`. Tickets are HS256 JWTs with their own issuer and audience, last 60 seconds,
carry the caller's tenant, subject and roles, and are refused as bearer tokens on other routes. A ticket can be
reused until it expires. Set `NETVRIO_STREAM_TICKET_SECRET` when more than one API instance runs; otherwise
each process uses its own random key.

## Gateway webhooks

Razorpay and YouPI webhooks are authenticated by their HMAC signatures, not by JWT. Their tenant comes from
`RAZORPAY_TENANT_ID` / `YOUPI_TENANT_ID`. Outside test mode a missing value now returns 503 instead of filing
events under `tenant_123`, and the unauthenticated `/status` endpoints no longer reveal the tenant id in
production (`tenant_bound` says whether one is set).

## Console sign-in

`GET /auth/config` (public, no secrets) tells the console which mode the API is in:
`test_header`, `oidc` (needs `NETVRIO_JWT_ISSUER` over https plus `NETVRIO_OIDC_CLIENT_ID`; optional
`NETVRIO_OIDC_SCOPE`, default `openid profile`) or `unconfigured`.

In `oidc` mode the console (`frontend/src/services/auth.ts`, `components/AuthGate.tsx`) runs the
authorization-code flow with PKCE (S256) as a public client. No new dependencies are involved. It reads
the issuer's discovery document, checks that its `issuer` matches, redirects to the authorization
endpoint, and on `/signin/callback` checks `state`, then exchanges the code with the verifier.

- The access token is kept **in memory only**, so a reload means a quick re-sign-in. Only the single-use
  PKCE transaction (verifier, state, return path) goes to `sessionStorage` across the redirect, and it is
  deleted on callback. The frontend security test allows exactly that one write.
- Every API call sends `Authorization: Bearer`. A 401 clears the token and shows the sign-in screen.
- The SSE stream uses a stream ticket. When the browser gives up on a reconnect (the ticket expired), the
  console fetches a new ticket and reconnects with backoff.
- The API's CSP `connect-src` adds the issuer's https origin, so discovery and the token exchange are allowed.
- Sign-out clears the token and calls the IdP's `end_session_endpoint` when it has one.

Identity-provider client setup (Keycloak names; other providers have equivalents):
- A public client (client authentication off) with standard flow on and PKCE method S256.
- Valid redirect URI `https://<console-host>/signin/callback`, and the console origin under Web origins
  (CORS for the token endpoint).
- An audience mapper that puts `NETVRIO_JWT_AUDIENCE` in the access token's `aud`, and a mapper for the
  `tenant_id` claim. Realm roles go in `realm_access.roles`, so set `NETVRIO_JWT_ROLES_CLAIM=realm_access.roles`.

## Not done yet

- Not yet run against a real identity provider. The tests use HS256 tokens, an RS256 key with a stubbed
  JWKS client, and a mocked discovery and token endpoint in the frontend tests.
- No refresh tokens: when the access token expires, the analyst signs in again.
- `/health/*`, `/integrations/*/status`, `/auth/config` and `/intel/exposures` (an HMAC-signed feed) stay
  unauthenticated by design.

## Tests

`backend/tests/api/test_jwt_auth_rbac.py` (23 tests): bad audience, issuer, expiry, missing `sub`/`exp`, wrong
key, `alg: none`, algorithm confusion, missing tenant claim, unconfigured and weak-secret 503s, role checks per
route, tenant isolation of the ledger, payload tenant spoofing, resolution actor, stream ticket issue / expiry /
tamper / misuse, admin-only demo controls, Keycloak role path, HTTPS-only JWKS, gateway tenant fail-closed.
