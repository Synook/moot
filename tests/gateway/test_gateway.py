"""Unit tests for the HTTP/WebSocket gateway against FakeWorld (auth, rate limits, headers, sockets)."""

import asyncio
import contextlib
import os
import shutil
import subprocess
import threading
import time
import tomllib
import zipfile

import pytest
from conftest import REPO_ROOT
from fakeworld import FakeWorld
from starlette.testclient import TestClient, WebSocketDenialResponse
from starlette.websockets import WebSocket, WebSocketDisconnect
from website import close

from moot.core import build_world
from moot.gateway import Limits, create_app
from moot.gateway.app import (
    ELSEWHERE,
    LEAVING,
    REPLACED,
    Connection,
    Gateway,
    Refusal,
    _deny,
    static_dir,
    web_dir,
)
from moot.gateway.ws import _Close
from moot.runtime import objref
from moot.world import DB, Server, Store, invites
from moot.world.service import Resumption

SECRET = "a secret for tests"
REPOSITORY = REPO_ROOT
PASSWORD = "correct horse battery staple"


def core_world() -> DB:
    db = DB()
    build_world(db)
    return db


SYS, WIZARD = 0, 2
_CORE = core_world()
START_ROOM, PLAYER = (_CORE.get_value(SYS, key)["__obj__"] for key in ("start_room", "player"))
ALICE = _CORE.next_id  # first signup player ID
BOB = ALICE + 1  # second signup player ID (neither gets a home room)


class Clock:
    """Manually stepped monotonic test clock."""

    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def make_world(runtime):
    """Factory fixture creating isolated FakeWorld instances with temporary stores."""
    worlds = []

    def make() -> FakeWorld:
        def make_server():
            store = Store(":memory:")
            db = core_world()
            store.save_db(db)
            return Server(db, runtime, store)

        worlds.append(FakeWorld(make_server))
        return worlds[-1]

    yield make
    for world in worlds:
        world.call(lambda server: server.store.close()).result()
        world.stop()


@pytest.fixture
def world(make_world):
    return make_world()


@pytest.fixture
def clock():
    return Clock()


def make_client(
    world, clock, secret=SECRET, signup=True, trust_proxy=False, client_ip_header=None, **limits
) -> TestClient:
    app = create_app(
        world,
        world.server.store,
        secret=secret,
        limits=Limits(**limits),
        clock=clock,
        signup=signup,
        trust_proxy=trust_proxy,
        client_ip_header=client_ip_header,
    )
    return TestClient(app)


@pytest.fixture
def client(world, clock):
    with make_client(world, clock) as client:
        yield client


def in_world(world, fn):
    return world.call(fn).result()


def signup(client, login="Alice", password=PASSWORD) -> dict:
    reply = client.post("/api/signup", json={"login": login, "password": password})
    assert reply.status_code == 201, reply.text
    return reply.json()


def command(line) -> dict:
    return {"type": "command", "line": line}


@contextlib.contextmanager
def connected(client, name="Alice", player=ALICE, path="/ws?fresh=1", **kwargs):
    """Connect a WebSocket for ``client`` and consume the initial greeting message."""
    with client.websocket_connect(path, **kwargs) as ws:
        assert ws.receive_json() == {"type": "system", "text": f"Connected as {name} (#{player})."}
        yield ws


def replaced(ws) -> None:
    """Read the replacement notice and close code from a displaced WebSocket."""
    assert ws.receive_json() == {"type": "system", "text": ELSEWHERE}
    with pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_json()
    assert closed.value.code == REPLACED == 4004


# -- the console ----------------------------------------------------------------


def built_client(tmp_path):
    """Create a temporary frontend directory with both source and built ``dist/`` files."""
    web = tmp_path / "web"
    (web / "dist" / "assets").mkdir(parents=True)
    (web / "index.html").write_text('<div id="root">not built</div>')
    (web / "dist" / "index.html").write_text('<script type="module" src="./assets/app.js"></script>')
    (web / "dist" / "assets" / "app.js").write_text("export {};\n")
    (web / "dist" / "assets" / "app.css").write_text("body {}\n")
    return web


def test_the_client_is_served_at_the_root_from_its_build(world, clock, tmp_path):
    app = create_app(world, world.server.store, secret=SECRET, web=built_client(tmp_path), clock=clock)
    with TestClient(app) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("text/html")
        assert '<script type="module" src="./assets/app.js"></script>' in page.text
        assert "default-src 'self'" in page.headers["content-security-policy"]
        assert page.headers["x-content-type-options"] == "nosniff"
        assert "camera=()" in page.headers["permissions-policy"]
        assert "microphone=()" in client.get("/api/me").headers["permissions-policy"]
        # CSP connect-src explicitly lists the request host's WebSocket URL alongside 'self'.
        policy = page.headers["content-security-policy"].split("; ")
        assert policy[:2] == ["default-src 'self'", "connect-src 'self' wss://testserver ws://testserver"]
        assert "frame-ancestors 'none'" in policy and "img-src 'self' data:" in policy
        for host, named in [
            ("moot.example:8443", "'self' wss://moot.example:8443 ws://moot.example:8443"),
            ("Moot.Example", "'self' wss://moot.example ws://moot.example"),
            ("127.0.0.1:8000", "'self' wss://127.0.0.1:8000 ws://127.0.0.1:8000"),
            ("[::1]:8000", "'self' wss://[::1]:8000 ws://[::1]:8000"),
            ("evil.example; script-src *", "'self'"),  # invalid Host cannot inject CSP directives
            ("evil.example ws://elsewhere", "'self'"),
            ("", "'self'"),
        ]:
            reply = client.get("/api/auth", headers={"host": host})
            directives = reply.headers["content-security-policy"].split("; ")
            assert f"connect-src {named}" in directives, host
            assert [d for d in directives if d.startswith("script-src")] == [], host
        for path, kind in [("/assets/app.js", "javascript"), ("/assets/app.css", "text/css")]:
            reply = client.get(path)
            assert reply.status_code == 200
            assert kind in reply.headers["content-type"]


def test_every_response_keeps_its_windows_from_other_sites(world, clock, tmp_path):
    # Every response (pages, API, guides, terms, static files, redirects, 404s) sets
    # Cross-Origin-Opener-Policy: same-origin to isolate window.opener from external navigations.
    app = create_app(world, world.server.store, secret=SECRET, web=built_client(tmp_path), clock=clock)
    with TestClient(app) as client:
        for path, status in [
            ("/", 200),
            ("/assets/app.js", 200),
            ("/api/me", 401),
            ("/api/auth", 200),
            ("/guide/", 200),
            ("/guide/playing/talking", 200),
            ("/guide/index.json", 200),
            ("/guide/playing", 308),
            ("/guide/guide.js", 200),
            ("/guide/guide.css", 200),
            ("/guide", 308),
            ("/terms", 404),  # no terms configured
            ("/api/terms", 404),
            ("/nothing-here", 404),
        ]:
            reply = client.get(path, follow_redirects=False)
            assert reply.status_code == status, path
            assert reply.headers["cross-origin-opener-policy"] == "same-origin", path
            assert reply.headers["x-content-type-options"] == "nosniff", path  # alongside other headers


def test_the_client_is_served_as_it_is_until_it_is_built(tmp_path):
    web = built_client(tmp_path)
    assert static_dir(web) == web / "dist"
    (web / "dist" / "index.html").unlink()  # incomplete or cleaned dist directory
    assert static_dir(web) == web
    assert static_dir(web / "dist") == web / "dist"  # --web pointing directly at dist/


def test_the_client_is_in_the_package_once_a_wheel_has_put_its_build_there(tmp_path):
    package = tmp_path / "site-packages" / "moot"
    package.mkdir(parents=True)
    assert web_dir(package) == tmp_path / "site-packages" / "web"  # falls back to source-tree web/
    (package / "web" / "dist").mkdir(parents=True)
    (package / "web" / "dist" / "index.html").write_text("<p>built</p>")
    assert web_dir(package) == package / "web"
    assert static_dir(web_dir(package)) == package / "web" / "dist"
    assert web_dir() == REPOSITORY / "web"  # repo web/ next to moot package


def test_the_wheel_puts_the_clients_build_where_web_dir_looks():
    wheel = tomllib.loads((REPOSITORY / "pyproject.toml").read_text())["tool"]["hatch"]["build"]["targets"]
    assert "web/dist" in wheel["wheel"]["only-include"]
    assert "/web/dist/" in wheel["wheel"]["artifacts"]  # included explicitly despite .gitignore
    # Wheel also bundles docs/guide for the built-in guide server.
    assert "docs/guide" in wheel["wheel"]["only-include"]
    assert wheel["wheel"]["sources"] == {"docs/guide": "moot/guide", "web/dist": "moot/web/dist"}


@pytest.mark.skipif(not os.environ.get("MOOT_BUILD"), reason="builds a wheel with uv: set MOOT_BUILD=1")
def test_a_wheel_holds_the_clients_build_if_there_is_one(tmp_path):
    source = tmp_path / "source"
    for name in ("pyproject.toml", "README.md", ".gitignore"):
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPOSITORY / name, source / name)
    shutil.copytree(REPOSITORY / "moot", source / "moot", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REPOSITORY / "docs" / "guide", source / "docs" / "guide")
    guide = REPOSITORY / "docs" / "guide"
    guides = sorted(
        f"moot/guide/{p.relative_to(guide)}" for p in guide.glob("*/*.md")
    )  # markdown pages across guide sections

    def built() -> list[str]:
        out = tmp_path / f"out{len(list(tmp_path.iterdir()))}"
        subprocess.run(
            ["uv", "build", str(source), "--wheel", "-o", str(out)], check=True, capture_output=True
        )
        [wheel] = out.glob("*.whl")
        names = zipfile.ZipFile(wheel).namelist()
        assert sorted(n for n in names if n.startswith("moot/guide/")) == guides
        return [name for name in names if "/web/" in name]

    assert built() == []  # without built frontend, wheel contains package and guides only
    (source / "web" / "dist" / "assets").mkdir(parents=True)
    (source / "web" / "dist" / "index.html").write_text("<p>built</p>")
    (source / "web" / "dist" / "assets" / "app.js").write_text("export {};")
    assert sorted(built()) == ["moot/web/dist/assets/app.js", "moot/web/dist/index.html"]


def test_the_repositorys_client_is_served_built_or_not(client):
    page = client.get("/")
    assert page.status_code == 200
    assert '<div id="root">' in page.text


# -- signup, login, and logout --------------------------------------------------


def test_signup_makes_a_player_and_an_account_and_logs_in(client, world):
    reply = client.post("/api/signup", json={"login": "Alice", "password": PASSWORD})
    assert reply.status_code == 201
    assert reply.json() == {"login": "Alice", "player": ALICE, "name": "Alice"}
    cookie = reply.headers["set-cookie"].lower()
    assert cookie.startswith("moot_session=")
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie

    def player(server):
        db = server.db
        return {
            "parent": db.obj(ALICE)["parent"],
            "owner": db.owner(ALICE),
            "name": db.get_value(ALICE, "name"),
            "location": db.get_value(ALICE, "location"),
            "in the room": objref(ALICE) in db.get_value(START_ROOM, "contents"),
            "account": server.store.account_by_login("alice")["obj"],
            "stored": server.store.load().name(ALICE),  # persisted to SQLite, not just memory
        }

    assert in_world(world, player) == {
        "parent": PLAYER,
        "owner": ALICE,
        "name": "Alice",
        "location": objref(START_ROOM),
        "in the room": True,
        "account": ALICE,
        "stored": "Alice",
    }
    # /api/me returns account metadata and initial zeroed quota usage.
    assert client.get("/api/me").json() == {
        "login": "Alice",
        "player": ALICE,
        "name": "Alice",
        "wizard": False,
        "grants": ["programmer"],  # default grant when default_grants is unset
        "quota": {
            "objects": {"used": 0, "limit": 100},
            "tasks": {"used": 0, "limit": 20},
            "schedules": {"used": 0, "limit": 10},
        },
        "identity": None,  # password account (no OIDC)
        "has_password": True,
        "passkeys": 0,  # no registered passkeys
        "consent": {"accepted_at": None, "terms_changed": False},  # no terms configured
        "status": "offline",  # not connected
    }


def test_signup_makes_the_new_objects_known_to_the_subscription_index(client, world):
    def subscribe_players(server):
        with server.db.writing_core():
            server.db.add_prop(PLAYER, "subscriptions", ["tick"], owner=WIZARD)
        return server._subscription_index()("tick")  # warm subscription index before signup

    assert in_world(world, subscribe_players) == [WIZARD, PLAYER]  # includes WIZARD as a player
    signup(client)
    assert in_world(world, lambda server: server._subscription_index()("tick")) == [WIZARD, PLAYER, ALICE]


def test_signup_refuses_a_login_taken_in_any_case(client, world):
    signup(client)
    reply = client.post("/api/signup", json={"login": "ALICE", "password": "another password"})
    assert (reply.status_code, reply.json()) == (409, {"error": "That login is taken."})
    assert in_world(world, lambda server: max(server.db.objects)) == ALICE  # Bob was not created


@pytest.mark.parametrize(
    "kwargs, status",
    [
        ({"json": {"login": "A", "password": PASSWORD}}, 400),
        ({"json": {"login": "Al ice", "password": PASSWORD}}, 400),
        ({"json": {"login": "Alice", "password": "short"}}, 400),
        ({"json": {"login": "Alice"}}, 400),
        ({"json": {"login": 7, "password": PASSWORD}}, 400),
        ({"json": ["Alice", PASSWORD]}, 400),
        ({"content": "{not json", "headers": {"content-type": "application/json"}}, 400),
        ({"data": {"login": "Alice", "password": PASSWORD}}, 415),  # form content-type rejected (CSRF)
        ({"json": {"login": "Alice", "password": "x" * 20000}}, 413),
    ],
)
def test_signup_refuses_what_will_not_do(client, world, kwargs, status):
    reply = client.post("/api/signup", **kwargs)
    assert reply.status_code == status
    assert isinstance(reply.json()["error"], str)
    assert in_world(world, lambda server: max(server.db.objects)) == ALICE - 1  # no player created
    assert client.get("/api/me").status_code == 401


def test_signup_with_accounts_in_a_store_of_their_own(runtime, tmp_path, clock):
    path = tmp_path / "world.sqlite"
    with Store(path) as store:
        store.save_db(core_world())
    stores = {}

    def make_server():  # run on world thread owning both stores
        stores["world"], stores["accounts"] = Store(path), Store(path)
        return Server(stores["world"].load(), runtime, stores["world"])

    world = FakeWorld(make_server)
    try:
        app = create_app(world, stores["accounts"], secret=SECRET, clock=clock)
        with TestClient(app) as client:
            assert signup(client)["player"] == ALICE
            assert client.get("/api/me").status_code == 200
        assert in_world(world, lambda server: stores["world"].account_by_login("alice")["obj"]) == ALICE
        assert in_world(world, lambda server: stores["accounts"].load().name(ALICE)) == "Alice"
    finally:
        in_world(world, lambda server: [s.close() for s in stores.values()])
        world.stop()


def test_signup_refuses_a_password_anyone_would_guess(client, world):
    for login, password, error in [
        ("Alice", "password123", "That password is too easy to guess. Choose another."),
        ("Alice", "QWERTYUIOP", "That password is too easy to guess. Choose another."),
        ("Alice", "zzzzzzzzzzzz", "That password is too easy to guess. Choose another."),
        ("Alice12345", "alice12345", "A password can't be the login. Choose another."),
    ]:
        reply = client.post("/api/signup", json={"login": login, "password": password})
        assert (reply.status_code, reply.json()) == (400, {"error": error})
    assert in_world(world, lambda server: max(server.db.objects)) == ALICE - 1  # no player created


def test_signup_keeps_the_worlds_password_rules_and_logging_in_does_not(client, world):
    assert client.get("/api/auth").json()["password_rules"] == {"min_length": 10, "classes": 0}
    signup(client, "Alice")  # passes initial loose password rules
    client.post("/api/logout")

    def stricter(server):  # tighten password rules
        server.db.set_meta("password_min_length", 16)
        server.db.set_meta("password_classes", 3)

    in_world(world, stricter)
    assert client.get("/api/auth").json()["password_rules"] == {"min_length": 16, "classes": 3}
    rule = "At least 16 characters, with 3 of: lowercase, uppercase, digits, symbols."
    for password in (PASSWORD, "Short, but 3!"):
        reply = client.post("/api/signup", json={"login": "Bob", "password": password})
        assert (reply.status_code, reply.json()) == (400, {"error": rule}), password
    assert signup(client, "Bob", "Correct horse battery staple")["player"] == BOB
    client.post("/api/logout")
    # Existing accounts can still log in with passwords created before stricter rules.
    reply = client.post("/api/login", json={"login": "Alice", "password": PASSWORD})
    assert reply.status_code == 200


def test_signup_refuses_a_name_no_player_may_have_or_another_has(client, world):
    for login in ("wizard", "Root", "me", "HERE", "sys"):
        reply = client.post("/api/signup", json={"login": login, "password": PASSWORD})
        assert reply.status_code == 400, login
        assert reply.json()["error"] == f"No player can be called {login}. It means something else."
    signup(client)
    in_world(world, lambda server: server.db.set_value(ALICE, "name", "Carol"))  # rename Alice to Carol
    reply = client.post("/api/signup", json={"login": "CAROL", "password": PASSWORD})
    assert (reply.status_code, reply.json()) == (
        409,
        {"error": "Another player has that name. Choose another login."},
    )
    assert in_world(world, lambda server: server.store.account_by_login("carol")) is None
    assert in_world(world, lambda server: max(server.db.objects)) == ALICE  # second Carol not created


def test_signup_refuses_a_name_taken_after_it_looked_and_makes_nothing(client, world):
    # Name collision occurring between pre-hash check and world-thread signup returns 409.
    signup(client)
    in_world(world, lambda server: server.db.set_value(ALICE, "name", "Carol"))
    gateway = client.app.state.gateway
    before = in_world(world, lambda server: server.db.next_id)
    for login, status in [("carol", 409), ("root", 400)]:
        with pytest.raises(Refusal) as refused:
            in_world(world, lambda server, login=login: gateway._signup(server, login, "scrypt$x"))
        assert refused.value.status == status
    assert in_world(world, lambda server: server.db.next_id) == before


def test_signup_refuses_a_name_too_like_another_players_and_says_whose(client, world):
    # Logins enforce player-name validation including confusable look-alikes (409 naming the conflict).
    signup(client, "lark")
    for login in ("Iark", "l_ark", "Iar_k", "IARK"):
        reply = client.post("/api/signup", json={"login": login, "password": PASSWORD})
        said = "That name looks like lark, another player. Choose another login."
        assert (reply.status_code, reply.json()) == (409, {"error": said}), login
    assert in_world(world, lambda server: max(server.db.objects)) == ALICE  # none created
    in_world(world, lambda server: server.db.set_value(ALICE, "name", "Ian"))  # rename Alice to Ian
    signup(client, "Lan")  # 'Lan' is not confusable with 'Ian'
    reply = client.post("/api/signup", json={"login": "I_an", "password": PASSWORD})
    like = "That name looks like Ian, another player. Choose another login."
    assert (reply.status_code, reply.json()["error"]) == (409, like)
    # Race condition with a look-alike name during hashing is also caught on the world thread.
    gateway = client.app.state.gateway
    before = in_world(world, lambda server: server.db.next_id)
    with pytest.raises(Refusal) as refused:
        in_world(world, lambda server: gateway._signup(server, "Ian_", "scrypt$x"))
    assert (refused.value.status, refused.value.text) == (
        409,
        "That name looks like Ian, another player. Choose another login.",
    )
    assert in_world(world, lambda server: server.db.next_id) == before


def test_signup_through_an_invite_another_process_spent_meanwhile_makes_no_account(client, world):
    gateway = client.app.state.gateway

    def spent_meanwhile(server):
        store = server.store
        made = invites.make(store, WIZARD, uses=1)
        store.use_invite = lambda *args: False  # simulate invite consumed concurrently
        try:
            gateway._signup(server, "Carol", "scrypt$x", made["code"])
        except Refusal as refused:
            return (
                refused.status,
                refused.text,
                store.account_by_login("carol"),
                store.invite_by_id(made["id"]),
            )
        finally:
            del store.use_invite

    status, text, account, invite = in_world(world, spent_meanwhile)
    assert (status, text, account) == (403, invites.SPENT, None)
    assert (invite["uses_left"], invite["used_by"]) == (1, [])  # invite untouched on world failure
    # Never leaves an orphan account without a matching player object.
    assert in_world(world, lambda server: server.db.name(ALICE)) == "Carol"


def test_signup_may_be_closed(world, clock):
    with make_client(world, clock, signup=False) as client:
        reply = client.post("/api/signup", json={"login": "Alice", "password": PASSWORD})
        assert (reply.status_code, reply.json()) == (
            403,
            {"error": "Sign-up is closed. Ask a wizard for an account."},
        )
        assert in_world(world, lambda server: max(server.db.objects)) == ALICE - 1
    with make_client(world, clock) as client:
        signup(client)
    with make_client(world, clock, signup=False) as client:  # login works when signup is closed
        reply = client.post("/api/login", json={"login": "alice", "password": PASSWORD})
        assert reply.status_code == 200


def test_logins_and_signups_from_one_address_are_limited(world, clock):
    with make_client(world, clock, attempts_per_minute=3) as client:
        signup(client)
        for _ in range(2):
            assert (
                client.post("/api/login", json={"login": "alice", "password": "wrong password"}).status_code
                == 401
            )
        for route in ("/api/login", "/api/signup"):
            reply = client.post(route, json={"login": "alice", "password": PASSWORD})
            assert reply.status_code == 429
            assert reply.json() == {
                "error": "Too many attempts to log in or sign up. Try again in 20 seconds."
            }
            assert reply.headers["retry-after"] == "20"
        clock.now += 20  # refill one attempt token
        assert client.post("/api/login", json={"login": "alice", "password": PASSWORD}).status_code == 200
        assert client.post("/api/login", json={"login": "alice", "password": PASSWORD}).status_code == 429
        # Without trust_proxy, spoofed X-Forwarded-For headers are ignored.
        spoofed = {"x-forwarded-for": "203.0.113.9"}
        reply = client.post("/api/login", json={"login": "alice", "password": PASSWORD}, headers=spoofed)
        assert reply.status_code == 429


def test_an_address_makes_three_accounts_a_day_but_those_an_invite_admits(world, clock):
    # Daily per-IP signup limit returns 429 on the 4th account; failed signups and invited signups do not
    # consume the daily quota.
    refusal = "Too many accounts were made from here today. Come back tomorrow or ask a wizard for an invite."
    with make_client(world, clock, trust_proxy=True) as client:

        def sign_up(login, address="203.0.113.9", **more):
            body = {"login": login, "password": PASSWORD, **more}
            return client.post("/api/signup", json=body, headers={"x-forwarded-for": address})

        assert sign_up("Ann").status_code == 201
        clock.now += 3600
        assert sign_up("Ann").status_code == 409  # rejected signup does not count
        assert sign_up("Bea").status_code == 201
        clock.now += 3600
        assert sign_up("Cat").status_code == 201
        clock.now += 3600
        reply = sign_up("Dee")
        assert (reply.status_code, reply.json()) == (429, {"error": refusal})
        assert reply.headers["retry-after"] == str(24 * 3600 - 3 * 3600)  # until oldest signup expires
        assert sign_up("Dee", "198.51.100.7").status_code == 201  # separate IP has its own quota
        made = in_world(world, lambda server: invites.make(server.store, WIZARD, uses=2))
        assert sign_up("Eve", invite=made["code"]).status_code == 201  # invite bypasses daily limit
        assert sign_up("Fay", invite=made["code"]).status_code == 201
        assert sign_up("Gus", invite="no such code").status_code == 403  # invalid invite is rejected
        assert sign_up("Gus").status_code == 429
        clock.now += 21 * 3600 - 1
        assert sign_up("Gus").status_code == 429
        clock.now += 1  # 24h after Ann's signup
        assert sign_up("Gus").status_code == 201
        assert sign_up("Hal").status_code == 429  # window still full with Bea, Cat, and Fay
        assert list(client.app.state.gateway._accounts) == ["198.51.100.7", "203.0.113.9"]
    # Logins do not count against accounts_per_day.
    with make_client(world, clock, accounts_per_day=1) as client:
        assert signup(client, "Ivy")["name"] == "Ivy"
        for _ in range(3):
            assert client.post("/api/login", json={"login": "ivy", "password": PASSWORD}).status_code == 200
        reply = client.post("/api/signup", json={"login": "Jo", "password": PASSWORD})
        assert (reply.status_code, reply.json()["error"]) == (429, refusal)


def test_the_addresses_whose_accounts_are_counted_are_bounded(world, clock):
    with make_client(world, clock, trust_proxy=True, tracked_addresses=2) as client:
        for i in range(4):
            headers = {"x-forwarded-for": f"203.0.113.{i}"}
            body = {"login": f"Ann{i}", "password": PASSWORD}
            assert client.post("/api/signup", json=body, headers=headers).status_code == 201
        assert list(client.app.state.gateway._accounts) == ["203.0.113.2", "203.0.113.3"]


def test_behind_a_trusted_proxy_the_address_is_the_one_it_adds(world, clock):
    with make_client(world, clock, attempts_per_minute=1, trust_proxy=True) as client:
        signup(client)  # uses peer address when header absent

        def login(chain):
            body = {"login": "alice", "password": PASSWORD}
            return client.post("/api/login", json=body, headers={"x-forwarded-for": chain}).status_code

        assert login("203.0.113.9") == 200
        assert login("203.0.113.9") == 429
        assert login("198.51.100.7, 203.0.113.9") == 429  # ignores client-prepended XFF entry
        assert login("203.0.113.9, 198.51.100.7") == 200
        gateway = client.app.state.gateway
        assert list(gateway._attempts) == ["testclient", "203.0.113.9", "198.51.100.7"]


def test_behind_a_proxy_that_names_the_client_in_a_header_the_address_is_that(world, clock):
    with make_client(world, clock, attempts_per_minute=1, client_ip_header="Fly-Client-IP") as client:
        signup(client)  # falls back to peer address

        def login(headers):
            body = {"login": "alice", "password": PASSWORD}
            return client.post("/api/login", json=body, headers=headers).status_code

        # Fly-Client-IP takes precedence over proxy-appended X-Forwarded-For entries.
        assert login({"fly-client-ip": "203.0.113.9", "x-forwarded-for": "203.0.113.9, 198.51.100.1"}) == 200
        assert login({"fly-client-ip": "203.0.113.9"}) == 429
        assert (
            login({"fly-client-ip": "198.51.100.7", "x-forwarded-for": "198.51.100.7, 198.51.100.1"}) == 200
        )
        gateway = client.app.state.gateway
        assert list(gateway._attempts) == ["testclient", "203.0.113.9", "198.51.100.7"]


def test_the_addresses_counted_are_bounded(world, clock):
    with make_client(world, clock, trust_proxy=True, tracked_addresses=2) as client:
        for i in range(5):
            headers = {"x-forwarded-for": f"203.0.113.{i}"}
            client.post("/api/login", json={"login": "alice", "password": PASSWORD}, headers=headers)
        assert list(client.app.state.gateway._attempts) == ["203.0.113.3", "203.0.113.4"]


def test_websocket_handshakes_from_one_address_are_limited_with_a_count_of_their_own(world, clock):
    with make_client(world, clock, handshakes_per_minute=3, attempts_per_minute=3) as client:
        signup(client)  # signup uses auth bucket, not WS bucket
        with connected(client):
            pass
        with pytest.raises(WebSocketDisconnect) as refused:  # rejected origin still consumes handshake quota
            with client.websocket_connect("/ws", headers={"origin": "https://evil.example"}):
                pass
        assert refused.value.code == 1008
        with connected(client):
            pass
        # Exceeding handshake limit returns HTTP 429 with Retry-After before upgrading.
        with pytest.raises(WebSocketDenialResponse) as denied:
            with client.websocket_connect("/ws"):
                pass
        assert denied.value.status_code == 429 and denied.value.headers["retry-after"] == "20"
        assert denied.value.json() == {"error": "Too many connections. Try again in 20 seconds."}
        assert world.log == [("connect", ALICE), ("disconnect", ALICE)] * 2  # denied handshakes skip world
        # Login attempts use a separate rate-limit bucket.
        assert client.post("/api/login", json={"login": "alice", "password": PASSWORD}).status_code == 200
        clock.now += 20  # refill one handshake token
        with connected(client):
            pass
        with pytest.raises(WebSocketDenialResponse):
            with client.websocket_connect("/ws"):
                pass
        # Without trust_proxy, spoofed X-Forwarded-For headers are ignored.
        with pytest.raises(WebSocketDenialResponse):
            with client.websocket_connect("/ws", headers={"x-forwarded-for": "203.0.113.9"}):
                pass
        assert list(client.app.state.gateway._handshakes) == ["testclient"]


def test_behind_a_trusted_proxy_a_handshakes_address_is_the_one_it_adds(world, clock):
    with make_client(world, clock, handshakes_per_minute=1, trust_proxy=True) as client:
        signup(client)

        def handshake(chain: str) -> int:
            try:
                with connected(client, headers={"x-forwarded-for": chain}):
                    return 101
            except WebSocketDenialResponse as denied:
                return denied.status_code

        assert handshake("203.0.113.9") == 101
        assert handshake("203.0.113.9") == 429
        assert handshake("198.51.100.7, 203.0.113.9") == 429  # ignores client-prepended XFF entry
        assert handshake("203.0.113.9, 198.51.100.7") == 101
        assert list(client.app.state.gateway._handshakes) == ["203.0.113.9", "198.51.100.7"]
    with make_client(world, clock, handshakes_per_minute=1, client_ip_header="Fly-Client-IP") as client:
        signup(client, "Bob")
        headers = {"fly-client-ip": "203.0.113.9", "x-forwarded-for": "203.0.113.9, 198.51.100.1"}
        with connected(client, "Bob", BOB, headers=headers):
            pass
        with pytest.raises(WebSocketDenialResponse):
            with client.websocket_connect("/ws", headers={"fly-client-ip": "203.0.113.9"}):
                pass
        with connected(client, "Bob", BOB, headers={"fly-client-ip": "198.51.100.7"}):
            pass


async def test_a_server_that_cannot_deny_a_handshake_with_a_response_closes_it():
    sent = []

    async def receive():
        return {"type": "websocket.connect"}

    async def send(message):
        sent.append(message)

    socket = WebSocket({"type": "websocket", "path": "/ws", "headers": [], "extensions": {}}, receive, send)
    await _deny(socket, Refusal(429, "Too many.", {"Retry-After": "20"}))
    assert sent == [{"type": "websocket.close", "code": 1013, "reason": ""}]


def test_a_session_lasts_as_long_as_the_limits_say(world, clock):
    with make_client(world, clock, session_max_age=3600) as client:
        reply = client.post("/api/signup", json={"login": "Alice", "password": PASSWORD})
        assert "max-age=3600" in reply.headers["set-cookie"].lower()


def test_login_sets_the_session(client, world, clock):
    me = signup(client)
    with make_client(world, clock) as other:
        assert other.get("/api/me").status_code == 401
        for login, password in [("alice", "wrong password"), ("nobody", PASSWORD)]:
            reply = other.post("/api/login", json={"login": login, "password": password})
            assert (reply.status_code, reply.json()) == (401, {"error": "Wrong login or password."})
            assert other.get("/api/me").status_code == 401
        reply = other.post("/api/login", json={"login": "  aLiCe ", "password": PASSWORD})
        assert (reply.status_code, reply.json()) == (200, me)
        assert {k: v for k, v in other.get("/api/me").json().items() if k in me} == me


def test_logout_ends_the_session(client):
    signup(client)
    reply = client.post("/api/logout")
    assert (reply.status_code, reply.json()) == (200, {})
    assert client.get("/api/me").status_code == 401


def test_me_without_a_session_is_refused(client):
    reply = client.get("/api/me")
    assert (reply.status_code, reply.json()) == (401, {"error": "Not logged in."})
    assert reply.headers["cache-control"] == "no-store"


def test_a_session_signed_with_another_secret_is_refused(world, clock):
    with make_client(world, clock) as client:
        signup(client)
        cookie = client.cookies["moot_session"]
    with make_client(world, clock, secret="another secret") as other:
        other.cookies["moot_session"] = cookie
        assert other.get("/api/me").status_code == 401


def test_a_session_for_another_worlds_account_is_refused(make_world, clock):
    # Sessions from another world fail even if both worlds share account ID 1 and secret.
    first, second = make_world(), make_world()
    with make_client(first, clock) as client:
        signup(client, "Alice")
        cookie = client.cookies["moot_session"]
    with make_client(second, clock) as other:
        signup(other, "Mallory")
        other.cookies.clear()
        other.cookies["moot_session"] = cookie
        assert other.get("/api/me").status_code == 401
        with pytest.raises(WebSocketDisconnect):
            with other.websocket_connect("/ws"):
                pass


def test_a_busy_world_is_reported_as_unavailable(world, clock):
    with make_client(world, clock, world_timeout=0.05) as client:
        signup(client)
        release = threading.Event()
        world.call(lambda server: release.wait(10))  # block world thread to trigger timeout
        try:
            reply = client.get("/api/me")
            assert reply.status_code == 503
            assert reply.json() == {"error": "The world is busy. Try again in a moment."}
            with pytest.raises(WebSocketDisconnect) as refused:
                with client.websocket_connect("/ws"):
                    pass
            assert refused.value.code == 1013
        finally:
            release.set()
        assert client.get("/api/me").status_code == 200


# -- the WebSocket ----------------------------------------------------------------


def test_the_websocket_is_refused_without_a_session(client, world):
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("/ws"):
            pass
    assert refused.value.code == 1008
    assert world.log == [] and world.subscribers == {}


def test_the_websocket_is_refused_from_another_origin(client, world):
    signup(client)
    proxied = {"x-forwarded-host": "moot.example"}  # proxy-rewritten Host via X-Forwarded-Host
    for headers in [{"origin": "https://evil.example"}, {"origin": "https://evil.example", **proxied}]:
        with pytest.raises(WebSocketDisconnect) as refused:
            with client.websocket_connect("/ws", headers=headers):
                pass
        assert refused.value.code == 1008
    assert world.log == []
    for headers in [{"origin": "http://testserver"}, {"origin": "https://moot.example", **proxied}]:
        with connected(client, headers=headers):
            pass


def test_the_websocket_is_accepted_with_a_session(client, world):
    signup(client)
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json() == {"type": "system", "text": f"Connected as Alice (#{ALICE})."}
        assert world.log == [("connect", ALICE)]
        assert len(world.subscribers[ALICE]) == 1


def test_a_command_reaches_the_world_as_the_sessions_player(client, world, clock):
    signup(client)
    with make_client(world, clock) as other:
        signup(other, "Bob")
        with connected(client) as alice, connected(other, "Bob", BOB) as bob:
            alice.send_json(command("look"))
            bob.send_json(command("say hi"))
            alice.send_json(command("  give rock to Bob  "))
            world.wait_for(lambda: len(world.submits) == 3)
    assert sorted(world.submits) == [(ALICE, "  give rock to Bob  "), (ALICE, "look"), (BOB, "say hi")]
    assert [line for player, line in world.submits if player == ALICE] == ["look", "  give rock to Bob  "]


def test_events_pushed_to_the_subscriber_arrive_as_json(client, world):
    signup(client)
    events = [
        {"type": "text", "text": "The First Room"},
        {"type": "error", "text": 'Traceback (most recent call last):\n  File "<look>", line 2'},
        {"type": "system", "text": "The world will restart in a minute."},
        {"type": "text", "text": 'café — "quoted" <b>not markup</b>'},
    ]
    with connected(client) as ws:
        for event in events:
            assert world.push(ALICE, event) == 1
        assert [ws.receive_json() for _ in events] == events
        assert world.push(BOB, {"type": "text", "text": "not for Alice"}) == 0


def test_a_pages_first_socket_takes_the_player_and_closes_the_one_open_as_replaced(client, world):
    signup(client)
    gateway = client.app.state.gateway
    with connected(client, path="/ws?page=one&fresh=1") as first:
        with connected(client, path="/ws?page=two&fresh=1") as second:
            replaced(first)  # notified and closed with code 4004
            world.wait_for(lambda: len(world.subscribers.get(ALICE, ())) == 1)  # old subscriber removed
            assert world.push(ALICE, {"type": "text", "text": "hello"}) == 1
            assert second.receive_json() == {"type": "text", "text": "hello"}
            [conn] = gateway.connections[ALICE]
            assert world.holding[ALICE] == (conn.key, "two")
            # First socket's disconnect does not drop the player because the second socket took over.
            assert world.log == [("connect", ALICE), ("connect", ALICE), ("disconnect", ALICE)]
            assert world.left == []
            assert [(page, take) for _, _, page, take in world.attached] == [("one", True), ("two", True)]


def test_another_pages_socket_is_refused_as_replaced_and_one_that_takes_over_takes_the_player(client, world):
    signup(client)
    gateway = client.app.state.gateway
    with connected(client, path="/ws?page=one&fresh=1") as first:
        # Reconnecting from a superseded page without takeover=1 is rejected before greeting.
        with client.websocket_connect("/ws?page=two") as back:
            replaced(back)
        assert world.attached[-1][2:] == ("two", False) and world.log == [("connect", ALICE)]
        assert world.push(ALICE, {"type": "text", "text": "still yours"}) == 1
        assert first.receive_json() == {"type": "text", "text": "still yours"}
        # Reconnecting with takeover=1 reclaims the session and replaces the active socket.
        with connected(client, path="/ws?page=two&takeover=1") as taken:
            replaced(first)
            world.wait_for(lambda: len(world.subscribers.get(ALICE, ())) == 1)
            assert world.push(ALICE, {"type": "text", "text": "here now"}) == 1
            assert taken.receive_json() == {"type": "text", "text": "here now"}
            assert world.holding[ALICE][1] == "two" and world.attached[-1][2:] == ("two", True)
            assert len(gateway.connections[ALICE]) == 1
    # Invalid page IDs (over 64 chars or non-[A-Za-z0-9_-]) are ignored.
    for page in ["a" * 65, "two%20pages", "%3Cb%3E"]:
        with connected(client, path=f"/ws?page={page}&fresh=1"):
            assert world.attached[-1][2] is None


def test_two_first_sockets_at_once_leave_the_later_greeting_connected(client, world, monkeypatch):
    # If a second socket takes over while the first is awaiting greeting, the first closes as replaced.
    signup(client)
    gateway = client.app.state.gateway
    greeting, on_world = gateway._greeting, gateway.on_world

    def tagged(player, key, page, take):
        fn = greeting(player, key, page, take)
        fn.page = page
        return fn

    async def slow(fn):
        result = await on_world(fn)
        while getattr(fn, "page", None) == "one" and not gateway.connections.get(ALICE):
            await asyncio.sleep(0.01)  # let second socket claim the player
        return result

    monkeypatch.setattr(gateway, "_greeting", tagged)
    monkeypatch.setattr(gateway, "on_world", slow)
    first: list = []

    def open_first():
        with client.websocket_connect("/ws?page=one&fresh=1") as ws:
            first.append(ws.receive_json())
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            first.append(closed.value.code)

    opening = threading.Thread(target=open_first)
    opening.start()
    world.wait_for(lambda: len(world.attached) == 1)  # wait for first greeting to complete
    with connected(client, path="/ws?page=two&fresh=1") as second:
        opening.join(10)
        assert first == [{"type": "system", "text": ELSEWHERE}, REPLACED]  # closed before greeting
        [conn] = gateway.connections[ALICE]
        assert world.holds(ALICE, conn.key) and world.holding[ALICE][1] == "two"
        assert world.push(ALICE, {"type": "text", "text": "one of us"}) == 1
        assert second.receive_json() == {"type": "text", "text": "one of us"}


def test_disconnecting_unsubscribes(client, world):
    signup(client)
    with connected(client):
        assert world.push(ALICE, {"type": "text", "text": "one"}) == 1
    assert world.subscribers == {}
    assert world.log == [("connect", ALICE), ("disconnect", ALICE)]
    assert world.push(ALICE, {"type": "text", "text": "two"}) == 0


def test_commands_are_rate_limited(world, clock):
    dropped = {
        "type": "error",
        "text": "That command was dropped. You can send 2 a second.",
    }
    with make_client(world, clock, burst=3, commands_per_second=2) as client:
        signup(client)
        with connected(client) as ws:
            for i in range(5):
                ws.send_json(command(f"c{i}"))
            assert [ws.receive_json(), ws.receive_json()] == [dropped, dropped]
            assert world.submits == [(ALICE, "c0"), (ALICE, "c1"), (ALICE, "c2")]
            clock.now += 1.0  # refill two command tokens
            for i in range(5, 8):
                ws.send_json(command(f"c{i}"))
            assert ws.receive_json() == dropped
            assert world.submits[3:] == [(ALICE, "c5"), (ALICE, "c6")]


def test_a_line_over_the_cap_is_refused(world, clock):
    with make_client(world, clock, max_line=10) as client:
        signup(client)
        with connected(client) as ws:
            ws.send_json(command("x" * 11))
            assert ws.receive_json() == {
                "type": "error",
                "text": "That line is too long. The most is 10 characters.",
            }
            ws.send_json(command("y" * 10))
            world.wait_for(lambda: world.submits == [(ALICE, "y" * 10)])


NOT_A_COMMAND = 'Send commands as {"type": "command", "line": "..."}.'


@pytest.mark.parametrize(
    "send, error",
    [
        (lambda ws: ws.send_text("look"), "That message is not JSON."),
        (lambda ws: ws.send_json({"type": "chat", "line": "hi"}), NOT_A_COMMAND),
        (lambda ws: ws.send_json(["command", "look"]), NOT_A_COMMAND),
        (lambda ws: ws.send_json({"type": "command", "line": 3}), "A command's line is a string."),
        (lambda ws: ws.send_json(command("look\nsay hi")), "Send one line at a time."),
        (lambda ws: ws.send_bytes(b'{"type": "command", "line": "look"}'), "Send commands as text messages."),
    ],
)
def test_a_message_that_is_not_a_command_is_answered_and_the_connection_kept(client, world, send, error):
    signup(client)
    with connected(client) as ws:
        send(ws)
        assert ws.receive_json() == {"type": "error", "text": error}
        ws.send_json(command("look"))
        world.wait_for(lambda: world.submits == [(ALICE, "look")])


def test_logging_out_closes_the_connection_if_that_session_has_it(client, world):
    signup(client)
    with TestClient(client.app) as other:  # second HTTP session on same gateway
        other.post("/api/login", json={"login": "alice", "password": PASSWORD})
        with connected(other) as elsewhere:
            # Logging out a session without a socket leaves other sessions' sockets open, but ends grace.
            client.post("/api/logout")
            world.wait_for(lambda: world.left == [ALICE])
            assert world.push(ALICE, {"type": "text", "text": "still here"}) == 1
            assert elsewhere.receive_json() == {"type": "text", "text": "still here"}
            other.post("/api/logout")
            assert elsewhere.receive_json() == {"type": "system", "text": "You are logged out."}
            with pytest.raises(WebSocketDisconnect) as closed:
                elsewhere.receive_json()
            assert closed.value.code == 4000
    world.wait_for(lambda: world.subscribers == {})
    assert world.left == [ALICE, ALICE]


def test_a_disconnect_from_the_world_closes_the_connection_and_goes_no_further(client, world):
    signup(client)
    for event, code in [
        ({"type": "disconnect", "text": "Wizard disconnected you.", "ended": False}, 4002),
        ({"type": "disconnect", "text": "Your account is disabled.", "ended": True}, 4000),
    ]:
        with connected(client) as ws:
            assert world.push(ALICE, event) == 1
            assert ws.receive_json() == {"type": "system", "text": event["text"]}  # forwarded as system text
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == code
    assert client.get("/api/me").status_code == 200  # world disconnect keeps HTTP session


# -- WebSocket close codes and grace resumption -------------------------------------


def test_a_connection_closed_with_no_code_is_lost_and_one_closed_leaving_is_not(client, world):
    signup(client)
    gateway = client.app.state.gateway
    # Only LEAVING (4001) marks an intentional disconnect; 1000/1001/1005/1006/4000 enter grace.
    codes = [1000, 1001, 1005, 1006, LEAVING, 4000]
    for code in codes:
        with connected(client) as ws:
            close(ws, code, gateway)
    assert world.lost == [True, True, True, True, False, True]
    assert world.log == [("connect", ALICE), ("disconnect", ALICE)] * len(codes)
    assert world.left == []  # gateway did not call leave() separately


def test_a_connection_the_gateway_closes_on_purpose_is_its_player_leaving(client, world):
    signup(client)
    quit = {"type": "disconnect", "text": "Goodbye.", "ended": False, "quit": True}
    boot = {"type": "disconnect", "text": "Wizard disconnected you.", "ended": False}
    ended = {"type": "disconnect", "text": "Your account is disabled.", "ended": True}
    for event in [quit, boot, ended]:
        with connected(client) as ws:
            world.push(ALICE, event)
            assert ws.receive_json() == {"type": "system", "text": event["text"]}
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
    with connected(client) as ws:
        client.post("/api/logout")
        assert ws.receive_json() == {"type": "system", "text": "You are logged out."}
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 4000
    world.wait_for(lambda: len(world.lost) == 4)
    assert world.lost == [False] * 4
    assert world.left == [ALICE]  # logout notifies world to end any active grace


def test_a_logout_or_a_boot_ends_the_grace_of_a_player_with_no_connection_open(client, world, clock):
    signup(client)
    gateway = client.app.state.gateway
    account = in_world(world, lambda server: server.store.account_by_login("alice"))
    gateway.close_sessions(account["id"], "Nobody has connected yet.")
    assert world.left == []  # no leave() for players who never connected
    with connected(client) as ws:
        close(ws, 1006, gateway)  # abrupt close enters grace with no open socket
    gateway.close_sessions(account["id"], "Wizard disconnected you.", code=4002)
    gateway.close_sessions(account["id"], "The password has changed.", but="this session")  # exclude current
    assert client.post("/api/logout").status_code == 200
    assert world.left == [ALICE, ALICE]
    assert client.post("/api/logout").status_code == 200  # logout without session is a no-op
    assert world.left == [ALICE, ALICE]


def test_a_connection_that_resumes_a_grace_is_told_so_and_what_was_kept_not_the_greeting(client, world):
    signup(client)
    in_world(world, lambda server: server.db.set_meta("motd", "Hello, all."))  # sent on fresh connect only
    kept = [
        {"type": "text", "text": "Bob pages you: are you there?"},
        {"type": "room", "id": START_ROOM, "name": "The First Room"},
    ]
    world.graces[ALICE] = Resumption(kept, 3)
    with client.websocket_connect("/ws?page=mine") as ws:
        assert ws.receive_json() == {"type": "resumed", "missed": 2, "dropped": 3}
        assert [ws.receive_json() for _ in kept] == kept
        assert world.push(ALICE, {"type": "text", "text": "and now"}) == 1
        assert ws.receive_json() == {"type": "text", "text": "and now"}  # skips greeting and MOTD
        [(player, key, page, take)] = world.attached
        [conns] = client.app.state.gateway.connections.values()
        assert player == ALICE and [conn.key for conn in conns] == [key]  # preserved connection key
        assert page == "mine" and not take  # take=False lets world skip room unless events dropped
    # After closing cleanly, the next connection gets a full greeting and MOTD.
    with connected(client) as ws:
        assert ws.receive_json() == {"type": "system", "kind": "motd", "text": "Hello, all."}


def test_a_pages_first_connection_resuming_a_grace_is_greeted_too_and_shown_the_room(client, world):
    # Reconnecting with fresh=1 sends greeting, missed events, and forces room refresh.
    signup(client)
    in_world(world, lambda server: server.db.set_meta("motd", "Hello, all."))
    kept = [{"type": "text", "text": "Bob pages you: are you there?"}]
    world.graces[ALICE] = Resumption(kept, 0)
    with connected(client, path="/ws?fresh=1") as ws:  # receives greeting first
        assert ws.receive_json() == {"type": "system", "kind": "motd", "text": "Hello, all."}
        assert ws.receive_json() == {"type": "resumed", "missed": 1, "dropped": 0}
        assert ws.receive_json() == kept[0]
    [(_player, _key, _page, take)] = world.attached
    assert take  # take=True requests room card even with 0 drops
    with connected(client, path="/ws?fresh=1") as ws:  # outside grace, behaves like a normal connect
        assert ws.receive_json() == {"type": "system", "kind": "motd", "text": "Hello, all."}


def test_a_pages_socket_back_while_its_last_is_open_takes_its_place_told_nothing_missed(client, world):
    # Same page opening a new socket before the old socket's close arrives resumes without greeting.
    signup(client)
    gateway = client.app.state.gateway
    in_world(world, lambda server: server.db.set_meta("motd", "Hello, all."))
    motd = {"type": "system", "kind": "motd", "text": "Hello, all."}
    with connected(client, path="/ws?page=mine&fresh=1") as first:  # initial socket for page
        assert first.receive_json() == motd
        with client.websocket_connect("/ws?page=mine") as back:  # reconnect on same page
            assert back.receive_json() == {"type": "resumed", "missed": 0, "dropped": 0}
            replaced(first)  # supersedes previous socket
            world.wait_for(lambda: len(world.subscribers.get(ALICE, ())) == 1)
            assert world.push(ALICE, {"type": "text", "text": "and now"}) == 1
            assert back.receive_json() == {"type": "text", "text": "and now"}  # no greeting or MOTD
            [conn] = gateway.connections[ALICE]
            assert world.holding[ALICE] == (conn.key, "mine") and world.attached[-1][2:] == ("mine", False)
    # Same page resumes during grace; after grace expires, any page gets a fresh greeting.
    with connected(client, path="/ws?page=mine&fresh=1") as ws:
        assert ws.receive_json() == motd
        close(ws, 1006, gateway)
    assert world.holding[ALICE][1] == "mine"
    with client.websocket_connect("/ws?page=mine") as back:
        assert back.receive_json() == {"type": "resumed", "missed": 0, "dropped": 0}
        close(back, 1006, gateway)
    world.leave(ALICE)  # expire grace period
    with connected(client, path="/ws?page=other") as ws:  # no active owner, so fresh connect succeeds
        assert ws.receive_json() == motd


def test_a_greeting_the_world_was_too_slow_for_is_a_connection_lost(world, clock, monkeypatch):
    with make_client(world, clock, world_timeout=0.05) as client:
        signup(client)
        gateway = client.app.state.gateway
        slow = lambda player, key, page, take: lambda server: time.sleep(0.3) or (True, False, [])  # noqa: E731
        monkeypatch.setattr(gateway, "_greeting", slow)
        with pytest.raises(WebSocketDisconnect) as refused:
            with client.websocket_connect("/ws"):
                pass
        assert refused.value.code == 1013
        # A socket closed mid-greeting notifies the world as a lost disconnect.
        assert world.log == [("disconnect", ALICE)] and world.lost == [True]


def test_a_disabled_account_logs_in_no_more_and_its_sessions_end(client, world, clock):
    signup(client)
    account = in_world(world, lambda server: server.store.account_by_login("alice"))
    in_world(world, lambda server: server.store.set_disabled(account["id"], ""))
    assert client.get("/api/me").status_code == 401
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("/ws"):
            pass
    assert refused.value.code == 1008
    with make_client(world, clock) as other:
        reply = other.post("/api/login", json={"login": "alice", "password": PASSWORD})
        assert (reply.status_code, reply.json()) == (403, {"error": "This account is disabled."})
        reply = other.post("/api/login", json={"login": "alice", "password": "wrong password"})
        assert (reply.status_code, reply.json()) == (401, {"error": "Wrong login or password."})
        in_world(world, lambda server: server.store.set_disabled(account["id"], None))
        assert other.post("/api/login", json={"login": "alice", "password": PASSWORD}).status_code == 200
    assert client.get("/api/me").status_code == 200  # session works again once re-enabled


def test_the_admins_settings_may_be_as_large_as_the_terms(world, clock):
    with make_client(world, clock, max_settings_body=1024) as client:
        signup(client)
        in_world(world, lambda server: server.db.set_wizard(ALICE, True))
        assert client.put("/api/admin/settings", json={"terms": "x" * 900}).status_code == 200
        assert client.put("/api/admin/settings", json={"terms": "x" * 1100}).status_code == 413


async def test_a_connection_too_far_behind_is_closed():
    class Socket:  # stub socket; test inspects the send queue directly
        pass

    gateway = Gateway(world=None, store=None, limits=Limits(max_queued=2), clock=Clock())
    conn = Connection(gateway, Socket(), {"obj": ALICE, "name": "Alice"})
    events = [{"type": "text", "text": str(i)} for i in range(4)]
    for event in events:
        conn.put(event)
    queued = [conn.queue.get_nowait() for _ in range(conn.queue.qsize())]
    assert queued == [
        *events[:2],
        {"type": "system", "text": "You are disconnected because too much output was waiting."},
        _Close(4003),  # slow-client close code (distinct from 4001 LEAVING)
    ]
    assert not conn.leaving  # slow disconnect enters grace so client can resume
