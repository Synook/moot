"""Tests for property setters (``set_name``, ``set_description``, ``set_message``) across commands and APIs.

Verifies that commands, the editor API, and object creation route writes through object setters so overrides
can validate, normalize, or veto with ``fail()``. Also verifies permission checks: unauthorized callers are
rejected before overrides run, and root setters write using ``request_perms()``.
"""

from __future__ import annotations

import textwrap

import pytest
from game import Game, new_game

from moot.runtime import objref
from moot.world.errors import Vetoed

SYS, WIZARD = 0, 2
PROPS = ("name", "description", "take_msg")


@pytest.fixture
def game(runtime) -> Game:
    return new_game(runtime)


def dropped(game: Game, who: str, name: str) -> int:
    """Create a thing for ``who`` via ``@create`` and drop it in the start room."""
    assert game.do(who, f"@create {name}") == ("done", None)
    thing = game.named(name)
    assert game.do(who, f"drop #{thing}") == ("done", None)
    game.heard()
    return thing


def setters(game: Game, oid: int, owner: str, sources: dict[str, str]) -> None:
    """Install setter verbs from ``verbs`` mapping on ``oid`` owned by ``owner``."""
    for source in sources.values():
        game.builder_verb(oid, source, owner=owner)


def values(game: Game, oid: int) -> dict[str, object]:
    return {name: game.db.get_value(oid, name) for name in PROPS}


# Pass-through setters that log a tell before calling inherited(), testing careless overrides.
PASSES_ON = {
    "set_name": """
        def set_name(text):
            player.tell('The lamp hums.')
            return inherited(text)
        """,
    "set_description": """
        def set_description(text):
            player.tell('The lamp hums.')
            return inherited(text)
        """,
    "set_message": """
        def set_message(name, text):
            player.tell('The lamp hums.')
            return inherited(name, text)
        """,
}

# Validating setters that reject invalid values with fail().
REFUSES = {
    "set_name": """
        def set_name(text):
            if not text.startswith('a '):
                fail('A lamp is called a something, such as a red lamp.')
            return inherited(text)
        """,
    "set_description": """
        def set_description(text):
            if len(text) > 20:
                fail("A lamp's description is 20 characters at most.")
            return inherited(text)
        """,
    "set_message": """
        def set_message(name, text):
            if '{thing}' not in text:
                fail('A message of the lamp names {thing}.')
            return inherited(name, text)
        """,
}

# Normalizing setters that transform values before calling inherited().
RESHAPES = {
    "set_name": """
        def set_name(text):
            return inherited(text.lower())
        """,
    "set_description": """
        def set_description(text):
            return inherited(text.lower())
        """,
    "set_message": """
        def set_message(name, text):
            return inherited(name, text.replace(' it.', ' {thing}.'))
        """,
}

# Helper verb that directly invokes an object's setter verb.
CALLS_SETTER = """
    def write(what, setter, *args):
        return what(setter, *args)
    """


# -- setter permission enforcement -------------------------------------------------------------------


def test_a_setter_override_that_calls_inherited_lets_no_one_write_who_may_not(game):
    db, alice = game.db, game.players["Alice"]
    lamp = dropped(game, "Bob", "a brass lamp")
    setters(game, lamp, "Bob", PASSES_ON)
    before = values(game, lamp)
    # Commands check write permissions before invoking setters, so Alice never triggers Bob's overrides.
    for line, said in [
        ("@describe lamp as Junk.", "You can't describe a brass lamp. It isn't yours."),
        ("@name lamp as junk", "You can't rename a brass lamp. It isn't yours."),
        (
            "@take_msg lamp is Mine now.",
            f"You can't change the messages of a brass lamp #{lamp}. It isn't yours.",
        ),
    ]:
        assert game.do("Alice", line) == ("failed", said), line
    assert "The lamp hums." not in game.heard().get("Alice", [])
    # If Alice calls Bob's pass-through setter directly, root's setter checks request_perms() (Alice) and
    # refuses the write.
    game.builder_verb(alice, CALLS_SETTER, owner="Alice")
    for args, said in [
        (["set_name", "junk"], "You can't rename a brass lamp. It isn't yours."),
        (["set_description", "Junk."], "You can't describe a brass lamp. It isn't yours."),
        (
            ["set_message", "take_msg", "Mine."],
            f"You can't change the messages of a brass lamp #{lamp}. It isn't yours.",
        ),
    ]:
        assert game.server.command(alice, alice, "write", [objref(lamp), *args]) == ("failed", said), args
    assert game.heard()["Alice"].count("The lamp hums.") == 3  # all three overrides ran, none wrote
    assert values(game, lamp) == before
    # Bob's own commands pass through his setters and succeed.
    assert game.do("Bob", "@describe lamp as Shiny.") == ("done", None)
    assert game.do("Bob", "@take_msg lamp is You lift {thing}.") == ("done", None)
    assert game.do("Bob", "@name lamp as an old lamp") == ("done", None)
    assert game.heard()["Bob"] == [
        "The lamp hums.",
        "You describe a brass lamp.",
        "The lamp hums.",
        f"The take_msg of a brass lamp (#{lamp}) is now: You lift {{thing}}.",
        "The lamp hums.",
        "You rename a brass lamp to an old lamp.",
    ]
    assert values(game, lamp) == {
        "name": "an old lamp",
        "description": "Shiny.",
        "take_msg": "You lift {thing}.",
    }
    assert db.owner(lamp) == game.players["Bob"]


def test_a_prototypes_setter_writes_on_each_copy_as_its_owner_asks_and_never_as_the_prototypes(game):
    # A prototype's setter runs on copies with the copy owner's permissions: Alice can describe her copy,
    # while prototype owner Bob cannot.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    parrot = dropped(game, "Bob", "a generic parrot")
    setters(game, parrot, "Bob", {"set_description": RESHAPES["set_description"]})
    assert game.do("Bob", "@fertile parrot")[0] == "done"
    assert game.do("Alice", "@create from parrot called Polly") == ("done", None)
    polly = game.named("Polly")
    assert db.owner(polly) == alice
    assert game.do("Alice", "@describe polly as GREEN AND LOUD.") == ("done", None)
    assert db.get_value(polly, "description") == "green and loud."
    assert db.objects[polly]["props"]["description"]["owner"] == alice
    assert game.do("Alice", "drop polly") == ("done", None)
    assert game.do("Bob", "@describe polly as Dull.") == (
        "failed",
        "You can't describe Polly. It isn't yours.",
    )
    game.builder_verb(bob, CALLS_SETTER, owner="Bob")
    refused = ("failed", "You can't describe Polly. It isn't yours.")
    assert game.server.command(bob, bob, "write", [objref(polly), "set_description", "Dull."]) == refused
    assert db.get_value(polly, "description") == "green and loud."


def test_a_builders_verb_in_another_players_task_writes_only_as_the_builder_may(game):
    # Carol's verb runs with Carol's permissions inside Alice's task, so it can rename Carol's whistle
    # but not Alice's lamp.
    db = game.db
    carol = game.join("Carol")
    whistle = dropped(game, "Carol", "a tin whistle")
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    blow = """
def blow():
    for thing in player.contents:
        thing.set_name('a tin pot')
"""
    twist = "def twist():\n    this.set_name('a bent whistle')\n"
    db.add_verb(whistle, "blow", blow, owner=carol, perms="rx", commands=["blow <this>"])
    db.add_verb(whistle, "twist", twist, owner=carol, perms="rx", commands=["twist <this>"])
    assert game.do("Alice", "blow whistle") == ("failed", "You can't rename a brass lamp. It isn't yours.")
    assert db.get_value(lamp, "name") == "a brass lamp"
    assert game.do("Alice", "twist whistle") == ("done", None)
    assert db.get_value(whistle, "name") == "a bent whistle"


# -- custom setter behavior --------------------------------------------------------------------------


def test_a_setter_override_that_refuses_stops_each_command_and_the_player_is_told_why(game):
    lamp = dropped(game, "Alice", "a brass lamp")
    setters(game, lamp, "Alice", REFUSES)
    before = values(game, lamp)
    for line, said in [
        ("@name lamp as Lamp", "A lamp is called a something, such as a red lamp."),
        (
            "@describe lamp as A lamp of brass, dented and green.",
            "A lamp's description is 20 characters at most.",
        ),
        ("@take_msg lamp is You lift it.", "A message of the lamp names {thing}."),
    ]:
        assert game.do("Alice", line) == ("failed", said), line
    assert values(game, lamp) == before
    # Valid values are accepted and written.
    assert game.do("Alice", "@name lamp as a red lamp") == ("done", None)
    assert game.do("Alice", "@describe lamp as Dented.") == ("done", None)
    assert game.do("Alice", "@take lamp is You lift {thing}.") == ("done", None)
    assert values(game, lamp) == {
        "name": "a red lamp",
        "description": "Dented.",
        "take_msg": "You lift {thing}.",
    }


def test_a_setter_override_that_changes_the_text_writes_the_changed_text(game):
    lamp = dropped(game, "Alice", "a brass lamp")
    setters(game, lamp, "Alice", RESHAPES)
    assert game.do("Alice", "@describe lamp as SHINY AND NEW.") == ("done", None)
    assert game.do("Alice", "@name lamp as A RED LAMP") == ("done", None)
    assert game.do("Alice", "@take_msg lamp is You lift it.") == ("done", None)
    assert values(game, lamp) == {
        "name": "a red lamp",
        "description": "shiny and new.",
        "take_msg": "You lift {thing}.",
    }
    # Command output reflects the normalized value actually written.
    assert game.heard()["Alice"] == [
        "You describe a brass lamp.",
        "You rename a brass lamp to a red lamp.",
        f"The take_msg of a red lamp (#{lamp}) is now: You lift {{thing}}.",
    ]
    # Root setters return the written value, which overrides propagate back.
    alice = game.players["Alice"]
    game.builder_verb(alice, CALLS_SETTER, owner="Alice")
    assert game.server.command(alice, alice, "write", [objref(lamp), "set_description", "DIM."]) == (
        "done",
        "dim.",
    )


def test_set_message_takes_only_a_message_the_object_has(game):
    alice = game.players["Alice"]
    lamp = dropped(game, "Alice", "a brass lamp")
    game.builder_verb(alice, CALLS_SETTER, owner="Alice")
    for which, said in [
        ("description", "description is not a message. A message's name ends in _msg, such as take_msg."),
        ("location", "location is not a message. A message's name ends in _msg, such as take_msg."),
        (3, "3 is not a message. A message's name ends in _msg, such as take_msg."),
        (
            "sing_msg",
            f"A brass lamp #{lamp} has no message sing_msg. Type @messages #{lamp} to list its messages.",
        ),
    ]:
        args = [objref(lamp), "set_message", which, "x"]
        assert game.server.command(alice, alice, "write", args) == ("failed", said), which
    assert game.db.get_value(lamp, "description") == "You see nothing special."
    args = [objref(lamp), "set_message", "take_msg", "Lifted."]
    assert game.server.command(alice, alice, "write", args) == ("done", "Lifted.")
    assert game.db.get_value(lamp, "take_msg") == "Lifted."


# -- object creation via set_name --------------------------------------------------------------------


def test_create_and_dig_name_what_they_make_through_its_set_name(game):
    db, alice = game.db, game.players["Alice"]
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    assert game.heard()["Alice"] == [f"You create a brass lamp (#{game.named('a brass lamp')})."]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    [north] = [o for o in db.objects if db.get_value(o, "name") == "north"]
    [south] = [o for o in db.objects if db.get_value(o, "name") == "south"]
    assert [db.owner(o) for o in (garden, north, south)] == [alice] * 3
    # Prototype whose set_name enforces naming rules and capitalizes names.
    parrot = dropped(game, "Bob", "a generic parrot")
    game.builder_verb(
        parrot,
        """
        def set_name(text):
            if not text.lower().endswith('y'):
                fail("A parrot's name ends in y. Choose another.")
            return inherited(text[:1].upper() + text[1:])
        """,
        owner="Bob",
    )
    assert game.do("Bob", "@fertile parrot")[0] == "done"
    game.heard()
    made, used = db.next_id, game.server.quota(alice)["objects"]["used"]
    assert game.do("Alice", "@create from parrot called Rex") == (
        "failed",
        "A parrot's name ends in y. Choose another.",
    )
    game.heard()
    # Vetoed creation recycles the provisional object and restores quota.
    assert db.next_id == made + 1 and not db.valid(made)
    assert game.server.quota(alice)["objects"]["used"] == used
    assert db.children(parrot) == []
    assert game.do("Alice", "@create from parrot called polly") == ("done", None)
    polly = game.named("Polly")
    assert game.heard()["Alice"] == [f"You create Polly (#{polly}) from a generic parrot (#{parrot})."]
    assert db.children(parrot) == [polly] and db.owner(polly) == alice
    # A runtime error in set_name also aborts creation and reports the error to its author.
    owl = dropped(game, "Bob", "a generic owl")
    game.builder_verb(owl, "def set_name(text):\n    return inherited(text.hoot())\n", owner="Bob")
    assert game.do("Bob", "@fertile owl")[0] == "done"
    made = db.next_id
    kind, detail = game.do("Alice", "@create from owl called Hoo")
    assert kind == "error" and detail.endswith("has no attribute 'hoot'")
    assert not db.valid(made) and db.children(owl) == []


def test_dig_makes_nothing_when_a_set_name_of_the_room_it_makes_refuses(game):
    # If a wizard unlocks the core and adds a rejecting set_name on sys.room, @dig rolls back the room
    # and leaves the source room's exits intact.
    db = game.db
    room, start = game.sys("room"), game.sys("start_room")
    source = textwrap.dedent(
        """
        def set_name(text):
            if text[:1].islower():
                fail('A room is called with a capital, such as The Garden.')
            return inherited(text)
        """
    )
    with db.writing_core():
        db.add_verb(room, "set_name", source, owner=WIZARD, perms="rx")
    made, exits = db.next_id, db.get_value(start, "exits")
    assert game.do("Alice", "@dig north to the garden") == (
        "failed",
        "A room is called with a capital, such as The Garden.",
    )
    assert not db.valid(made) and db.next_id == made + 1
    assert db.get_value(start, "exits") == exits
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert db.owner(game.named("The Garden")) == game.players["Alice"]


def test_the_create_form_writes_the_name_description_and_messages_through_the_setters(game):
    # Server.make_object (used by POST /api/objects) runs setters: vetoes roll back with Vetoed (409)
    # and normalized values are stored as returned.
    db, alice = game.db, game.players["Alice"]
    parrot = dropped(game, "Bob", "a generic parrot")
    setters(game, parrot, "Bob", REFUSES)
    assert game.do("Bob", "@fertile parrot")[0] == "done"
    made = db.next_id
    for name, props, said in [
        ("Polly", {}, "A lamp is called a something, such as a red lamp."),
        (
            "a polly",
            {"description": "A green parrot with a loud voice."},
            "A lamp's description is 20 characters at most.",
        ),
        ("a polly", {"take_msg": "You lift it."}, "A message of the lamp names {thing}."),
    ]:
        with pytest.raises(Vetoed) as refused:
            game.server.make_object(alice, parrot, name, props, "inventory")
        assert refused.value.message == said, name
    assert db.children(parrot) == [] and all(not db.valid(o) for o in range(made, db.next_id))
    setters(game, parrot, "Bob", RESHAPES)
    polly = game.server.make_object(
        alice, parrot, "A Polly", {"description": "GREEN.", "take_msg": "You lift it."}, "here"
    )
    assert values(game, polly) == {
        "name": "a polly",
        "description": "green.",
        "take_msg": "You lift {thing}.",
    }


# -- editor API --------------------------------------------------------------------------------------


def _add_setters(site, oid: int, owner: int, sources: dict[str, str]) -> None:
    def add(server) -> None:
        for name, source in sources.items():
            server.db.add_verb(oid, name, textwrap.dedent(source), owner=owner, perms="rx")

    site.world(add)


def test_the_editor_writes_through_the_setter_and_asks_first_whether_the_actor_may(site, alice, bob):
    # Bob's lamp has pass-through setters that count calls in a property.
    lamp = site.thing(bob.player, "a brass lamp")
    counted = {
        name: source.replace("player.tell('The lamp hums.')", "this.hums = this.hums + 1")
        for name, source in PASSES_ON.items()
    }
    assert bob.post(f"/api/objects/{lamp}/props", {"name": "hums", "value": 0}).status_code == 201
    _add_setters(site, lamp, bob.player, counted)
    path = f"/api/objects/{lamp}/props"
    # Unauthorized API writes are rejected before running any setter.
    for name, value in [("name", "junk"), ("description", "Junk."), ("take_msg", "Mine now.")]:
        reply = alice.put(f"{path}/{name}", {"value": value})
        assert (reply.status_code, reply.json()) == (
            403,
            {"error": f"#{lamp}.{name} is not writable by #{alice.player}"},
        )
    assert bob.get(f"{path}/hums").json()["value"] == 0
    # Authorized API writes pass through Bob's setters.
    for name, value in [
        ("name", "an old lamp"),
        ("description", "Shiny."),
        ("take_msg", "You lift {thing}."),
    ]:
        reply = bob.put(f"{path}/{name}", {"value": value})
        assert (reply.status_code, reply.json()["value"]) == (200, value), name
    assert bob.get(f"{path}/hums").json()["value"] == 3


def test_the_editors_write_is_refused_with_the_setters_words_or_written_as_it_reshapes_it(site, alice):
    lamp = site.thing(alice.player, "a brass lamp")
    path = f"/api/objects/{lamp}/props"
    _add_setters(site, lamp, alice.player, REFUSES)
    for name, value, said in [
        ("name", "Lamp", "A lamp is called a something, such as a red lamp."),
        (
            "description",
            "A lamp of brass, dented and green.",
            "A lamp's description is 20 characters at most.",
        ),
        ("take_msg", "You lift it.", "A message of the lamp names {thing}."),
    ]:
        reply = alice.put(f"{path}/{name}", {"value": value})
        assert (reply.status_code, reply.json()) == (409, {"error": said}), name
    assert alice.get(f"{path}/description").json()["value"] == "You see nothing special."
    # Schema-invalid values fail with 400 before running setters (name must be a str).
    assert alice.put(f"{path}/name", {"value": 3}).status_code == 400
    _add_setters(site, lamp, alice.player, RESHAPES)
    assert alice.put(f"{path}/description", {"value": "DENTED."}).json()["value"] == "dented."
    assert alice.put(f"{path}/take_msg", {"value": "You lift it."}).json()["value"] == "You lift {thing}."
    # Setting perms alongside value still routes the value through the setter.
    assert alice.post(path, {"name": "glow_msg", "value": "It glows."}).status_code == 201
    reply = alice.put(f"{path}/glow_msg", {"value": "IT GLOWS.", "perms": "r"})
    assert (reply.status_code, reply.json()["value"], reply.json()["perms"]) == (200, "IT GLOWS.", "r")
