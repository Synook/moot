# HTTP & WebSocket Gateway (`moot/gateway/`)

The gateway is a Starlette ASGI application running on `asyncio` that bridges browser clients to [`WorldService`](../../moot/world/service.py).

## Module Layout

| Module | Responsibility |
|---|---|
| [`app.py`](../../moot/gateway/app.py) | `create_app()`, route assembly, `Limits`, request body-size limits, proxy-aware client IP extraction, static asset serving (`web/dist/`), and startup/shutdown lifespan. |
| [`middleware.py`](../../moot/gateway/middleware.py) | Security response headers (CSP with `frame-ancestors 'none'`, `X-Content-Type-Options`, `Referrer-Policy`), WebSocket same-origin check (`_same_origin`), and per-IP token-bucket rate limiter (`_Bucket`). |
| [`ws.py`](../../moot/gateway/ws.py) | Single-connection WebSocket handler (`/ws`), rate limiting, handshake throttling, multi-tab takeover (`?page=`, `?fresh=1`, `?takeover=1`), and presence grace resume. |
| [`api.py`](../../moot/gateway/api.py) | REST endpoints for objects, properties, verbs, formatting, type checking, schedules, tasks, gallery, search, and inbox/messages. |
| [`completion.py`](../../moot/gateway/completion.py) | `/api/commands` endpoint returning offered commands, in-reach objects, possessives, connected players, and prelude builtins for client Tab completion. |
| [`accounts.py`](../../moot/gateway/accounts.py) | Password validation/hashing (scrypt, bounded concurrency), signed session cookies, and login/signup helpers. |
| [`account.py`](../../moot/gateway/account.py) | Self-service account routes (`/api/me`, password change/removal, account export, account deletion). |
| [`oidc.py`](../../moot/gateway/oidc.py) & [`signin.py`](../../moot/gateway/signin.py) | OAuth2/OIDC sign-in (Google, Discord, GitHub, or generic OIDC issuer), PKCE/state cookies, account linking, and name-selection step. |
| [`passkeys.py`](../../moot/gateway/passkeys.py) | WebAuthn passkey registration, login, and passwordless sign-up ceremonies (`py_webauthn`). |
| [`consent.py`](../../moot/gateway/consent.py) | Terms-of-service rendering (`/terms`), minimum-age checks, and terms-version acceptance gating. |
| [`admin.py`](../../moot/gateway/admin.py) | Admin & wizard endpoints: player list, grants, quotas, boot/disable/delete, invites, reports, world settings, and core lock. |
| [`guide.py`](../../moot/gateway/guide.py) & [`reference.py`](../../moot/gateway/reference.py) | Static/rendered documentation site at `/guide/` and searchable `/guide/index.json` combining [`docs/guide/`](../guide/) with generated builtin reference entries. |

## Authentication & Sessions

- **Sessions**: HMAC-signed HTTP-only `SameSite=Lax` cookies (`session_max_age`, default 14 days). JSON mutations require `Content-Type: application/json` (enforced in [`app.py`](../../moot/gateway/app.py)), and WebSocket handshakes verify same-origin headers via `_same_origin` in [`middleware.py`](../../moot/gateway/middleware.py). When deployed behind Caddy ([`deploy/Caddyfile`](../../deploy/Caddyfile)), the reverse proxy terminates TLS and adds HSTS.
- **Passwords**: hashed off the event loop with bounded concurrency (max 4 concurrent hashes) to prevent CPU DoS; configurable minimum length and character-class rules.
- **OIDC & Passkeys**: players can link an OIDC identity and up to 20 WebAuthn passkeys. Removing a password or last passkey is refused if no other login method remains.
- **Terms gating**: when terms change, existing sessions can only issue `@quit`, `@abort`, or `help` over the WebSocket until they accept the updated terms.

## WebSocket Connection Model (`/ws`)

Each logged-in player has **one active connection** at a time, identified by a per-tab random `page` token:

- Opening a fresh tab (`?fresh=1`) claims the session and closes the older tab with `4004` (`REPLACED` on the server, `CLOSE_REPLACED` on the client); the displaced tab stays disconnected until the user explicitly clicks **Use here** (`?takeover=1`).
- Closing a tab explicitly sends `4001` (`LEAVING` on the server, `CLOSE_LEAVING` on the client), disconnecting immediately without a grace period.
- Network drops or mobile backgrounding trigger the presence grace window (`90s` default); reconnecting within the window replays missed events and emits a `resumed` marker.
- Backpressure & rate limits: max 1,000 chars per line, 20 commands/s sustained (burst 20), max 1,000 queued outbound events before disconnecting a slow client, and 30 WebSocket handshakes/minute per IP (`429` before upgrade).

## Guide Server (`/guide/`)

[`guide.py`](../../moot/gateway/guide.py) renders Markdown guides from [`docs/guide/`](../guide/) into standalone HTML pages and exposes `/guide/index.json` so the browser client's in-app Guide pane and CodeMirror builtin tooltips share a single source of truth.
