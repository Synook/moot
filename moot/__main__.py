"""Command-line entry point for Moot (``python -m moot``).

Subcommands: ``init``, ``serve``, ``upgrade``, ``core``, ``export``, ``import``, and ``bench``.
"""

from __future__ import annotations

import contextlib
import functools
import getpass
import json
import math
import os
import secrets
import signal
import sqlite3
import sys
from collections.abc import Callable, Collection, Iterator
from pathlib import Path
from typing import Any

from moot import bench
from moot.bundled import PROVIDERS
from moot.cli.parser import build_parser
from moot.core import build_world, upgrade
from moot.core.world import CORE_LINE, CORE_VERSION, WIZARD
from moot.gateway import accounts, create_app
from moot.gateway.app import (
    SIGNUP,
    WEB_DIR,
    WORLD_NAME,
    Limits,
    check_world_name,
    stored_signup,
)
from moot.gateway.oidc import CALLBACK, Provider, Settings
from moot.gateway.oidc import SECRET_ENV as OIDC_SECRET_ENV
from moot.gateway.oidc import settings as oidc_settings
from moot.runtime import Runtime, make_check_pool, make_pool
from moot.runtime.engine import DEFAULT_WARM_SESSIONS
from moot.runtime.pool import warm_text_room
from moot.world import DB, Store, invites, packages
from moot.world.errors import WorldError
from moot.world.server import DEFAULT_QUOTA, DEFAULT_SCHEDULES, MAX_QUOTA, Quotas, quota_number
from moot.world.service import PRESENCE_GRACE
from moot.world.store import SCHEMA_VERSION, StoreError

SECRET_ENV = "MOOT_SECRET"
PASSWORD_ENV = "MOOT_WIZARD_PASSWORD"
WS_MAX_SIZE = 64 * 1024  # max bytes per WebSocket message (well above any command line)


class NoWorld(Exception):
    """Raised when the target database file does not contain a world."""


def secret_path(db_path: str | os.PathLike) -> Path:
    return Path(f"{os.fspath(db_path)}.secret")


def write_secret(path: Path) -> str:
    """Generate a new signing secret and write it to ``path`` with mode ``0o600``."""
    secret = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(secret + "\n")
    return secret


def load_secret(db_path: str | os.PathLike) -> str:
    """Return ``$MOOT_SECRET`` if set, otherwise read or create the ``.secret`` file beside ``db_path``."""
    if os.environ.get(SECRET_ENV):
        return os.environ[SECRET_ENV]
    path = secret_path(db_path)
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        return write_secret(path)


def wizard_password(given: str | None, ask: Callable[[str], str] | None = None) -> str:
    """Resolve the wizard password from ``given``, ``$MOOT_WIZARD_PASSWORD``, or an interactive prompt.

    Prompts twice using ``ask`` (default ``getpass.getpass``). Raises ``AccountError`` if
    the two entries do not match or stdin hits EOF.
    """
    if given is not None:
        return given
    if os.environ.get(PASSWORD_ENV):
        return os.environ[PASSWORD_ENV]
    ask = ask or getpass.getpass
    try:
        password = ask("The wizard's password: ")
        again = ask("The same again: ")
    except EOFError:
        problem = f"give the wizard's password with --password or ${PASSWORD_ENV}"
        raise accounts.AccountError(problem) from None
    if password != again:
        raise accounts.AccountError("the two passwords differ")
    return password


def init(db_path: str | os.PathLike, wizard: str, password: str, name: str | None = None) -> None:
    """Initialize a new core world and wizard account in ``db_path``.

    Validates the wizard login, password, and optional world ``name`` before touching
    disk (raising ``AccountError`` or ``ValueError``). Raises ``StoreError`` if
    ``db_path`` already contains a world or account.
    """
    accounts.check_login(wizard)
    accounts.check_new_password(password, wizard)
    if name is not None:
        name = check_world_name(name)
    password_hash = accounts.hash_password(password)
    db = DB()
    build_world(db)
    db.set_meta(DEFAULT_QUOTA, 0)  # start non-wizards with zero object quota until a wizard raises it
    if name is not None:
        db.set_meta(WORLD_NAME, name)
    with Store(db_path, migrate=False) as store:  # reject existing worlds without auto-migrating
        if store.load().objects:
            raise StoreError(f"{os.fspath(db_path)} already holds a world")
        with store.transaction():
            store.bring_up_to_date()
            store.save_db(db)
            if store.create_account(wizard, password_hash, WIZARD) is None:
                raise StoreError(f"{os.fspath(db_path)} already has an account {wizard!r}")
    write_secret(secret_path(db_path))


@contextlib.contextmanager
def open_world(
    db_path: str | os.PathLike,
    *,
    secret: str | None = None,
    web: str | os.PathLike = WEB_DIR,
    https_only: bool = False,
    pool: Any = None,
    service: Callable[[Store, Runtime], Any] | None = None,
    quotas: Quotas | None = None,
    limits: Limits | None = None,
    signup: bool | None = None,
    trust_proxy: bool = False,
    client_ip_header: str | None = None,
    max_workers: int | None = None,
    default_quota: int | None = None,
    public_url: str | None = None,
    oidc: Settings | None = None,
    presence_grace: float = PRESENCE_GRACE,
    default_schedules: int | None = None,
) -> Iterator[tuple[Any, Any]]:
    """Open the world in ``db_path``, wire up runtime and gateway, and yield ``(app, world)``.

    Creates the store, Monty worker pool (or uses ``pool``), type-check pool, ``Runtime``,
    world service (``WorldService`` by default), and Starlette app, closing all resources
    when the context exits. The caller is responsible for starting and stopping ``world``.

    Optional overrides (``default_quota``, ``default_schedules``, ``signup``,
    ``public_url``) are persisted in the same transaction as any pending schema migration,
    after all arguments and pools have been validated. When ``oidc`` is set, a public URL
    is required for the OAuth callback (otherwise raises ``ValueError``). Session cookies
    are signed with ``secret`` (defaulting to ``load_secret(db_path)``).

    Raises ``NoWorld`` if ``db_path`` is missing or empty, and ``upgrade.Outdated`` if the
    world's core or bundled packages are older than this version supports.
    """
    _check_exists(db_path)
    if service is None:
        from moot.world.service import WorldService

        service = functools.partial(WorldService, quotas=quotas, presence_grace=presence_grace)
    with contextlib.ExitStack() as stack:
        store = stack.enter_context(Store(db_path, migrate=False))  # migrated atomically in _written()
        db = _world(store, db_path)
        if secret is None:
            secret = load_secret(db_path)
        if default_quota is not None:
            if quota_number(default_quota) is None:
                raise ValueError(f"a default quota is a whole number of objects, from 0 to {MAX_QUOTA}")
            db.set_meta(DEFAULT_QUOTA, default_quota)
        if default_schedules is not None:
            if quota_number(default_schedules) is None:
                raise ValueError(f"a default quota of schedules is a whole number, from 0 to {MAX_QUOTA}")
            db.set_meta(DEFAULT_SCHEDULES, default_schedules)
        if signup is not None:
            db.set_meta(SIGNUP, bool(signup))  # CLI flag overrides any admin-configured signup setting
        if public_url is not None:
            db.set_meta(invites.PUBLIC_URL, invites.check_public_url(public_url))
        changes = db.drain_changes()  # committed in _written() once validation and pool startup succeed
        provider = None
        if oidc is not None:
            address = invites.public_url(db)
            if address is None:
                raise ValueError(
                    f"signing in with {oidc.name} needs the world's address, for the redirect URI the "
                    f"provider sends people back to, <address>{CALLBACK}: give --public-url, such as "
                    "https://moot.example"
                )
            provider = Provider(oidc, address + CALLBACK)
        kept = stored_signup(db)
        signup = True if kept is None else kept
        why = upgrade.pending(db)
        if why is not None:
            if (upgrade.core_line(db), upgrade.world_version(db)) < (CORE_LINE, CORE_VERSION):
                why += (
                    f". Bring it up to date with python -m moot upgrade --db {os.fspath(db_path)}, "
                    "while it is not being served"
                )
            print(f"python -m moot serve: {why}.", file=sys.stderr)
        del db  # WorldService reloads its own DB from the store on start
        if pool is None:
            overrides = {} if max_workers is None else {"max_processes": max_workers}
            pool = stack.enter_context(make_pool(**overrides))
        # Isolate type checks on a small dedicated pool so process-wide typeshed memory
        # and editor checks stay separate from verb-execution workers.
        check_pool = stack.enter_context(make_check_pool())
        # Size warm Text sessions to fit within max_workers alongside plain warm and task workers.
        runtime = Runtime(pool, check_pool=check_pool, warm_text_sessions=warm_text_room(max_workers))
        # Commit CLI setting overrides and any pending schema migration in one transaction
        # only after all validation and pool startup succeed, leaving the DB untouched on error.
        _written(store, changes)
        world = service(store, runtime)
        app = create_app(
            world,
            store,
            secret=secret,
            web=Path(web),
            https_only=https_only,
            limits=limits,
            signup=signup,
            trust_proxy=trust_proxy,
            client_ip_header=client_ip_header,
            oidc=provider,
        )
        yield app, world


def _check_exists(db_path: str | os.PathLike) -> None:
    if not os.path.exists(db_path):  # avoid letting Store() create an empty file for a mistyped path
        raise NoWorld(f"there is no {os.fspath(db_path)}: make a world in it with python -m moot init")


def _world(store: Store, db_path: str | os.PathLike) -> DB:
    """Load the world from ``store``, raising ``NoWorld`` if empty or ``upgrade.Outdated`` if unsupported."""
    db = store.load()
    if not db.objects:
        raise NoWorld(f"{os.fspath(db_path)} holds no world: make one with python -m moot init")
    upgrade.check_world(db, db_path)
    return db


@contextlib.contextmanager
def _stored_world(db_path: str | os.PathLike) -> Iterator[tuple[Store, DB]]:
    """Open ``db_path`` without eagerly migrating its schema and yield ``(store, db)``."""
    _check_exists(db_path)
    with Store(db_path, migrate=False) as store:
        yield store, _world(store, db_path)


def _written(store: Store, changes: list) -> None:
    """Apply ``changes`` and any pending schema migration in a single transaction."""
    with store.transaction():
        store.bring_up_to_date()
        store.apply(changes)


def upgrade_world(
    db_path: str | os.PathLike, *, dry_run: bool = False, packages: Collection[str] = ()
) -> list[str]:
    """Upgrade the world's core and any requested bundled packages, returning report lines."""
    with _stored_world(db_path) as (store, db):
        schema = store.schema_version()
        report = upgrade.upgrade(db, packages=packages, dry_run=dry_run)
        if not dry_run:
            _written(store, db.drain_changes())
    name = os.fspath(db_path)
    did = "Would bring" if dry_run else "Brought"
    if report.nothing_to_do:
        head = f"The core of {name} is up to date, at version {report.to_version}: nothing to do."
    elif report.from_version == report.to_version:
        head = f"{did} the core of {name} up to date, at version {report.to_version}:"
    else:
        head = f"{did} the core of {name} from version {report.from_version} to {report.to_version}:"
    schemas = (
        []
        if schema == SCHEMA_VERSION
        else [f"{did} the file of {name} from schema {schema} to {SCHEMA_VERSION}."]
    )
    lines = [
        *schemas,
        head,
        *(f"  {line}" for line in report.lines(db)),
    ]
    for package in report.packages:
        if not package.installed:
            continue
        what, at = f"the {package.name} package of {name}", package.to_version
        steps = [f"  {line}" for line in package.lines(db)]
        if package.nothing_to_do:
            lines.append(f"{what[:1].upper()}{what[1:]} is up to date, at version {at}: nothing to do.")
        elif package.from_version is None:  # no recorded package version yet, though objects may exist
            head = f"{'Would install' if dry_run else 'Installed'} {what}, at version {at}"
            lines.append(f"{head}:" if steps else f"{head}. The world had all of it already.")
        elif package.from_version == at:
            lines.append(f"{did} {what} up to date, at version {at}:")
        else:
            lines.append(f"{did} {what} from version {package.from_version} to {at}:")
        lines += steps
    if report.offered:
        lines.append("Bundled packages newer than the world's, left as they are:")
        for package in report.offered:
            had = "no record of it" if package.from_version is None else f"version {package.from_version}"
            lines.append(f"  {package.name}, version {package.to_version}: the world has {had}")
        lines.append(
            f"Install one with python -m moot upgrade --db {name} --packages NAME, or every one with "
            "--packages all."
        )
    return lines


def lock_core(db_path: str | os.PathLike, locked: bool | None) -> bool:
    """Lock, unlock, or query the core lock state for ``db_path``."""
    with _stored_world(db_path) as (store, db):
        if locked is not None:
            db.set_core_locked(locked)
            _written(store, db.drain_changes())
        return db.core_is_locked


def export_object(
    db_path: str | os.PathLike, oid: int, out: str | os.PathLike, *, contents: bool, descendants: bool
) -> dict:
    """Export object ``oid`` from ``db_path`` to package file ``out`` and return the package dict."""
    with _stored_world(db_path) as (_store, db):  # read-only open; no changes or migrations written
        package = packages.export(db, oid, include_descendants=descendants, contents=contents)
    Path(out).write_text(packages.dumps(package), encoding="utf-8")
    return package


def import_file(
    db_path: str | os.PathLike, path: str | os.PathLike, owner: int, where: int | None = None
) -> dict:
    """Import package file ``path`` into ``db_path`` as the wizard and return the import result."""
    package = json.loads(Path(path).read_text(encoding="utf-8"))
    with _stored_world(db_path) as (store, db):
        result = packages.import_package(
            db, package, owner=owner, where=where, actor=WIZARD, providers=PROVIDERS
        )
        _written(store, db.drain_changes())
    return result


class Terminated(BaseException):
    """Raised in the main thread on SIGTERM by ``ended_by_sigterm()`` for clean shutdown."""


@contextlib.contextmanager
def ended_by_sigterm() -> Iterator[None]:
    """Convert the first SIGTERM into ``Terminated`` so the context exits cleanly.

    Uvicorn intercepts SIGTERM, shuts down, and then re-raises the signal under the
    prior handler. With the default handler, that would terminate the process before the
    world stops and closes its store. Translating the first SIGTERM to ``Terminated``
    matches ``KeyboardInterrupt`` behavior on SIGINT while letting a second SIGTERM pass.
    """
    raised = False

    def terminate(signum: int, frame: Any) -> None:
        nonlocal raised
        if not raised:
            raised = True
            raise Terminated

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        yield
    except Terminated:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous)


def serve(
    db_path: str,
    host: str,
    port: int,
    web: str | os.PathLike,
    https_only: bool,
    quotas: Quotas | None = None,
    max_workers: int | None = None,
    **gateway: Any,
) -> None:
    """Open and serve the world in ``db_path`` over HTTP/WebSocket until SIGINT or SIGTERM.

    Forwards ``**gateway`` keyword arguments to ``open_world()`` and stops the world cleanly
    on shutdown.
    """
    import uvicorn

    # Defer secret loading inside open_world() until the world is validated.
    opened = open_world(
        db_path,
        web=web,
        https_only=https_only,
        quotas=quotas,
        max_workers=max_workers,
        **gateway,
    )
    with ended_by_sigterm(), opened as (app, world):
        world.start()
        try:
            # Disable uvicorn's proxy_headers; the gateway parses forwarded IP headers
            # itself only when explicitly configured to trust a proxy.
            uvicorn.run(app, host=host, port=port, ws_max_size=WS_MAX_SIZE, proxy_headers=False)
        finally:
            world.stop()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        if args.command == "init":
            accounts.check_login(args.wizard)  # validate login and world name before prompting for password
            if args.name is not None:
                check_world_name(args.name)
            init(args.db, args.wizard, wizard_password(args.password), args.name)
            print(
                f"Made a world in {args.db}, with {args.wizard} its wizard. "
                f"Serve it with: python -m moot serve --db {args.db}"
            )
        elif args.command == "upgrade":
            print("\n".join(upgrade_world(args.db, dry_run=args.dry_run, packages=args.packages)))
        elif args.command == "core":
            locked = lock_core(args.db, args.locked)
            again = f"python -m moot core --db {args.db} --{'unlock' if locked else 'lock'}"
            if args.locked is None:
                print(f"The core of {args.db} is {'locked' if locked else 'unlocked'}.")
            elif locked:
                print(f"Locked the core of {args.db}. Nobody can change it. Unlock it with: {again}")
            else:
                print(f"Unlocked the core of {args.db}. Wizards can change it. Lock it again with: {again}")
        elif args.command == "export":
            descendants = not args.no_descendants
            package = export_object(
                args.db, args.object, args.out, contents=args.contents, descendants=descendants
            )
            for warning in package["warnings"]:
                print(f"python -m moot export: {warning}", file=sys.stderr)
            more = len(package["objects"]) - 1
            print(f"Wrote #{args.object} ({package['name']}) and {more} more objects to {args.out}.")
        elif args.command == "import":
            result = import_file(args.db, args.file, args.owner, args.where)
            for warning in result["warnings"]:
                print(f"python -m moot import: {warning}", file=sys.stderr)
            made = ", ".join(f"{ref} as #{oid}" for ref, oid in result["mapping"].items())
            print(f"Made {made}, owned by #{args.owner}.")
        elif args.command == "bench":
            settings = bench.Settings(
                repeats=args.repeats,
                call_repeats=args.call_repeats,
                warmup=args.warmup,
                calls=args.calls,
                look_sizes=args.look_sizes,
                players=args.players,
                listeners=args.listeners,
            )
            results = bench.run(settings)
            print("\n".join(bench.report(results)))
            if args.json is not None:
                Path(args.json).write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
                print(f"Wrote the results to {args.json}.")
        else:
            if not args.session_days > 0:
                raise accounts.AccountError("--session-days must be more than 0")
            if args.default_quota is not None and quota_number(args.default_quota) is None:
                raise accounts.AccountError(f"--default-quota must be a number from 0 to {MAX_QUOTA}")
            if args.default_schedules is not None and quota_number(args.default_schedules) is None:
                raise accounts.AccountError(f"--default-schedules must be a number from 0 to {MAX_QUOTA}")
            if args.public_url is not None:
                try:
                    invites.check_public_url(args.public_url)
                except WorldError as e:
                    raise ValueError(f"--public-url: {e.message}") from None
            sign_in = None
            if args.oidc_issuer is not None or args.oidc_provider is not None:
                sign_in = oidc_settings(
                    provider=args.oidc_provider,
                    issuer=args.oidc_issuer,
                    client_id=args.oidc_client_id,
                    client_secret=os.environ.get(OIDC_SECRET_ENV),
                    name=args.oidc_name,
                    only=args.oidc_only,
                )
                if args.public_url == "":
                    raise ValueError(
                        f"signing in with {sign_in.name} needs the world's address: --public-url is a URL"
                    )
            elif args.oidc_client_id is not None or args.oidc_name is not None or args.oidc_only:
                raise ValueError(
                    "--oidc-client-id, --oidc-name and --oidc-only need --oidc-issuer or --oidc-provider"
                )
            if args.handshakes_per_minute < 1:
                raise ValueError("--handshakes-per-minute must be 1 or more")
            if not (math.isfinite(args.presence_grace) and args.presence_grace >= 0):
                raise ValueError("--presence-grace must be a number of seconds, 0 or more")
            limits = Limits(
                session_max_age=round(args.session_days * 86400),
                handshakes_per_minute=args.handshakes_per_minute,
            )
            if args.max_workers is not None and not args.max_workers > DEFAULT_WARM_SESSIONS + 1:
                raise ValueError(
                    f"--max-workers must be more than {DEFAULT_WARM_SESSIONS + 1}: "
                    f"the {DEFAULT_WARM_SESSIONS} warm ones, and two for the task running"
                )
            serve(
                args.db,
                args.host,
                args.port,
                args.web,
                args.https_only,
                max_workers=args.max_workers,
                limits=limits,
                signup=args.signup,
                trust_proxy=args.trust_proxy,
                client_ip_header=args.client_ip_header,
                default_quota=args.default_quota,
                default_schedules=args.default_schedules,
                public_url=args.public_url,
                oidc=sign_in,
                presence_grace=args.presence_grace,
            )
    except (
        NoWorld,
        StoreError,
        sqlite3.DatabaseError,
        accounts.AccountError,
        OSError,
        ValueError,
        bench.BenchError,
    ) as e:
        print(f"python -m moot {args.command}: {e}", file=sys.stderr)
        return 1
    except WorldError as e:
        print(f"python -m moot {args.command}: {e.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
