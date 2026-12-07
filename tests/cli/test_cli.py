"""Tests for ``python -m moot`` CLI commands: init, serve, upgrade, export, and import."""

import contextlib
import json
import os
import re
import signal
import sqlite3
import stat
import subprocess
import sys
import time
import urllib.request
from unittest.mock import ANY

import pytest
from conftest import REPO_ROOT
from fakeworld import FakeWorld
from starlette.applications import Starlette
from starlette.testclient import TestClient

from moot import __main__ as cli
from moot.bundled import containers
from moot.core import build_world, upgrade
from moot.core.world import CORE_LINE, CORE_VERSION
from moot.gateway import accounts, oidc
from moot.runtime import objref
from moot.runtime.engine import DEFAULT_WARM_SESSIONS
from moot.world import DB, Server, Store, WorldService, packages
from moot.world.errors import InvalidValue
from moot.world.server import Quotas
from moot.world.store import SCHEMA_VERSION, StoreError
from moot.world.store import store as store_module

SYS, WIZARD = 0, 2
PASSWORD = "correct horse battery staple"


def init(path, login="Merlin", password=PASSWORD) -> int:
    return cli.main(["init", "--db", str(path), "--wizard", login, "--password", password])


def core_world() -> DB:
    """Build a fresh core world matching ``init`` defaults (default_quota = 0)."""
    db = DB()
    build_world(db)
    db.set_meta("default_quota", 0)
    return db


# -- python -m moot init ----------------------------------------------------------


def test_init_builds_the_core_world_and_the_wizards_account(tmp_path, capsys):
    path = tmp_path / "world.sqlite"
    assert init(path) == 0
    out = capsys.readouterr().out
    assert "with Merlin its wizard" in out and "python -m moot serve --db" in out

    with Store(path) as store:
        db = store.load()
        account = accounts.verify(store, "merlin", PASSWORD)
        assert accounts.verify(store, "merlin", "not the password") is None
    assert db.to_json() == core_world().to_json()
    assert account["obj"] == WIZARD and db.is_wizard(WIZARD)
    assert db.name(db.get_value(SYS, "start_room")["__obj__"]) == "The First Room"


def test_init_names_the_world_when_told(tmp_path, capsys):
    named = tmp_path / "named.sqlite"
    argv = ["init", "--db", str(named), "--wizard", "Merlin", "--password", PASSWORD]
    assert cli.main([*argv, "--name", "  Moot  for Friends "]) == 0
    assert stored(named).meta["world_name"] == "Moot for Friends"
    plain = tmp_path / "plain.sqlite"
    assert init(plain) == 0
    assert "world_name" not in stored(plain).meta  # Defaults to "Moot" until set.
    for name in ("", "x" * 61, "Moot\x00"):
        other = tmp_path / "other.sqlite"
        argv = ["init", "--db", str(other), "--wizard", "Merlin", "--password", PASSWORD, "--name", name]
        assert cli.main(argv) == 1
        assert "A world's name is 1 to 60 characters" in capsys.readouterr().err
        assert not other.exists()  # Validation rejects before creating the DB file.


@pytest.mark.parametrize(
    "login, password, error",
    [
        ("M", PASSWORD, "A login is 2 to 24 letters"),
        ("Merlin", "short", "At least 10 characters."),
    ],
)
def test_init_refuses_a_login_or_password_that_will_not_do(tmp_path, capsys, login, password, error):
    path = tmp_path / "world.sqlite"
    assert init(path, login, password) == 1
    assert error in capsys.readouterr().err
    assert not path.exists() and not cli.secret_path(path).exists()


def wizard_can_log_in(path, password, login="merlin") -> bool:
    with Store(path) as store:
        return accounts.verify(store, login, password) is not None


def test_init_takes_the_password_from_the_environment_without_the_flag(tmp_path, monkeypatch):
    monkeypatch.setenv(cli.PASSWORD_ENV, "from the environment")
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: pytest.fail("asked for a password"))
    path = tmp_path / "world.sqlite"
    assert cli.main(["init", "--db", str(path), "--wizard", "Merlin"]) == 0
    assert wizard_can_log_in(path, "from the environment")
    # Explicit --password overrides the environment variable.
    other = tmp_path / "other.sqlite"
    assert init(other) == 0
    assert wizard_can_log_in(other, PASSWORD) and not wizard_can_log_in(other, "from the environment")


def test_init_asks_for_the_password_twice_without_the_flag_or_environment(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(cli.PASSWORD_ENV, raising=False)
    answers = iter([PASSWORD, PASSWORD, PASSWORD, "something else"])
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr(cli.getpass, "getpass", ask)
    path = tmp_path / "world.sqlite"
    assert cli.main(["init", "--db", str(path), "--wizard", "Merlin"]) == 0
    assert prompts == ["The wizard's password: ", "The same again: "]
    assert wizard_can_log_in(path, PASSWORD)
    # Mismatched password confirmation aborts without creating the world.
    other = tmp_path / "other.sqlite"
    assert cli.main(["init", "--db", str(other), "--wizard", "Merlin"]) == 1
    assert "the two passwords differ" in capsys.readouterr().err
    assert not other.exists()


def test_init_without_a_password_or_a_terminal_says_how_to_give_one(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(cli.PASSWORD_ENV, raising=False)

    def no_terminal(prompt):
        raise EOFError

    monkeypatch.setattr(cli.getpass, "getpass", no_terminal)
    path = tmp_path / "world.sqlite"
    assert cli.main(["init", "--db", str(path), "--wizard", "Merlin"]) == 1
    assert "--password or $MOOT_WIZARD_PASSWORD" in capsys.readouterr().err
    assert not path.exists()
    # Invalid login is rejected before prompting for a password.
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: pytest.fail("asked for a password"))
    assert cli.main(["init", "--db", str(path), "--wizard", "M"]) == 1


def test_init_makes_a_signing_key_only_its_owner_can_read(tmp_path):
    path = tmp_path / "world.sqlite"
    init(path)
    key = cli.secret_path(path)
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert len(key.read_text().strip()) >= 40
    assert cli.load_secret(path) == key.read_text().strip()


def test_init_refuses_a_file_that_holds_a_world(tmp_path, capsys):
    path = tmp_path / "world.sqlite"
    init(path)
    key = cli.secret_path(path).read_text()
    with Store(path) as store:
        db = store.load()
        with db.writing_core():
            db.add_prop(SYS, "colour", "green", owner=WIZARD)
        store.apply(db.drain_changes())

    assert init(path, "Morgana") == 1
    assert "already holds a world" in capsys.readouterr().err
    with Store(path) as store:
        assert store.load().get_value(SYS, "colour") == "green"
        assert store.account_by_login("morgana") is None
    assert cli.secret_path(path).read_text() == key


def test_the_signing_key_comes_from_the_environment_first(tmp_path, monkeypatch):
    path = tmp_path / "world.sqlite"
    monkeypatch.setenv(cli.SECRET_ENV, "from the environment")
    assert cli.load_secret(path) == "from the environment"
    assert not cli.secret_path(path).exists()
    monkeypatch.delenv(cli.SECRET_ENV)
    made = cli.load_secret(path)  # Generates and persists a secret file when none exists.
    assert cli.load_secret(path) == made != "from the environment"


# -- python -m moot serve ---------------------------------------------------------


def test_serve_wires_the_world_to_an_app(tmp_path, pool):
    path = tmp_path / "world.sqlite"
    init(path)
    services = []

    def service(store, runtime):  # Matches WorldService(store, runtime) factory signature.
        server = Server(store.load(), runtime, store)
        services.append(server)
        return FakeWorld(lambda: server)

    with cli.open_world(path, secret="s", pool=pool, service=service) as (app, world):
        assert isinstance(app, Starlette)
        assert not world.started  # open_world wires components without starting the service.
        (server,) = services
        assert server.store is app.state.gateway.store
        assert server.runtime.pool is pool
        assert server.db.name(WIZARD) == "Wizard"
        with TestClient(app) as client:
            assert client.get("/").status_code == 200
            assert client.get("/api/me").status_code == 401
        # open_world creates a dedicated type-checking worker pool separate from the execution pool.
        checks = server.runtime.check_pool
        assert checks is not None and checks is not pool
        [d] = server.check_verb(WIZARD, "rub", "def rub():\n    notfy(player, 'hi')\n")
        assert d["code"] == "unresolved-reference"
    with pytest.raises(RuntimeError, match="not active"):  # Check pool closes when context exits.
        with checks.checkout():
            pass
        world.stop()


def test_serve_takes_the_gateways_flags(tmp_path, monkeypatch, capsys):
    path = tmp_path / "world.sqlite"
    init(path)
    served = []
    monkeypatch.setattr(cli, "serve", lambda *args, **kwargs: served.append((args, kwargs)))
    argv = ["serve", "--db", str(path), "--no-signup", "--trust-proxy", "--session-days", "2"]
    assert cli.main([*argv, "--handshakes-per-minute", "5"]) == 0
    [(_args, kwargs)] = served
    assert (kwargs["signup"], kwargs["trust_proxy"]) == (False, True)
    assert kwargs["limits"].session_max_age == 2 * 86400
    assert kwargs["limits"].handshakes_per_minute == 5
    assert cli.main(["serve", "--db", str(path)]) == 0
    assert (served[1][1]["signup"], served[1][1]["trust_proxy"]) == (None, False)  # None = keep DB setting.
    assert cli.main(["serve", "--db", str(path), "--signup"]) == 0
    assert cli.main(["serve", "--db", str(path), "--signup", "--no-signup"]) == 0  # Last flag wins.
    assert [kwargs["signup"] for _args, kwargs in served[2:]] == [True, False]
    served[2:] = []
    assert served[1][1]["limits"].session_max_age == 14 * 86400
    assert served[1][1]["limits"].handshakes_per_minute == 30
    assert cli.main(["serve", "--db", str(path), "--session-days", "0"]) == 1
    assert "--session-days" in capsys.readouterr().err
    assert cli.main(["serve", "--db", str(path), "--handshakes-per-minute", "0"]) == 1
    assert "--handshakes-per-minute must be 1 or more" in capsys.readouterr().err
    assert served[1][1]["default_quota"] is None  # None = keep persisted quota.
    assert cli.main(["serve", "--db", str(path), "--default-quota", "5"]) == 0
    assert served[-1][1]["default_quota"] == 5
    assert cli.main(["serve", "--db", str(path), "--default-quota", "-1"]) == 1
    assert "--default-quota" in capsys.readouterr().err


def test_serve_takes_the_presence_grace_to_the_world_service(tmp_path, monkeypatch, capsys, pool):
    path = tmp_path / "world.sqlite"
    init(path)
    served = []
    monkeypatch.setattr(cli, "serve", lambda *args, **kwargs: served.append(kwargs))
    for argv in [[], ["--presence-grace", "30"], ["--presence-grace", "0"], ["--presence-grace", "2.5"]]:
        assert cli.main(["serve", "--db", str(path), *argv]) == 0
    assert [kwargs["presence_grace"] for kwargs in served] == [90.0, 30.0, 0.0, 2.5]
    for bad in ["-1", "nan", "inf"]:
        assert cli.main(["serve", "--db", str(path), "--presence-grace", bad]) == 1
        assert "--presence-grace must be a number of seconds, 0 or more" in capsys.readouterr().err
    # open_world passes presence_grace through to WorldService.
    with cli.open_world(path, secret="s", pool=pool, presence_grace=12) as (_app, world):
        assert world.presence_grace == 12.0
    with cli.open_world(path, secret="s", pool=pool) as (_app, world):
        assert world.presence_grace == 90.0


def test_a_new_world_lets_no_player_make_anything_until_serve_or_a_wizard_says_so(tmp_path, pool):
    path = tmp_path / "world.sqlite"
    init(path)
    service = lambda store, runtime: FakeWorld(lambda: Server(store.load(), runtime, store))  # noqa: E731
    with cli.open_world(path, secret="s", pool=pool, service=service) as (_app, world):
        assert world.call(lambda server: server.default_quota).result() == 0
        world.stop()
    with cli.open_world(path, secret="s", pool=pool, service=service, default_quota=12) as (_app, world):
        assert world.call(lambda server: server.default_quota).result() == 12
        world.stop()
    assert stored(path).meta["default_quota"] == 12  # Persisted for subsequent starts.
    with pytest.raises(ValueError, match="a default quota is a whole number"):
        with cli.open_world(path, secret="s", pool=pool, service=service, default_quota=-3):
            pass


def test_serve_sets_the_worlds_default_quota_of_schedules_when_told(tmp_path, monkeypatch, capsys, pool):
    path = tmp_path / "world.sqlite"
    init(path)
    served = []
    monkeypatch.setattr(cli, "serve", lambda *args, **kwargs: served.append(kwargs))
    assert cli.main(["serve", "--db", str(path)]) == 0
    assert cli.main(["serve", "--db", str(path), "--default-schedules", "3"]) == 0
    assert [kwargs["default_schedules"] for kwargs in served] == [None, 3]  # None = keep persisted value.
    assert cli.main(["serve", "--db", str(path), "--default-schedules", "-1"]) == 1
    assert "--default-schedules must be a number from 0 to 1000000" in capsys.readouterr().err
    service = lambda store, runtime: FakeWorld(lambda: Server(store.load(), runtime, store))  # noqa: E731
    with cli.open_world(path, secret="s", pool=pool, service=service) as (_app, world):
        assert world.call(lambda server: server.default_schedules).result() == 10  # Server default.
        world.stop()
    with cli.open_world(path, secret="s", pool=pool, service=service, default_schedules=3) as (_app, world):
        assert world.call(lambda server: server.default_schedules).result() == 3
        world.stop()
    assert stored(path).meta["default_schedules"] == 3  # Persisted for subsequent starts.
    with pytest.raises(ValueError, match="a default quota of schedules is a whole number"):
        with cli.open_world(path, secret="s", pool=pool, service=service, default_schedules=True):
            pass


def test_serve_caps_the_monty_workers_when_told(tmp_path, monkeypatch, capsys):
    path = tmp_path / "world.sqlite"
    init(path)
    served = []
    monkeypatch.setattr(cli, "serve", lambda *args, **kwargs: served.append(kwargs))
    assert cli.main(["serve", "--db", str(path), "--max-workers", "6"]) == 0
    assert cli.main(["serve", "--db", str(path)]) == 0
    assert [kwargs["max_workers"] for kwargs in served] == [6, None]
    # Warm sessions occupy workers permanently, so max_workers must leave at least two extra workers
    # for active frames (current frame + caller).
    for few in (DEFAULT_WARM_SESSIONS, DEFAULT_WARM_SESSIONS + 1):
        assert cli.main(["serve", "--db", str(path), "--max-workers", str(few)]) == 1
        assert "--max-workers must be more than 5: the 4 warm ones, and two" in capsys.readouterr().err
    assert len(served) == 2


def test_open_world_makes_a_pool_of_at_most_max_workers(tmp_path, monkeypatch):
    path = tmp_path / "world.sqlite"
    init(path)
    made = []

    def maker(kind):
        def make(**overrides):
            made.append((kind, overrides))
            return contextlib.nullcontext(kind)

        return make

    monkeypatch.setattr(cli, "make_pool", maker("world"))
    monkeypatch.setattr(cli, "make_check_pool", maker("checks"))
    runtimes = []

    def service(store, runtime):
        runtimes.append(runtime)
        return FakeWorld(lambda: None)

    for max_workers in (6, 8, None):
        with cli.open_world(path, secret="s", service=service, max_workers=max_workers) as (_app, world):
            world.stop()
    # None uses make_pool defaults; the type-check pool ignores --max-workers.
    assert made == [
        ("world", {"max_processes": 6}),
        ("checks", {}),
        ("world", {"max_processes": 8}),
        ("checks", {}),
        ("world", {}),
        ("checks", {}),
    ]
    assert [(r.pool, r.check_pool) for r in runtimes] == [("world", "checks")] * 3
    # Warm Text sessions take remaining capacity after plain warm sessions and 2 active workers:
    # 0 at cap 6, 2 at cap 8, and 3 (full default) when uncapped.
    assert [(r.warm_sessions, r.warm_text_sessions) for r in runtimes] == [(4, 0), (4, 2), (4, 3)]


def test_serve_takes_the_clients_address_from_a_header_when_told(tmp_path, monkeypatch, pool):
    path = tmp_path / "world.sqlite"
    init(path)
    served = []
    monkeypatch.setattr(cli, "serve", lambda *args, **kwargs: served.append(kwargs))
    assert cli.main(["serve", "--db", str(path), "--client-ip-header", "Fly-Client-IP"]) == 0
    assert cli.main(["serve", "--db", str(path)]) == 0
    assert [kwargs["client_ip_header"] for kwargs in served] == ["Fly-Client-IP", None]
    service = lambda store, runtime: FakeWorld(lambda: None)  # noqa: E731
    with cli.open_world(path, secret="s", pool=pool, service=service, client_ip_header="Fly-Client-IP") as (
        app,
        world,
    ):
        assert app.state.gateway.client_ip_header == "Fly-Client-IP"
        world.stop()


def test_open_world_closes_signup_and_trusts_a_proxy_when_told(tmp_path, pool):
    path = tmp_path / "world.sqlite"
    init(path)
    service = lambda store, runtime: FakeWorld(lambda: Server(store.load(), runtime, store))  # noqa: E731
    with cli.open_world(path, secret="s", pool=pool, service=service, signup=False, trust_proxy=True) as (
        app,
        world,
    ):
        gateway = app.state.gateway
        assert (gateway.signup_open, gateway.trust_proxy) == (False, True)
        with TestClient(app) as client:
            assert (
                client.post("/api/signup", json={"login": "Alice", "password": PASSWORD}).status_code == 403
            )
        world.stop()


@contextlib.contextmanager
def serving(path, pool, **kwargs):
    """Serve the world at ``path`` with a real ``WorldService`` and yield the Starlette app."""
    with cli.open_world(path, secret="s", pool=pool, **kwargs) as (app, world):
        world.start()
        try:
            yield app
        finally:
            world.stop()


def signs_up(app, login: str) -> int:
    return TestClient(app).post("/api/signup", json={"login": login, "password": PASSWORD}).status_code


def set_signup(app, open_: bool) -> None:
    with TestClient(app) as wizard:
        assert wizard.post("/api/login", json={"login": "merlin", "password": PASSWORD}).status_code == 200
        assert wizard.put("/api/admin/settings", json={"signup": open_}).json()["signup"] is open_


def test_sign_up_is_kept_with_the_world_across_a_restart_and_a_flag_forces_it(tmp_path, pool):
    path = tmp_path / "world.sqlite"
    init(path)
    with serving(path, pool) as app:  # New world has no stored signup setting, so signup defaults open.
        assert app.state.gateway.signup_open is True and "signup" not in stored(path).meta
        assert signs_up(app, "Alice") == 201
        set_signup(app, False)
        assert signs_up(app, "Bob") == 403
    assert stored(path).meta["signup"] is False
    with serving(path, pool) as app:  # Restart preserves the wizard's persisted setting.
        assert app.state.gateway.signup_open is False and signs_up(app, "Bob") == 403
    with serving(path, pool, signup=True) as app:  # --signup re-opens and persists.
        assert signs_up(app, "Bob") == 201
    assert stored(path).meta["signup"] is True
    with serving(path, pool) as app:
        assert app.state.gateway.signup_open is True
    with serving(path, pool, signup=False) as app:  # --no-signup forces closed on startup.
        assert signs_up(app, "Carol") == 403
        set_signup(app, True)  # Wizard can re-open at runtime, but --no-signup re-closes on next start.
        assert signs_up(app, "Carol") == 201
    assert stored(path).meta["signup"] is True
    with serving(path, pool, signup=False) as app:
        assert app.state.gateway.signup_open is False and signs_up(app, "Dave") == 403
    assert stored(path).meta["signup"] is False


def test_serve_gives_the_world_the_address_it_is_served_at(tmp_path, monkeypatch, capsys, pool):
    path = tmp_path / "world.sqlite"
    init(path)
    served = []
    monkeypatch.setattr(cli, "serve", lambda *args, **kwargs: served.append(kwargs))
    assert cli.main(["serve", "--db", str(path), "--public-url", "https://moot.example/"]) == 0
    assert cli.main(["serve", "--db", str(path)]) == 0
    assert [kwargs["public_url"] for kwargs in served] == ["https://moot.example/", None]
    assert cli.main(["serve", "--db", str(path), "--public-url", "moot.example"]) == 1
    assert "--public-url: the world's address is an http or https URL" in capsys.readouterr().err
    assert len(served) == 2
    service = lambda store, runtime: FakeWorld(lambda: None)  # noqa: E731
    for given, kept in [
        ("https://moot.example/", "https://moot.example"),
        (None, "https://moot.example"),
        ("", None),
    ]:
        with cli.open_world(path, secret="s", pool=pool, service=service, public_url=given) as (_app, world):
            world.stop()
        assert stored(path).meta["public_url"] == kept, given  # Persisted until explicitly cleared.
    with pytest.raises(InvalidValue, match="an http or https URL"):
        with cli.open_world(path, secret="s", pool=pool, service=service, public_url="ftp://moot.example"):
            pass


def test_serve_takes_the_providers_flags_and_its_secret_from_the_environment(tmp_path, monkeypatch, capsys):
    path = tmp_path / "world.sqlite"
    init(path)
    served = []
    monkeypatch.setattr(cli, "serve", lambda *args, **kwargs: served.append(kwargs))
    monkeypatch.setenv(oidc.SECRET_ENV, "the client secret")
    base = ["serve", "--db", str(path), "--public-url", "https://moot.example"]
    assert cli.main([*base, "--oidc-provider", "discord", "--oidc-client-id", "1234", "--oidc-only"]) == 0
    assert served[-1]["oidc"] == oidc.Settings(
        "discord", "https://discord.com", "1234", "the client secret", "Discord", only=True
    )
    argv = ["--oidc-issuer", "https://id.example/realms/x", "--oidc-client-id", "c", "--oidc-name", "Friends"]
    assert cli.main([*base, *argv]) == 0
    assert served[-1]["oidc"] == oidc.Settings(
        "oidc", "https://id.example/realms/x", "c", "the client secret", "Friends", only=False
    )
    assert cli.main(base) == 0 and served[-1]["oidc"] is None  # No OIDC flags -> password auth only.
    assert len(served) == 3
    for argv, error in [
        (["--oidc-provider", "google"], "--oidc-client-id is needed"),
        (["--oidc-issuer", "http://id.example", "--oidc-client-id", "c"], "the provider's https URL"),
        (
            ["--oidc-provider", "github", "--oidc-issuer", "https://id.example"],
            "signs in at https://github.com",
        ),
        (["--oidc-only"], "--oidc-only need --oidc-issuer or --oidc-provider"),
        (["--oidc-client-id", "c"], "need --oidc-issuer or --oidc-provider"),
        (
            ["--oidc-provider", "google", "--oidc-client-id", "c", "--public-url", ""],
            "needs the world's address",
        ),
    ]:
        assert cli.main([*base, *argv]) == 1, argv
        assert error in capsys.readouterr().err, argv
    monkeypatch.delenv(oidc.SECRET_ENV)
    assert cli.main([*base, "--oidc-provider", "google", "--oidc-client-id", "c"]) == 1
    assert "$MOOT_OIDC_CLIENT_SECRET is needed, in the environment" in capsys.readouterr().err
    for argv in (["--oidc-client-secret", "s"], ["--oidc-provider", "facebook"]):  # Reject flag/unknown.
        with pytest.raises(SystemExit):
            cli.main([*base, *argv])
    assert len(served) == 3


def test_a_world_that_signs_in_through_a_provider_needs_its_address(tmp_path, monkeypatch, capsys, pool):
    path = tmp_path / "world.sqlite"
    init(path)
    settings = oidc.settings(provider="google", client_id="c", client_secret="s")
    service = lambda store, runtime: FakeWorld(lambda: None)  # noqa: E731
    with pytest.raises(ValueError, match="signing in with Google needs the world's address"):
        with cli.open_world(path, secret="s", pool=pool, service=service, oidc=settings):
            pass
    # CLI serve rejects missing public URL before spawning worker pools.
    monkeypatch.setenv(oidc.SECRET_ENV, "s")
    monkeypatch.setattr(cli, "make_pool", lambda **kwargs: pytest.fail("a pool was made"))
    assert cli.main(["serve", "--db", str(path), "--oidc-provider", "google", "--oidc-client-id", "c"]) == 1
    error = capsys.readouterr().err
    assert "needs the world's address, for the redirect URI" in error and "/auth/oidc/callback" in error
    with cli.open_world(
        path, secret="s", pool=pool, service=service, oidc=settings, public_url="https://moot.example/"
    ) as (app, world):
        provider = app.state.gateway.oidc
        assert (provider.redirect_uri, provider.name, provider.issuer) == (
            "https://moot.example/auth/oidc/callback",
            "Google",
            "https://accounts.google.com",
        )
        world.stop()
    # Subsequent runs reuse the persisted public_url from DB metadata.
    with cli.open_world(path, secret="s", pool=pool, service=service, oidc=settings) as (app, world):
        assert app.state.gateway.oidc.redirect_uri == "https://moot.example/auth/oidc/callback"
        assert app.state.gateway.oidc_only is False
        world.stop()
    with cli.open_world(path, secret="s", pool=pool, service=service) as (app, world):
        assert app.state.gateway.oidc is None
        world.stop()


def test_serve_refuses_a_file_without_a_world(tmp_path, capsys):
    missing = tmp_path / "missing.sqlite"
    assert cli.main(["serve", "--db", str(missing)]) == 1
    assert "python -m moot init" in capsys.readouterr().err
    assert not missing.exists() and not cli.secret_path(missing).exists()

    empty = tmp_path / "empty.sqlite"
    Store(empty).close()
    with pytest.raises(cli.NoWorld):
        with cli.open_world(empty, secret="s", service=lambda store, runtime: None):
            pass
    assert os.path.exists(empty)


def test_serve_runs_the_world_service_behind_the_gateway(tmp_path, pool):
    path = tmp_path / "world.sqlite"
    init(path)
    with cli.open_world(path, secret="s", pool=pool, quotas=Quotas(max_tasks=7)) as (app, world):
        assert isinstance(world, WorldService)
        world.start()  # World thread adopts the store opened by open_world.
        assert world.server.quotas.max_tasks == 7
        try:
            with TestClient(app) as client:
                reply = client.post("/api/login", json={"login": "merlin", "password": PASSWORD})
                assert reply.json() == {"login": "Merlin", "player": WIZARD, "name": "Wizard"}
                me = client.get("/api/me").json()
                assert (me["wizard"], me["quota"]["objects"]["limit"]) == (True, None)  # No wizard quota
                with client.websocket_connect("/ws") as ws:
                    assert ws.receive_json() == {
                        "type": "system",
                        "text": f"Connected as Wizard (#{WIZARD}).",
                    }
                    # Initial location event, welcome text, then room card from look.
                    where = {"type": "location", "id": ANY, "name": "Nowhere", "exits": [], "players": []}
                    assert ws.receive_json() == where
                    assert ws.receive_json()["text"].startswith("Welcome, Wizard. Type help to see")
                    room = ws.receive_json()  # Room card: single text event starting with room name.
                    assert (room["type"], room["kind"], room["parts"][0]) == (
                        "text",
                        "room",
                        {"id": ANY, "name": "Nowhere", "kind": "room"},
                    )
                    assert room["text"].startswith("Nowhere\nThere is nothing here")
                    ws.send_json({"type": "command", "line": "dance"})
                    assert ws.receive_json() == {"type": "error", "text": "I don't understand that."}
        finally:
            world.stop()


def serve_until(path, log, sent: signal.Signals) -> subprocess.CompletedProcess:
    """Start ``python -m moot serve`` on ``path``, wait for HTTP, send ``sent``, and wait for exit."""
    argv = [sys.executable, "-m", "moot", "serve", "--db", str(path), "--port", "0"]
    root = REPO_ROOT
    with open(log, "w") as out:
        process = subprocess.Popen(argv, cwd=root, stdout=out, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 60
        while not (running := re.search(r"Uvicorn running on (http://\S+)", log.read_text())):
            assert process.poll() is None, log.read_text()
            assert time.monotonic() < deadline, log.read_text()
            time.sleep(0.1)
        with urllib.request.urlopen(running[1] + "/", timeout=10) as reply:
            assert reply.status == 200
        assert os.path.exists(f"{path}-wal")  # WAL file confirms SQLite store is open.
        process.send_signal(sent)
        process.wait(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    return subprocess.CompletedProcess(argv, process.returncode, log.read_text())


@pytest.mark.parametrize("sent", [signal.SIGINT, signal.SIGTERM])
def test_serve_stops_the_world_and_closes_it_on_sigterm_as_on_sigint(tmp_path, sent):
    # Uvicorn re-raises SIGTERM after shutting down; serve must catch it so the world and store close cleanly.
    path = tmp_path / "world.sqlite"
    init(path)
    ended = serve_until(path, tmp_path / "serve.log", sent)
    assert ended.returncode == 0, ended.stdout
    assert "Finished server process" in ended.stdout and "Traceback" not in ended.stdout
    # SQLite removes -wal and -shm files when the last connection closes cleanly.
    assert not os.path.exists(f"{path}-wal") and not os.path.exists(f"{path}-shm")
    with Store(path) as store:
        assert store.load().name(WIZARD) == "Wizard"


def test_sigterm_ends_the_block_once_and_the_handler_it_found_comes_back():
    found = signal.getsignal(signal.SIGTERM)
    reached = []
    with cli.ended_by_sigterm():
        assert signal.getsignal(signal.SIGTERM) is not found
        try:
            signal.raise_signal(signal.SIGTERM)  # First SIGTERM exits the block via finally.
            reached.append("after it")
        finally:
            signal.raise_signal(signal.SIGTERM)  # Second SIGTERM during cleanup is ignored.
            reached.append("closed")
    assert reached == ["closed"]
    assert signal.getsignal(signal.SIGTERM) is found
    with pytest.raises(ValueError):  # Non-signal exceptions propagate normally.
        with cli.ended_by_sigterm():
            raise ValueError
    assert signal.getsignal(signal.SIGTERM) is found


# -- python -m moot upgrade -------------------------------------------------------


def stored(path) -> DB:
    with Store(path) as store:
        return store.load()


def set_core_version(path, recorded) -> None:
    """Record ``recorded`` as the core_version of the world in ``path``."""
    with Store(path) as store:
        db = store.load()
        db.set_meta("core_version", recorded)
        store.apply(db.drain_changes())


def test_upgrade_brings_a_worlds_core_up_to_date_and_says_what_it_did(tmp_path, capsys):
    path = tmp_path / "world.sqlite"
    init(path)
    capsys.readouterr()
    with Store(path) as store:  # Remove sys.root so upgrade has a concrete change to apply.
        db = store.load()
        with db.writing_core():
            db.remove_prop(SYS, "root")
        store.apply(db.drain_changes())
    assert cli.main(["upgrade", "--db", str(path), "--dry-run"]) == 0
    assert capsys.readouterr().out == (
        f"Would bring the core of {path} up to date, at version {CORE_VERSION}:\n  added sys.root\n"
    )
    assert stored(path).get_value(SYS, "root") is None  # Dry run leaves DB unchanged.
    assert cli.main(["upgrade", "--db", str(path)]) == 0
    assert capsys.readouterr().out == (
        f"Brought the core of {path} up to date, at version {CORE_VERSION}:\n  added sys.root\n"
    )
    db = stored(path)
    assert db.get_value(SYS, "root") == objref(1)
    assert db.meta["core_version"] == {"line": CORE_LINE, "version": CORE_VERSION}
    assert cli.main(["upgrade", "--db", str(path)]) == 0
    assert (
        capsys.readouterr().out
        == f"The core of {path} is up to date, at version {CORE_VERSION}: nothing to do.\n"
    )
    missing = tmp_path / "missing.sqlite"
    assert cli.main(["upgrade", "--db", str(missing)]) == 1
    assert "python -m moot init" in capsys.readouterr().err and not missing.exists()


def test_serve_says_when_the_worlds_core_wants_upgrading(tmp_path, capsys, monkeypatch, pool):
    path = tmp_path / "world.sqlite"
    init(path)
    capsys.readouterr()
    with cli.open_world(path, secret="s", pool=pool, service=lambda store, runtime: None):
        pass
    assert capsys.readouterr().err == ""
    with monkeypatch.context() as patch:
        patch.setattr(upgrade, "CORE_VERSION", CORE_VERSION + 1)
        patch.setattr(cli, "CORE_VERSION", CORE_VERSION + 1)
        with cli.open_world(path, secret="s", pool=pool, service=lambda store, runtime: None):
            pass
    assert capsys.readouterr().err == (
        f"python -m moot serve: this world's core is version {CORE_VERSION}, older than this Moot's, "
        f"{CORE_VERSION + 1}. Bring it up to date with python -m moot upgrade --db {path}, while it is not "
        "being served.\n"
    )
    for recorded, newer in [
        ({"line": CORE_LINE, "version": CORE_VERSION + 1}, f"version {CORE_VERSION + 1}"),
        ({"line": CORE_LINE + 1, "version": 1}, f"version 1 of line {CORE_LINE + 1}"),
    ]:
        set_core_version(path, recorded)
        with cli.open_world(path, secret="s", pool=pool, service=lambda store, runtime: None):
            pass
        said = f"this world's core is {newer}, newer than this Moot's, {CORE_VERSION}"
        assert capsys.readouterr().err == f"python -m moot serve: {said}.\n"
        assert cli.main(["upgrade", "--db", str(path)]) == 1
        assert capsys.readouterr().err == f"python -m moot upgrade: {said}\n"
        assert stored(path).meta["core_version"] == recorded


# -- unsupported older worlds -----------------------------------------------------


def dump(path) -> list[str]:
    """Return a SQL dump of ``path`` to verify commands refused a file without mutating it."""
    with contextlib.closing(sqlite3.connect(path)) as connection:
        return list(connection.iterdump())


OLD_CORE_MSG = (
    f"{{path}} uses an older core before version {upgrade.OLDEST}. This version of Moot can't open it."
)
REFUSED = {
    "old line": OLD_CORE_MSG,
    "unversioned": OLD_CORE_MSG,
    "older core": OLD_CORE_MSG,
    "older package": "{path} has an older containers package that this version of Moot can't upgrade.",
    "older schema": f"{{path}} uses schema version {SCHEMA_VERSION - 1}, before version {SCHEMA_VERSION}. "
    "This version of Moot can't open it.",
}


def old_file(path, kind: str) -> None:
    """Create a world file with an unsupported legacy core, package, or schema version."""
    init(path)
    db = stored(path)
    if kind == "old line":
        db.set_meta("core_version", 28)
    elif kind == "unversioned":
        del db.meta["core_version"]
    elif kind == "older core":
        db.set_meta("core_version", {"line": CORE_LINE, "version": upgrade.OLDEST - 1})
    elif kind == "older package":
        boxes = {**db.meta["packages"]["containers"], "version": containers.VERSION - 1}
        db.set_meta("packages", {**db.meta["packages"], "containers": boxes})
    with Store(path) as store:
        store.save_db(db)
    if kind == "older schema":
        with contextlib.closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(
                "UPDATE meta SET value = ? WHERE key = 'schema_version'", (SCHEMA_VERSION - 1,)
            )
    cli.secret_path(path).unlink()


@pytest.mark.parametrize("kind", list(REFUSED))
def test_serve_upgrade_export_and_import_refuse_unsupported_worlds_and_change_nothing(tmp_path, capsys, kind):
    path, out, lamp = tmp_path / "world.sqlite", tmp_path / "out.json", tmp_path / "lamp.json"
    other = DB()
    build_world(other)
    thing = other.create(other.get_value(SYS, "thing")["__obj__"], owner=WIZARD)
    other.set_value(thing, "name", "a lamp")
    lamp.write_text(packages.dumps(packages.export(other, thing)), encoding="utf-8")
    old_file(path, kind)
    capsys.readouterr()
    before = dump(path)
    refused = REFUSED[kind].format(path=path)
    for argv in [
        [
            "serve",
            "--db",
            str(path),
            "--default-quota",
            "5",
            "--no-signup",
            "--public-url",
            "https://a.example",
        ],
        ["upgrade", "--db", str(path)],
        ["upgrade", "--db", str(path), "--dry-run"],
        ["upgrade", "--db", str(path), "--packages", "all"],
        ["export", "--db", str(path), "--object", "1", "--out", str(out)],
        ["import", "--db", str(path), "--file", str(lamp), "--owner", str(WIZARD)],
    ]:
        assert cli.main(argv) == 1, argv
        assert capsys.readouterr() == ("", f"python -m moot {argv[0]}: {refused}\n"), argv
        assert dump(path) == before, argv
    assert not out.exists() and not cli.secret_path(path).exists()


@pytest.mark.parametrize(
    ("kind", "refusal"),
    [("old line", upgrade.Outdated), ("older core", upgrade.Outdated), ("older schema", StoreError)],
)
def test_open_world_refuses_unsupported_worlds_before_starting_pools(tmp_path, monkeypatch, kind, refusal):
    path = tmp_path / "world.sqlite"
    old_file(path, kind)
    made = []
    monkeypatch.setattr(cli, "make_pool", lambda **kwargs: made.append("pool"))
    monkeypatch.setattr(cli, "make_check_pool", lambda **kwargs: made.append("check pool"))
    with pytest.raises(refusal, match=f"^{re.escape(REFUSED[kind].format(path=path))}$"):
        with cli.open_world(path, default_quota=5, service=lambda store, runtime: made.append("service")):
            pass
    assert made == [] and not cli.secret_path(path).exists()
    with contextlib.closing(sqlite3.connect(path)) as connection:
        row = connection.execute("SELECT value FROM meta WHERE key = 'default_quota'").fetchone()
        assert row is None or json.loads(row[0]) != 5


# -- python -m moot export and import ---------------------------------------------

LIGHT = "def light():\n    player.tell('It glows.')\n"


def test_export_and_import_move_objects_from_one_world_to_another(tmp_path, capsys):
    here, there, file = tmp_path / "here.sqlite", tmp_path / "there.sqlite", tmp_path / "lamp.json"
    init(here)
    init(there)
    with Store(here) as store:
        db = store.load()
        lamp = db.create(db.get_value(SYS, "thing")["__obj__"], owner=WIZARD)
        db.set_value(lamp, "name", "a lamp")
        db.add_verb(lamp, "light", LIGHT, owner=WIZARD, commands=["light <this>"])
        wick = db.create(lamp, owner=WIZARD)
        db.set_value(wick, "name", "a wick")
        store.apply(db.drain_changes())
    capsys.readouterr()
    assert cli.main(["export", "--db", str(here), "--object", str(lamp), "--out", str(file)]) == 0
    assert capsys.readouterr().out == f"Wrote #{lamp} (a lamp) and 1 more objects to {file}.\n"
    package = json.loads(file.read_text())
    assert [e["name"] for e in package["objects"]] == ["a lamp", "a wick"]
    assert (
        cli.main(["export", "--db", str(here), "--object", str(lamp), "--out", str(file), "--no-descendants"])
        == 0
    )
    assert capsys.readouterr().out == f"Wrote #{lamp} (a lamp) and 0 more objects to {file}.\n"

    start = stored(there).get_value(SYS, "start_room")["__obj__"]
    first = stored(there).next_id
    argv = ["import", "--db", str(there), "--file", str(file), "--owner", str(WIZARD), "--where", str(start)]
    assert cli.main(argv) == 0
    assert capsys.readouterr().out == f"Made p:1 as #{first}, owned by #{WIZARD}.\n"
    db = stored(there)
    assert db.name(first) == "a lamp" and db.get_value(first, "location") == objref(start)
    assert db.objects[first]["verbs"]["light"]["commands"] == ["light <this>"]

    for argv, error in [
        (["export", "--db", str(here), "--object", "999", "--out", str(file)], "#999 is not a valid object"),
        (["import", "--db", str(there), "--file", str(tmp_path / "none.json"), "--owner", "2"], "none.json"),
        (["import", "--db", str(there), "--file", str(here), "--owner", "2"], "python -m moot import:"),
        (["import", "--db", str(there), "--file", str(file), "--owner", "999"], "#999 is not a valid object"),
    ]:
        assert cli.main(argv) == 1
        assert error in capsys.readouterr().err


# -- transactional schema migrations ----------------------------------------------


def schema_of(path) -> int:
    with contextlib.closing(sqlite3.connect(path)) as connection:
        return connection.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0]


def test_upgrade_migrates_schema_atomically_and_rolls_back_on_failure(tmp_path, capsys, monkeypatch):
    path = tmp_path / "world.sqlite"
    assert init(path) == 0
    capsys.readouterr()

    next_schema = SCHEMA_VERSION + 1
    monkeypatch.setattr(store_module, "SCHEMA_VERSION", next_schema)
    monkeypatch.setattr(cli, "SCHEMA_VERSION", next_schema)
    monkeypatch.setattr(
        store_module,
        "_MIGRATIONS",
        {SCHEMA_VERSION: ("CREATE TABLE extra_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)",)},
    )

    before = dump(path)
    # Dry run reports the schema migration without mutating the file.
    assert cli.main(["upgrade", "--db", str(path), "--dry-run"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        f"Would bring the file of {path} from schema {SCHEMA_VERSION} to {next_schema}."
    )
    assert dump(path) == before and schema_of(path) == SCHEMA_VERSION

    # Failure while applying changes rolls back both changes and schema migration.
    with monkeypatch.context() as broken:
        broken.setattr(Store, "apply", lambda self, changes: (_ for _ in ()).throw(RuntimeError("killed")))
        with pytest.raises(RuntimeError, match="killed"):
            cli.upgrade_world(path)
    assert dump(path) == before and schema_of(path) == SCHEMA_VERSION

    # A clean upgrade applies the schema migration even when the core has nothing to do.
    assert cli.main(["upgrade", "--db", str(path)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        f"Brought the file of {path} from schema {SCHEMA_VERSION} to {next_schema}."
    )
    assert schema_of(path) == next_schema
