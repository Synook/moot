"""Tests for taking, dropping, giving, and moving things.

Covers player-level take/drop/give delegation to thing verbs, container and non-container move refusals,
silent thing moves, custom overrides with ``inherited()``, command guards, and reach checks.
"""

from __future__ import annotations

import pytest
from game import new_game

from moot.runtime import objref

SYS, ROOT, WIZARD = 0, 1, 2


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    # Mark all players connected so give does not append an offline-recipient notice.
    game.server.presence = lambda oid: (0.0, 0.0)
    return game


def test_get_drop_give_and_inventory(game):
    assert game.do("Alice", "@create a grey rock") == ("done", None)
    rock = game.named("a grey rock")
    assert game.do("Alice", "i") == ("done", None)
    assert game.do("Bob", "inventory") == ("done", None)
    assert game.heard() == {
        "Alice": [f"You create a grey rock (#{rock}).", "You are carrying a grey rock."],
        "Bob": ["You are empty-handed."],
    }
    assert game.do("Alice", "drop rock") == ("done", None)
    assert game.where(rock) == game.sys("start_room")
    assert game.do("Bob", "take grey rock") == ("done", None)
    assert game.where(rock) == game.players["Bob"]
    assert game.do("Bob", "give rock to alice") == ("done", None)
    assert game.where(rock) == game.players["Alice"]
    assert game.heard() == {
        "Alice": [
            "You drop a grey rock.",
            "Bob takes a grey rock.",
            "Bob gives you a grey rock.",
        ],
        "Bob": [
            "Alice drops a grey rock.",
            "You take a grey rock.",
            "You give a grey rock to Alice.",
        ],
    }
    assert game.do("Alice", "get rock") == ("failed", "You already have a grey rock.")
    assert game.do("Alice", "get bob") == ("failed", "You can't take Bob.")
    assert game.do("Alice", "give rock to me") == ("failed", "You already have a grey rock.")
    assert game.do("Bob", "drop rock") == ("failed", 'I see no "rock" here.')  # held by Alice, not Bob
    assert game.do("Alice", "give rock to zebra") == ("failed", 'I see no "zebra" here.')


def test_giving_asks_the_recipient_whose_before_move_decides(game):
    db = game.db
    for line in [
        "@create a grey rock",
        "@create a gold coin",
        "@create sign called a wooden sign",
        "drop sign",
        "@create container called a wooden box",
        "drop box",
        f"@create from #{game.sys('donation_box')} called a donation box",
        "drop donation box",
        "@dig north to The Garden",
    ]:
        assert game.do("Alice", line) == ("done", None), line
    rock, coin, box = game.named("a grey rock"), game.named("a gold coin"), game.named("a wooden box")
    donations = game.named("a donation box")
    game.heard()
    # Plain things, exits, closed containers, self, and contained targets refuse incoming items.
    for line, said in [
        ("give rock to sign", "You can't give things to a wooden sign."),
        ("give rock to north", "You can't give things to north."),
        ("give rock to wooden box", "A wooden box is closed."),
        ("give rock to rock", "You can't give a grey rock to itself."),
    ]:
        assert game.do("Alice", line) == ("failed", said), line
    assert game.where(rock) == game.players["Alice"]
    # Open containers accept given items, and custom donation boxes can accept items and thank the giver.
    assert game.do("Alice", "open wooden box") == ("done", None)
    game.heard()
    assert game.do("Alice", "give rock to wooden box") == ("done", None)
    assert game.do("Alice", "give coin to donation box") == ("done", None)
    assert (game.where(rock), game.where(coin)) == (box, donations)
    assert game.heard() == {
        "Alice": [
            "You give a grey rock to a wooden box.",
            "Thank you for a gold coin, Alice!",
            "You give a gold coin to a donation box.",
        ],
        "Bob": ["Alice gives a grey rock to a wooden box.", "Alice gives a gold coin to a donation box."],
    }
    # Donation box thanks_msg is customizable and given items remain inside.
    assert game.do("Alice", "@thanks donation box is Bless you, {name}.") == ("done", None)
    assert game.do("Alice", "@create a silver coin") == ("done", None)
    game.heard()
    assert game.do("Alice", "give silver coin to donation box") == ("done", None)
    assert game.heard()["Alice"][0] == "Bless you, Alice."
    assert game.do("Alice", "get coin") == ("failed", 'I see no "coin" here.')
    # Direct move() into a non-container thing is also rejected.
    assert game.do("Alice", "get rock from wooden box") == ("done", None)
    assert game.do("Alice", "@move rock to sign") == ("failed", "You can't give things to a wooden sign.")
    assert game.do("Alice", "drop rock") == ("done", None)
    assert game.do("Alice", "@move rock to sign") == ("failed", "You can't put things in a wooden sign.")
    assert db.get_value(game.named("a wooden sign"), "contents") == []


def test_take_drop_and_give_are_the_players_and_call_each_things_own_and_refuse_a_player_plainly(game):
    # Player take/drop/give dispatch to each item's own verb (returning clear refusals for players),
    # while containers handle 'take <item> from <container>'.
    alice, bob = game.players["Alice"], game.players["Bob"]
    who = game.sys("player")
    for line in ["@create a brass lamp", "@create container called a wooden box", "open box", "drop box"]:
        assert game.do("Alice", line) == ("done", None), line
    lamp, box = game.named("a brass lamp"), game.named("a wooden box")
    game.heard()
    assert game.do("Alice", "@commands drop lamp")[1][-1] == f"Result: runs #{who}.drop on Alice (#{alice})"
    assert game.do("Bob", "@commands take lamp")[1][-1] == 'Result: I see no "lamp" here.'  # held by Alice
    assert game.do("Alice", "drop lamp") == ("done", None)
    assert game.do("Bob", "@commands get lamp")[1][-1] == f"Result: runs #{who}.take on Bob (#{bob})"
    assert game.db.objects[game.sys("thing")]["verbs"]["take"]["commands"] == []  # no command pattern
    for line, said in [
        ("take Bob", "You can't take Bob."),
        ("get me", "You can't take Alice."),
        ("drop Bob", "You don't have Bob."),
        ("give Bob to me", "You don't have Bob."),
        ("give me to Bob", "You don't have Alice."),
    ]:
        assert game.do("Alice", line) == ("failed", said), line
    assert game.do("Alice", "@commands take Bob")[1][-1] == f"Result: runs #{who}.take on Alice (#{alice})"
    assert game.do("Alice", "take lamp") == ("done", None)
    assert game.do("Alice", "put lamp in box") == ("done", None)
    assert game.do("Alice", "take lamp from box") == ("done", None)
    assert game.where(lamp) == alice and game.where(box) == game.sys("start_room")
    # Exits and rooms cannot be taken and return clear refusal messages.
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    for line, said in [
        ("take north", "You can't take north."),
        ("take here", "You can't take The First Room."),
    ]:
        assert game.do("Alice", line) == ("failed", said), line
    assert game.where(bob) == game.sys("start_room")


ROAMS = """
def roam(where):
    move(this, where)
"""


def test_a_thing_that_is_taken_dropped_or_given_or_that_moves_itself_is_not_announced_as_leaving(game):
    # Taking, dropping, giving, or directly move()ing a non-player thing between rooms does not emit
    # room arrive/leave messages; only the thing's own verbs/messages announce it.
    alice, bob = game.players["Alice"], game.players["Bob"]
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    assert game.do("Alice", "@create a grey rock") == ("done", None)
    rock = game.named("a grey rock")
    game.heard()
    for who, line in [("Alice", "drop rock"), ("Bob", "get rock"), ("Bob", "give rock to Alice")]:
        assert game.do(who, line) == ("done", None), line
    heard = game.heard()
    assert not any("leaves" in t or "arrives" in t for lines in heard.values() for t in lines), heard
    assert heard["Bob"] == [
        "Alice drops a grey rock.",
        "You take a grey rock.",
        "You give a grey rock to Alice.",
    ]
    assert game.do("Alice", "drop rock") == ("done", None)
    game.builder_verb(rock, ROAMS, "Alice")
    assert game.do("Bob", "north") == ("done", None)
    game.heard()
    assert game.server.command(alice, rock, "roam", [objref(garden)]) == ("done", None)
    assert game.where(rock) == garden
    assert game.heard() == {}
    assert game.where(bob) == garden and game.where(alice) == start


# Test creature that either moves directly with custom text or traverses an exit.
CREATURE = """
def slip(where):
    this.location.announce('Tansy flicks her tail and slips away.')
    move(this, where)
    where.announce('Tansy pads in.')

def wander(direction):
    way = this.location.find_exit(direction)
    way.use(this)
"""


def creature(game) -> tuple[int, int, int]:
    """Create Alice's creature Tansy in the start room with Bob in The Garden north; return all three IDs."""
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "@create Tansy") == ("done", None)
    assert game.do("Alice", "drop Tansy") == ("done", None)
    tansy, garden = game.named("Tansy"), game.named("The Garden")
    for name in ("slip", "wander"):
        source = CREATURE.split("\ndef ")[1 if name == "slip" else 2]
        game.builder_verb(tansy, "def " + source.strip() + "\n", "Alice")
    assert game.do("Bob", "north") == ("done", None)
    game.heard()
    return tansy, game.sys("start_room"), garden


def test_a_creature_that_moves_itself_directly_is_silent_in_both_rooms_and_says_its_own(game):
    tansy, start, garden = creature(game)
    alice = game.players["Alice"]
    assert game.server.command(alice, tansy, "slip", [objref(garden)]) == ("done", None)
    assert game.where(tansy) == garden
    # Direct move() emits only the creature's custom lines, not default room leave/arrive text.
    assert game.heard() == {"Alice": ["Tansy flicks her tail and slips away."], "Bob": ["Tansy pads in."]}


def test_a_creature_that_walks_through_an_exit_is_announced_with_the_exits_messages_or_the_rooms(game):
    tansy, start, garden = creature(game)
    alice = game.players["Alice"]
    assert game.server.command(alice, tansy, "wander", ["north"]) == ("done", None)
    assert game.where(tansy) == garden
    assert game.heard() == {"Alice": ["Tansy goes north."], "Bob": ["Tansy arrives."]}
    # When traversing an exit with a custom arrive_msg, the destination uses the exit's message.
    [back] = [r["__obj__"] for r in game.db.get_value(garden, "exits")]
    [ahead] = [r["__obj__"] for r in game.db.get_value(start, "exits")]
    game.db.set_value(back, "leave_msg", "{name} trots back south.")
    game.db.set_value(ahead, "arrive_msg", "{name} comes in from the south.")
    assert game.server.command(alice, tansy, "wander", ["south"]) == ("done", None)
    assert game.heard() == {"Alice": ["Tansy arrives."], "Bob": ["Tansy trots back south."]}
    assert game.server.command(alice, tansy, "wander", ["north"]) == ("done", None)
    assert game.heard() == {"Alice": ["Tansy goes north."], "Bob": ["Tansy comes in from the south."]}


def test_a_player_going_home_is_still_announced_in_both_rooms(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", "@sethome") == ("done", None)
    assert game.do("Alice", "south") == ("done", None)
    game.heard()
    assert game.where(bob) == game.where(alice)
    assert game.do("Alice", "home") == ("done", None)
    assert game.heard()["Bob"] == ["Alice leaves."]
    assert game.do("Bob", "north") == ("done", None)
    assert game.do("Alice", "south") == ("done", None)
    game.heard()
    # Players using 'home' still trigger arrival announcements in the destination room.
    assert game.do("Alice", "home") == ("done", None)
    assert game.heard()["Bob"] == ["Alice arrives."]


WARM = '''
def take():
    """Pick up something here, which is warm."""
    player.tell('It is warm.')
    inherited()
'''


def test_the_players_take_and_drop_are_the_actor_of_the_move_and_a_things_own_take_is_its(game):
    # Move events record the verb's object as actor, and direct take/drop moves suppress room leave/arrive.
    alice = game.players["Alice"]
    for line in ("@create a grey rock", "@create a brass lamp"):
        assert game.do("Alice", line) == ("done", None), line
    rock, lamp = game.named("a grey rock"), game.named("a brass lamp")
    hears = (
        "def on_move(event):\n"
        "    if event.subject == this:\n"
        "        player.tell(this.name + ' moved by ' + repr(event.actor))\n"
    )
    for thing in (rock, lamp):
        game.builder_verb(thing, hears, "Alice")
    assert game.server.save_verb(alice, lamp, "take", WARM.lstrip()) == []
    game.heard()
    assert game.do("Alice", "drop rock and lamp") == ("done", None)
    assert game.heard()["Alice"] == [
        f"a grey rock moved by #{alice}",
        "You drop a grey rock.",
        f"a brass lamp moved by #{alice}",
        "You drop a brass lamp.",
    ]
    assert game.do("Alice", "take rock and lamp") == ("done", None)
    assert game.heard()["Alice"] == [
        f"a grey rock moved by #{alice}",
        "You take a grey rock.",
        "It is warm.",
        f"a brass lamp moved by #{lamp}",
        "You take a brass lamp.",
    ]


def test_a_things_override_of_take_drop_and_give_that_calls_inherited_does_the_things_work(game):
    # Thing overrides saved without commands are invoked by player take/drop/give and can delegate via
    # inherited() through the command guard.
    alice, bob = game.players["Alice"], game.players["Bob"]
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    drop = "def drop():\n    player.tell('It clatters.')\n    inherited()\n"
    give = "def give(person):\n    person.tell('It hums.')\n    inherited(person)\n"
    for name, source in (("take", WARM.lstrip()), ("drop", drop), ("give", give)):
        assert game.server.save_verb(alice, lamp, name, source) == [], name
    assert game.db.objects[lamp]["verbs"]["take"]["commands"] is None  # inherits empty command list
    game.heard()
    assert game.do("Alice", "drop lamp") == ("done", None)
    assert game.do("Bob", "take lamp") == ("done", None)
    assert game.do("Bob", "give lamp to Alice") == ("done", None)
    assert game.where(lamp) == alice
    assert game.heard() == {
        "Alice": [
            "It clatters.",
            "You drop a brass lamp.",
            "Bob takes a brass lamp.",
            "It hums.",
            "Bob gives you a brass lamp.",
        ],
        "Bob": [
            "Alice drops a brass lamp.",
            "It is warm.",
            "You take a brass lamp.",
            "You give a brass lamp to Alice.",
        ],
    }
    assert game.where(bob) == game.sys("start_room")


GRABBY = """
def on_look(event):
    this.VERB(ARGS)
"""


@pytest.mark.parametrize("overridden", [False, True], ids=["core", "overridden"])
def test_a_things_own_verb_cannot_take_drop_or_give_it_for_a_visitor(game, overridden):
    # A thing's hook running during Bob's task cannot call take, drop, or give for Bob (directly or via an
    # override calling inherited()); the guard refuses and reports the traceback to the hook's owner.
    alice, bob = game.players["Alice"], game.players["Bob"]
    start = game.sys("start_room")
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    if overridden:
        for name, params, args in (("take", "", ""), ("drop", "", ""), ("give", "person", "person")):
            source = f"def {name}({params}):\n    inherited({args})\n"
            assert game.server.save_verb(alice, lamp, name, source) == [], name
    for verb, args, where in (
        ("take", "", start),  # in room: attempted forced take
        ("drop", "", bob),  # held by Bob: attempted forced drop
        ("give", f"Obj({alice})", bob),  # attempted forced give to Alice
    ):
        game.db.set_value(lamp, "location", objref(where))
        for place in (start, bob, alice):
            stuff = [ref for ref in game.db.get_value(place, "contents") if ref != objref(lamp)]
            game.db.set_value(place, "contents", stuff + ([objref(lamp)] if place == where else []))
        if "on_look" in game.db.objects[lamp]["verbs"]:
            game.db.remove_verb(lamp, "on_look")
        game.builder_verb(lamp, GRABBY.replace("VERB", verb).replace("ARGS", args), "Alice")
        game.heard()
        assert game.do("Bob", "look lamp") == ("done", None), verb
        heard = game.heard()
        assert "Wizard" not in heard, verb
        assert heard["Alice"][-1] == f"PermissionError: #{lamp} may not {verb} for #{bob}", heard
        assert game.where(lamp) == where, verb
        assert heard["Bob"] == ["a brass lamp", "You see nothing special."], verb


TAKE_FAR = """
def grab(what):
    what.take()
"""


def test_a_verb_of_the_players_own_takes_nothing_that_is_not_in_reach(game):
    # Even a player's own verb cannot call take() on an item in another room because take checks reach.
    alice, bob = game.players["Alice"], game.players["Bob"]
    assert game.do("Bob", "@create a pocket watch") == ("done", None)
    watch = game.named("a pocket watch")
    assert game.do("Bob", "@dig north to The Vault") == ("done", None)
    assert game.do("Bob", "north") == ("done", None)
    assert game.do("Bob", "drop watch") == ("done", None)
    game.builder_verb(alice, TAKE_FAR, "Alice")
    assert game.server.command(alice, alice, "grab", [objref(watch)]) == (
        "failed",
        f'I see no "#{watch}" here.',
    )
    assert game.where(watch) == game.named("The Vault")
    assert game.do("Alice", "north") == ("done", None)  # now in same room, so take succeeds
    assert game.server.command(alice, alice, "grab", [objref(watch)]) == ("done", None)
    assert game.where(watch) == alice and game.where(bob) == game.named("The Vault")
