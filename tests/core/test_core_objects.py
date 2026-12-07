"""Core thing behavior: creation, taking, dropping, giving, and examining."""

import pytest
from core_helpers import (
    DESCRIBED,
    EXAMINED,
    ROOT,
    SYS,
    WIZARD,
    part,
    room_events,
)
from game import new_game

from moot.runtime import objref
from moot.world.server import Quotas


@pytest.fixture
def game(runtime):
    return new_game(runtime)


# -- things -----------------------------------------------------------------------


def test_a_number_names_anything_and_each_command_says_what_it_does_with_one_out_of_reach(game):
    db = game.db
    carol = game.join("Carol")
    # Leave Alice's lamp and Carol in The Garden; return Alice to the start room with Bob, a coin,
    # an open box, a locked door, and social poses.
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    for line in [
        "@create a brass lamp",
        "@describe lamp as Dented, but it shines.",
        "north",
        "drop lamp",
        "south",
    ]:
        assert game.do("Alice", line) == ("done", None), line
    lamp = game.named("a brass lamp")
    start = game.sys("start_room")
    db.set_value(carol, "location", objref(garden))
    db.set_value(start, "contents", [r for r in db.get_value(start, "contents") if r != objref(carol)])
    db.set_value(garden, "contents", [*db.get_value(garden, "contents"), objref(carol)])
    door = game.sys("locked_door")
    for line in [
        "@create a gold coin",
        "@create container called a wooden box",
        "open box",
        f"@create from #{door} called an oak door",
        f"@add-feature #{game.sys('pose_feature')}",
    ]:
        assert game.do("Alice", line) == ("done", None), line
    game.heard()
    # Looking by ID shows readable name and description only (no contents), and does not notify the target.
    assert game.do("Alice", f"look #{lamp}") == ("done", None)
    assert game.do("Alice", f"look #{garden}") == ("done", None)
    assert game.do("Alice", f"look #{SYS}") == ("done", None)
    assert game.heard() == {
        "Alice": [
            "a brass lamp",
            "Dented, but it shines.",
            "The Garden",
            "A room like any other.",
            "The System Object",
        ]
    }
    # Actions requiring proximity or ownership fail cleanly without tracebacks; <this> patterns match only
    # objects in reach.
    for line, said in [
        (f"take #{lamp}", f'I see no "#{lamp}" here.'),
        (f"take #{SYS}", f'I see no "#{SYS}" here.'),
        (f"drop #{lamp}", f'I see no "#{lamp}" here.'),
        (f"drop #{SYS}", f'I see no "#{SYS}" here.'),
        (f"give #{lamp} to Bob", f'I see no "#{lamp}" here.'),
        (f"give coin to #{carol}", f'I see no "#{carol}" here.'),
        (f"give coin to #{SYS}", f'I see no "#{SYS}" here.'),
        (f"put #{lamp} in box", f'I see no "#{lamp}" here.'),
        (f"put #{SYS} in box", f'I see no "#{SYS}" here.'),
        (f"unlock oak door with #{lamp}", "You are not holding a brass lamp."),
        (f"unlock oak door with #{SYS}", "You are not holding The System Object."),
        (f"hug #{carol}", f'I see nobody called "#{carol}" here.'),  # <person> needs someone here
        (f"@describe #{SYS} as A registry.", "The System Object has no description."),
        (f"@name #{SYS} as The Big Index", "You can't rename The System Object. It isn't yours."),
        (f"@fertile #{SYS}", "You can't change who makes things from The System Object. It isn't yours."),
    ]:
        assert game.do("Alice", line) == ("failed", said), line
    assert game.where(lamp) == garden and game.where(carol) == garden
    # Owner-level editing commands like @describe work on remote owned objects by ID.
    assert game.do("Alice", f"@describe #{lamp} as Polished.") == ("done", None)
    assert db.get_value(lamp, "description") == "Polished."
    assert game.do("Bob", f"@describe #{lamp} as Bob's.") == (
        "failed",
        "You can't describe a brass lamp. It isn't yours.",
    )
    # Objects in another player's inventory are out of reach even by ID; Bob is told who is holding it.
    coin = game.named("a gold coin")
    assert game.do("Bob", f"give #{coin} to Alice") == ("failed", "Alice has a gold coin.")
    assert game.do("Alice", f"give #{game.named('a gold coin')} to #{game.players['Bob']}") == ("done", None)


def test_a_container_must_be_open(game):
    assert game.do("Alice", "@create container called a wooden box") == ("done", None)
    assert game.do("Alice", "@create a gold coin") == ("done", None)
    assert game.do("Alice", "drop box") == ("done", None)
    game.heard()
    assert game.do("Alice", "put coin in box") == ("failed", "A wooden box is closed.")
    assert game.do("Alice", "open box") == ("done", None)
    assert game.do("Alice", "put coin in box") == ("done", None)
    assert game.do("Bob", "look at box") == ("done", None)
    assert game.heard() == {
        "Alice": [
            "A wooden box is closed.",
            "You open a wooden box.",
            "You put a gold coin in a wooden box.",
        ],
        "Bob": [
            "Alice opens a wooden box.",
            "Alice puts a gold coin in a wooden box.",
            "a wooden box",
            "Something to keep things in.",
            "It contains a gold coin.",
        ],
    }
    assert game.do("Bob", "close box") == ("done", None)
    assert game.do("Bob", "take coin from box") == ("failed", "A wooden box is closed.")
    assert game.do("Bob", "open box") == ("done", None)
    assert game.do("Bob", "take penny from box") == ("failed", 'There is no "penny" in a wooden box.')
    assert game.do("Bob", "get gold from box") == ("done", None)
    assert game.where(game.named("a gold coin")) == game.players["Bob"]
    assert game.heard() == {
        "Alice": [
            "Bob closes a wooden box.",
            "Bob opens a wooden box.",
            "Bob takes a gold coin from a wooden box.",
        ],
        "Bob": [
            "You close a wooden box.",
            "A wooden box is closed.",
            "You open a wooden box.",
            'There is no "penny" in a wooden box.',
            "You take a gold coin from a wooden box.",
        ],
    }
    assert game.do("Alice", "close box") == ("done", None)
    assert game.do("Alice", "look at box") == ("done", None)
    assert game.heard()["Alice"][-1] == "It is closed."
    assert game.do("Alice", "put box in box") == ("failed", "You can't put a wooden box inside itself.")


def test_a_closed_container_refuses_any_move_through_it(game):
    # A container's before_move hook also vetoes direct move() calls from verbs.
    assert game.do("Alice", "@create container called a wooden box") == ("done", None)
    assert game.do("Alice", "@create a gold coin") == ("done", None)
    box, coin = game.named("a wooden box"), game.named("a gold coin")
    game.builder_verb(coin, "def hide(box):\n    move(this, box)\n", owner="Alice")
    assert game.server.command(game.players["Alice"], coin, "hide", [objref(box)]) == (
        "failed",
        "A wooden box is closed.",
    )
    assert game.where(coin) == game.players["Alice"]


def test_writing_and_reading_a_note(game):
    assert game.do("Alice", "@create note called a scrap of paper") == ("done", None)
    assert game.do("Alice", "read scrap") == ("done", None)
    assert game.do("Alice", "write meet me on the hill on scrap") == ("done", None)
    assert game.do("Alice", "write at noon on paper") == ("done", None)
    assert game.do("Alice", "give scrap to bob") == ("done", None)
    game.heard()
    assert game.do("Bob", "look at scrap") == ("done", None)
    assert game.do("Bob", "read scrap") == ("done", None)
    assert game.heard() == {
        "Bob": [
            "a scrap of paper",
            "A piece of paper.",
            "Something is written on it.",
            "A scrap of paper reads:",
            "meet me on the hill",
            "at noon",
        ]
    }
    assert game.db.get_value(game.named("a scrap of paper"), "text") == "meet me on the hill\nat noon"


def test_create_and_describe_are_for_the_owner(game):
    db = game.db
    assert game.do("Alice", "@create a grey rock") == ("done", None)
    rock = game.named("a grey rock")
    assert db.owner(rock) == game.players["Alice"]
    assert db.obj(rock)["parent"] == game.sys("thing")
    assert game.do("Alice", "@describe rock as Smooth and unremarkable.") == ("done", None)
    assert game.do("Alice", "drop rock") == ("done", None)
    game.heard()
    assert game.do("Bob", "@describe rock as Covered in graffiti.") == (
        "failed",
        "You can't describe a grey rock. It isn't yours.",
    )
    assert game.do("Bob", "@name rock as a lump of coal") == (
        "failed",
        "You can't rename a grey rock. It isn't yours.",
    )
    assert game.do("Bob", "@describe here as Bob's now.") == (
        "failed",
        "You can't describe The First Room. It isn't yours.",
    )
    assert game.do("Bob", "look at rock") == ("done", None)
    assert game.heard()["Bob"][-2:] == ["a grey rock", "Smooth and unremarkable."]
    assert game.do("Alice", "@name rock as a lump of coal") == ("done", None)
    assert game.do("Bob", "@describe me as Tall.") == ("done", None)
    assert game.heard() == {
        "Alice": ["You rename a grey rock to a lump of coal."],
        "Bob": ["You describe Bob."],
    }
    assert db.get_value(game.players["Bob"], "description") == "Tall."
    assert game.do("Alice", "@create widget called a gizmo") == (
        "failed",
        'There is no kind "widget". You can create chatterbox, container, note, sign or thing.',
    )


def test_an_owners_own_verb_may_change_what_the_prototypes_declare_rc(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "@create a grey rock") == ("done", None)
    garden, rock = game.named("The Garden"), game.named("a grey rock")
    north = db.get_value(game.sys("start_room"), "exits")[0]
    game.builder_verb(
        rock,
        """
        def tinker(garden, way, bob):
            this.name = 'a rose quartz'
            this.drop_msg = 'You set {thing} down gently.'
            garden.description = 'Roses, everywhere.'
            way.use_msg = 'You push through the hedge.'
            refused = []
            for thing, name in [(this, 'location'), (garden, 'contents'), (way, 'source'),
                                (sys.start_room, 'description'), (bob, 'name')]:
                try:
                    setprop(thing, name, None)
                except PermissionError:
                    refused.append(name)
            return refused
        """,
        owner="Alice",
    )
    assert game.server.command(alice, rock, "tinker", [objref(garden), north, objref(bob)]) == (
        "done",
        ["location", "contents", "source", "description", "name"],
    )
    game.heard()
    assert game.do("Alice", "drop quartz") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    assert game.heard()["Alice"] == [
        "You set a rose quartz down gently.",
        "You push through the hedge.",
        "The Garden",
        "Roses, everywhere.",
    ]


def test_a_builders_own_verb_may_make_things_of_the_fertile_kinds(game):
    alice = game.players["Alice"]
    assert game.do("Alice", "@create a magic hat") == ("done", None)
    hat = game.named("a magic hat")
    game.builder_verb(
        hat,
        """
        def conjure():
            rabbit = create(sys.thing)
            rabbit.name = 'a white rabbit'
            move(rabbit, player)
            try:
                create(sys.player)
            except PermissionError as e:
                return [rabbit, str(e)]
        """,
        owner="Alice",
    )
    kind, (rabbit, refused) = game.server.command(alice, hat, "conjure")
    assert kind == "done"
    assert game.db.owner(rabbit["__obj__"]) == alice
    assert refused == f"#{alice} may not create children of #{game.sys('player')}, which is not fertile"
    assert game.do("Alice", "i") == ("done", None)
    assert game.heard()["Alice"][-1] == "You are carrying a magic hat and a white rabbit."


def test_create_from_makes_a_child_of_anything_the_player_may_make_children_of(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    chatterbox = game.sys("chatterbox")
    # Creating from a prototype by ID places the new object in the player's inventory.
    assert game.do("Alice", f"@create from #{chatterbox} called a green parrot") == ("done", None)
    parrot = game.named("a green parrot")
    assert (db.obj(parrot)["parent"], db.owner(parrot), game.where(parrot)) == (chatterbox, alice, alice)
    assert game.heard()["Alice"] == [
        f"You create a green parrot (#{parrot}) from generic chatterbox (#{chatterbox})."
    ]
    # Owners can create children from their own objects by name whether fertile or not.
    assert game.do("Alice", "@create from green parrot called a red parrot") == ("done", None)
    red = game.named("a red parrot")
    assert (db.obj(red)["parent"], db.owner(red)) == (parrot, alice)
    assert game.do("Alice", "drop red parrot") == ("done", None)
    game.heard()
    # Other players cannot inherit from an object until its owner marks it fertile.
    before = db.next_id
    assert game.do("Bob", "@create from red parrot called a blue parrot") == (
        "failed",
        "You can't make things from a red parrot. It isn't fertile or yours.",
    )
    assert game.do("Bob", f"@create from #{ROOT} called a thing of no kind") == (
        "failed",
        "You can't make things from generic object. It isn't fertile or yours.",
    )
    assert db.next_id == before  # no object allocated
    assert game.do("Alice", "@fertile red parrot") == ("done", None)
    assert game.do("Bob", "@create from red parrot called a blue parrot") == ("done", None)
    blue = game.named("a blue parrot")
    assert (db.obj(blue)["parent"], db.owner(blue), game.where(blue)) == (red, bob, bob)
    # Nonexistent IDs and out-of-reach names are rejected.
    assert game.do("Bob", "@create from #9999 called a ghost") == ("failed", "There is no #9999.")
    assert game.do("Bob", "@create from green parrot called a ghost") == (
        "failed",
        'I see no "green parrot" here.',
    )
    assert game.do("Bob", "@create from parrot called a ghost") == (
        "failed",
        f'Which "parrot" do you mean: a blue parrot (#{blue}) or a red parrot (#{red})?',
    )
    # Standard @create <kind> still works, while '@create from ...' parses as prototype inheritance.
    assert game.do("Bob", "@create container called a box") == ("done", None)
    assert db.obj(game.named("a box"))["parent"] == game.sys("container")


def test_create_from_says_which_values_of_the_copy_stay_the_prototype_owners(game):
    # Inherited properties without the 'c' flag remain owned by the prototype's owner on child copies.
    # @create from warns per non-creator owner; 'c' properties, own prototypes, and core properties do not.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    assert game.do("Alice", "@create a generic board") == ("done", None)
    board = game.named("a generic board")
    db.add_prop(board, "notes", [], owner=alice, perms="r")
    db.add_prop(board, "winds", 0, owner=alice, perms="")
    db.add_prop(board, "title", "Notices", owner=alice, perms="rc")
    assert game.do("Alice", "@fertile generic board") == ("done", None)
    assert game.do("Alice", "drop generic board") == ("done", None)
    game.heard()
    assert game.do("Bob", "@create from generic board called my board") == ("done", None)
    mine = game.named("my board")
    assert game.heard()["Bob"] == [
        f"You create my board (#{mine}) from a generic board (#{board}).",
        "The values of notes and winds stay Alice's on your copy. Only Alice and wizards can change them.",
    ]
    assert game.do("Bob", "@create from my board called a small board") == ("done", None)
    small = game.named("a small board")
    assert game.heard()["Bob"] == [
        f"You create a small board (#{small}) from my board (#{mine}).",
        "The values of notes and winds stay Alice's on your copy. Only Alice and wizards can change them.",
    ]
    db.add_prop(mine, "pins", 3, owner=bob, perms="r")
    assert game.do("Bob", "@fertile my board") == ("done", None)
    game.heard()
    assert game.do("Alice", "@create from #" + str(mine) + " called her board") == ("done", None)
    assert game.heard()["Alice"][1:] == [
        "The value of pins stays Bob's on your copy. Only Bob and wizards can change it."
    ]
    assert game.do("Alice", "@create from #" + str(board) + " called a plain board") == ("done", None)
    assert len(game.heard()["Alice"]) == 1  # no warning for own prototype


def test_create_from_a_room_makes_a_room_that_starts_nowhere_and_says_how_to_reach_it(game):
    # Rooms created via @create start at location None (nowhere) rather than in inventory, and the maker is
    # told how to reach them. Verb create() uses the explicit location argument (defaulting to None).
    db, alice = game.db, game.players["Alice"]
    room, hall = game.sys("room"), game.sys("echoing_hall")
    for parent, name in ((room, "The Far Shore"), (hall, "The Long Hall")):
        assert game.do("Alice", f"@create from #{parent} called {name}") == ("done", None)
        made = game.named(name)
        assert (db.obj(made)["parent"], db.owner(made), game.where(made)) == (parent, alice, None)
        assert game.heard()["Alice"] == [
            f"You create {name} (#{made}) from {db.name(parent)} (#{parent}).",
            "It is nowhere, so nobody can reach it yet. Connect an exit to it with @connect, or go there "
            f"with @go #{made}.",
        ]
        assert db.get_value(alice, "contents") == []  # room is not placed in inventory
    # Descendants of custom rooms also start nowhere and can be entered with @go.
    shore = game.named("The Far Shore")
    assert game.do("Alice", "@fertile #" + str(shore)) == ("done", None)
    assert game.do("Alice", f"@create from #{shore} called The Near Shore") == ("done", None)
    near = game.named("The Near Shore")
    assert game.where(near) is None
    game.heard()
    assert game.do("Alice", f"@go #{shore}") == ("done", None)
    assert game.where(alice) == shore
    # Regular things created from sys.thing still start in inventory with no extra notice.
    assert game.do("Alice", f"@create from #{game.sys('thing')} called a pebble") == ("done", None)
    assert game.where(game.named("a pebble")) == alice
    assert [line for line in game.heard()["Alice"] if "nowhere" in line] == []


def test_what_create_makes_is_born_in_your_hands_and_nothing_is_asked(game):
    db, alice = game.db, game.players["Alice"]
    start = game.sys("start_room")
    # Prototype that vetoes all moves, paired with a room that announces entries.
    assert game.do("Alice", "@create a millstone") == ("done", None)
    millstone = game.named("a millstone")
    game.builder_verb(
        millstone,
        """
        def before_move(event):
            if event.subject == this:
                fail('The millstone will not budge.')
        """,
        owner="Alice",
    )
    game.builder_verb(start, "def entered(who):\n    this.announce('In comes ' + who.name)\n", "Alice")
    game.heard()
    # Initial placement by @create is not a move(), so before_move and room entry hooks do not fire.
    assert game.do("Alice", "@create from millstone called a second millstone") == ("done", None)
    second = game.named("a second millstone")
    assert (db.obj(second)["parent"], game.where(second)) == (millstone, alice)
    assert db.get_value(alice, "contents")[-1] == objref(second)
    assert game.do("Alice", "@create a lamp") == ("done", None)
    lamp = game.named("a lamp")
    assert game.heard() == {
        "Alice": [
            f"You create a second millstone (#{second}) from a millstone (#{millstone}).",
            f"You create a lamp (#{lamp}).",
        ]
    }
    # Subsequent moves (like drop) do trigger before_move and are refused.
    assert game.do("Alice", "drop second millstone") == ("failed", "The millstone will not budge.")
    assert game.heard() == {"Alice": ["The millstone will not budge."]}
    # Verb create() accepts inventory or current room, rejecting non-containers and unowned rooms.
    game.builder_verb(
        lamp,
        """
        def conjure(where):
            try:
                made = create(sys.thing, location=where)
            except (PermissionError, ValueError) as e:
                return str(e)
            return made.location
        """,
        owner="Alice",
    )
    nowhere = game.sys("nowhere")
    assert game.server.command(alice, lamp, "conjure", [objref(start)]) == ("done", objref(start))
    assert game.server.command(alice, lamp, "conjure", [objref(SYS)]) == (
        "done",
        f"#{SYS} has no contents, so nothing can be made in it",
    )
    assert game.server.command(alice, lamp, "conjure", [objref(nowhere)]) == (
        "done",
        f"#{alice} may not make an object in #{nowhere}",
    )
    assert game.heard() == {}  # creation fires no room arrival hook


def test_create_from_counts_against_the_quota(game):
    game.server.quotas = Quotas(max_objects=1)
    chatterbox = game.sys("chatterbox")
    assert game.do("Alice", f"@create from #{chatterbox} called a parrot") == ("done", None)
    before = game.db.next_id
    assert game.do("Alice", f"@create from #{chatterbox} called a crow") == (
        "failed",
        "You own 1 object, which is your quota. A wizard can give you more.",
    )
    assert game.db.next_id == before


def test_examine_tells_two_things_of_one_name_apart_by_number(game):
    db, alice = game.db, game.players["Alice"]
    start, note = game.sys("start_room"), game.sys("note")
    assert game.do("Alice", "@create note called a note") == ("done", None)
    assert game.do("Alice", "@create note called a note") == ("done", None)
    first, second = sorted(oid for oid in db.objects if db.get_value(oid, "name") == "a note")
    assert game.do("Alice", "drop #" + str(second)) == ("done", None)
    game.heard()
    assert game.do("Alice", "@examine note") == (
        "failed",
        f'Which "note" do you mean: a note (#{first}) or a note (#{second})?',
    )
    game.heard()
    assert game.do("Alice", f"@examine #{second}") == ("done", None)
    assert room_events(game, "Alice") == [
        {
            **EXAMINED,
            "text": f"a note (#{second}) is a generic note owned by Alice (#{alice}). "
            f"It is in The First Room (#{start}).",
            # Structured Text parts tag each object reference by kind.
            "parts": [
                part(second, "a note"),
                f" (#{second}) is a ",
                part(note, "generic note"),
                " owned by ",
                part(alice, "Alice", "player"),
                f" (#{alice}). It is in ",
                part(start, "The First Room", "room"),
                f" (#{start}).",
            ],
        },
        {**DESCRIBED, "text": "A piece of paper."},
        {
            **EXAMINED,
            "text": "Commands: read a note, write <text> on a note, @lock a note with <key>, @unlock a note",
        },
        {
            "type": "examine",
            "id": second,
            "name": "a note",
            "parent": {"id": note, "name": "generic note"},
            "owner": {"id": alice, "name": "Alice"},
            "location": {"id": start, "name": "The First Room"},
            "leads": None,  # populated only for exits
            "description": "A piece of paper.",
            "fertile": False,
            "commands": [
                "read <this>",
                "write <text> on <this>",  # take/drop/give belong to player
                "@lock <this> with <key>",
                "@unlock <this>",
            ],
            "pronouns": None,  # populated only for players
        },
    ]
    # Bare 'examine' is an alias for '@examine'.
    assert game.do("Alice", f"@examine #{first}") == ("done", None)
    events = room_events(game, "Alice")
    assert events[0]["text"].endswith(
        f"owned by Alice (#{alice}). It is in Alice (#{alice})."
    )  # carried in inventory
    assert events[-1]["location"] == {"id": alice, "name": "Alice"}


def test_examine_names_me_here_and_anything_by_number(game):
    bob = game.players["Bob"]
    start, room = game.sys("start_room"), game.sys("room")
    assert game.do("Bob", "@examine me") == ("done", None)
    events = room_events(game, "Bob")
    assert (
        events[0]["text"]
        == f"Bob (#{bob}) is a generic player owned by Bob (#{bob}). It is in The First Room (#{start})."
    )
    card = events[-1]
    assert (card["id"], card["parent"]["name"], card["owner"]["id"]) == (bob, "generic player", bob)
    assert "@who" in card["commands"] and len(card["commands"]) == 20  # capped at 20 commands
    assert events[2]["text"] == "Pronouns: they/them." and card["pronouns"] == "they/them"
    assert events[3]["text"].startswith(  # raw command patterns
        "Commands: i, inv*entory, take <things>, get <things>, drop <things>, give <things> to <person>, home"
    )
    assert game.do("Alice", "@examine here") == ("done", None)
    events = room_events(game, "Alice")
    assert events[0]["text"] == f"The First Room (#{start}) is a generic room owned by Wizard (#{WIZARD})."
    assert events[-1]["location"] is None and events[-1]["parent"] == {"id": room, "name": "generic room"}
    assert "@lock here" in events[2]["text"] and "say <text...>" in events[-1]["commands"]  # room commands
    assert game.do("Alice", f"@examine #{SYS}") == ("done", None)  # @examine works on any ID, including SYS
    events = room_events(game, "Alice")
    assert events[0]["text"] == f"The System Object (#{SYS}) is owned by Wizard (#{WIZARD})."
    assert (events[-1]["parent"], events[-1]["location"], events[-1]["description"]) == (None, None, "")
    assert game.do("Alice", "@examine #99999") == ("failed", "There is no #99999.")
    assert game.do("Alice", "@examine zebra") == ("failed", 'I see no "zebra" here.')
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    game.heard()
    assert game.do("Alice", "@examine north") == ("done", None)  # resolves exit name when unambiguous
    assert room_events(game, "Alice")[0]["text"].startswith("north (#")


def test_examine_finds_a_player_anywhere_by_their_name_in_full(game):
    # @examine finds remote players by exact name (case/whitespace-insensitive, not prefix), with local
    # items taking priority.
    db, bob = game.db, game.players["Bob"]
    garden = db.create(game.sys("room"), owner=WIZARD)
    db.set_value(garden, "name", "The Garden")
    game.server.move_object(WIZARD, bob, garden)
    game.heard()
    for line in ("@examine Bob", "@exam  bob ", "@examine BOB"):
        assert game.do("Alice", line) == ("done", None), line
        assert room_events(game, "Alice")[0]["text"] == (
            f"Bob (#{bob}) is a generic player owned by Bob (#{bob}). It is in The Garden (#{garden})."
        )
    assert game.do("Alice", "@examine bo") == ("failed", 'I see no "bo" here.')
    assert game.do("Alice", "@create a bob doll") == ("done", None)
    game.heard()
    assert game.do("Alice", "@examine bob") == ("done", None)
    assert room_events(game, "Alice")[0]["text"].startswith("a bob doll (#")


def test_examine_says_where_an_exit_leads_from_and_to_in_its_line_and_its_card(game):
    # For exits, @examine shows source and destination rooms ('no room' / 'nowhere' when unset).
    alice, start, way = game.players["Alice"], game.sys("start_room"), game.sys("exit")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    [north] = [o for o in game.db.objects if game.db.get_value(o, "direction") == "north"]
    game.heard()
    assert game.do("Alice", "@examine north") == ("done", None)
    events = room_events(game, "Alice")
    assert {key: value for key, value in events[0].items() if key != "parts"} == {
        **EXAMINED,
        "text": f"north (#{north}) is a generic exit owned by Alice (#{alice}). "
        f"It leads from The First Room (#{start}) to The Garden (#{garden}).",
    }
    named = [(p["id"], p["kind"]) for p in events[0]["parts"] if isinstance(p, dict)]
    assert named == [(north, "exit"), (way, "exit"), (alice, "player"), (start, "room"), (garden, "room")]
    card = events[-1]
    assert card["location"] is None and card["leads"] == {
        "from": {"id": start, "name": "The First Room"},
        "to": {"id": garden, "name": "The Garden"},
    }
    # A carried, unconnected exit shows both its location and unset endpoints.
    assert game.do("Alice", f"@create from #{way} called a hatch") == ("done", None)
    hatch = game.named("a hatch")
    game.heard()
    assert game.do("Alice", "@examine hatch") == ("done", None)
    events = room_events(game, "Alice")
    assert events[0]["text"] == (
        f"a hatch (#{hatch}) is a generic exit owned by Alice (#{alice}). It is in Alice (#{alice}). "
        "It leads from no room to nowhere."
    )
    assert events[-1]["leads"] == {"from": None, "to": None}
    assert events[-1]["location"] == {"id": alice, "name": "Alice"}
    # Non-exit objects omit the 'leads' line and card field.
    assert game.do("Alice", "@examine here") == ("done", None)
    events = room_events(game, "Alice")
    assert "leads" not in events[0]["text"] and events[-1]["leads"] is None


TELLTALE = '''
def get_display_description():
    """Lines that look like those of @examine."""
    return "The Den (#2) is owned by Wizard.\\nIt is in nowhere."
'''


def test_examine_tags_the_lines_of_a_description_its_object_wrote_as_its_own(game):
    # Description lines in @examine are tagged so clients can visually separate them from @examine's own
    # metadata lines, preventing spoofing.
    alice = game.players["Alice"]
    assert game.do("Alice", "@dig north to The Den") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    den = game.named("The Den")
    game.builder_verb(den, TELLTALE, owner="Alice")
    game.heard()
    assert game.do("Alice", "@examine here") == ("done", None)
    events = room_events(game, "Alice")
    assert [{key: value for key, value in e.items() if key != "parts"} for e in events[:3]] == [
        {**EXAMINED, "text": f"The Den (#{den}) is a generic room owned by Alice (#{alice})."},
        {**DESCRIBED, "text": "The Den (#2) is owned by Wizard."},
        {**DESCRIBED, "text": "It is in nowhere."},
    ]
    assert all("part" not in e for e in events[3:-1])  # @examine metadata lines have no 'part' tag
    assert events[-1]["description"] == "The Den (#2) is owned by Wizard.\nIt is in nowhere."
    # Plain-text output still renders one line per event.
    assert game.do("Alice", "@examine here") == ("done", None)
    assert game.heard()["Alice"][:3] == [
        f"The Den (#{den}) is a generic room owned by Alice (#{alice}).",
        "The Den (#2) is owned by Wizard.",
        "It is in nowhere.",
    ]


def test_examine_lists_a_players_take_drop_and_give_as_their_own_and_a_things_as_none(game):
    # @examine lists take/get/drop/give on the viewing player (not on other players or things, since those
    # patterns live on sys.player without <this>). Trying to take a player still returns a clear refusal.
    alice = game.players["Alice"]
    lists = {"take <things>", "get <things>", "drop <things>", "give <things> to <person>"}
    assert game.do("Bob", "@examine me") == ("done", None)
    events = room_events(game, "Bob")
    [said] = [e["text"] for e in events[:-1] if e["text"].startswith("Commands: ")]
    assert lists <= set(said[10:].split(", ")) and not any("<this>" in p for p in events[-1]["commands"])
    assert lists <= set(events[-1]["commands"]) and "@who" in events[-1]["commands"]
    assert game.do("Bob", "@examine Alice") == ("done", None)
    events = room_events(game, "Bob")
    assert events[0]["text"].startswith(f"Alice (#{alice}) is a generic player")
    assert not [e for e in events[:-1] if e["text"].startswith("Commands: ")]  # no <this> commands offered
    assert events[-1]["commands"] == []
    assert game.do("Bob", "take Alice") == ("failed", "You can't take Alice.")
    assert game.do("Bob", "@create a brass lamp") == ("done", None)
    assert game.do("Bob", "@examine lamp") == ("done", None)
    assert room_events(game, "Bob")[-1]["commands"] == ["@lock <this> with <key>", "@unlock <this>"]


def test_examine_shows_a_description_only_to_whom_may_read_it(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    # An orphan object with a private description owned by Bob.
    box = db.create(None, owner=bob)
    db.add_prop(box, "name", "a sealed box", owner=bob, perms="r")
    db.add_prop(box, "description", "Inside: the crown jewels.", owner=bob, perms="")
    db.add_prop(box, "location", objref(game.sys("start_room")), owner=WIZARD, perms="r")
    game.heard()
    assert game.do("Alice", f"@examine #{box}") == ("done", None)
    events = room_events(game, "Alice")
    assert [e["text"] for e in events[:-1]] == [
        f"a sealed box (#{box}) is owned by Bob (#{bob}). "
        f"It is in The First Room (#{game.sys('start_room')}).",
    ]
    assert events[-1]["description"] == "" and events[-1]["parent"] is None
    assert game.do("Bob", f"@examine #{box}") == ("done", None)
    assert room_events(game, "Bob")[1] == {**DESCRIBED, "text": "Inside: the crown jewels."}
    # Overlong descriptions are truncated in both text and card output.
    db.set_value(game.sys("start_room"), "description", "x" * 500)
    assert game.do("Alice", "@examine here") == ("done", None)
    events = room_events(game, "Alice")
    assert events[-1]["description"] == "x" * 397 + "..." and events[1]["text"] == "x" * 397 + "..."
    assert alice


def test_read_as_reads_only_as_the_callers_own_but_for_a_wizards_verb(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    db.add_prop(bob, "diary", "Dear diary", owner=bob, perms="")
    game.builder_verb(
        alice, f"def peek():\n    return sys.read_as(Obj({bob}), Obj({bob}), 'diary')\n", "Alice"
    )
    kind, detail = game.server.command(alice, alice, "peek")
    assert kind == "error" and f"PermissionError: #{alice} may not read as #{bob}" in detail
    game.builder_verb(
        alice, f"def own():\n    return sys.read_as(Obj({alice}), Obj({bob}), 'diary')\n", "Alice"
    )
    assert game.server.command(alice, alice, "own") == ("done", None)  # Alice's verb sees None (unreadable)
    game.builder_verb(bob, f"def mine():\n    return sys.read_as(Obj({bob}), Obj({bob}), 'diary')\n", "Bob")
    assert game.server.command(bob, bob, "mine") == ("done", "Dear diary")


def test_create_and_dig_refuse_what_would_take_a_player_over_their_quota(game):
    game.server.quotas = Quotas(max_objects=4)
    db, alice = game.db, game.players["Alice"]
    assert game.do("Alice", "@create a grey rock") == ("done", None)
    assert game.do("Alice", "@create a gold coin") == ("done", None)
    assert game.do("Alice", "@create a tin coin") == ("done", None)  # reaches quota of 3
    before = db.next_id
    assert game.do("Alice", "@dig north to The Garden") == (
        "failed",
        "That needs 3 objects. You can own 1 more.",
    )
    assert db.next_id == before and db.get_value(game.sys("start_room"), "exits") == []  # no exits created
    assert game.do("Alice", "@create a silver coin") == ("done", None)
    assert game.do("Alice", "@create a copper coin") == (
        "failed",
        "You own 4 objects, which is your quota. A wizard can give you more.",
    )
    assert game.server.quota(alice)["objects"] == {"used": 4, "limit": 4}
    # When quota is lowered below current usage, the error pluralizes both counts accurately.
    db.set_value(alice, "quota_objects", 1)
    assert game.do("Alice", "@create a copper coin") == (
        "failed",
        "You own 4 objects. Your quota is 1 object. A wizard can give you more.",
    )
    assert game.do("Alice", "@quota me") == ("done", None)
    assert game.heard()["Alice"][-2] == "Your quota is 1 object. You own 4."
    db.set_value(alice, "quota_objects", None)
    # Quotas are enforced per player, and wizards are exempt.
    assert game.do("Bob", "@dig north to The Garden") == ("done", None)
    game.players["Wizard"] = WIZARD
    assert game.do("Wizard", "home") == ("done", None)
    for i in range(5):
        assert game.do("Wizard", f"@create a pebble {i}") == ("done", None)


ZERO = "You can't own objects yet. A wizard can give you a quota."


def test_a_player_with_a_quota_of_none_is_told_a_wizard_can_grant_one(game):
    game.server.set_default_quota(0)
    db, alice = game.db, game.players["Alice"]
    before = db.next_id
    assert game.do("Alice", "@create a grey rock") == ("failed", ZERO)
    assert game.do("Alice", "@dig north to The Garden") == ("failed", ZERO)
    assert db.next_id == before  # no object allocated
    assert game.server.quota(alice)["objects"]["limit"] == 0
    assert db.meta["default_quota"] == 0


def test_a_wizard_sets_a_players_quota_with_at_quota_and_anyone_may_ask(game):
    game.server.set_default_quota(0)
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    game.players["Wizard"] = WIZARD
    owned = game.server.quota(alice)["objects"]["used"]
    assert game.do("Alice", "@quota me") == ("done", None)
    assert game.heard()["Alice"] == [
        f"Your quota is 0 objects, the world's default. You own {owned}.",
        "Your quota is 10 schedules, the world's default. You have 0.",
    ]
    assert game.do("Alice", "@quota Alice is 5") == (
        "failed",
        "Only a wizard or an admin can change a quota.",
    )
    assert db.get_value(alice, "quota_objects") is None
    db.set_value(bob, "grants", ["admin"])  # admins can manage quotas
    assert game.do("Bob", "@quota alice is 2") == ("done", None)
    assert db.get_value(alice, "quota_objects") == 2
    db.set_value(bob, "grants", ["programmer"])
    assert game.do("Wizard", "@quota alice is 5") == ("done", None)
    assert game.heard()["Wizard"] == [f"Alice's quota is 5 objects. Alice owns {owned}."]
    record = db.objects[alice]["props"]["quota_objects"]
    assert (record["value"], record["owner"], record["perms"]) == (5, WIZARD, "r")
    assert game.do("Alice", "@create a grey rock") == ("done", None)
    assert game.do("Bob", "@create a grey rock") == ("failed", ZERO)  # Bob still uses default quota 0
    assert game.do("Bob", "@quota alice") == ("done", None)
    assert game.heard()["Bob"][-2:] == [
        f"Alice's quota is 5 objects. Alice owns {owned + 1}.",
        "Alice's quota is 10 schedules, the world's default. Alice has 0.",
    ]
    assert game.do("Wizard", "@quota Alice is default") == ("done", None)
    assert db.get_value(alice, "quota_objects") is None
    assert game.do("Wizard", "@quota Alice is lots") == (
        "failed",
        "A quota is a whole number of objects up to a million, or default.",
    )
    assert game.do("Wizard", "@quota Nobody") == ("failed", "There is no player called Nobody.")
    assert game.do("Bob", "@quota wizard") == ("done", None)
    wizardly = "Wizard is a wizard, with no quota of objects. Wizard owns "
    objects, schedules = game.heard()["Bob"][-2:]
    assert objects.startswith(wizardly)
    assert schedules == "Wizard is a wizard, with no quota of schedules. Wizard has 0."
    # Players cannot raise their own quota_objects because the property is wizard-owned.
    game.builder_verb(bob, "def more():\n    this.quota_objects = 100\n", "Bob")
    assert game.server.command(bob, bob, "more")[0] == "error"
    assert db.get_value(bob, "quota_objects") is None


def test_an_admin_sets_a_players_quota_of_schedules_with_at_quota(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    game.players["Wizard"] = WIZARD
    assert game.do("Alice", "@quota Alice schedules is 5") == (
        "failed",
        "Only a wizard or an admin can change a quota.",
    )
    assert db.get_value(alice, "quota_schedules") is None
    db.set_value(bob, "grants", ["admin"])  # admins can manage schedule quotas
    assert game.do("Bob", "@quota alice schedules is 1") == ("done", None)
    assert game.heard()["Bob"] == ["Alice's quota is 1 schedule. Alice has 0."]  # only changed quota
    record = db.objects[alice]["props"]["quota_schedules"]
    assert (record["value"], record["owner"], record["perms"]) == (1, WIZARD, "r")
    assert db.get_value(alice, "quota_objects") is None  # object quota remains unchanged
    assert game.server.quota(alice)["schedules"] == {"used": 0, "limit": 1}
    # Schedule quota blocks creating a second schedule.
    for name in ("tick", "tock"):
        game.builder_verb(alice, f"def {name}():\n    pass\n", "Alice")
    plan = "def plan(verb):\n    schedule(this, verb, every=60)\n"
    game.builder_verb(alice, plan, "Alice")
    assert game.server.command(alice, alice, "plan", ["tick"])[0] == "done"
    kind, text = game.server.command(alice, alice, "plan", ["tock"])
    assert (kind, text.splitlines()[-1]) == (
        "error",
        f"PermissionError: #{alice} already has 1 schedule, the most allowed",
    )
    assert game.do("Alice", "@quota me") == ("done", None)
    assert game.heard()["Alice"][-1] == "Your quota is 1 schedule. You have 1."
    assert game.do("Wizard", "@quota Alice schedules is default") == ("done", None)
    assert db.get_value(alice, "quota_schedules") is None
    assert game.heard()["Wizard"] == ["Alice's quota is 10 schedules, the world's default. Alice has 1."]
    assert game.do("Wizard", "@quota Alice schedules is lots") == (
        "failed",
        "A quota is a whole number of schedules up to a million, or default.",
    )
    # Setting object quota leaves schedule quota unchanged.
    assert game.do("Wizard", "@quota alice is 3") == ("done", None)
    assert (db.get_value(alice, "quota_objects"), db.get_value(alice, "quota_schedules")) == (3, None)
    # Players cannot raise their own quota_schedules because the property is wizard-owned.
    game.builder_verb(bob, "def more():\n    this.quota_schedules = 100\n", "Bob")
    assert game.server.command(bob, bob, "more")[0] == "error"
    assert db.get_value(bob, "quota_schedules") is None
