"""Tests for OIDC and OAuth2 (Discord/GitHub) login, signup, account linking, and token validation."""

import contextlib
import hashlib
import logging
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from fakeprovider import FakeProvider, new_key
from fakeworld import FakeWorld
from starlette.testclient import TestClient

import moot
from moot.core import build_world
from moot.gateway import Limits, accounts, create_app, oidc
from moot.gateway.signin import UNLINK_LAST
from moot.world import DB, Server, Store, invites

SECRET = "a secret for tests"
PASSWORD = "correct horse battery staple"
PUBLIC_URL = "https://moot.example"
REDIRECT_URI = f"{PUBLIC_URL}/auth/oidc/callback"
SYS, WIZARD = 0, 2
_CORE = DB()
build_world(_CORE)
ALICE = _CORE.next_id  # first signup player ID
BOB = ALICE + 1


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def world(runtime):
    def make_server():
        store = Store(":memory:")
        db = DB()
        build_world(db)
        store.save_db(db)
        return Server(db, runtime, store)

    world = FakeWorld(make_server)
    yield world
    world.call(lambda server: server.store.close()).result()
    world.stop()


def in_world(world, fn):
    return world.call(fn).result()


@pytest.fixture
def fake():
    return FakeProvider()


def make_app(world, fake, *, provider="oidc", signup=True, only=False, name=None, clock=None, **limits):
    issuer = fake.issuer if provider == "oidc" else None
    settings = oidc.settings(
        provider=provider,
        issuer=issuer,
        client_id=fake.client_id,
        client_secret=fake.client_secret,
        name=name,
        only=only,
    )
    signer = oidc.Provider(settings, REDIRECT_URI, transport=fake.transport)
    return create_app(
        world,
        world.server.store,
        secret=SECRET,
        signup=signup,
        oidc=signer,
        limits=Limits(**limits),
        clock=clock or Clock(),
    )


@contextlib.contextmanager
def browser(world, fake, **kwargs):
    with TestClient(make_app(world, fake, **kwargs)) as client:
        yield client


@pytest.fixture
def client(world, fake):
    with browser(world, fake) as client:
        yield client


def where(reply) -> str:
    """Assert ``reply`` is a 302 redirect and return its ``Location`` header."""
    assert reply.status_code == 302, reply.text
    return reply.headers["location"]


def start(client, query: str = "") -> str:
    """Start the OIDC login flow and return the provider authorization redirect URL."""
    return where(client.get(f"/auth/oidc/login{query}", follow_redirects=False))


def come_back(client, fake, authorize_url: str):
    """Simulate provider authorization and follow the callback redirect to the gateway."""
    back = urlsplit(where(fake.browser.get(authorize_url, follow_redirects=False)))
    assert f"{back.scheme}://{back.netloc}{back.path}" == REDIRECT_URI
    return client.get(f"{back.path}?{back.query}", follow_redirects=False)


def sign_in(client, fake, query: str = "") -> str:
    """Run a complete OIDC sign-in round trip and return the final gateway redirect location."""
    return where(come_back(client, fake, start(client, query)))


def make_invite(world, uses=1) -> dict:
    return in_world(world, lambda server: invites.make(server.store, WIZARD, uses=uses, note="for Alice"))


def signup_with_password(client, login="Bob") -> dict:
    reply = client.post("/api/signup", json={"login": login, "password": PASSWORD})
    assert reply.status_code == 201, reply.text
    return reply.json()


def finish(client, login="Alice", **body):
    return client.post("/api/signup/oidc", json={"login": login, **body})


def new_person(client, fake, login="Alice", query="") -> dict:
    """Complete first-time OIDC login for ``fake.next`` and finish signup as ``login``."""
    assert sign_in(client, fake, query) == "/?signup=oidc"
    reply = finish(client, login)
    assert reply.status_code == 201, reply.text
    return reply.json()


def identities(world) -> list[tuple]:
    rows = in_world(world, lambda server: server.store.all_identities())
    return [(i["issuer"], i["subject"], i["account"], i["username"]) for i in rows]


@pytest.fixture
def warnings(caplog):
    caplog.set_level(logging.WARNING, logger="moot.gateway")
    return caplog


# -- auth capabilities (/api/auth) ------------------------------------------------


def test_auth_says_how_one_signs_in_here(world, fake, monkeypatch):
    monkeypatch.delenv("MOOT_VERSION", raising=False)  # falls back to package version when unset
    with TestClient(create_app(world, world.server.store, secret=SECRET)) as plain:
        reply = plain.get("/api/auth")
        assert reply.json() == {
            "world": "Moot",
            "password": True,
            "oidc": None,
            "signup": True,
            "consent": None,  # no terms or min_age configured
            "version": moot.__version__,
            "password_rules": {"min_length": 10, "classes": 0},  # the defaults
            "passkeys": False,  # disabled without public_url or localhost
        }
        assert reply.headers["cache-control"] == "no-store"
        assert plain.get("/auth/oidc/login", follow_redirects=False).status_code == 404  # no OIDC configured
        assert plain.post("/api/signup/oidc", json={"login": "Alice"}).status_code == 404
    in_world(world, lambda server: server.db.set_meta("world_name", "Moot for Friends"))  # custom world name
    with browser(world, fake, name="Our Keycloak") as client:
        assert client.get("/api/auth").json() == {
            "world": "Moot for Friends",
            "password": True,
            "oidc": {"name": "Our Keycloak"},
            "signup": True,
            "consent": None,
            "version": moot.__version__,
            "password_rules": {"min_length": 10, "classes": 0},
            "passkeys": False,
        }
    in_world(world, lambda server: server.db.set_meta("min_age", 16))  # configure min_age
    in_world(world, lambda server: server.db.set_meta("password_classes", 2))
    with browser(world, fake, provider="discord", signup=False, only=True) as client:
        assert client.get("/api/auth").json() == {
            "world": "Moot for Friends",
            "password": False,
            "oidc": {"name": "Discord"},
            "signup": False,
            "consent": {"min_age": 16, "terms": False},
            "version": moot.__version__,
            "password_rules": {"min_length": 10, "classes": 2},
            "passkeys": False,
        }
    in_world(world, lambda server: server.db.set_meta("terms", "Be kind."))
    with browser(world, fake) as client:
        assert client.get("/api/auth").json()["consent"] == {"min_age": 16, "terms": True}
    in_world(world, lambda server: server.db.set_meta("min_age", 0))
    with browser(world, fake) as client:
        assert client.get("/api/auth").json()["consent"] == {"min_age": 0, "terms": True}
    with browser(world, fake, attempts_per_minute=1) as client:  # /api/auth is not rate-limited
        for _ in range(3):
            assert client.get("/api/auth").status_code == 200


def test_the_buttons_name_is_the_profiles_or_the_issuers_host():
    def name(**kwargs):
        return oidc.settings(client_id="id", client_secret="s", **kwargs).name

    assert name(issuer="https://login.example.org/realms/friends") == "login.example.org"
    assert name(provider="google") == "Google"
    assert name(provider="github") == "GitHub"
    assert name(provider="discord", name="  The   Discord ") == "The Discord"


# -- first-time OIDC signup and invites -------------------------------------------


def test_a_new_person_signs_up_with_an_invite_while_sign_up_is_closed(world, fake):
    invite = make_invite(world)
    with browser(world, fake, signup=False) as client:
        url = start(client, f"?invite={invite['code']}")
        assert fake.paths() == ["/.well-known/openid-configuration"]  # OIDC discovery fetched on startup
        authorize = urlsplit(url)
        assert f"{authorize.scheme}://{authorize.netloc}{authorize.path}" == "https://id.example/authorize"
        query = {k: v for k, [v] in parse_qs(authorize.query).items()}
        assert set(query) == {
            "response_type",
            "client_id",
            "redirect_uri",
            "scope",
            "state",
            "nonce",
            "code_challenge",
            "code_challenge_method",
        }
        assert (query["client_id"], query["redirect_uri"]) == (fake.client_id, REDIRECT_URI)
        assert (query["response_type"], query["scope"], query["code_challenge_method"]) == (
            "code",
            "openid profile",  # minimal scopes (no email)
            "S256",
        )
        assert query["state"] != query["nonce"] and len(query["state"]) >= 40 and len(query["nonce"]) >= 40
        assert "email" not in url and invite["code"] not in url  # invite stays server-side in session

        assert where(come_back(client, fake, url)) == "/?signup=oidc"
        assert fake.paths()[1:] == ["/authorize", "/token", "/jwks"]  # skips userinfo when claim present
        token = fake.params("/token")
        assert (token["grant_type"], token["redirect_uri"]) == ("authorization_code", REDIRECT_URI)
        assert len(token["code_verifier"]) >= 43
        assert client.get("/api/me").status_code == 401  # pending signup until username chosen
        assert identities(world) == []

        waiting = client.get("/api/signup/oidc").json()
        assert waiting == {
            "provider": "id.example",
            "username": "alice",
            "login": "alice",
            "invite": invite["code"],
            "expires_at": waiting["expires_at"],
        }
        reply = finish(client, "Alice")
        assert (reply.status_code, reply.json()) == (
            201,
            {"login": "Alice", "player": ALICE, "name": "Alice"},
        )
        me = client.get("/api/me").json()
        assert (me["login"], me["player"], me["identity"], me["has_password"]) == (
            "Alice",
            ALICE,
            {"provider": "id.example", "username": "alice"},
            False,
        )

    def stored(server):
        store = server.store
        return store.account_by_login("alice")["password_hash"], store.invite_by_id(invite["id"])

    password_hash, used = in_world(world, stored)
    assert password_hash is None
    assert (used["uses_left"], used["used_by"]) == (0, ["Alice"])  # invite consumed on signup
    assert identities(world) == [("https://id.example", "alice-1", 1, "alice")]


def test_the_sign_up_waiting_is_gone_once_used(client, fake):
    new_person(client, fake)
    assert client.get("/api/signup/oidc").status_code == 404
    reply = finish(client, "Alicia")
    assert (reply.status_code, reply.json()) == (
        403,
        {"error": "Log in with id.example first. A sign-up waits 10 minutes at most."},
    )


def test_a_new_person_without_an_invite_while_sign_up_is_closed_is_refused(world, fake):
    spent = make_invite(world)
    in_world(world, lambda server: server.store.use_invite(spent["id"], 99, server.store.clock()))
    with browser(world, fake, signup=False) as client:
        assert sign_in(client, fake) == "/?error=signup-closed"
        assert client.get("/api/signup/oidc").status_code == 404  # no pending OIDC signup
        assert sign_in(client, fake, f"?invite={spent['code']}") == f"/?error=invite&invite={spent['code']}"
        assert (
            sign_in(client, fake, "?invite=nothing-of-the-kind")
            == "/?error=invite&invite=nothing-of-the-kind"
        )
        assert start(client, "?invite=not%20a%20code!") == "/?error=invite"  # rejected before redirect
        assert finish(client).status_code == 403
    assert identities(world) == [] and in_world(world, lambda server: server.store.all_accounts()) == []


def test_sign_up_is_closed_again_before_the_name_is_given(world, fake):
    with browser(world, fake) as client:
        assert sign_in(client, fake) == "/?signup=oidc"
        client.app.state.gateway.signup_open = False  # close open signup
        reply = finish(client)
        assert (reply.status_code, reply.json()) == (
            403,
            {"error": "Sign-up is closed. Ask a wizard for an account."},
        )
        invite = make_invite(world)  # valid invite bypasses closed signup
        assert finish(client, invite=invite["code"]).status_code == 201


def test_the_invite_is_checked_again_when_the_name_is_given(world, fake):
    invite = make_invite(world)
    with browser(world, fake, signup=False) as client:
        assert sign_in(client, fake, f"?invite={invite['code']}") == "/?signup=oidc"
        in_world(world, lambda server: server.store.delete_invite(invite["id"]))  # deleted before finish
        reply = finish(client)
        assert (reply.status_code, reply.json()) == (403, {"error": invites.UNKNOWN})
    assert in_world(world, lambda server: server.store.all_accounts()) == []


def test_the_name_given_must_do(world, fake):
    with browser(world, fake) as client:
        signup_with_password(client, "Bob")
        client.post("/api/logout")
        assert sign_in(client, fake) == "/?signup=oidc"
        for body, status in [
            ({"login": "A"}, 400),
            ({"login": "wizard"}, 400),
            ({}, 400),
            ({"login": 7}, 400),
            ({"login": "Alice", "invite": 7}, 400),
            ({"login": "BOB"}, 409),
        ]:
            reply = client.post("/api/signup/oidc", json=body)
            assert reply.status_code == status, body
            assert isinstance(reply.json()["error"], str)
        assert finish(client, "  Alice ").status_code == 201  # pending state survives invalid attempts


def test_the_name_given_is_held_to_the_rule_for_players_names_look_alikes_too(world, fake):
    with browser(world, fake) as client:
        signup_with_password(client, "lark")
        client.post("/api/logout")
        assert sign_in(client, fake) == "/?signup=oidc"
        reply = finish(client, "Iark")
        said = "That name looks like lark, another player. Choose another login."
        assert (reply.status_code, reply.json()) == (409, {"error": said})
        assert finish(client, "Wren").status_code == 201


def test_a_sign_up_through_the_provider_counts_as_an_account_made_but_one_an_invite_admits(world, fake):
    # OIDC signups count toward Limits.accounts_per_day per IP, except when admitted by an invite.
    refusal = "Too many accounts were made from here today. Come back tomorrow or ask a wizard for an invite."
    with browser(world, fake, accounts_per_day=2) as client:
        signup_with_password(client, "Bob")
        client.post("/api/logout")
        new_person(client, fake, "Alice")
        client.post("/api/logout")
        fake.next = {"sub": "carol-1", "preferred_username": "carol"}  # distinct provider user
        assert sign_in(client, fake) == "/?signup=oidc"
        reply = finish(client, "Carol")
        assert (reply.status_code, reply.json()) == (429, {"error": refusal})
        invite = make_invite(world)
        assert finish(client, "Carol", invite=invite["code"]).status_code == 201
        client.post("/api/logout")
        reply = client.post("/api/signup", json={"login": "Dan", "password": PASSWORD})
        assert (reply.status_code, reply.json()) == (429, {"error": refusal})


def test_an_identity_linked_meanwhile_makes_no_second_account(world, fake):
    with browser(world, fake) as first, browser(world, fake) as second:
        assert sign_in(first, fake) == "/?signup=oidc"
        assert sign_in(second, fake) == "/?signup=oidc"  # same provider user in second browser
        assert finish(first, "Alice").status_code == 201
        reply = finish(second, "Alicia")
        assert (reply.status_code, reply.json()) == (
            409,
            {"error": "That id.example account has a player here already. Log in with id.example."},
        )
    assert [a["login"] for a in in_world(world, lambda server: server.store.all_accounts())] == ["Alice"]


def test_an_identity_another_process_linked_after_the_look_makes_no_account(client, world):
    gateway = client.app.state.gateway
    identity = oidc.Identity("https://id.example", "carol-1", "carol")

    def linked_meanwhile(server):
        store = server.store
        store.create_identity = lambda *args: None  # simulate concurrent identity link
        try:
            gateway._signup(server, "Carol", None, None, identity)
        except Exception as refused:
            return refused.status, store.account_by_login("carol")
        finally:
            del store.create_identity

    assert in_world(world, linked_meanwhile) == (409, None)
    assert in_world(world, lambda server: server.db.name(ALICE)) == "Carol"  # player object preserved


# -- returning OIDC users --------------------------------------------------------


def test_an_identity_with_an_account_logs_it_in(world, fake):
    with browser(world, fake) as client:
        new_person(client, fake)
        client.post("/api/logout")
        assert client.get("/api/me").status_code == 401
        fake.next = {"sub": "alice-1", "preferred_username": "alice.renamed"}
        assert sign_in(client, fake) == "/"
        me = client.get("/api/me").json()
        assert (me["login"], me["identity"]) == (
            "Alice",
            {"provider": "id.example", "username": "alice.renamed"},
        )
        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json() == {"type": "system", "text": f"Connected as Alice (#{ALICE})."}
    assert identities(world) == [("https://id.example", "alice-1", 1, "alice.renamed")]


def test_signing_up_through_the_provider_takes_accept_where_the_world_asks_it(world, fake):
    in_world(world, lambda server: server.db.set_meta("terms", "Be kind."))
    in_world(world, lambda server: server.db.set_meta("min_age", 18))
    with browser(world, fake) as client:
        assert sign_in(client, fake) == "/?signup=oidc"
        for body in ({}, {"accept": False}, {"accept": "true"}):
            reply = finish(client, **body)
            assert (reply.status_code, reply.json()) == (
                400,
                {"error": "You must be at least 18 and accept the terms to sign up."},
            )
        assert in_world(world, lambda server: server.store.account_by_login("alice")) is None
        assert finish(client, accept=True).status_code == 201
        assert client.get("/api/me").json()["consent"]["terms_changed"] is False
    account = in_world(world, lambda server: server.store.account_by_login("alice"))
    assert account["accepted_terms_hash"] == hashlib.sha256(b"Be kind.").hexdigest()
    assert isinstance(account["accepted_at"], float)


def test_a_disabled_account_signs_in_through_the_provider_no_more(world, fake):
    with browser(world, fake) as client:
        new_person(client, fake)
        account = in_world(world, lambda server: server.store.account_by_login("alice"))
        in_world(world, lambda server: server.store.set_disabled(account["id"], "spam"))
        assert client.get("/api/me").status_code == 401  # session invalidated
    with browser(world, fake) as client:
        assert sign_in(client, fake) == "/?error=disabled"
        assert client.get("/api/me").status_code == 401
        in_world(world, lambda server: server.store.set_disabled(account["id"], None))
        assert sign_in(client, fake) == "/"
        assert client.get("/api/me").json()["login"] == "Alice"


def test_an_account_with_no_password_is_deleted_with_its_login_alone(world, fake):
    with browser(world, fake) as client:
        new_person(client, fake)
        body = {"confirm": "alice", "objects": "keep"}
        assert client.request("DELETE", "/api/account", json=body).status_code == 204
        assert client.get("/api/me").status_code == 401
    assert identities(world) == []  # identities removed with account
    assert in_world(world, lambda server: server.db.name(ALICE)) == "Alice (former player)"  # toaded player
    with browser(world, fake) as client:  # same provider identity can register a fresh account
        assert sign_in(client, fake) == "/?signup=oidc"


def test_logging_in_with_a_password_to_an_account_without_one_says_to_use_the_provider(world, fake):
    with browser(world, fake, name="Discord") as client:
        new_person(client, fake)
        reply = client.post("/api/login", json={"login": "alice", "password": PASSWORD})
        assert (reply.status_code, reply.json()) == (
            401,
            {"error": "That account has no password. Log in with Discord."},
        )
    with TestClient(create_app(world, world.server.store, secret=SECRET)) as plain:  # OIDC disabled
        reply = plain.post("/api/login", json={"login": "alice", "password": ""})
        assert (reply.status_code, reply.json()["error"]) == (
            401,
            "That account has no password. It can't log in here.",
        )


def test_the_userinfo_endpoint_names_someone_the_id_token_does_not(world, fake):
    fake.next = {"sub": "alice-1"}  # falls back to userinfo endpoint
    fake.userinfo = {"sub": "alice-1", "name": "Alice ‮Liddell\x07"}
    with browser(world, fake) as client:
        assert sign_in(client, fake) == "/?signup=oidc"
        assert fake.paths()[-1] == "/userinfo"
        assert client.get("/api/signup/oidc").json()["username"] == "Alice Liddell"  # control chars stripped
        fake.userinfo = {"sub": "someone-else", "name": "Mallory"}  # mismatched userinfo sub ignored
        assert sign_in(client, fake) == "/?signup=oidc"
        waiting = client.get("/api/signup/oidc").json()
        assert (waiting["username"], waiting["login"]) == (None, None)
        assert finish(client, "Alice").status_code == 201


def test_what_a_provider_calls_someone_is_cleaned_and_capped():
    assert oidc.clean_username("  alice\n\tsmith  ") == "alice smith"
    assert oidc.clean_username("x" * 500) == "x" * oidc.MAX_USERNAME
    assert oidc.clean_username("\x00​\x1b") is None
    assert oidc.clean_username(42) is None
    assert oidc.suggested_login("42 Alice-Smith!") == "AliceSmith"
    assert oidc.suggested_login("été") is None and oidc.suggested_login(None) is None


# -- linking and unlinking ---------------------------------------------------------


def test_an_account_with_a_password_links_and_unlinks_the_provider(world, fake):
    with browser(world, fake) as client:
        bob = signup_with_password(client, "Bob")
        assert client.get("/api/me").json()["identity"] is None
        fake.next = {"sub": "bob-1", "preferred_username": "bobby"}
        assert sign_in(client, fake, "?link=1") == "/?linked=1"
        me = client.get("/api/me").json()
        assert (me["login"], me["identity"], me["has_password"]) == (
            "Bob",
            {"provider": "id.example", "username": "bobby"},
            True,
        )
        assert sign_in(client, fake, "?link=1") == "/?linked=1"  # idempotent when already linked
        client.post("/api/logout")
        assert sign_in(client, fake) == "/"  # logs in as linked Bob account
        assert client.get("/api/me").json()["player"] == bob["player"]
        fake.next = {"sub": "bob-2"}
        assert sign_in(client, fake, "?link=1") == "/?error=already-linked"  # cannot link a second identity
        reply = client.delete("/api/account/identity")
        assert reply.status_code == 204
        assert client.get("/api/me").json()["identity"] is None
        assert client.delete("/api/account/identity").status_code == 404
        client.post("/api/logout")
        fake.next = {"sub": "bob-1", "preferred_username": "bobby"}
        assert sign_in(client, fake) == "/?signup=oidc"  # unlinked identity starts signup
        assert client.delete("/api/account/identity").status_code == 401
    assert identities(world) == []


def test_an_identity_linked_to_another_account_is_not_linked_again(world, fake):
    with browser(world, fake) as alice, browser(world, fake) as bob:
        new_person(alice, fake)
        signup_with_password(bob, "Bob")
        assert sign_in(bob, fake, "?link=1") == "/?error=identity-taken"
        assert bob.get("/api/me").json()["login"] == "Bob"  # remains logged in as Bob
        bob.post("/api/logout")
        assert sign_in(bob, fake, "?link=1") == "/"  # when logged out, link=1 acts as login
        assert bob.get("/api/me").json()["login"] == "Alice"
    assert identities(world) == [("https://id.example", "alice-1", 1, "alice")]


def test_an_account_without_a_password_keeps_its_provider(client, fake):
    new_person(client, fake)
    reply = client.delete("/api/account/identity")
    assert (reply.status_code, reply.json()) == (409, {"error": UNLINK_LAST})
    assert UNLINK_LAST.startswith("Set a password or add a passkey first")
    assert client.get("/api/me").json()["identity"] is not None
    # Clearing password on an account without one is a no-op.
    assert client.put("/api/account/password", json={"password": None}).status_code == 204


# -- passwords ---------------------------------------------------------------------


def test_an_account_sets_its_first_password_and_changes_it(world, fake):
    app = make_app(world, fake, attempts_per_minute=100)  # shared gateway for two browser sessions
    with TestClient(app) as client, TestClient(app) as elsewhere:
        new_person(client, fake)
        assert sign_in(elsewhere, fake) == "/"  # second browser session for same user
        with elsewhere.websocket_connect("/ws") as ws:
            ws.receive_json()
            reply = client.put("/api/account/password", json={"password": "short"})
            assert reply.status_code == 400
            assert client.put("/api/account/password", json={"password": "alice"}).status_code == 400
            assert client.put("/api/account/password", json={"password": PASSWORD}).status_code == 204
            assert ws.receive_json() == {"type": "system", "text": "Your password changed. Log in again."}
        assert elsewhere.get("/api/me").status_code == 401  # other sessions invalidated
        me = client.get("/api/me").json()  # current session remains valid
        assert (me["login"], me["has_password"]) == ("Alice", True)
        assert client.post("/api/login", json={"login": "alice", "password": PASSWORD}).status_code == 200

        new = "another long password"
        for body, status, error in [
            ({"password": new}, 400, "Enter your current password too."),
            ({"password": new, "current": "not it at all"}, 403, "That is not your current password."),
            ({"password": new, "current": PASSWORD, "extra": 1}, 400, None),
        ]:
            reply = client.put("/api/account/password", json=body)
            assert reply.status_code == status, body
            assert error is None or reply.json() == {"error": error}
        assert (
            client.put("/api/account/password", json={"password": new, "current": PASSWORD}).status_code
            == 204
        )
        assert client.get("/api/me").status_code == 200
        assert client.post("/api/login", json={"login": "alice", "password": new}).status_code == 200
        assert client.delete("/api/account/identity").status_code == 204  # allowed because password exists
    with TestClient(create_app(world, world.server.store, secret=SECRET)) as plain:
        assert plain.put("/api/account/password", json={"password": new}).status_code == 401


def test_a_new_password_keeps_the_worlds_rules_as_they_are_now(client, world, fake):
    new_person(client, fake)
    in_world(world, lambda server: server.db.set_meta("password_min_length", 30))  # set min password length
    reply = client.put("/api/account/password", json={"password": PASSWORD})
    assert (reply.status_code, reply.json()) == (400, {"error": "At least 30 characters."})
    in_world(world, lambda server: server.db.set_meta("password_min_length", 12))
    assert client.put("/api/account/password", json={"password": PASSWORD}).status_code == 204
    in_world(world, lambda server: server.db.set_meta("password_classes", 4))
    body = {"password": "Correct horse battery staple", "current": PASSWORD}
    reply = client.put("/api/account/password", json=body)
    rule = "At least 12 characters, with 4 of: lowercase, uppercase, digits, symbols."
    assert (reply.status_code, reply.json()) == (400, {"error": rule})
    body["password"] = "Correct horse battery staple 4"
    assert client.put("/api/account/password", json=body).status_code == 204


def test_a_password_changed_meanwhile_is_not_changed_again(client, world, fake):
    new_person(client, fake)
    in_world(world, lambda server: server.store.set_password(1, accounts.hash_password(PASSWORD), None))
    # Changing the password invalidates sessions carrying the previous stamp.
    assert client.put("/api/account/password", json={"password": "another long password"}).status_code == 401


def test_setting_a_password_is_limited_as_logins_are(world, fake):
    with browser(world, fake, attempts_per_minute=2) as client:
        signup_with_password(client, "Bob")  # consumes one rate-limit attempt
        body = {"password": "another long password", "current": "wrong password"}
        assert client.put("/api/account/password", json=body).status_code == 403
        assert client.put("/api/account/password", json=body).status_code == 429


# -- error handling and token/state validation -------------------------------------


def test_a_pending_sign_up_waits_ten_minutes(world, fake):
    with browser(world, fake) as client:
        provider = client.app.state.gateway.oidc
        assert sign_in(client, fake) == "/?signup=oidc"
        waiting = client.get("/api/signup/oidc").json()
        began = provider.clock()
        provider.clock = lambda: began + oidc.FLOW_SECONDS - 5
        assert waiting["expires_at"] == pytest.approx(began + oidc.FLOW_SECONDS, abs=5)
        assert client.get("/api/signup/oidc").status_code == 200
        provider.clock = lambda: began + oidc.FLOW_SECONDS + 1
        reply = finish(client)
        assert (reply.status_code, reply.json()) == (
            403,
            {"error": "Log in with id.example first. A sign-up waits 10 minutes at most."},
        )
        provider.clock = lambda: began  # expired state is discarded, not just rejected
        assert client.get("/api/signup/oidc").status_code == 404
    assert in_world(world, lambda server: server.store.all_accounts()) == []


def test_a_sign_in_takes_ten_minutes_at_most(client, fake, warnings):
    provider = client.app.state.gateway.oidc
    url = start(client)
    began = provider.clock()
    provider.clock = lambda: began + oidc.FLOW_SECONDS + 1
    assert where(come_back(client, fake, url)) == "/?error=oidc"
    assert "took too long" in warnings.text


def test_a_callback_whose_state_is_not_the_sessions_is_refused(client, fake, warnings):
    url = start(client)
    back = urlsplit(where(fake.browser.get(url, follow_redirects=False)))
    query = parse_qs(back.query)
    forged = f"{back.path}?code={query['code'][0]}&state=not-the-state"
    assert where(client.get(forged, follow_redirects=False)) == "/?error=oidc"
    assert "the state is not the one this session sent" in warnings.text
    assert "/token" not in fake.paths()  # rejected before token exchange
    # Any callback clears pending state so replaying the original state fails.
    assert where(client.get(f"{back.path}?{back.query}", follow_redirects=False)) == "/?error=oidc"
    assert "no sign-in was under way" in warnings.text
    assert client.get("/api/me").status_code == 401


def test_a_callback_is_good_once_even_with_the_cookie_it_came_with(client, fake, warnings):
    url = start(client)
    cookie = client.cookies["moot_session"]
    back = urlsplit(where(fake.browser.get(url, follow_redirects=False)))
    assert where(client.get(f"{back.path}?{back.query}", follow_redirects=False)) == "/?signup=oidc"
    client.cookies.clear()
    client.cookies["moot_session"] = cookie  # replay pre-callback session cookie
    assert where(client.get(f"{back.path}?{back.query}", follow_redirects=False)) == "/?error=oidc"
    assert "the state has been used already" in warnings.text


def test_a_callback_without_a_sign_in_under_way_is_refused(client, warnings):
    assert where(client.get("/auth/oidc/callback?code=x&state=y", follow_redirects=False)) == "/?error=oidc"
    assert "no sign-in was under way" in warnings.text


@pytest.mark.parametrize(
    "claims, why",
    [
        ({"nonce": "not-the-nonce"}, "the ID token's nonce is not the one sent"),
        ({"nonce": None}, "the ID token's nonce is not the one sent"),
        ({"aud": "another-client"}, "aud"),
        ({"aud": ["another-client", "and-another"]}, "aud"),
        ({"iss": "https://evil.example"}, "iss"),
        ({"exp": 1000}, "exp"),
        ({"iat": 4_000_000_000}, "The token was issued in the future"),
        ({"sub": None}, "sub"),
        ({"sub": ""}, "sub"),
    ],
)
def test_an_id_token_that_will_not_do_is_refused(client, fake, warnings, claims, why):
    fake.claims = claims
    assert sign_in(client, fake) == "/?error=oidc"
    assert why in warnings.text
    assert client.get("/api/signup/oidc").status_code == 404 and client.get("/api/me").status_code == 401


def test_an_id_token_for_this_client_among_others_will_do(client, fake):
    fake.claims = {"aud": ["another-client", fake.client_id], "azp": fake.client_id}
    assert sign_in(client, fake) == "/?signup=oidc"


def test_an_id_token_signed_with_another_key_is_refused(client, fake, warnings):
    fake.signing_key = new_key("key-1", "an impostor's")  # wrong key reusing same kid
    assert sign_in(client, fake) == "/?error=oidc"
    assert "the ID token does not verify" in warnings.text
    fake.signing_key = new_key("key-2")  # unknown kid triggers single JWKS refresh
    assert sign_in(client, fake) == "/?error=oidc"
    assert fake.paths().count("/jwks") == 2


def test_a_new_key_of_the_providers_is_fetched(client, fake):
    assert sign_in(client, fake) == "/?signup=oidc"
    fake.key = fake.signing_key = new_key("key-2")  # provider rotates signing key
    assert sign_in(client, fake) == "/?signup=oidc"
    assert fake.paths().count("/jwks") == 2


def test_an_id_token_signed_with_no_key_is_refused(client, fake, warnings):
    fake.discovery["id_token_signing_alg_values_supported"] = ["none", "HS256"]
    assert sign_in(client, fake) == "/?error=oidc"
    assert "signs ID tokens with none of ours" in warnings.text


def test_a_provider_that_refuses_is_logged_and_not_shown(client, fake, warnings):
    fake.authorize_error = "access_denied"
    reply = come_back(client, fake, start(client))
    assert where(reply) == "/?error=oidc"
    assert "Really" not in reply.text and "Really" not in reply.headers["location"]
    assert "the provider refused: 'access_denied' 'The person said no. <b>Really</b>.'" in warnings.text
    fake.authorize_error, fake.token_error = None, "invalid_grant"
    assert sign_in(client, fake) == "/?error=oidc"
    assert "the token endpoint refused the code: 'invalid_grant' 'Refused: invalid_grant.'" in warnings.text


def test_a_response_from_another_issuer_is_refused(client, fake, warnings):
    fake.send_iss = "https://evil.example"
    assert sign_in(client, fake) == "/?error=oidc"
    assert "/token" not in fake.paths()  # rejected before token exchange
    assert "the authorization response is from 'https://evil.example'" in warnings.text
    fake.send_iss = fake.issuer  # RFC 9207 iss callback parameter
    assert sign_in(client, fake) == "/?signup=oidc"


def test_a_discovery_document_for_another_issuer_is_refused(client, fake, warnings):
    fake.discovery["issuer"] = "https://evil.example"
    assert start(client) == "/?error=oidc"
    assert "names the issuer 'https://evil.example'" in warnings.text
    assert client.get("/api/me").status_code == 401


def test_starting_to_sign_in_is_limited_as_logins_are(world, fake):
    with browser(world, fake, attempts_per_minute=2) as client:
        start(client)
        start(client)
        assert start(client) == "/?error=rate-limited"


def test_starting_twice_keeps_the_last_sign_in(client, fake):
    first = start(client)
    second = start(client)
    assert where(come_back(client, fake, second)) == "/?signup=oidc"
    assert where(come_back(client, fake, first)) == "/?error=oidc"  # superseded by second login flow


# -- --oidc-only mode and admin views ----------------------------------------------


def test_under_oidc_only_no_account_is_made_with_a_password(world, fake):
    in_world(
        world, lambda server: server.store.create_account("Merlin", accounts.hash_password(PASSWORD), WIZARD)
    )
    with browser(world, fake, provider="google", only=True) as client:
        reply = client.post("/api/signup", json={"login": "Bob", "password": PASSWORD})
        assert (reply.status_code, reply.json()) == (
            403,
            {"error": "This world has no password accounts. Sign up with Google."},
        )
        assert client.post("/api/login", json={"login": "merlin", "password": PASSWORD}).status_code == 200


def test_an_admin_sees_who_each_player_is_at_the_provider(world, fake):
    in_world(
        world, lambda server: server.store.create_account("Merlin", accounts.hash_password(PASSWORD), WIZARD)
    )
    app = make_app(world, fake, name="Keycloak")
    with TestClient(app) as alice, TestClient(app) as wizard:
        new_person(alice, fake)
        assert wizard.post("/api/login", json={"login": "merlin", "password": PASSWORD}).status_code == 200
        rows = {row["login"]: row for row in wizard.get("/api/admin/players").json()}
        assert rows["Alice"]["identity"] == {"provider": "Keycloak", "username": "alice"}
        assert rows["Merlin"]["identity"] is None
        reply = wizard.put(f"/api/admin/players/{ALICE}", json={"quota": {"objects": 3}})
        assert reply.json()["identity"] == {"provider": "Keycloak", "username": "alice"}
    # Unconfigured provider identities fall back to displaying the issuer hostname.
    with TestClient(create_app(world, world.server.store, secret=SECRET)) as plain:
        assert plain.post("/api/login", json={"login": "merlin", "password": PASSWORD}).status_code == 200
        rows = {row["login"]: row for row in plain.get("/api/admin/players").json()}
        assert rows["Alice"]["identity"] == {"provider": "id.example", "username": "alice"}


# -- non-OIDC OAuth2 profiles (Discord and GitHub) ---------------------------------


def test_discord_signs_in_with_identify_and_users_me(world):
    fake = FakeProvider("https://discord.com")
    fake.send_iss = "https://discord.com"  # Discord RFC 9207 iss parameter
    fake.next = {"id": "80351110224678912", "username": "nelly", "global_name": "Nelly", "avatar": None}
    with browser(world, fake, provider="discord", signup=False) as client:
        invite = make_invite(world)
        url = start(client, f"?invite={invite['code']}")
        authorize = urlsplit(url)
        assert (
            f"{authorize.scheme}://{authorize.netloc}{authorize.path}"
            == "https://discord.com/oauth2/authorize"
        )
        query = {k: v for k, [v] in parse_qs(authorize.query).items()}
        assert query["scope"] == "identify" and query["code_challenge_method"] == "S256"
        assert query["prompt"] == "none"  # skips repeat consent screen
        assert "nonce" not in query
        assert where(come_back(client, fake, url)) == "/?signup=oidc"
        assert fake.paths() == ["/oauth2/authorize", "/api/oauth2/token", "/api/users/@me"]  # static URLs
        assert client.get("/api/signup/oidc").json()["username"] == "nelly"
        assert finish(client, "Nelly").status_code == 201
        assert client.get("/api/me").json()["identity"] == {"provider": "Discord", "username": "nelly"}
    assert identities(world) == [("https://discord.com", "80351110224678912", 1, "nelly")]


def test_github_signs_in_with_no_scope_and_its_user(world):
    fake = FakeProvider("https://github.com")
    fake.next = {"id": 583231, "login": "octocat", "name": "The Octocat"}
    fake.send_iss = "https://github.com/login/oauth"  # GitHub issuer string check
    with browser(world, fake, provider="github") as client:
        url = start(client)
        authorize = urlsplit(url)
        assert f"{authorize.scheme}://{authorize.netloc}{authorize.path}" == (
            "https://github.com/login/oauth/authorize"
        )
        query = {k: v for k, [v] in parse_qs(authorize.query).items()}
        assert "scope" not in query  # public profile needs no scope parameter
        assert "prompt" not in query  # GitHub does not use prompt=none
        assert where(come_back(client, fake, url)) == "/?signup=oidc"
        token = fake.params("/login/oauth/access_token")
        assert token["client_id"] == fake.client_id  # GitHub expects client_id in form body
        headers = fake.params("/user")
        assert headers["accept"] == "application/vnd.github+json" and headers["user-agent"] == "Moot"
        waiting = client.get("/api/signup/oidc").json()
        assert (waiting["provider"], waiting["username"], waiting["login"]) == (
            "GitHub",
            "octocat",
            "octocat",
        )
        assert finish(client, "octocat").status_code == 201
    assert identities(world) == [("https://github.com", "583231", 1, "octocat")]


def test_a_user_endpoint_that_names_no_one_is_refused(world, warnings):
    fake = FakeProvider("https://github.com")
    fake.next = {"login": "nobody"}  # missing required user id
    with browser(world, fake, provider="github") as client:
        assert sign_in(client, fake) == "/?error=oidc"
    assert "the provider named no subject" in warnings.text


# -- CLI serve OIDC configuration ----------------------------------------------------


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({}, "--oidc-issuer is needed"),
        ({"issuer": "http://id.example"}, "--oidc-issuer is the provider's https URL"),
        ({"issuer": "https://id.example?x=1"}, "--oidc-issuer is the provider's https URL"),
        ({"issuer": "id.example"}, "--oidc-issuer is the provider's https URL"),
        ({"provider": "discord", "issuer": "https://id.example"}, "signs in at https://discord.com"),
        ({"provider": "facebook"}, "--oidc-provider is one of oidc, google, discord, github"),
        ({"provider": "google", "client_id": " "}, "--oidc-client-id is needed"),
        ({"provider": "google", "client_secret": ""}, "$MOOT_OIDC_CLIENT_SECRET is needed"),
        ({"provider": "google", "name": "x" * 41}, "--oidc-name is what the button says"),
    ],
)
def test_settings_that_will_not_do_are_refused(kwargs, error):
    given = {"client_id": "id", "client_secret": "secret", **kwargs}
    with pytest.raises(ValueError, match=re.escape(error)):
        oidc.settings(**given)


def test_settings_take_a_local_issuer_and_the_profiles_own():
    local = oidc.settings(issuer="http://localhost:8080/realms/moot", client_id="id", client_secret="s")
    assert (local.provider, local.issuer, local.name) == (
        "oidc",
        "http://localhost:8080/realms/moot",
        "localhost",
    )
    google = oidc.settings(
        provider="google", issuer="https://accounts.google.com", client_id="id", client_secret="s"
    )
    assert (google.issuer, google.name, google.only) == ("https://accounts.google.com", "Google", False)
    assert "hidden" not in repr(oidc.settings(provider="github", client_id="i", client_secret="hidden"))
