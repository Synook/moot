"""Tests for player identity rules, confusable-name checks, rename announcements, and former-name history."""

from __future__ import annotations

import pytest
from game import Game, keeping, new_game

from moot.core import make_player
from moot.core.world import PlayerNameTaken
from moot.runtime import objref
from moot.world import editing, names
from moot.world.errors import Vetoed
from moot.world.names import NameClash, alike

SYS, WIZARD = 0, 2


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def game(runtime) -> Game:
    """Create a core world with Alice, Bob, Wizard, and a SQLite store for former-name history."""
    game = new_game(runtime)
    game.players["Wizard"] = WIZARD
    keeping(game)
    game.server.clock = Clock()
    return game


def present(game: Game, *names: str) -> None:
    """Mark the named players as online with zero idle time."""
    online = {game.players[name]: (0.0, 0.0) for name in names}
    game.server.online = lambda: list(online)
    game.server.presence = online.get


def texts(game: Game) -> dict[str, list[dict]]:
    """Drain text events grouped by player name, excluding ``object_changed`` notifications."""
    out: dict[str, list[dict]] = {}
    for oid, event in game.server.drain_events():
        if event["type"] in ("text", "error"):
            out.setdefault(game.db.name(oid), []).append(event)
    return out


def words(game: Game) -> dict[str, list[str]]:
    return {name: [e["text"] for e in events] for name, events in texts(game).items()}


# -- confusable name matching ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b", "clash"),
    [
        ("Iark", "lark", True),  # uppercase I confusable with lowercase l
        ("lark", "1ark", True),  # digit 1 confusable with lowercase l
        ("Ian", "lan", True),
        ("Ian", "Lan", False),  # uppercase L is distinct from uppercase I
        ("Lan", "lan", True),  # case-insensitive match
        ("Bob", "B0b", True),  # letter O/o confusable with digit 0
        ("Oscar", "0scar", True),
        ("moss", "rnoss", True),  # 'rn' confusable with 'm'
        ("wren", "vvren", True),  # 'vv' confusable with 'w'
        ("Ann Marie", "annmarie", True),  # spaces and punctuation (- ' . _) are ignored
        ("Ann-Marie", "Ann'Marie", True),
        ("l.ark", "lark", True),
        ("Lark", "L_ARK", True),
        ("IaRK", "lark", True),  # matches via skeleton after case/glyph folding
        ("Iark", "Lark", False),  # uppercase L is not confusable with uppercase I
        ("lark", "iark", False),  # lowercase i has a dot and does not match l
        ("Alice", "Allce", False),
        ("vexdecoy", "lark", False),
    ],
)
def test_two_names_clash_the_same_ignoring_case_or_once_look_alikes_count_as_one(a, b, clash):
    assert alike(a, b) is clash and alike(b, a) is clash


def test_like_names_another_player_first_one_called_so_in_any_case(game):
    db = game.db
    lark, lark2 = game.join("lark"), game.join("lark 2")
    assert names.like(db, "Iark") == lark and names.like(db, "IARK 2") == lark2
    assert names.like(db, "lark", but=lark) is None  # ignores the player's own object ID
    db.set_value(lark2, "name", "Iark")  # simulate legacy pre-rule collision
    assert names.like(db, "LARK") == lark  # exact case-insensitive match takes priority over lookalike
    assert names.like(db, "l.ark") == lark  # ties break by lowest object ID
    assert names.like(db, "a lark") is None


# -- name uniqueness enforcement across all write paths ----------------------------------------------


def test_at_name_refuses_a_name_too_like_another_players_and_says_whose(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    lark = game.join("lark")
    for name in ("moss", "wren", "Ian"):
        game.join(name)
    game.server.drain_events()
    kind, said = game.do("Bob", "@name me as Iark")
    assert (kind, said) == ("failed", "Iark looks like lark, another player. Choose another name.")
    [error] = texts(game)["Bob"]
    assert error["parts"] == [  # error is a Text highlighting the conflicting player
        "Iark looks like ",
        {"id": lark, "name": "lark", "kind": "player"},
        ", another player. Choose another name.",
    ]
    for name, other in [
        ("  l_ark ", "lark"),
        ("IARK", "lark"),
        ("rnoss", "moss"),
        ("vvren", "wren"),
        ("lan", "Ian"),
        ("A1ice", "Alice"),
    ]:
        said = f"{name.strip()} looks like {other}, another player. Choose another name."
        assert game.do("Bob", f"@name me as {name}") == ("failed", said), name
    # Exact case-insensitive collisions are still rejected by core set_name.
    assert game.do("Bob", "@name me as LARK") == ("failed", "Another player is already called lark.")
    assert db.name(bob) == "Bob"
    # Distinct capitals (L vs I) are allowed, players can adjust their own capitalization/punctuation,
    # and non-player things can take any name.
    assert game.do("Bob", "@name me as Lan") == ("done", None)
    assert game.do("lark", "@name me as La.rk") == ("done", None)
    assert game.do("Alice", "@create Iark") == ("done", None)
    assert game.do("Alice", "@name Iark as LARK") == ("done", None)
    assert db.name(game.named("LARK")) == "LARK" and db.name(lark) == "La.rk"
    assert alice in names.players(db)


def test_every_write_of_a_players_name_keeps_the_rule_but_names_already_in_the_world_stay(game):
    db, server, bob = game.db, game.server, game.players["Bob"]
    lark = game.join("lark")
    said = "Iark looks like lark, another player. Choose another name."
    # Wizard property writes via console fail cleanly with Failure.
    assert game.do("Wizard", f";Obj({bob}).name = 'Iark'") == ("failed", said)
    assert game.do("Wizard", f";Obj({bob}).set_name('Iark')") == ("failed", said)
    caught = f"def act():\n    try:\n        Obj({bob}).name = 'Iark'\n    except Failure as e:\n"
    caught += "        return str(e)\n"
    db.add_verb(WIZARD, "act", caught, owner=WIZARD)
    assert server.command(WIZARD, WIZARD, "act") == ("done", said)  # catching Failure leaves name unchanged
    # Editor writes (via setter and direct wizard write) also enforce uniqueness.
    with pytest.raises(Vetoed, match=said):
        server.write_through_setter(WIZARD, bob, "name", "Iark")
    with pytest.raises(NameClash, match=said) as refused:
        editing.write_prop(db, WIZARD, bob, "name", "Iark")
    assert refused.value.other == lark
    # Account signup rejects confusable player names.
    with pytest.raises(PlayerNameTaken, match=said):
        make_player(db, "Iark")
    assert db.name(bob) == "Bob" and names.like(db, "Iark") == lark
    # Existing legacy collisions remain valid, and those players can still rename to unique names.
    carol = game.join("Carol")
    db.set_value(carol, "name", "Iark")  # simulate legacy confusable name in DB
    game.players["Iark"] = carol
    assert game.do("lark", "say hello") == ("done", None)
    assert game.do("Iark", "@name me as Iark the Second") == ("done", None)
    assert game.do("Iark", "@name me as Iark") == ("failed", said)
    # Non-player objects are exempt from player-name uniqueness rules.
    rock = db.create(game.sys("thing"), owner=bob)
    db.set_value(rock, "name", "a rock")
    assert game.do("Wizard", f";Obj({rock}).name = 'lark'")[0] == "done"


# -- rename announcements and former-name history ----------------------------------------------------


def test_a_players_new_name_is_said_to_everyone_connected_in_their_room_in_a_line_of_the_worlds(game):
    db, server, store = game.db, game.server, game.server.store
    alice, bob = game.players["Alice"], game.players["Bob"]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    carol = game.join("Carol")
    editing.relocate(db, carol, garden)
    present(game, "Alice", "Bob", "Carol", "Wizard")
    texts(game)
    # Renaming broadcasts an announcement to the room (old name plain, new name as an object part).
    # The renaming player already gets command confirmation; players in other rooms hear nothing.
    assert game.do("Bob", "@name me as vexdecoy") == ("done", None)
    said = texts(game)
    assert said["vexdecoy"] == [
        {"type": "text", "text": "You rename Bob to vexdecoy.", "run": said["vexdecoy"][0]["run"]}
    ]
    assert said["Alice"] == [
        {
            "type": "text",
            "text": "Bob is now called vexdecoy.",
            "parts": ["Bob is now called ", {"id": bob, "name": "vexdecoy", "kind": "player"}, "."],
        }
    ]  # server-generated event: no run id or via attribution
    assert "Carol" not in said and "Wizard" not in said
    # When a wizard renames a player remotely, the renamed player is also notified.
    server.clock.now += 60
    assert game.do("Wizard", f";Obj({bob}).set_name('Quill')")[0] == "done"
    assert words(game) == {
        "Wizard": ["=> 'Quill'"],
        "Alice": ["vexdecoy is now called Quill."],
        "Quill": ["vexdecoy is now called Quill."],
    }
    # Announcements still fire even if the verb fails after writing the name.
    server.clock.now += 60
    game.builder_verb(bob, "def rename_and_fail():\n    this.set_name('Wren')\n    fail('No.')\n", "Bob")
    assert server.command(bob, bob, "rename_and_fail") == ("failed", "No.")
    assert words(game) == {"Wren": ["No."], "Alice": ["Quill is now called Wren."]}
    # Renaming and immediately reverting within the same task produces no announcement or history entry.
    game.builder_verb(
        bob, "def back():\n    this.set_name('Wren the Bold')\n    this.set_name('Wren')\n", "Bob"
    )
    assert server.command(bob, bob, "back") == ("done", None)
    assert words(game) == {}
    # Renaming non-player objects emits no announcement.
    assert game.do("Alice", "@create a lamp") == ("done", None)
    assert game.do("Alice", "drop lamp") == ("done", None)
    texts(game)
    assert game.do("Alice", "@name lamp as a brass lamp") == ("done", None)
    assert words(game) == {"Alice": ["You rename a lamp to a brass lamp."]}
    # Renaming a player located nowhere emits no announcement.
    editing.relocate(db, bob, None)
    server.clock.now += 60
    assert game.do("Wizard", f";Obj({bob}).set_name('Nobody')")[0] == "done"
    assert words(game) == {"Wizard": ["=> 'Nobody'"]}
    # Former names are recorded newest-first with the timestamp when each name ended.
    assert store.former_names(bob) == {
        bob: [
            {"name": "Wren", "until": 1180.0},
            {"name": "Quill", "until": 1120.0},
            {"name": "vexdecoy", "until": 1060.0},
            {"name": "Bob", "until": 1000.0},
        ]
    }
    assert store.former_names(alice) == {}  # non-player renames are not recorded


def test_a_rename_made_in_the_editor_is_said_and_kept_too(game):
    db, server, store, bob = game.db, game.server, game.server.store, game.players["Bob"]
    present(game, "Alice", "Bob")
    texts(game)
    server.write_through_setter(WIZARD, bob, "name", "Robert")  # PUT /api/objects/{id}/props/name path
    server.persist()  # persist changes as WorldService does
    assert words(game) == {"Alice": ["Bob is now called Robert."], "Robert": ["Bob is now called Robert."]}
    editing.write_prop(db, WIZARD, bob, "name", "Rob")  # direct wizard write bypassing setter
    server.persist()
    assert words(game) == {"Alice": ["Robert is now called Rob."], "Rob": ["Robert is now called Rob."]}
    assert [n["name"] for n in store.former_names(bob)[bob]] == ["Robert", "Bob"]


def test_a_deleted_players_former_names_go_with_their_account(game):
    db, server, store, bob = game.db, game.server, game.server.store, game.players["Bob"]
    store.create_account("Bob", None, bob)
    assert game.do("Bob", "@name me as Robert") == ("done", None)
    assert store.former_names(bob) == {bob: [{"name": "Bob", "until": 1000.0}]}
    source = f"def act():\n    delete_player(Obj({bob}), 'keep')\n"
    db.add_verb(WIZARD, "act", source, owner=WIZARD)
    assert server.command(WIZARD, WIZARD, "act") == ("done", None)
    assert store.former_names() == {}
    assert db.name(bob) == "Robert (former player)"  # toading turns player into a thing; no rename recorded


# -- names in inbox and letters ----------------------------------------------------------------------


def walk(value):
    """Recursively yield every dict inside ``value``."""
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item)


def test_letters_find_a_renamed_player_by_their_new_name_and_no_card_of_the_inbox_says_whose(game):
    # Server-side @send resolves players by current name, and inbox/letter cards include player status
    # without leaking owner metadata (including for toaded former players).
    db, server, store = game.db, game.server, game.server.store
    alice, bob = game.players["Alice"], game.players["Bob"]
    carol = game.join("Carol")
    present(game, "Alice", "Bob")
    texts(game)
    assert game.do("Bob", "@name me as vexdecoy") == ("done", None)
    assert words(game)["Alice"] == ["Bob is now called vexdecoy."]
    assert game.do("Alice", "@send vexdecoy the boat leaves at eight") == ("done", None)
    told = words(game)
    assert told["vexdecoy"] == ["Alice sends you a message: the boat leaves at eight"]
    kind, said = game.do("Alice", "@send Bob are you there?")
    assert kind == "failed" and said.startswith("There is no player called Bob.")
    assert [m["text"] for m in store.conversation(bob, alice)] == ["the boat leaves at eight"]
    assert game.do("Alice", "@name me as vexdec0y") == (
        "failed",
        "vexdec0y looks like vexdecoy, another player. Choose another name.",
    )
    # Verify inbox and letter cards for a toaded sender alongside an active player.
    assert game.do("Carol", "@send vexdecoy hello from Carol") == ("done", None)
    store.create_account("Carol", None, carol)
    db.add_verb(WIZARD, "act", f"def act():\n    delete_player(Obj({carol}), 'keep')\n", owner=WIZARD)
    assert server.command(WIZARD, WIZARD, "act") == ("done", None)
    texts(game)
    for line in ("@inbox", "@read Alice", f"@read #{carol}", "@send Alice"):
        assert game.do("Bob", line) == ("done", None), line
    shown = [e for e in texts(game)["vexdecoy"] if e.get("card") is not None]
    assert [e["kind"] for e in shown] == ["inbox", "letters", "letters", "compose"]
    parts = [p for e in shown for p in walk([e["parts"], e["card"]]) if "kind" in p and "id" in p]
    assert {p["id"] for p in parts} == {alice, carol}
    assert not any("owner" in p for p in parts)
    assert {"id": carol, "name": "Carol (former player)", "kind": "thing"} in parts  # toaded: plain thing
    assert {"id": alice, "name": "Alice", "kind": "player", "status": "idle"} in parts  # player status only


# -- player identity predicate -----------------------------------------------------------------------


def test_what_is_made_from_the_generic_player_but_owns_itself_not_is_no_player_anywhere(game):
    # A player must both descend from sys.player and own itself. Objects created from sys.player by
    # another owner are regular things (not listed by players() and recyclable by their owner).
    db, server, alice, bob = game.db, game.server, game.players["Alice"], game.players["Bob"]
    start = game.sys("start_room")
    puppet = db.create(game.sys("player"), owner=alice)
    db.set_value(puppet, "name", "Bob's double")
    editing.relocate(db, puppet, start)
    server.created(puppet)
    assert puppet not in names.players(db) and puppet not in editing.players(db)
    assert not server.is_player(puppet) and not names.is_player(db, puppet)
    assert all(server.is_player(p) for p in (alice, bob, WIZARD))
    # Puppet objects are typed as things and excluded from location-event people lists.
    present(game, "Alice", "Bob")
    texts(game)
    assert game.do("Alice", "look") == ("done", None)
    [card] = [e for e in texts(game)["Alice"] if e.get("kind") == "room"]
    assert {
        "id": puppet,
        "name": "Bob's double",
        "kind": "thing",
        "owner": {"id": alice, "name": "Alice"},
    } in card["parts"]
    server.locate(alice)
    [where] = [e for who, e in server.drain_events() if who == alice and e["type"] == "location"]
    assert [p["id"] for p in where["players"]] == [bob]
    # set_player rejects puppets, paging ignores them, and owners can recycle them normally.
    kind, said = game.do("Wizard", f";set_player(Obj({puppet}))")
    assert kind == "error" and f"#{puppet} is not a player, so it can't be the player" in said
    assert game.do("Alice", "page Bob's double hello")[0] == "failed"
    assert server.chown(WIZARD, puppet, bob) == [puppet]  # wizards can chown puppets like any thing
    assert game.do("Bob", f";recycle(Obj({puppet}))")[0] == "done"
    assert not db.valid(puppet)
    # Real players and account-backed objects (even if reparented away from sys.player) still cannot be
    # recycled.
    kind, said = game.do("Wizard", f";recycle(Obj({bob}))")
    assert kind == "error" and f"#{bob} is a player, and a player can't be recycled" in said
    game.server.store.create_account("Bob", None, bob)
    server.chparent(WIZARD, bob, game.sys("thing"))
    assert not names.is_player(db, bob) and bob not in names.players(db)
    kind, said = game.do("Wizard", f";recycle(Obj({bob}))")
    assert kind == "error" and f"#{bob} is the player of an account, and a player can't be recycled" in said
    assert db.valid(bob) and objref(bob) in db.get_value(start, "contents")
