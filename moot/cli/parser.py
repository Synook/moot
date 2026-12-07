"""Command-line argument parser for ``python -m moot``."""

from __future__ import annotations

import argparse

from moot import bench
from moot.gateway import accounts
from moot.gateway.app import (
    DEFAULT_WORLD_NAME,
    MAX_WORLD_NAME,
    SESSION_MAX_AGE,
    WEB_DIR,
    Limits,
)
from moot.gateway.oidc import PROFILES
from moot.gateway.oidc import SECRET_ENV as OIDC_SECRET_ENV
from moot.runtime.engine import DEFAULT_WARM_SESSIONS, DEFAULT_WARM_TEXT_SESSIONS
from moot.runtime.pool import CHECK_POOL, POOL_DEFAULTS
from moot.world.server import Quotas
from moot.world.service import PRESENCE_GRACE

PASSWORD_ENV = "MOOT_WIZARD_PASSWORD"


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI parser for ``python -m moot``."""
    parser = argparse.ArgumentParser(prog="python -m moot", description="Moot, a Python MOO.")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("init", help="make a new world in a SQLite file")
    p.add_argument("--db", required=True, help="the world's file, which must not hold a world yet")
    p.add_argument("--wizard", required=True, metavar="LOGIN", help="the login of the world's wizard")
    p.add_argument(
        "--password",
        help=f"the wizard's password, {accounts.DEFAULT_MIN_PASSWORD} characters or more "
        f"(default: ${PASSWORD_ENV}, or ask for it)",
    )
    p.add_argument(
        "--name",
        help=f"what the world is called, 1 to {MAX_WORLD_NAME} characters, which an admin may change "
        f"(default: {DEFAULT_WORLD_NAME})",
    )
    p = commands.add_parser("serve", help="serve a world to browsers")
    p.add_argument("--db", required=True, help="the world's file, made by init")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--web", default=WEB_DIR, help="the console's directory (default: %(default)s)")
    p.add_argument("--https-only", action="store_true", help="send the session cookie over HTTPS only")
    p.add_argument(
        "--default-quota",
        type=int,
        metavar="N",
        help="how many objects a player with no quota of their own may own (default: what the world keeps, "
        "0 for a new one)",
    )
    p.add_argument(
        "--default-schedules",
        type=int,
        metavar="N",
        help="how many schedules a player with no quota of schedules of their own may have (default: what "
        f"the world keeps, {Quotas.max_schedules} for one that keeps none)",
    )
    p.add_argument(
        "--signup",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="open sign-up as the server starts, or with --no-signup close it, so that only accounts "
        "there are and invites let anyone in, whatever an admin chose (default: what the world keeps, "
        "open for a world that keeps nothing)",
    )
    p.add_argument(
        "--public-url",
        metavar="URL",
        help="the address the world is served at, such as https://moot.example, which it keeps for "
        "whole links to invites ('' for none; default: what the world keeps)",
    )
    p.add_argument(
        "--trust-proxy",
        action="store_true",
        help="take a request's address from the X-Forwarded-For a proxy in front of the server adds",
    )
    p.add_argument(
        "--client-ip-header",
        metavar="NAME",
        help="take a request's address from the header NAME a proxy in front of the server sets, "
        "such as Fly-Client-IP on Fly.io",
    )
    p.add_argument(
        "--session-days",
        type=float,
        default=SESSION_MAX_AGE / 86400,
        metavar="DAYS",
        help="how long a session lasts before its player logs in again (default: %(default)g)",
    )
    p.add_argument(
        "--handshakes-per-minute",
        type=int,
        default=Limits.handshakes_per_minute,
        metavar="N",
        help="how many WebSocket handshakes one address may make a minute, and at once "
        "(default: %(default)s)",
    )
    p.add_argument(
        "--presence-grace",
        type=float,
        default=PRESENCE_GRACE,
        metavar="SECONDS",
        help="how long a player whose connection was lost, not closed, stays in the world, with what "
        "is said to them kept for when they come back; 0 for none (default: %(default)g)",
    )
    p.add_argument(
        "--max-workers",
        type=int,
        metavar="N",
        help=f"the most Monty worker processes for the world's verbs, the {DEFAULT_WARM_SESSIONS} kept warm "
        f"among them, and up to {DEFAULT_WARM_TEXT_SESSIONS} more kept warm with the Text class where "
        f"there is room, beside the {CHECK_POOL['max_processes']} for type checks "
        f"(default: {POOL_DEFAULTS['max_processes']})",
    )
    p.add_argument(
        "--oidc-issuer",
        metavar="URL",
        help="let people sign in through the OpenID Connect provider at URL, which serves "
        "/.well-known/openid-configuration, such as https://accounts.google.com; needs the world's "
        "address (--public-url), --oidc-client-id, and the client secret in $" + OIDC_SECRET_ENV,
    )
    p.add_argument(
        "--oidc-provider",
        choices=list(PROFILES),
        help="sign in through a provider that needs a profile of its own, whose address it knows "
        "(default: oidc, plain discovery at --oidc-issuer)",
    )
    p.add_argument("--oidc-client-id", metavar="ID", help="the client ID the provider gave this world")
    p.add_argument(
        "--oidc-name",
        metavar="NAME",
        help="what the button to sign in says (default: the provider's name, or the issuer's host)",
    )
    p.add_argument(
        "--oidc-only",
        action="store_true",
        help="make no accounts with passwords: people sign up through the provider alone",
    )
    p = commands.add_parser("upgrade", help="bring a world's core up to this Moot's, while it is not served")
    p.add_argument("--db", required=True, help="the world's file")
    p.add_argument("--dry-run", action="store_true", help="say what it would do, and change nothing")
    p.add_argument(
        "--packages",
        nargs="+",
        default=[],
        metavar="NAME",
        help="install these bundled packages too, or all of them with all (default: none, only listed)",
    )
    p = commands.add_parser("core", help="lock or unlock a world's core, while it is not served")
    p.add_argument("--db", required=True, help="the world's file")
    which = p.add_mutually_exclusive_group()
    which.add_argument(
        "--lock", dest="locked", action="store_const", const=True, help="lock the core: nobody can change it"
    )
    which.add_argument(
        "--unlock", dest="locked", action="store_const", const=False, help="unlock it, for wizards to change"
    )
    p = commands.add_parser("export", help="write an object and those made from it to a package file")
    p.add_argument("--db", required=True, help="the world's file")
    p.add_argument("--object", required=True, type=int, metavar="N", help="the package's root, #N")
    p.add_argument("--out", required=True, metavar="FILE", help="the package file to write")
    p.add_argument("--contents", action="store_true", help="with what the objects hold, and so on")
    p.add_argument("--no-descendants", action="store_true", help="without the objects made from it")
    p = commands.add_parser("import", help="make a package's objects in a world, while it is not served")
    p.add_argument("--db", required=True, help="the world's file")
    p.add_argument("--file", required=True, help="the package file to read")
    p.add_argument("--owner", required=True, type=int, metavar="N", help="who owns what is made, #N")
    p.add_argument("--where", type=int, metavar="N", help="what to put it in, #N (default: the owner)")
    p = commands.add_parser("bench", help="time a few commands on a fresh world, to compare two commits")
    p.add_argument(
        "--repeats",
        type=int,
        default=bench.Settings.repeats,
        metavar="N",
        help="timed runs of each command (default: %(default)s)",
    )
    p.add_argument(
        "--call-repeats",
        type=int,
        default=bench.Settings.call_repeats,
        metavar="N",
        help="timed runs of the verb call loop (default: %(default)s)",
    )
    p.add_argument(
        "--warmup",
        type=int,
        default=bench.Settings.warmup,
        metavar="N",
        help="untimed runs before them (default: %(default)s)",
    )
    p.add_argument(
        "--calls",
        type=int,
        default=bench.Settings.calls,
        metavar="N",
        help="verb calls in one run of the loop (default: %(default)s)",
    )
    p.add_argument(
        "--look-sizes",
        type=bench.parse_sizes,
        default=bench.Settings.look_sizes,
        metavar="N,N,...",
        help="how many things are in each room looked at (default: 0,20,100)",
    )
    p.add_argument(
        "--players",
        type=int,
        default=bench.Settings.players,
        metavar="N",
        help="players in the room for say, the one who says it among them (default: %(default)s)",
    )
    p.add_argument(
        "--listeners",
        type=int,
        default=bench.Settings.listeners,
        metavar="N",
        help="things with an on_say in the room for say (default: %(default)s)",
    )
    p.add_argument("--json", metavar="FILE", help="write the results to FILE as JSON too")
    return parser
