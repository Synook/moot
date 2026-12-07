"""Tests for configurable new-player prototypes, starter features, and the ``players()`` builtin.

Covers player lookup across custom player prototypes, ``make_player`` configuration, all signup flows
(password, invite, passkey, OIDC), and admin settings validation.
"""

from __future__ import annotations

import logging

import pytest
from authenticator import Authenticator
from fakeprovider import FakeProvider
from fakeworld import FakeWorld
from game import new_game
from starlette.testclient import TestClient
from website import Browser

from moot.core import build_world, make_player
from moot.core.world import (
    NEW_PLAYER_FEATURES,
    NEW_PLAYER_PROTOTYPE,
    PlayerNameTaken,
    check_new_player_features,
    check_new_player_prototype,
    player_named,
)
from moot.gateway import Limits, create_app, oidc
from moot.gateway.admin import ONLY_WIZARDS_NEW_PLAYERS
from moot.gateway.app import NAME_TAKEN
from moot.runtime import objref
from moot.world import DB, Server, Store, editing, invites, moderation

SYS, ROOT, WIZARD = 0, 1, 2
SECRET = "a secret for tests"
PASSWORD = "correct horse battery staple"
PUBLIC_URL = "https://moot.example"
FISH_VERB = "def swim():\n    player.tell('You swim.')\n"


def sys_ref(db: DB, key: str) -> int:
    return db.get_value(SYS, key)["__obj__"]


def prototype(db: DB, name: str = "generic fish", owner: int = WIZARD, parent: int | None = None) -> int:
    """Create a fertile player prototype owned by ``owner`` with a ``swim`` command."""
    oid = db.create(sys_ref(db, "player") if parent is None else parent, owner=owner, fertile=True)
    db.set_value(oid, "name", name)
    db.add_verb(oid, "swim", FISH_VERB, owner=owner, perms="rx", commands=["swim"])
    return oid


def feature(db: DB, name: str, owner: int = WIZARD, *, shared: bool = True) -> int:
    """Create a thing owned by ``owner`` with a ``splash`` command, optionally marked as a shared feature."""
    oid = db.create(sys_ref(db, "thing"), owner=owner)
    db.set_value(oid, "name", name)
    if shared:
        db.set_value(oid, "feature", True)
    code = "def splash():\n    player.tell('You splash.')\n"
    db.add_verb(oid, "splash", code, owner=owner, perms="rx", commands=["splash"])
    return oid


def features_of(db: DB, who: int) -> list[int]:
    return [ref["__obj__"] for ref in db.get_value(who, "features")]


# -- players() and core player lookup commands --------------------------------------------------------------


@pytest.fixture
def game(runtime):
    """Create a core world with Alice, Bob, Wizard, and Carol (from a custom 'fish' player prototype)."""
    with Store(":memory:") as store:
        game = new_game(runtime, store)
        game.players["Wizard"] = WIZARD
        db = game.db
        game.fish = prototype(db)
        db.set_meta(NEW_PLAYER_PROTOTYPE, game.fish)
        game.join("Carol")
        db.set_meta(NEW_PLAYER_PROTOTYPE, None)
        for name, oid in game.players.items():
            store.create_account("Merlin" if oid == WIZARD else name, None, oid)
        yield game


def test_players_is_every_player_whatever_prototype_they_are_made_from_and_anyones_to_ask(game):
    db, players = game.db, game.players
    carol = players["Carol"]
    assert db.obj(carol)["parent"] == game.fish and db.obj(players["Alice"])["parent"] == sys_ref(
        db, "player"
    )
    # Excludes prototypes, non-self-owned puppets, and toaded players reparented to sys.thing.
    shadow = db.create(players["Bob"], owner=players["Bob"])
    dave = game.join("Dave")
    game.server.store.create_account("Dave", None, dave)
    moderation.delete_player(game.server, dave, moderation.KEEP)
    assert db.valid(dave) and db.obj(dave)["parent"] == sys_ref(db, "thing")  # toaded player
    code = "def everyone():\n    return players()\n"
    db.add_verb(players["Bob"], "everyone", code, owner=players["Bob"])
    expected = [objref(o) for o in (WIZARD, players["Alice"], players["Bob"], carol)]
    assert game.server.command(players["Bob"], players["Bob"], "everyone") == ("done", expected)
    assert editing.players(db) == [WIZARD, players["Alice"], players["Bob"], carol]
    assert game.fish not in editing.players(db) and shadow not in editing.players(db)
    code = "def wrong():\n    return _players(1)\n"
    db.add_verb(players["Bob"], "wrong", code, owner=players["Bob"])
    outcome = game.server.command(players["Bob"], players["Bob"], "wrong")
    assert outcome.kind == "error" and "TypeError" in str(outcome.detail)


def test_each_command_that_names_a_player_finds_one_made_from_a_prototype(game):
    # Core commands find players from custom player prototypes, not only direct children of sys.player.
    assert game.do("Alice", "@join Carol") == ("failed", "You are already with Carol.")
    game.do("Wizard", "@create a pebble")
    game.heard()
    for who, line, said in [
        ("Wizard", "@allow Carol here", "Carol can come into Nowhere even when it is locked."),
        ("Alice", "@grants Carol", "Carol has programmer."),
        ("Alice", "@gag Carol", "You gag Carol. You hear nothing more from them until you @ungag Carol."),
        ("Alice", "@ungag Carol", "You hear Carol again."),
        ("Alice", "page Carol hi", "Carol is not connected. Your page waits in their messages."),
        ("Alice", "@quota Carol", "Carol's quota is 100 objects, the world's default. Carol owns 0."),
        ("Wizard", "@quota Carol is 5", "Carol's quota is 5 objects. Carol owns 0."),
        ("Wizard", "@grant Carol admin", "You grant admin to Carol."),
        ("Wizard", "@revoke Carol admin", "You take admin from Carol."),
        ("Wizard", "@wizard Carol", "Carol is a wizard now."),
        ("Wizard", "@dewizard Carol", "Carol is no longer a wizard."),
        ("Wizard", "@boot Carol", "Carol is not connected."),
        ("Wizard", "@disable Carol", "You disable the account of Carol. They can't log in until you @enable "
         "Carol."),
        ("Wizard", "@enable Carol", "You enable the account of Carol. They can log in again."),
        ("Wizard", "@chown pebble to Carol", f"Carol now owns a pebble (#{game.named('a pebble')}). So do "
         "its "
         "properties and verbs that were Wizard's."),
        ("Wizard", "@toad Carol", f"You toad Carol. Their account is gone. The toad Carol (former player) "
         f"(#{game.players['Carol']}) keeps their 1 object."),
    ]:  # fmt: skip
        assert game.do(who, line) == ("done", None), line
        assert game.heard()[who][0] == said, line


def test_no_two_players_share_a_name_whatever_prototype_either_is_made_from(game):
    db = game.db
    assert (
        player_named(db, "CAROL") == game.players["Carol"]
        and player_named(db, "alice") == game.players["Alice"]
    )
    assert game.do("Bob", "@name me as carol") == ("failed", "Another player is already called Carol.")
    assert game.do("Carol", "@name me as BOB") == ("failed", "Another player is already called Bob.")
    with pytest.raises(PlayerNameTaken, match="Another player is already called Carol."):
        make_player(db, "Carol")


def test_dewizard_counts_a_wizard_made_from_a_prototype(game):
    # Wizard counts include wizards from custom player prototypes, not only direct sys.player children.
    db = game.db
    db.set_parent(WIZARD, game.fish)
    db.set_wizard(game.players["Alice"], True)
    assert game.do("Wizard", "@dewizard Alice") == ("done", None)
    assert not db.is_wizard(game.players["Alice"])


# -- new-player settings and make_player ---------------------------------------------------------------------


def new_world() -> DB:
    db = DB()
    build_world(db)
    return db


def test_unset_a_new_player_is_made_as_before():
    db = new_world()
    who = make_player(db, "Alice")
    assert db.obj(who)["parent"] == sys_ref(db, "player")
    assert "features" not in db.objects[who]["props"] and db.get_value(who, "features") == []
    assert check_new_player_prototype(db, None) is None and check_new_player_features(db, []) == []
    # Selecting sys.player normalizes to None (the default).
    assert check_new_player_prototype(db, sys_ref(db, "player")) is None


def test_a_new_player_is_made_from_the_prototype_and_starts_with_the_features():
    db = new_world()
    fish, poses = prototype(db), sys_ref(db, "pose_feature")
    fin = feature(db, "fin")
    db.set_meta(NEW_PLAYER_PROTOTYPE, check_new_player_prototype(db, fish))
    db.set_meta(NEW_PLAYER_FEATURES, check_new_player_features(db, [poses, fin, poses]))
    assert db.meta[NEW_PLAYER_FEATURES] == [poses, fin]  # deduplicated
    who = make_player(db, "Alice")
    assert db.obj(who)["parent"] == fish and db.owner(who) == who
    record = db.objects[who]["props"]["features"]
    assert (record["value"], record["owner"]) == ([objref(poses), objref(fin)], who)  # owned via rc
    # Prototype-defined features come first and duplicates are removed.
    pond = feature(db, "pond")
    db.set_value(fish, "features", [objref(pond), objref(fin)])
    assert features_of(db, make_player(db, "Bob")) == [pond, fin, poses]


def test_players_made_before_keep_their_parent_and_features():
    db = new_world()
    before = make_player(db, "Alice")
    fish, fin = prototype(db), feature(db, "fin")
    db.set_meta(NEW_PLAYER_PROTOTYPE, fish)
    db.set_meta(NEW_PLAYER_FEATURES, [fin])
    during = make_player(db, "Bob")
    db.set_meta(NEW_PLAYER_PROTOTYPE, None)
    db.set_meta(NEW_PLAYER_FEATURES, [])
    after = make_player(db, "Carol")
    assert db.obj(before)["parent"] == db.obj(after)["parent"] == sys_ref(db, "player")
    assert db.obj(during)["parent"] == fish
    assert (features_of(db, before), features_of(db, during), features_of(db, after)) == ([], [fin], [])


def test_what_is_no_prototype_of_players_is_refused_with_a_plain_message():
    db = new_world()
    alice, bob = make_player(db, "Alice"), make_player(db, "Bob")
    lamp = db.create(sys_ref(db, "thing"), owner=WIZARD, fertile=True)
    db.set_value(lamp, "name", "brass lamp")
    fish = prototype(db)
    shy = prototype(db, "shy fish")
    db.set_fertile(shy, False)
    bobs = prototype(db, "Bob's fish", owner=bob, parent=fish)
    guppy = prototype(db, "guppy", parent=bobs)
    salmon = prototype(db, "salmon")
    db.add_verb(salmon, "leap", "def leap():\n    pass\n", owner=bob)
    trout = prototype(db, "trout")
    db.add_prop(trout, "scales", 3, owner=bob, perms="rc")
    gone = prototype(db, "gone fish")
    db.recycle(gone)
    for value, error in [
        ("#5", "New players are made from an object. Give its number, or null for the generic player."),
        (True, "New players are made from an object. Give its number, or null for the generic player."),
        (gone, f"There is no #{gone}."),
        (lamp, f"Brass lamp #{lamp} isn't made from the generic player. Choose a prototype that is."),
        (alice, f"Alice #{alice} is a player. Choose a prototype made from the generic player."),
        (shy, f"Shy fish #{shy} isn't fertile. Make it fertile first."),
        (bobs, f"Bob's fish #{bobs} is Bob's. A wizard must own it and what it is made from."),
        (
            guppy,
            f"Guppy #{guppy} is made from Bob's fish #{bobs}, which is Bob's. A wizard must own it and what "
            "it "
            "is made from.",
        ),
        (salmon, f"Bob owns the verb leap on salmon #{salmon}. A wizard must own it."),
        (trout, f"Bob owns the property scales on trout #{trout}. A wizard must own it."),
    ]:
        with pytest.raises(ValueError) as refused:
            check_new_player_prototype(db, value)
        assert str(refused.value) == error, value
    assert check_new_player_prototype(db, fish) == fish


def test_what_is_no_feature_for_every_new_player_is_refused_with_a_plain_message():
    db = new_world()
    alice, bob = make_player(db, "Alice"), make_player(db, "Bob")
    fish, room, building = prototype(db), sys_ref(db, "start_room"), sys_ref(db, "building")
    private = feature(db, "private fin", shared=False)
    bobs = feature(db, "Bob's fin", owner=bob)
    many = [feature(db, f"fin {n}") for n in range(21)]
    for value, error in [
        ("fin", "New players' features are a list of objects' numbers."),
        ([True], "New players' features are a list of objects' numbers."),
        (many, "A player has 20 features at most."),
        ([999], "There is no #999."),
        ([alice], f"Alice #{alice} can't be a feature. A feature is a thing."),
        ([fish], f"Generic fish #{fish} can't be a feature. A feature is a thing."),
        ([room], f"The First Room #{room} can't be a feature. A feature is a thing."),
        (
            [building],
            f"Building commands #{building} is a command set. A grant gives it, so it can't be a feature.",
        ),
        (
            [private],
            f"New players can't use private fin #{private}. It isn't fertile, and its owner hasn't made it a "
            "feature.",
        ),
        ([bobs], f"Bob's fin #{bobs} is Bob's. A wizard must own it and what it is made from."),
    ]:
        with pytest.raises(ValueError) as refused:
            check_new_player_features(db, value)
        assert str(refused.value) == error, value
    db.set_fertile(private, True)  # fertile objects also qualify
    poses = sys_ref(db, "pose_feature")
    assert check_new_player_features(db, [poses, private]) == [poses, private]


def test_make_player_checks_each_again_and_leaves_out_what_will_not_do_now(caplog):
    db = new_world()
    bob = make_player(db, "Bob")
    fish, fin, gill = prototype(db), feature(db, "fin"), feature(db, "gill")
    db.set_meta(NEW_PLAYER_PROTOTYPE, fish)
    db.set_meta(NEW_PLAYER_FEATURES, [fin, gill])
    # Invalidate previously accepted prototype/features via builder verb, ownership change, and recycle.
    db.add_verb(fish, "leap", "def leap():\n    pass\n", owner=bob)
    db.set_owner(fin, bob)
    db.recycle(gill)
    caplog.set_level(logging.WARNING, logger="moot.core.world")
    who = make_player(db, "Alice")
    assert db.obj(who)["parent"] == sys_ref(db, "player") and features_of(db, who) == []
    assert [r.getMessage() for r in caplog.records] == [
        f"A new player is made from the generic player, not #{fish}: Bob owns the verb leap on generic fish "
        f"#{fish}. A wizard must own it.",
        f"A new player starts without #{fin} as a feature: Fin #{fin} is Bob's. A wizard must own it and "
        "what "
        "it is made from.",
        f"A new player starts without #{gill} as a feature: There is no #{gill}.",
    ]


# -- signup flows: password, invite, passkey, and OIDC -----------------------------------------------------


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
        db.set_meta("public_url", PUBLIC_URL)  # required for passkey RP origin
        store.save_db(db)
        return Server(db, runtime, store)

    world = FakeWorld(make_server)
    yield world
    world.call(lambda server: server.store.close()).result()
    world.stop()


def in_world(world, fn):
    return world.call(fn).result()


def test_each_way_a_player_is_made_uses_both_settings(world):
    fake = FakeProvider()
    settings = oidc.settings(
        provider="oidc", issuer=fake.issuer, client_id=fake.client_id, client_secret=fake.client_secret
    )
    provider = oidc.Provider(settings, f"{PUBLIC_URL}/auth/oidc/callback", transport=fake.transport)
    app = create_app(
        world,
        world.server.store,
        secret=SECRET,
        limits=Limits(attempts_per_minute=100, accounts_per_day=10),  # allow all signup flows in one test
        clock=Clock(),
        oidc=provider,
    )

    def choose(server) -> tuple[int, int, int]:
        db = server.db
        fish, fin = prototype(db), feature(db, "fin")
        db.set_meta(NEW_PLAYER_PROTOTYPE, fish)
        db.set_meta(NEW_PLAYER_FEATURES, [fin, sys_ref(db, "pose_feature")])
        invite = invites.make(server.store, WIZARD, uses=1)
        return fish, fin, invite["code"]

    fish, fin, code = in_world(world, choose)
    made: dict[str, int] = {}
    with TestClient(app) as client:  # password signup
        reply = client.post("/api/signup", json={"login": "Alice", "password": PASSWORD})
        made["password"] = reply.json()["player"]
    with TestClient(app) as client:  # invite signup
        reply = client.post("/api/signup", json={"login": "Bob", "password": PASSWORD, "invite": code})
        made["invite"] = reply.json()["player"]
    with TestClient(app) as client:  # passkey signup
        reply = client.post("/api/passkeys/signup/options", json={"login": "Carol"})
        credential = Authenticator().create(reply.json()["options"], PUBLIC_URL)
        made["passkey"] = client.post("/api/passkeys/signup", json={"credential": credential}).json()[
            "player"
        ]
    with TestClient(app) as client:  # OIDC signup
        url = client.get("/auth/oidc/login", follow_redirects=False).headers["location"]
        back = fake.browser.get(url, follow_redirects=False).headers["location"]
        assert client.get(back.removeprefix(PUBLIC_URL), follow_redirects=False).headers["location"] == (
            "/?signup=oidc"
        )
        made["provider"] = client.post("/api/signup/oidc", json={"login": "Dave"}).json()["player"]

    def made_from(server) -> dict[str, tuple[int, list[int]]]:
        db = server.db
        poses = sys_ref(db, "pose_feature")
        assert all(features_of(db, who) == [fin, poses] for who in made.values())
        return {way: db.obj(who)["parent"] for way, who in made.items()}

    assert in_world(world, made_from) == dict.fromkeys(("password", "invite", "passkey", "provider"), fish)
    # Player name uniqueness applies across all prototypes.
    in_world(world, lambda server: server.db.set_value(made["password"], "name", "Ann"))
    with TestClient(app) as client:
        reply = client.post("/api/signup", json={"login": "ann", "password": PASSWORD})
        assert (reply.status_code, reply.json()) == (409, {"error": NAME_TAKEN})


# -- admin settings API ------------------------------------------------------------------------------------


def test_a_wizard_alone_sets_what_new_players_are_made_from_and_start_with(site, alice, wizard):
    def make(server) -> tuple[int, int, int]:
        db = server.db
        fish, fin = prototype(db), feature(db, "fin")
        server.created(fish, fin)
        return fish, fin, sys_ref(db, "pose_feature")

    fish, fin, poses = site.world(make)
    settings = wizard.get("/api/admin/settings").json()
    assert (settings["new_player_prototype"], settings["new_player_features"]) == (None, [])
    reply = wizard.put(
        "/api/admin/settings", {"new_player_prototype": fish, "new_player_features": [poses, fin]}
    )
    assert reply.status_code == 200
    assert reply.json()["new_player_prototype"] == {"id": fish, "name": "generic fish", "problem": None}
    assert reply.json()["new_player_features"] == [
        {"id": poses, "name": "social poses", "problem": None},
        {"id": fin, "name": "fin", "problem": None},
    ]
    carol = Browser(site, "Carol")
    assert site.world(lambda server: server.db.obj(carol.player)["parent"]) == fish
    with carol.connected():
        for line, said in [("swim", "You swim."), ("splash", "You splash."), ("wave", "You wave.")]:
            carol.type(line)
            assert carol.heard() == [said], line
    # Non-wizard admins can view new-player settings but cannot modify them.
    assert (
        wizard.put(f"/api/admin/players/{alice.player}", {"grants": ["admin", "programmer"]}).status_code
        == 200
    )
    assert alice.get("/api/admin/settings").json()["new_player_prototype"]["id"] == fish
    for body in ({"new_player_prototype": None, "signup": False}, {"new_player_features": []}):
        reply = alice.put("/api/admin/settings", body)
        assert (reply.status_code, reply.json()) == (403, {"error": ONLY_WIZARDS_NEW_PLAYERS})
    settings = wizard.get("/api/admin/settings").json()
    assert settings["signup"] is True and settings["new_player_features"][1]["id"] == fin
    # Invalid prototype or feature IDs return 400 with an explanation and leave settings unchanged.
    building = site.sys("building")
    for body, error in [
        ({"new_player_prototype": poses}, f"Social poses #{poses} isn't made from the generic player. "
         "Choose a "
         "prototype that is."),
        ({"new_player_features": [building], "signup": False}, f"Building commands #{building} is a "
         "command set. "
         "A grant gives it, so it can't be a feature."),
        ({"new_player_features": "fin"}, "New players' features are a list of objects' numbers."),
    ]:  # fmt: skip
        reply = wizard.put("/api/admin/settings", body)
        assert (reply.status_code, reply.json()) == (400, {"error": error})
    assert wizard.get("/api/admin/settings").json()["signup"] is True
    # Settings report stale/invalid entries, new players skip them, and sys.player clears the override.
    site.world(lambda server: server.db.set_value(fin, "feature", False))
    reply = wizard.put("/api/admin/settings", {"new_player_prototype": site.sys("player")})
    assert reply.json()["new_player_prototype"] is None
    assert reply.json()["new_player_features"][1] == {
        "id": fin,
        "name": "fin",
        "problem": f"New players can't use fin #{fin}. It isn't fertile, and its owner hasn't made it a "
        "feature.",
    }
    dave = Browser(site, "Dave")

    def dave_is(server) -> tuple[int, list[int]]:
        return server.db.obj(dave.player)["parent"], features_of(server.db, dave.player)

    assert site.world(dave_is) == (site.sys("player"), [poses])
    with Store(site.path) as other:  # persisted in SQLite
        meta = other.load().meta
        assert (meta[NEW_PLAYER_PROTOTYPE], meta[NEW_PLAYER_FEATURES]) == (None, [poses, fin])
    assert site.world(lambda server: server.db.obj(carol.player)["parent"]) == fish  # keeps prototype
