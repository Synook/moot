#!/bin/sh
# Container entrypoint: initializes the world database on first boot, runs core
# upgrades when requested, and starts the server.
#
# With no arguments (or only flags starting with "-"), this starts `moot serve`
# and passes any flags through. Any other command (such as `python -m moot
# export ...` or `sh`) runs directly as the `moot` user without initializing or
# upgrading the database. Pass `--entrypoint sh` to get a root shell.
#
# Environment variables (all optional except wizard login/password on first start):
#
#   MOOT_DB                     Path to the world SQLite file (default: /srv/moot/world.sqlite)
#   MOOT_WIZARD_LOGIN           Initial wizard login for `moot init` when $MOOT_DB does not exist
#   MOOT_WIZARD_PASSWORD        Initial wizard password (read by `moot init`, then unset)
#   MOOT_WORLD_NAME             Initial world name (`init --name`), editable later by an admin
#   MOOT_UPGRADE=1              Run `python -m moot upgrade` before serving
#   MOOT_UPGRADE_ONLY=1         Run `python -m moot upgrade` and exit without serving
#   MOOT_HOST, MOOT_PORT        Bind address and port for `serve` (defaults: 0.0.0.0 and 8000)
#   MOOT_TRUST_PROXY=1          Pass `--trust-proxy` when behind a proxy setting X-Forwarded-For
#   MOOT_CLIENT_IP_HEADER=NAME  Pass `--client-ip-header NAME` for proxies using a custom client
#                               IP header (such as X-Real-IP or CF-Connecting-IP)
#   MOOT_HTTPS_ONLY=1           Pass `--https-only` when the reverse proxy terminates HTTPS
#   MOOT_NO_SIGNUP=1            Pass `--no-signup` to keep sign-up closed (invite-only) on every
#                               start, overriding any saved admin setting
#   MOOT_SIGNUP=1               Pass `--signup` to open sign-up on every start (MOOT_NO_SIGNUP
#                               takes precedence). If neither is set, keeps the world's saved
#                               setting (open for new worlds)
#   MOOT_PUBLIC_URL=URL         Pass `--public-url URL` to generate full invite links
#   MOOT_DEFAULT_QUOTA=N        Pass `--default-quota N`
#   MOOT_DEFAULT_SCHEDULES=N    Pass `--default-schedules N`
#   MOOT_SESSION_DAYS=N         Pass `--session-days N`
#   MOOT_HANDSHAKES_PER_MINUTE=N  Pass `--handshakes-per-minute N`
#   MOOT_PRESENCE_GRACE=N       Pass `--presence-grace N`: seconds a disconnected player remains
#                               in-world with buffered output (default 90, or 0 to disable)
#   MOOT_MAX_WORKERS=N          Pass `--max-workers N`
#   MOOT_OIDC_ISSUER=URL        Pass `--oidc-issuer URL` to enable OpenID Connect login
#   MOOT_OIDC_PROVIDER=P        Pass `--oidc-provider P` (google, discord, or github) using its
#                               built-in discovery URL
#   MOOT_OIDC_CLIENT_ID=ID      Pass `--oidc-client-id ID` for the OIDC provider
#   MOOT_OIDC_CLIENT_SECRET     OIDC client secret, read directly by Moot (not a CLI flag)
#   MOOT_OIDC_NAME=NAME         Pass `--oidc-name NAME` to label the OIDC login button
#   MOOT_OIDC_ONLY=1            Pass `--oidc-only` to disable password sign-ups and require OIDC
#   MOOT_SECRET                 Session cookie signing key, read directly by Moot (defaults to
#                               the secret file created by init at $MOOT_DB.secret)
#   MOOT_VERSION                Version reported by GET /api/auth (set to the build tag or dev
#                               at image build time)
#
# Boolean switches treat 1, true, yes, and on (case-insensitive) as enabled, and
# all other values as disabled.
set -eu

db=${MOOT_DB:-/srv/moot/world.sqlite}

say() {
    echo "moot-entrypoint: $*" >&2
}

on() {
    case $(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]') in
        1 | true | yes | on) return 0 ;;
        *) return 1 ;;
    esac
}

if [ "$(id -u)" = 0 ]; then
    # Mounted volumes and host directories often start owned by root.
    # Fix ownership on the database directory, then re-exec as moot.
    dir=$(dirname "$db")
    mkdir -p "$dir"
    if [ "$(stat -c %U "$dir")" != moot ]; then
        chown -R moot:moot "$dir"
    fi
    exec setpriv --reuid=moot --regid=moot --init-groups -- "$0" "$@"
fi

case ${1:-} in
    '' | -*) ;;
    *) exec "$@" ;;
esac

if [ ! -e "$db" ]; then
    if [ -z "${MOOT_WIZARD_LOGIN:-}" ]; then
        say "there is no world in $db: set MOOT_WIZARD_LOGIN and MOOT_WIZARD_PASSWORD to make one"
        exit 1
    fi
    if [ -z "${MOOT_WIZARD_PASSWORD:-}" ] && [ ! -t 0 ]; then
        say "there is no world in $db: set MOOT_WIZARD_PASSWORD, the wizard's password, to make one"
        exit 1
    fi
    if [ -n "${MOOT_WORLD_NAME:-}" ]; then
        python -m moot init --db "$db" --wizard "$MOOT_WIZARD_LOGIN" --name "$MOOT_WORLD_NAME"
    else
        python -m moot init --db "$db" --wizard "$MOOT_WIZARD_LOGIN"
    fi
fi
unset MOOT_WIZARD_PASSWORD

if on "${MOOT_UPGRADE:-}" || on "${MOOT_UPGRADE_ONLY:-}"; then
    python -m moot upgrade --db "$db"
fi
if on "${MOOT_UPGRADE_ONLY:-}"; then
    exit 0
fi

# Prepend env-derived flags before CLI arguments so explicit CLI flags take precedence.
if on "${MOOT_TRUST_PROXY:-}"; then set -- --trust-proxy "$@"; fi
if [ -n "${MOOT_CLIENT_IP_HEADER:-}" ]; then set -- --client-ip-header "$MOOT_CLIENT_IP_HEADER" "$@"; fi
if on "${MOOT_HTTPS_ONLY:-}"; then set -- --https-only "$@"; fi
if on "${MOOT_NO_SIGNUP:-}"; then set -- --no-signup "$@"; fi
if on "${MOOT_SIGNUP:-}"; then set -- --signup "$@"; fi # prepended before --no-signup so --no-signup comes later and wins
if [ -n "${MOOT_PUBLIC_URL:-}" ]; then set -- --public-url "$MOOT_PUBLIC_URL" "$@"; fi
if [ -n "${MOOT_DEFAULT_QUOTA:-}" ]; then set -- --default-quota "$MOOT_DEFAULT_QUOTA" "$@"; fi
if [ -n "${MOOT_DEFAULT_SCHEDULES:-}" ]; then set -- --default-schedules "$MOOT_DEFAULT_SCHEDULES" "$@"; fi
if [ -n "${MOOT_SESSION_DAYS:-}" ]; then set -- --session-days "$MOOT_SESSION_DAYS" "$@"; fi
if [ -n "${MOOT_HANDSHAKES_PER_MINUTE:-}" ]; then
    set -- --handshakes-per-minute "$MOOT_HANDSHAKES_PER_MINUTE" "$@"
fi
if [ -n "${MOOT_PRESENCE_GRACE:-}" ]; then set -- --presence-grace "$MOOT_PRESENCE_GRACE" "$@"; fi
if [ -n "${MOOT_MAX_WORKERS:-}" ]; then set -- --max-workers "$MOOT_MAX_WORKERS" "$@"; fi
if [ -n "${MOOT_OIDC_ISSUER:-}" ]; then set -- --oidc-issuer "$MOOT_OIDC_ISSUER" "$@"; fi
if [ -n "${MOOT_OIDC_PROVIDER:-}" ]; then set -- --oidc-provider "$MOOT_OIDC_PROVIDER" "$@"; fi
if [ -n "${MOOT_OIDC_CLIENT_ID:-}" ]; then set -- --oidc-client-id "$MOOT_OIDC_CLIENT_ID" "$@"; fi
if [ -n "${MOOT_OIDC_NAME:-}" ]; then set -- --oidc-name "$MOOT_OIDC_NAME" "$@"; fi
if on "${MOOT_OIDC_ONLY:-}"; then set -- --oidc-only "$@"; fi
exec python -m moot serve --db "$db" --host "${MOOT_HOST:-0.0.0.0}" --port "${MOOT_PORT:-8000}" "$@"
