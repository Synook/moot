"""HTTP tests for WebAuthn passkey registration, login, passwordless signup, and error handling."""

from __future__ import annotations

import logging

import pytest
from authenticator import Authenticator, b64, unb64
from fakeprovider import FakeProvider
from fakeworld import FakeWorld
from starlette.testclient import TestClient

from moot.core import build_world, make_player
from moot.core.world import player_named
from moot.gateway import Limits, create_app, oidc, passkeys, signin
from moot.gateway import app as gateway
from moot.gateway.app import SIGNUP_CLOSED
from moot.gateway.passkeys import (
    CHALLENGE_SECONDS,
    LAST_WAY,
    MAX_NAME,
    MAX_PASSKEYS,
    NO_ADDRESS,
    TOO_MANY,
    relying_party,
)
from moot.gateway.signin import REMOVE_LAST
from moot.world import DB, Server, Store, invites

SECRET = "a secret for tests"
PASSWORD = "correct horse battery staple"
PUBLIC_URL = "https://moot.example"
ORIGIN = PUBLIC_URL  # expected WebAuthn origin matching public_url
RP_ID = "moot.example"
LOCAL = "http://localhost:5173"  # local dev origin when public_url is unset
_CORE = DB()
build_world(_CORE)
ALICE = _CORE.next_id  # first signup player ID
BOB = ALICE + 1


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make_world(runtime, public_url: str | None = PUBLIC_URL) -> FakeWorld:
    def make_server():
        store = Store(":memory:")
        db = DB()
        build_world(db)
        if public_url is not None:
            db.set_meta("public_url", public_url)  # configure world public_url
        store.save_db(db)
        return Server(db, runtime, store)

    return FakeWorld(make_server)


@pytest.fixture
def world(runtime):
    world = make_world(runtime)
    yield world
    world.call(lambda server: server.store.close()).result()
    world.stop()


@pytest.fixture
def clock():
    return Clock()


def make_app(world, clock, *, attempts_per_minute=100, provider=None):
    return create_app(
        world,
        world.server.store,
        secret=SECRET,
        limits=Limits(attempts_per_minute=attempts_per_minute),
        clock=clock,
        oidc=provider,
    )


@pytest.fixture
def app(world, clock):
    return make_app(world, clock)


@pytest.fixture
def client(app):
    with TestClient(app) as client:
        yield client


@pytest.fixture
def warnings(caplog):
    caplog.set_level(logging.WARNING, logger="moot.gateway")
    return caplog


def in_world(world, fn):
    return world.call(fn).result()


def signup(client, login="Alice") -> dict:
    reply = client.post("/api/signup", json={"login": login, "password": PASSWORD})
    assert reply.status_code == 201, reply.text
    return reply.json()


def register_options(client, **kwargs) -> dict:
    reply = client.post("/api/passkeys/register/options", **kwargs)
    assert reply.status_code == 200, reply.text
    return reply.json()["options"]


def register(client, key: Authenticator, name="My phone", origin=ORIGIN, **kwargs):
    """Complete a passkey registration ceremony with ``key`` at ``origin`` and return the HTTP response."""
    options = register_options(client, **kwargs)
    return client.post(
        "/api/passkeys/register", json={"name": name, "credential": key.create(options, origin)}, **kwargs
    )


def login_options(client, login: str | None = None, **kwargs) -> dict:
    body = {} if login is None else {"login": login}
    reply = client.post("/api/passkeys/login/options", json=body, **kwargs)
    assert reply.status_code == 200, reply.text
    return reply.json()["options"]


def sign_in(client, key: Authenticator, login: str | None = None, origin=ORIGIN, **kwargs):
    """Complete a passkey login ceremony with ``key`` at ``origin`` and return the HTTP response."""
    options = login_options(client, login)
    return client.post("/api/passkeys/login", json={"credential": key.get(options, origin, **kwargs)})


def stored(world, account_id=1) -> list[dict]:
    return in_world(world, lambda server: server.store.passkeys_for(account_id))


# -- passkey registration -----------------------------------------------------------


def test_a_player_registers_a_passkey_and_lists_it(client, world):
    signup(client)
    assert client.get("/api/auth").json()["passkeys"] is True  # enabled because public_url is HTTPS
    assert client.get("/api/me").json()["passkeys"] == 0
    options = register_options(client)
    assert options["rp"] == {"id": RP_ID, "name": "Moot"}
    assert options["user"]["name"] == options["user"]["displayName"] == "Alice"  # matches login
    assert len(unb64(options["user"]["id"])) == 32  # opaque 32-byte random user handle
    assert len(unb64(options["challenge"])) == 64
    assert [p["alg"] for p in options["pubKeyCredParams"]] == [-8, -7, -257]  # EdDSA, ES256, RS256
    assert options["authenticatorSelection"] == {
        "residentKey": "required",  # require discoverable credential for usernameless login
        "requireResidentKey": True,
        "userVerification": "preferred",
    }
    assert (options["attestation"], options["timeout"], options["excludeCredentials"]) == (
        "none",
        300_000,
        [],
    )
    key = Authenticator()
    credential = key.create(options, ORIGIN)
    reply = client.post("/api/passkeys/register", json={"name": "  My   phone ", "credential": credential})
    assert reply.status_code == 201, reply.text
    made = reply.json()
    assert made == {
        "id": made["id"],
        "name": "My phone",  # collapsed whitespace
        "created_at": made["created_at"],
        "last_used": None,  # unused so far
        "transports": ["hybrid", "internal"],  # filtered to valid WebAuthn transport names
    }
    assert isinstance(made["created_at"], float)
    assert client.get("/api/passkeys").json() == [made]
    assert client.get("/api/me").json()["passkeys"] == 1
    [row] = stored(world)
    assert (row["credential_id"], row["sign_count"], row["account"]) == (key.credential_id, 0, 1)
    # Reuses the account's user handle and lists existing credentials in excludeCredentials.
    again = register_options(client)
    assert again["user"]["id"] == options["user"]["id"] and again["challenge"] != options["challenge"]
    assert again["excludeCredentials"] == [
        {"id": b64(key.credential_id), "type": "public-key", "transports": ["hybrid", "internal"]}
    ]
    reply = client.post(
        "/api/passkeys/register", json={"name": "Again", "credential": key.create(again, ORIGIN)}
    )
    assert (reply.status_code, reply.json()) == (409, {"error": "This passkey is already added here."})
    # Blank passkey names default to 'Passkey'.
    other = register_options(client)
    reply = client.post("/api/passkeys/register", json={"credential": Authenticator().create(other, ORIGIN)})
    assert (reply.status_code, reply.json()["name"]) == (201, "Passkey")
    assert [p["name"] for p in client.get("/api/passkeys").json()] == ["My phone", "Passkey"]  # oldest first


def test_a_passkeys_name_is_short_and_plain(client):
    signup(client)
    for name in ("x" * (MAX_NAME + 1), "bad\x07name", 7, ["phone"]):
        reply = register(client, Authenticator(), name=name)
        assert reply.status_code == 400, name
        assert reply.json() == {
            "error": "A passkey's name is up to 60 characters, with no control characters."
        }
    assert register(client, Authenticator(), name="x" * MAX_NAME).status_code == 201


def test_registering_needs_a_session_and_the_options_first(app, client, clock):
    anyone = TestClient(app)
    for method, path in [
        ("POST", "/api/passkeys/register/options"),
        ("POST", "/api/passkeys/register"),
        ("GET", "/api/passkeys"),
        ("DELETE", "/api/passkeys/1"),
    ]:
        assert anyone.request(method, path, json={}).status_code == 401, path
    signup(client)
    key = Authenticator()
    options = register_options(client)
    credential = key.create(options, ORIGIN)
    for body in (
        {"credential": "not one"},
        {"name": "x"},
        {"name": "x", "credential": credential, "extra": 1},
    ):
        assert client.post("/api/passkeys/register", json=body).status_code == 400, body
    # Validation errors leave the pending challenge intact; once used, the challenge cannot be reused.
    reply = client.post("/api/passkeys/register", json={"name": "x", "credential": credential})
    assert reply.status_code == 201
    reply = client.post("/api/passkeys/register", json={"name": "x", "credential": credential})
    assert (
        reply.status_code == 400
        and reply.json()["error"]
        == "Adding the passkey took too long. Start again and finish within 5 minutes."
    )
    # Registration challenges expire after 5 minutes.
    options = register_options(client)
    clock.now += CHALLENGE_SECONDS + 1
    credential = Authenticator().create(options, ORIGIN)
    reply = client.post("/api/passkeys/register", json={"name": "x", "credential": credential})
    assert reply.status_code == 400 and "within 5 minutes" in reply.json()["error"]
    assert client.post("/api/passkeys/register/options", json={"what": 1}).status_code == 400
    assert len(client.get("/api/passkeys").json()) == 1


def test_an_account_has_twenty_passkeys_at_most(client, world):
    signup(client)

    def many(server):
        for n in range(MAX_PASSKEYS):
            server.store.create_passkey(1, bytes([n]), b"key", sign_count=0, transports=[], name=f"#{n}")

    in_world(world, many)
    reply = client.post("/api/passkeys/register/options")
    assert (reply.status_code, reply.json()) == (409, {"error": TOO_MANY})


# -- passkey login ----------------------------------------------------------------------


def test_a_passkey_signs_in_with_a_login_or_without_one(app, world):
    key = Authenticator()
    with TestClient(app) as alice:
        signup(alice)
        assert register(alice, key).status_code == 201
    with TestClient(app) as browser:  # fresh unauthenticated browser client
        options = login_options(browser, "alice")  # case-insensitive login lookup
        # allowCredentials stays empty to avoid leaking account existence; discoverable keys still match.
        assert options["allowCredentials"] == []
        assert (options["rpId"], options["userVerification"], options["timeout"]) == (
            RP_ID,
            "preferred",
            300_000,
        )
        reply = browser.post("/api/passkeys/login", json={"credential": key.get(options, ORIGIN)})
        assert (reply.status_code, reply.json()) == (
            200,
            {"login": "Alice", "player": ALICE, "name": "Alice"},
        )
        me = browser.get("/api/me").json()
        assert (me["login"], me["passkeys"], me["has_password"]) == ("Alice", 1, True)
        [row] = stored(world)
        assert row["sign_count"] == 1 and isinstance(row["last_used"], float)
        assert browser.get("/api/passkeys").json()[0]["last_used"] == row["last_used"]
        browser.post("/api/logout")
        # Usernameless login works with no request body (supporting autofill).
        reply = browser.post("/api/passkeys/login/options")  # empty POST body
        assert reply.status_code == 200 and reply.json()["options"]["allowCredentials"] == []
        options = reply.json()["options"]
        reply = browser.post("/api/passkeys/login", json={"credential": key.get(options, ORIGIN)})
        assert reply.status_code == 200 and browser.get("/api/me").json()["login"] == "Alice"
        assert stored(world)[0]["sign_count"] == 2
        browser.post("/api/logout")
        # Synced passkeys with sign_count=0 succeed repeatedly.
        synced = Authenticator(counts=False)
        signup(browser, "Bob")
        assert register(browser, synced).status_code == 201
        browser.post("/api/logout")
        for _ in range(2):
            assert sign_in(browser, synced).json()["login"] == "Bob"
            browser.post("/api/logout")
        assert stored(world, 2)[0]["sign_count"] == 0
        # Login options return identical structure regardless of whether the login exists or has passkeys.
        bobs = stored(world, 2)[0]["id"]
        in_world(world, lambda server: server.store.delete_passkey(bobs, 2))
        discoverable = login_options(browser)
        challenges = {discoverable["challenge"]}
        for login in ("Nobody", "Bob", "Alice", ""):
            options = login_options(browser, login)
            assert options.keys() == discoverable.keys()
            assert {k: v for k, v in options.items() if k != "challenge"} == {
                k: v for k, v in discoverable.items() if k != "challenge"
            }
            assert options["allowCredentials"] == []
            challenges.add(options["challenge"])  # unique challenge per request
        assert len(challenges) == 5
        # Providing a passkey belonging to a different login than requested is rejected.
        for login in ("Nobody", "Bob"):
            options = login_options(browser, login)
            reply = browser.post("/api/passkeys/login", json={"credential": key.get(options, ORIGIN)})
            assert (reply.status_code, reply.json()) == (
                401,
                {"error": "This passkey is for another account."},
            )
        assert browser.get("/api/me").status_code == 401


def test_a_passkey_from_another_origin_or_for_another_site_is_refused(client, world, warnings):
    signup(client)
    key = Authenticator()
    options = register_options(client)
    credential = key.create(options, "https://evil.example")
    reply = client.post("/api/passkeys/register", json={"name": "x", "credential": credential})
    assert (reply.status_code, reply.json()) == (
        400,
        {"error": "Adding this passkey failed. Try again."},
    )
    assert 'Unexpected client data origin "https://evil.example"' in warnings.text
    options = register_options(client)
    credential = key.create(options, ORIGIN, rp_id="evil.example")
    assert (
        client.post("/api/passkeys/register", json={"name": "x", "credential": credential}).status_code == 400
    )
    assert "Unexpected RP ID hash" in warnings.text
    assert client.get("/api/passkeys").json() == []
    assert register(client, key).status_code == 201
    client.post("/api/logout")
    reply = sign_in(client, key, origin="https://evil.example")
    assert (reply.status_code, reply.json()) == (401, {"error": "This passkey can't log in here."})
    assert sign_in(client, key, rp_id="evil.example").status_code == 401
    assert client.get("/api/me").status_code == 401
    assert stored(world)[0]["sign_count"] == 0 and stored(world)[0]["last_used"] is None  # unchanged


def test_a_challenge_is_good_once_even_with_the_cookie_it_came_with(client, world):
    signup(client)
    key = Authenticator()
    assert register(client, key).status_code == 201
    client.post("/api/logout")
    options = login_options(client)
    cookie = client.cookies["moot_session"]  # snapshot cookie holding challenge
    credential = key.get(options, ORIGIN)
    assert client.post("/api/passkeys/login", json={"credential": credential}).status_code == 200
    client.post("/api/logout")
    client.cookies.clear()
    client.cookies["moot_session"] = cookie  # replay pre-login cookie
    reply = client.post("/api/passkeys/login", json={"credential": credential})
    assert reply.status_code == 400
    assert reply.json()["error"] == "Logging in took too long. Start again and finish within 5 minutes."
    assert client.get("/api/me").status_code == 401
    assert stored(world)[0]["sign_count"] == 1
    # Replaying a pre-registration cookie also fails.
    client.cookies.clear()
    assert client.post("/api/login", json={"login": "Alice", "password": PASSWORD}).status_code == 200
    options = register_options(client)
    cookie = client.cookies["moot_session"]
    other = Authenticator()
    credential = other.create(options, ORIGIN)
    assert (
        client.post("/api/passkeys/register", json={"name": "x", "credential": credential}).status_code == 201
    )
    second = stored(world)[1]["id"]
    in_world(world, lambda server: server.store.delete_passkey(second, 1))
    client.cookies.clear()
    client.cookies["moot_session"] = cookie
    assert (
        client.post("/api/passkeys/register", json={"name": "x", "credential": credential}).status_code == 400
    )
    assert len(stored(world)) == 1


def test_a_count_of_uses_that_goes_back_is_refused(client, world, warnings):
    signup(client)
    key = Authenticator()
    assert register(client, key).status_code == 201
    client.post("/api/logout")
    assert sign_in(client, key, sign_count=5).status_code == 200
    client.post("/api/logout")
    for count in (5, 3):  # non-increasing sign_count signals cloned key or replay
        reply = sign_in(client, key, sign_count=count)
        assert (reply.status_code, reply.json()) == (401, {"error": "This passkey can't log in here."})
    assert "sign count of 3 was not greater than current count of 5" in warnings.text
    assert client.get("/api/me").status_code == 401
    assert stored(world)[0]["sign_count"] == 5
    assert sign_in(client, key, sign_count=6).status_code == 200  # strictly higher sign_count succeeds


def test_a_login_named_takes_only_its_own_passkeys(app, world):
    alice_key, bob_key = Authenticator(), Authenticator()
    with TestClient(app) as alice, TestClient(app) as bob:
        signup(alice)
        signup(bob, "Bob")
        assert register(alice, alice_key).status_code == 201
        assert register(bob, bob_key).status_code == 201
    with TestClient(app) as browser:
        # Bob's passkey cannot satisfy login options requested for Alice.
        options = login_options(browser, "Alice")
        reply = browser.post("/api/passkeys/login", json={"credential": bob_key.get(options, ORIGIN)})
        assert (reply.status_code, reply.json()) == (401, {"error": "This passkey is for another account."})
        # Mismatched user handle in assertion is rejected.
        alice_key.user_handle = bob_key.user_handle
        reply = sign_in(browser, alice_key)
        assert (reply.status_code, reply.json()) == (401, {"error": "This passkey is for another account."})
        # Unknown credential IDs return 401.
        reply = sign_in(browser, Authenticator())
        assert (reply.status_code, reply.json()) == (401, {"error": "This passkey is unknown here."})
        assert browser.get("/api/me").status_code == 401
        options = login_options(browser)
        reply = browser.post("/api/passkeys/login", json={"credential": {"id": "x"}})
        assert (reply.status_code, reply.json()) == (
            400,
            {"error": "This is not a passkey credential."},
        )
        for body in ({}, {"credential": "x"}, {"credential": {}, "login": "Alice"}):
            assert browser.post("/api/passkeys/login", json=body).status_code == 400, body
        for body in ({"login": 7}, {"user": "Alice"}):
            assert browser.post("/api/passkeys/login/options", json=body).status_code == 400, body


def test_a_disabled_account_signs_in_with_a_passkey_no_more(client, world):
    signup(client)
    key = Authenticator()
    assert register(client, key).status_code == 201
    client.post("/api/logout")
    in_world(world, lambda server: server.store.set_disabled(1, "spam"))  # disable account
    reply = sign_in(client, key)
    assert (reply.status_code, reply.json()) == (403, {"error": "This account is disabled."})
    assert client.get("/api/me").status_code == 401
    # Disabled-account error is returned only after signature and origin verification pass.
    assert sign_in(client, key, origin="https://evil.example").status_code == 401


def test_signing_in_with_a_passkey_is_limited_as_logins_are(world, clock):
    key = Authenticator()
    with TestClient(make_app(world, clock, attempts_per_minute=4)) as client:
        signup(client)  # attempt 1
        assert register(client, key).status_code == 201  # authenticated registration not rate-limited
        client.post("/api/logout")
        assert sign_in(client, key).status_code == 200  # attempts 2 and 3 (options + login)
        reply = client.post("/api/passkeys/login/options", json={})  # attempt 4 hits limit
        assert reply.status_code == 200
        reply = client.post(
            "/api/passkeys/login", json={"credential": key.get(reply.json()["options"], ORIGIN)}
        )
        assert reply.status_code == 429 and "Retry-After" in reply.headers
        assert client.post("/api/passkeys/login/options", json={}).status_code == 429


def test_signing_up_with_a_passkey_is_limited_as_signing_up_is(world, clock):
    with TestClient(make_app(world, clock, attempts_per_minute=3)) as client:
        assert sign_up(client, Authenticator()).status_code == 201  # attempts 1 and 2 (options + signup)
        client.post("/api/logout")
        options = signup_options(client, "Bob")  # attempt 3
        reply = client.post(
            "/api/passkeys/signup", json={"credential": Authenticator().create(options, ORIGIN)}
        )
        assert reply.status_code == 429 and "Retry-After" in reply.headers
        reply = client.post("/api/passkeys/signup/options", json={"login": "Bob"})
        assert reply.status_code == 429


# -- preventing account lockout (last sign-in method) -------------------------------------


def test_a_password_may_go_once_a_passkey_signs_in_and_the_last_way_in_stays(app, client, world):
    signup(client)
    me = client.get("/api/me").json()
    assert (me["has_password"], me["passkeys"]) == (True, 0)
    reply = client.put("/api/account/password", json={"password": None, "current": PASSWORD})
    assert (reply.status_code, reply.json()) == (409, {"error": REMOVE_LAST})
    key = Authenticator()
    assert register(client, key).status_code == 201
    for body, status in [
        ({"password": None}, 400),  # requires current password to remove
        ({"password": None, "current": "not it at all"}, 403),
    ]:
        assert client.put("/api/account/password", json=body).status_code == status, body
    with TestClient(app) as elsewhere:
        assert elsewhere.post("/api/login", json={"login": "Alice", "password": PASSWORD}).status_code == 200
        with elsewhere.websocket_connect("/ws") as ws:
            ws.receive_json()
            reply = client.put("/api/account/password", json={"password": None, "current": PASSWORD})
            assert reply.status_code == 204
            assert ws.receive_json() == {
                "type": "system",
                "text": "Your password was removed. Log in again.",
            }
        assert elsewhere.get("/api/me").status_code == 401  # other sessions invalidated
    me = client.get("/api/me").json()  # current session stays valid
    assert (me["has_password"], me["passkeys"]) == (False, 1)
    assert client.put("/api/account/password", json={"password": None}).status_code == 204  # already cleared
    # Password login fails once removed and tells the user to use their passkey.
    reply = TestClient(app).post("/api/login", json={"login": "Alice", "password": PASSWORD})
    assert (reply.status_code, reply.json()) == (
        401,
        {"error": "That account has no password. Log in with a passkey."},
    )
    # Cannot delete the sole remaining sign-in method; adding a second passkey allows deletion.
    [only] = client.get("/api/passkeys").json()
    reply = client.delete(f"/api/passkeys/{only['id']}")
    assert (reply.status_code, reply.json()) == (409, {"error": LAST_WAY})
    assert register(client, Authenticator(), name="My key").status_code == 201
    assert client.delete(f"/api/passkeys/{only['id']}").status_code == 204
    assert [p["name"] for p in client.get("/api/passkeys").json()] == ["My key"]
    assert client.delete(f"/api/passkeys/{only['id']}").status_code == 404  # already deleted
    [last] = client.get("/api/passkeys").json()
    assert client.delete(f"/api/passkeys/{last['id']}").status_code == 409
    # Setting a password allows deleting the remaining passkey.
    assert client.put("/api/account/password", json={"password": PASSWORD}).status_code == 204
    assert client.delete(f"/api/passkeys/{last['id']}").status_code == 204
    assert client.get("/api/me").json()["passkeys"] == 0


def test_a_passkey_is_another_accounts_to_delete_by_no_one(app, world):
    with TestClient(app) as alice, TestClient(app) as bob:
        signup(alice)
        signup(bob, "Bob")
        assert register(alice, Authenticator()).status_code == 201
        [mine] = alice.get("/api/passkeys").json()
        assert bob.get("/api/passkeys").json() == []
        reply = bob.delete(f"/api/passkeys/{mine['id']}")
        assert (reply.status_code, reply.json()) == (
            404,
            {"error": f"You have no passkey {mine['id']}."},
        )
        assert len(stored(world)) == 1


def test_an_account_deleted_takes_its_passkeys(client, world):
    signup(client)
    assert register(client, Authenticator()).status_code == 201
    reply = client.request(
        "DELETE", "/api/account", json={"confirm": "alice", "password": PASSWORD, "objects": "delete"}
    )
    assert reply.status_code == 204
    assert stored(world) == []  # cascade-deleted with the account


def test_an_identity_may_be_unlinked_once_a_passkey_signs_in(runtime, clock):
    world = make_world(runtime)
    fake = FakeProvider()
    settings = oidc.settings(
        provider="oidc", issuer=fake.issuer, client_id=fake.client_id, client_secret=fake.client_secret
    )
    provider = oidc.Provider(settings, f"{PUBLIC_URL}/auth/oidc/callback", transport=fake.transport)
    try:
        with TestClient(make_app(world, clock, provider=provider)) as client:
            url = client.get("/auth/oidc/login", follow_redirects=False).headers["location"]
            back = fake.browser.get(url, follow_redirects=False).headers["location"]
            path = back.removeprefix(PUBLIC_URL)
            assert client.get(path, follow_redirects=False).headers["location"] == "/?signup=oidc"
            assert client.post("/api/signup/oidc", json={"login": "Alice"}).status_code == 201
            assert client.get("/api/me").json()["has_password"] is False
            key = Authenticator()
            assert register(client, key).status_code == 201
            # Deleting the passkey succeeds while an OIDC identity remains linked.
            [only] = client.get("/api/passkeys").json()
            assert client.delete(f"/api/passkeys/{only['id']}").status_code == 204
            assert register(client, key).status_code == 201
            assert client.delete("/api/account/identity").status_code == 204  # passkey keeps access
            [last] = client.get("/api/passkeys").json()
            assert client.delete(f"/api/passkeys/{last['id']}").status_code == 409  # last sign-in method
            client.post("/api/logout")
            assert sign_in(client, key).json()["login"] == "Alice"
    finally:
        world.call(lambda server: server.store.close()).result()
        world.stop()


# -- passwordless passkey signup -----------------------------------------------------------


def signup_options(client, login: str = "Alice", **body) -> dict:
    reply = client.post("/api/passkeys/signup/options", json={"login": login, **body})
    assert reply.status_code == 200, reply.text
    return reply.json()["options"]


def sign_up(client, key: Authenticator, login: str = "Alice", *, name=None, origin=ORIGIN, **body):
    """Complete a passwordless passkey signup ceremony as ``login`` and return the HTTP response."""
    options = signup_options(client, login, **body)
    finish = {"credential": key.create(options, origin)} | ({} if name is None else {"name": name})
    return client.post("/api/passkeys/signup", json=finish)


def account_of(world, login: str) -> dict | None:
    return in_world(world, lambda server: server.store.account_by_login(login))


def test_a_sign_up_with_a_passkey_makes_an_account_with_no_password_that_the_passkey_signs_in_to(
    client, world
):
    options = signup_options(client)
    assert options["rp"] == {"id": RP_ID, "name": "Moot"}
    assert options["user"]["name"] == options["user"]["displayName"] == "Alice"  # matches login
    handle = unb64(options["user"]["id"])
    assert len(handle) == 32 and len(unb64(options["challenge"])) == 64
    assert options["authenticatorSelection"] == {
        "residentKey": "required",
        "requireResidentKey": True,
        "userVerification": "preferred",
    }
    assert (options["attestation"], options["timeout"], options["excludeCredentials"]) == (
        "none",
        300_000,
        [],
    )
    assert account_of(world, "Alice") is None and client.get("/api/me").status_code == 401  # not yet created
    key = Authenticator()
    reply = client.post(
        "/api/passkeys/signup", json={"credential": key.create(options, ORIGIN), "name": " My  phone "}
    )
    assert (reply.status_code, reply.json()) == (201, {"login": "Alice", "player": ALICE, "name": "Alice"})
    # Account is created logged in with no password and one passkey.
    me = client.get("/api/me").json()
    assert (me["login"], me["has_password"], me["passkeys"]) == ("Alice", False, 1)
    account = account_of(world, "Alice")
    assert account["password_hash"] is None and account["obj"] == ALICE
    assert in_world(world, lambda server: server.store.webauthn_user(account["id"])) == handle
    [made] = client.get("/api/passkeys").json()
    assert (made["name"], made["last_used"]) == ("My phone", None)
    assert in_world(world, lambda server: server.db.name(ALICE)) == "Alice"
    # Passkey works for both usernameless and login-targeted sign-in; password login is rejected.
    assert client.post("/api/logout").status_code == 200
    reply = client.post("/api/login", json={"login": "Alice", "password": PASSWORD})
    assert (reply.status_code, reply.json()) == (
        401,
        {"error": "That account has no password. Log in with a passkey."},
    )
    assert sign_in(client, key).json() == {"login": "Alice", "player": ALICE, "name": "Alice"}
    assert client.post("/api/logout").status_code == 200
    assert sign_in(client, key, login="alice").json()["login"] == "Alice"
    assert client.get("/api/me").json()["passkeys"] == 1
    # The sole signup passkey cannot be deleted without adding another auth method.
    reply = client.delete(f"/api/passkeys/{made['id']}")
    assert (reply.status_code, reply.json()) == (409, {"error": LAST_WAY})


def test_a_sign_up_with_a_passkey_is_refused_as_a_sign_up_is_with_the_same_words(client, world):
    in_world(world, lambda server: make_player(server.db, "Carol"))  # existing player without an account
    signup(client, "Bob")
    reply = client.post("/api/passkeys/signup/options", json={"login": "Alice"})
    assert (reply.status_code, reply.json()) == (409, {"error": passkeys.LOGGED_IN})
    assert client.post("/api/logout").status_code == 200
    for body, status in [
        ({"login": "a"}, 400),  # login too short
        ({"login": "Wizard"}, 400),  # reserved name
        ({"login": "bob"}, 409),  # duplicate login (case-insensitive)
        ({"login": "carol"}, 409),  # conflicts with existing player name
        ({"login": "Alice", "invite": 5}, 400),
        ({"login": "Alice", "invite": "no-such-code"}, 403),
    ]:
        reply = client.post("/api/passkeys/signup/options", json=body)
        assert reply.status_code == status, (body, reply.json())
        as_password = client.post("/api/signup", json={**body, "password": PASSWORD})
        assert (reply.status_code, reply.json()) == (as_password.status_code, as_password.json()), body
    assert reply.json() == {"error": invites.UNKNOWN}
    for body, error in [
        ({"login": 7}, "Enter a login."),
        ({"login": "Alice", "password": PASSWORD}, 'Send {"login"}, and "invite" and "accept" where they'),
    ]:
        reply = client.post("/api/passkeys/signup/options", json=body)
        assert reply.status_code == 400 and reply.json()["error"].startswith(error), body
    assert account_of(world, "Alice") is None
    # Rejects completion without active options or with malformed payloads.
    key = Authenticator()
    reply = client.post("/api/passkeys/signup", json={"credential": key.create(register_like(), ORIGIN)})
    assert (reply.status_code, reply.json()) == (400, {"error": passkeys.SIGNUP_EXPIRED})
    options = signup_options(client)
    reply = client.post(
        "/api/passkeys/signup", json={"credential": key.create(options, "https://evil.example")}
    )
    assert (reply.status_code, reply.json()) == (400, {"error": passkeys.NOT_REGISTERED})
    options = signup_options(client)
    reply = client.post(
        "/api/passkeys/signup", json={"credential": key.create(options, ORIGIN), "name": "x" * 61}
    )
    assert (reply.status_code, reply.json()) == (400, {"error": passkeys.BAD_NAME})
    reply = client.post("/api/passkeys/signup", json={"credential": "nothing"})
    assert (reply.status_code, reply.json()) == (400, {"error": passkeys.SEND_JSON})
    assert account_of(world, "Alice") is None
    assert in_world(world, lambda server: player_named(server.db, "Alice")) is None  # no player created


def test_a_sign_up_with_a_passkey_counts_as_an_account_made_and_its_name_keeps_the_rule(world, clock):
    # Passkey signup checks confusable names at both steps and enforces Limits.accounts_per_day on finish.
    refusal = "Too many accounts were made from here today. Come back tomorrow or ask a wizard for an invite."
    app = make_app(world, clock)
    with TestClient(app) as client, TestClient(app) as other:
        signup(other, "lark")
        reply = client.post("/api/passkeys/signup/options", json={"login": "Iark"})
        said = "That name looks like lark, another player. Choose another login."
        assert (reply.status_code, reply.json()) == (409, {"error": said})
        key = Authenticator()
        options = signup_options(client, "Wren")  # started while daily quota still had room
        for login in ("Bob", "Cat"):
            assert other.post("/api/logout").status_code == 200
            signup(other, login)
        reply = client.post("/api/passkeys/signup", json={"credential": key.create(options, ORIGIN)})
        assert (reply.status_code, reply.json()) == (429, {"error": refusal})
        assert account_of(world, "Wren") is None
        reply = client.post("/api/passkeys/signup/options", json={"login": "Wren"})
        assert (reply.status_code, reply.json()) == (429, {"error": refusal})
        clock.now += 24 * 60 * 60
        assert sign_up(client, key, "Wren").status_code == 201


def register_like() -> dict:
    """Return synthetic registration options for testing unsolicited authenticator responses."""
    return {"rp": {"id": RP_ID}, "user": {"id": b64(bytes(32))}, "challenge": b64(bytes(64))}


def test_a_sign_up_with_a_passkey_is_good_once_and_for_five_minutes(client, world, clock):
    key = Authenticator()
    options = signup_options(client)
    clock.now += CHALLENGE_SECONDS + 1
    reply = client.post("/api/passkeys/signup", json={"credential": key.create(options, ORIGIN)})
    assert (reply.status_code, reply.json()) == (400, {"error": passkeys.SIGNUP_EXPIRED})
    # Replaying a pre-completion signup session cookie fails.
    options = signup_options(client)
    cookies = dict(client.cookies)
    assert (
        client.post("/api/passkeys/signup", json={"credential": key.create(options, ORIGIN)}).status_code
        == 201
    )
    client.post("/api/logout")
    client.cookies.clear()
    client.cookies.update(cookies)
    other = Authenticator()
    reply = client.post("/api/passkeys/signup", json={"credential": other.create(options, ORIGIN)})
    assert (reply.status_code, reply.json()) == (400, {"error": passkeys.SIGNUP_EXPIRED})


def test_a_sign_up_with_a_passkey_registered_already_or_a_login_taken_meanwhile_leaves_no_account(
    app, world, monkeypatch
):
    bobs = Authenticator()
    with TestClient(app) as bob, TestClient(app) as alice, TestClient(app) as racer:
        signup(bob, "Bob")
        assert register(bob, bobs).status_code == 201
        # Reusing Bob's existing passkey credential for another signup is rejected before player creation.
        reply = sign_up(alice, bobs)
        assert (reply.status_code, reply.json()) == (409, {"error": passkeys.REGISTERED_ALREADY})
        assert account_of(world, "Alice") is None
        assert in_world(world, lambda server: player_named(server.db, "Alice")) is None
        # Login claimed concurrently between options and finish returns 409.
        key = Authenticator()
        options = signup_options(alice)
        signup(racer, "Alice")
        reply = alice.post("/api/passkeys/signup", json={"credential": key.create(options, ORIGIN)})
        assert (reply.status_code, reply.json()) == (409, {"error": "That login is taken."})
        assert account_of(world, "Alice")["password_hash"] is not None  # concurrent signup won
        assert in_world(world, lambda server: server.store.passkey(key.credential_id)) is None
        # Concurrent credential registration rolls back the new account cleanly.
        store = world.server.store
        monkeypatch.setattr(store, "passkey", lambda credential_id: None)  # simulate TOCTOU race
        reply = sign_up(alice, bobs, "Dana")
        assert (reply.status_code, reply.json()) == (409, {"error": passkeys.REGISTERED_ALREADY})
        monkeypatch.undo()
        assert account_of(world, "Dana") is None and alice.get("/api/me").status_code == 401
        kept = in_world(world, lambda server: server.store.passkey(bobs.credential_id))
        assert kept["account"] == account_of(world, "Bob")["id"]  # credential stays on Bob's account


def test_a_sign_up_with_a_passkey_takes_an_invite_while_sign_up_is_closed(world, clock):
    app = create_app(world, world.server.store, secret=SECRET, clock=clock, signup=False)
    invite = in_world(world, lambda server: invites.make(server.store, 2, uses=1))
    with TestClient(app) as client, TestClient(app) as other:
        reply = client.post("/api/passkeys/signup/options", json={"login": "Alice"})
        assert (reply.status_code, reply.json()) == (403, {"error": SIGNUP_CLOSED})
        key = Authenticator()
        reply = sign_up(client, key, invite=invite["code"])
        assert reply.status_code == 201, reply.text
        assert in_world(world, lambda server: invites.find(server.store, invite["code"]))["uses_left"] == 0
        # Exhausted invites are rejected at both options and finish.
        reply = other.post("/api/passkeys/signup/options", json={"login": "Bob", "invite": invite["code"]})
        assert (reply.status_code, reply.json()) == (403, {"error": invites.SPENT})
        second = in_world(world, lambda server: invites.make(server.store, 2, uses=1))
        options = signup_options(other, "Bob", invite=second["code"])
        assert client.post("/api/logout").status_code == 200
        taken = client.post(
            "/api/signup", json={"login": "Carol", "password": PASSWORD, "invite": second["code"]}
        )
        assert taken.status_code == 201
        reply = other.post(
            "/api/passkeys/signup", json={"credential": Authenticator().create(options, ORIGIN)}
        )
        assert (reply.status_code, reply.json()) == (403, {"error": invites.SPENT})
        assert account_of(world, "Bob") is None


def test_a_sign_up_with_a_passkey_accepts_what_the_world_asks(client, world):
    in_world(world, lambda server: server.db.set_meta("min_age", 13))
    reply = client.post("/api/passkeys/signup/options", json={"login": "Alice"})
    assert (reply.status_code, reply.json()) == (400, {"error": "You must be at least 13 to sign up."})
    assert sign_up(client, Authenticator(), accept=True).status_code == 201
    assert account_of(world, "Alice")["accepted_at"] is not None
    # Terms added after options were issued are still enforced on signup completion.
    client.post("/api/logout")
    in_world(world, lambda server: server.db.set_meta("min_age", 0))
    options = signup_options(client, "Bob")
    in_world(world, lambda server: server.db.set_meta("min_age", 16))
    reply = client.post("/api/passkeys/signup", json={"credential": Authenticator().create(options, ORIGIN)})
    assert (reply.status_code, reply.json()) == (400, {"error": "You must be at least 16 to sign up."})
    assert account_of(world, "Bob") is None


def test_no_sign_up_with_a_passkey_under_oidc_only_nor_where_passkeys_cannot_be_used(runtime, clock):
    fake = FakeProvider()
    settings = oidc.settings(
        provider="oidc",
        issuer=fake.issuer,
        client_id=fake.client_id,
        client_secret=fake.client_secret,
        only=True,
    )
    provider = oidc.Provider(settings, f"{PUBLIC_URL}/auth/oidc/callback", transport=fake.transport)
    world = make_world(runtime)
    try:
        with TestClient(make_app(world, clock, provider=provider)) as client:
            reply = client.post("/api/passkeys/signup/options", json={"login": "Alice"})
            as_password = client.post("/api/signup", json={"login": "Alice", "password": PASSWORD})
            assert reply.status_code == 403 and reply.json() == as_password.json()
            assert reply.json()["error"].endswith("Sign up with id.example.")
    finally:
        world.call(lambda server: server.store.close()).result()
        world.stop()
    world = make_world(runtime, public_url=None)
    try:
        with TestClient(make_app(world, clock)) as client:
            reply = client.post("/api/passkeys/signup/options", json={"login": "Alice"})
            assert (reply.status_code, reply.json()) == (409, {"error": NO_ADDRESS})
            # Requests from localhost are permitted during local development without public_url.
            reply = client.post(
                "/api/passkeys/signup/options", json={"login": "Alice"}, headers={"origin": LOCAL}
            )
            assert (reply.status_code, reply.json()["options"]["rp"]["id"]) == (200, "localhost")
    finally:
        world.call(lambda server: server.store.close()).result()
        world.stop()


# -- origin and relying-party validation -------------------------------------------------


def test_a_world_with_no_address_offers_passkeys_to_localhost_alone(runtime, clock):
    world = make_world(runtime, public_url=None)
    try:
        with TestClient(make_app(world, clock)) as client:
            assert client.get("/api/auth").json()["passkeys"] is False  # non-HTTPS non-localhost host
            assert client.get("/api/auth", headers={"origin": LOCAL}).json()["passkeys"] is True
            local = TestClient(client.app, base_url="http://localhost:8000")
            assert local.get("/api/auth").json()["passkeys"] is True  # localhost Host without Origin
            signup(client)
            reply = client.post("/api/passkeys/register/options")
            assert (reply.status_code, reply.json()) == (409, {"error": NO_ADDRESS})
            reply = client.post("/api/passkeys/register/options", headers={"origin": "http://127.0.0.1:8000"})
            assert reply.status_code == 409  # WebAuthn forbids IP literals as RP ID
            key = Authenticator()
            headers = {"origin": LOCAL}
            options = register_options(client, headers=headers)
            assert options["rp"]["id"] == "localhost"
            credential = key.create(options, LOCAL)
            reply = client.post("/api/passkeys/register", json={"credential": credential}, headers=headers)
            assert reply.status_code == 201
            client.post("/api/logout")
            assert client.post("/api/passkeys/login/options", json={}).status_code == 409
            options = login_options(client, headers=headers)
            assert options["rpId"] == "localhost"
            reply = client.post("/api/passkeys/login", json={"credential": key.get(options, LOCAL)})
            assert reply.status_code == 200
    finally:
        world.call(lambda server: server.store.close()).result()
        world.stop()


@pytest.mark.parametrize(
    "address, origin, party",
    [
        ("https://moot.example", None, ("moot.example", "https://moot.example")),
        ("https://Moot.Example:8443/world", LOCAL, ("moot.example", "https://moot.example:8443")),
        ("https://moot.example:443", None, ("moot.example", "https://moot.example")),
        ("http://localhost:8000", None, ("localhost", "http://localhost:8000")),
        ("http://moot.example", None, None),  # HTTP non-localhost disallowed
        ("https://192.0.2.7", None, None),  # IP address cannot be a WebAuthn RP ID
        (None, "https://localhost", ("localhost", "https://localhost")),
        (None, "http://localhost:80", ("localhost", "http://localhost")),
        (None, "http://example.org", None),
        (None, "null", None),
        (None, "http://localhost:99999", None),
        (None, None, None),
    ],
)
def test_the_relying_party_is_the_worlds_address_or_a_page_at_localhost(address, origin, party):
    db = DB()
    if address is not None:
        db.set_meta("public_url", address)
    db.set_meta("world_name", "Moot for Friends")
    found = relying_party(db, origin)
    assert (None if found is None else (found.id, found.origin)) == party
    if found is not None:
        assert found.name == "Moot for Friends"


def test_each_passkey_refusal_is_a_plain_statement_or_two():
    # Passkey error messages follow writing style: concise sentences without colons.
    said = [  # passkey-specific error messages (excluding shared gateway signup errors)
        value
        for name, value in vars(passkeys).items()
        if name.isupper() and isinstance(value, str) and value.endswith(".") and not hasattr(gateway, name)
    ]
    said += [signin.UNLINK_LAST, signin.REMOVE_LAST]
    assert len(said) >= 15
    for text in said:
        assert ":" not in text and len(text) <= 110, text
        assert all(len(sentence.split()) <= 16 for sentence in text.split(". ")), text
    assert passkeys.UNKNOWN == "This passkey is unknown here."
    assert signin.REMOVE_LAST == "Add a passkey first. Otherwise you can't log in."
    assert passkeys.REGISTER_EXPIRED.startswith("Adding the passkey took too long. Start again")
