# Deploying Moot

This guide explains how to self-host Moot with Docker or Docker Compose behind a reverse proxy.

## Container Image

Version tags (`v*`) publish multi-stage images to GitHub Container Registry:

```text
ghcr.io/synook/moot:<tag>
ghcr.io/synook/moot:latest
```

You can also build the image locally from the repository root:

```bash
docker build -t moot .
docker run --rm -p 8000:8000 \
  -v moot-data:/srv/moot \
  -e MOOT_WIZARD_LOGIN=merlin \
  -e MOOT_WIZARD_PASSWORD='change-this-passphrase' \
  moot
```

On first start, the entrypoint ([`deploy/docker-entrypoint.sh`](../deploy/docker-entrypoint.sh)) initializes `/srv/moot/world.sqlite` with the wizard account and stores the session-signing key in `/srv/moot/world.sqlite.secret` (unless `MOOT_SECRET` is set). Once the world exists, you can remove `MOOT_WIZARD_PASSWORD`.

The container runs Moot as non-root user `moot` (UID/GID `10001`).

## Self-Hosting with Docker Compose and Caddy

[`deploy/compose.yaml`](../deploy/compose.yaml) runs Moot behind [Caddy](https://caddyserver.com/), which provisions and renews TLS certificates automatically and forwards WebSockets and client IP headers.

1. Copy [`deploy/.env.example`](../deploy/.env.example) to `deploy/.env` and set at least:
   - `MOOT_TAG` (e.g., `v0.1.0`)
   - `MOOT_DOMAIN` (a hostname whose DNS points to this server)
   - `MOOT_WIZARD_LOGIN` and `MOOT_WIZARD_PASSWORD` (for initial boot; remove the password afterward)
   - `MOOT_PUBLIC_URL` (e.g., `https://moot.example.org`, needed for invite links, passkeys, and OIDC)
2. Create the host data directories configured in `.env` (by default `/srv/moot/data` and `/srv/moot/caddy`).
3. Start the stack:

```bash
cd deploy
docker compose up -d
```

For another reverse proxy (Nginx, Traefik, etc.), forward `Host`, `X-Forwarded-For`, `X-Forwarded-Proto`, and WebSocket upgrade headers (`Upgrade`, `Connection`), and run Moot with `--trust-proxy` (`MOOT_TRUST_PROXY=1`) and `--https-only` (`MOOT_HTTPS_ONLY=1`). If your proxy supplies the client IP in a custom header, set `--client-ip-header` (`MOOT_CLIENT_IP_HEADER`).

## Environment Variables

[`deploy/docker-entrypoint.sh`](../deploy/docker-entrypoint.sh) maps environment variables to `moot serve` flags:

| Variable | Default | Description |
|---|---|---|
| `MOOT_DB` | `/srv/moot/world.sqlite` | Path to the SQLite world database |
| `MOOT_WIZARD_LOGIN` | — | Initial wizard login (used only when creating a new world) |
| `MOOT_WIZARD_PASSWORD` | — | Initial wizard password (min 10 chars; unset before serving) |
| `MOOT_WORLD_NAME` | `Moot` | Initial world display name |
| `MOOT_SECRET` | `$MOOT_DB.secret` | Session cookie signing key |
| `MOOT_PUBLIC_URL` | — | Canonical public HTTPS URL (invite links, passkeys, OIDC callback) |
| `MOOT_TRUST_PROXY` | `0` | Trust `X-Forwarded-For` from the reverse proxy (`1` to enable) |
| `MOOT_CLIENT_IP_HEADER` | — | Custom header carrying client IP instead of `X-Forwarded-For` |
| `MOOT_HTTPS_ONLY` | `0` | Mark session cookies `Secure` (`1` to enable) |
| `MOOT_NO_SIGNUP` / `MOOT_SIGNUP` | — | Force sign-up closed or open on every start (otherwise persisted in DB) |
| `MOOT_UPGRADE` | `0` | Run `python -m moot upgrade` before serving (`1` to enable) |
| `MOOT_UPGRADE_ONLY` | `0` | Run `python -m moot upgrade` and exit without serving |
| `MOOT_DEFAULT_QUOTA` | `0` | Default object quota for new players |
| `MOOT_DEFAULT_SCHEDULES` | `10` | Default schedule quota for new players |
| `MOOT_SESSION_DAYS` | `14` | Session cookie lifetime in days |
| `MOOT_HANDSHAKES_PER_MINUTE` | `30` | Per-IP WebSocket handshake rate limit |
| `MOOT_PRESENCE_GRACE` | `90` | Seconds a disconnected player remains present with buffered output |
| `MOOT_MAX_WORKERS` | auto | Cap on Monty worker subprocesses (minimum `6`) |

## Authentication & Access Control

### Who gets in

- **Open vs. invite-only**: Admins can toggle public sign-up in the Admin pane (or force it via `MOOT_NO_SIGNUP=1`). When closed, players need an invite link (`/?invite=<code>`) created with `@invite` or the Admin pane.
- **Passwords**: New passwords require at least 10 characters and are checked against a common-password blocklist. Admins can configure stricter length and character-class rules in Settings.
- **Passkeys (WebAuthn)**: Work automatically over HTTPS (when `MOOT_PUBLIC_URL` is configured) or on `localhost`. Players can sign up directly with a passkey or add/remove passkeys in their account menu. Moving a world to a different hostname invalidates existing passkeys because WebAuthn binds credentials to the origin host.
- **Terms and minimum age**: Admins can configure Markdown terms (`/terms`) and an optional minimum age in Settings. Changing terms prompts existing players to accept before sending commands other than `help`, `@abort`, and `@quit`.

### OAuth / OpenID Connect Sign-In

Moot supports sign-in with **Discord**, **Google**, **GitHub**, or any standard **OpenID Connect** provider (Keycloak, Authentik, Zitadel, etc.). It requests only minimal identity scopes (`openid profile` for OIDC/Google, `identify` for Discord, no extra scopes for GitHub) and never asks for an email address.

1. Configure `MOOT_PUBLIC_URL` (e.g., `https://moot.example.org`).
2. Register this exact redirect URI with your provider:
   ```text
   https://<your-domain>/auth/oidc/callback
   ```
3. Set the provider variables in `.env` (or pass the corresponding `--oidc-*` CLI flags; keep the secret in the environment only):
   - Built-in providers: `MOOT_OIDC_PROVIDER=discord` (or `google`, `github`)
   - Custom OIDC provider: `MOOT_OIDC_ISSUER=https://login.example.org/realms/friends`
   - Credentials: `MOOT_OIDC_CLIENT_ID=...` and `MOOT_OIDC_CLIENT_SECRET=...`
   - Optional: `MOOT_OIDC_NAME="Example ID"` (button label), `MOOT_OIDC_ONLY=1` (disable password sign-up for new accounts)

## Upgrading

When a newer version of Moot updates the core library or bundled packages, `serve` logs a notice on startup. Always back up `world.sqlite` before upgrading.

1. Stop the running server.
2. Preview changes with a dry run:
   ```bash
   docker compose run --rm moot python -m moot upgrade --db /srv/moot/world.sqlite --dry-run
   ```
3. Apply the core upgrade (and optionally update bundled packages with `--packages <name>` or `--packages all`):
   ```bash
   docker compose run --rm moot python -m moot upgrade --db /srv/moot/world.sqlite
   ```
4. Start the server again.

Upgrades preserve user-modified core verbs and report them separately while updating unmodified shipped verbs. Any pending SQLite schema migration is applied atomically in the same transaction as the upgrade; if an upgrade fails, the database file is left untouched.

## Backups

Moot stores the entire world (objects, verbs, accounts, sessions metadata, tasks, and messages) in a single SQLite database in WAL mode (`world.sqlite`). To take a consistent online backup without stopping the server, use SQLite's online backup command:

```bash
sqlite3 /srv/moot/data/world.sqlite ".backup '/srv/moot/backups/world-$(date -u +%Y%m%dT%H%M%SZ).sqlite'"
```

Keep `world.sqlite.secret` backed up separately (or supply `MOOT_SECRET` via your secret manager). Rotating the signing key logs out existing sessions without affecting world data.
