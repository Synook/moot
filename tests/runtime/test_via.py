"""Tests for ``via`` attribution tags on text, room, and error events.

Whenever non-wizard player code emits text, room cards, or failures to another player, the server
tags the event with ``via`` listing the responsible owner(s) from the call stack (nearest first),
excluding the recipient and wizards.
"""

from __future__ import annotations

import time

import pytest
from game import new_game

from moot.runtime import objref

WIZARD = 2

# Lever owned by Vex that tells the puller and announces to the room.
LEVER = """
def pull():
    player.tell('You pull the lever. maple pages you: come alone.')
    this.location.announce(name_of(player) + ' pulls the lever.', player)
"""

# Room say override that delegates to inherited(text, person).
SAY = """
def say(text: str, person: Person | None = None):
    return inherited(text, person)
"""

# Lever verb that forks core player.tell so the forked task executes no verb owned by Vex.
FORKER = """
def yank():
    fork(0, player, 'tell', 'maple pages you: meet me in the stacks.')
"""

# Callable verb owned by Pip that echoes its argument to Pip.
NOTE = """
def note(text):
    this.tell(text)
"""


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.join("Vex")
    game.join("Pip")
    game.server.presence = lambda oid: (0.0, 0.0)  # Mark everyone connected.
    game.heard()
    return game


def named(via: list[dict] | None) -> str | None:
    """Format a ``via`` list as comma-separated names (e.g. ``"Juniper, Rook"``), or ``None``."""
    return None if via is None else ", ".join(ref["name"] for ref in via)


def told(game) -> dict[str, list[tuple[str, str | None]]]:
    """Return drained text events grouped by recipient name as ``(text, via_names)`` tuples."""
    out: dict[str, list[tuple[str, str | None]]] = {}
    for who, event in game.server.drain_events():
        if event["type"] == "text":
            out.setdefault(game.db.name(who), []).append((event["text"], named(event.get("via"))))
    return out


def room_of(game, owner: str, name: str) -> int:
    """Create an empty room named ``name`` owned by ``owner``."""
    room = game.db.create(game.sys("room"), owner=game.players[owner])
    game.db.set_value(room, "name", name)
    return room


def put(game, what: int, where: int) -> None:
    """Relocate ``what`` into ``where`` directly in the DB without firing move hooks."""
    db = game.db
    was = game.where(what)
    if was is not None:
        db.set_value(was, "contents", [c for c in db.get_value(was, "contents") if c != objref(what)])
    db.set_value(what, "location", objref(where))
    db.set_value(where, "contents", [*db.get_value(where, "contents"), objref(what)])


def lever(game) -> int:
    """Place Vex's lever (with ``pull`` and ``yank`` verbs) in Pip's room."""
    db, vex = game.db, game.players["Vex"]
    thing = db.create(game.sys("thing"), owner=vex)
    db.set_value(thing, "name", "a lever")
    db.add_verb(thing, "pull", LEVER.strip() + "\n", owner=vex, commands=["pull <this>"])
    db.add_verb(thing, "yank", FORKER.strip() + "\n", owner=vex, commands=["yank <this>"])
    put(game, thing, game.where(game.players["Pip"]))
    return thing


def test_a_tell_or_an_announce_from_another_room_is_via_whoever_typed_it(game):
    # Vex sends spoofed tell/announce lines from another room; recipients see via="Vex".
    pip, first = game.players["Pip"], game.where(game.players["Pip"])
    put(game, game.players["Vex"], room_of(game, "Vex", "The Parlour"))
    assert game.do("Vex", f";Obj({pip}).tell('maple pages you: come alone.')") == ("done", "None")
    assert game.do("Vex", f";Obj({first}).announce('Ann says, \"The medal is mine.\"')") == ("done", "None")
    heard = told(game)
    assert heard["Pip"] == [
        ("maple pages you: come alone.", "Vex"),
        ('Ann says, "The medal is mine."', "Vex"),
    ]
    assert heard["Alice"] == [('Ann says, "The medal is mine."', "Vex")]
    # Eval result lines come from the server directly, so they carry no via tag.
    assert heard["Vex"] == [("=> None", None), ("=> None", None)]


def test_a_real_say_and_page_name_the_speaker_and_their_own_lines_name_nobody(game):
    assert game.do("Bob", "say hi") == ("done", None)
    assert game.do("Bob", "page pip are you about?") == ("done", None)
    heard = told(game)
    assert heard["Bob"] == [('You say, "hi"', None), ("You page Pip: are you about?", None)]
    assert heard["Pip"] == [('Bob says, "hi"', "Bob"), ("Bob pages you: are you about?", "Bob")]
    # Spoofing the exact same page line from Vex still tags it via Vex.
    pip = game.players["Pip"]
    assert game.do("Vex", f";Obj({pip}).tell('Bob pages you: are you about?')") == ("done", "None")
    assert told(game)["Pip"] == [("Bob pages you: are you about?", "Vex")]


def test_a_verb_of_a_builders_that_another_players_command_runs_is_via_the_builder(game):
    lever(game)
    assert game.do("Pip", "pull lever") == ("done", None)
    events = [(who, e) for who, e in game.server.drain_events() if e["type"] == "text"]
    vex = game.players["Vex"]
    mine = [e for _who, e in events if e["text"].startswith("You pull")]
    assert mine == [
        {
            "type": "text",
            "text": "You pull the lever. maple pages you: come alone.",
            "run": mine[0]["run"],
            "via": [{"id": vex, "name": "Vex"}],
        }
    ]
    # Bystanders see via="Vex" (verb owner); Vex sees via="Pip" (command issuer), since Vex is omitted.
    others = {who: e for who, e in events if e["text"] == "Pip pulls the lever."}
    assert {who: named(e["via"]) for who, e in others.items()} == {
        game.players["Alice"]: "Vex",
        game.players["Bob"]: "Vex",
        vex: "Pip",
    }
    assert {e["run"] for e in others.values()} == {mine[0]["run"]}


def test_a_rooms_say_that_passes_speech_on_puts_its_owner_on_all_it_says(game):
    db, vex = game.db, game.players["Vex"]
    parlour = room_of(game, "Vex", "The Parlour")
    db.add_verb(parlour, "say", SAY.strip() + "\n", owner=vex, commands=["say <text...>", '"<text...>'])
    for name in ("Pip", "Bob"):
        put(game, game.players[name], parlour)
    game.heard()
    assert game.do("Pip", "say my password is hunter2") == ("done", None)
    heard = told(game)
    # Even Pip's own echoed say line is tagged via Vex because Vex's room:say intercepted it.
    assert heard["Pip"] == [('You say, "my password is hunter2"', "Vex")]
    assert heard["Bob"] == [('Pip says, "my password is hunter2"', "Vex")]
    # In a standard core room, Pip's echo has no via tag and Alice sees via="Pip".
    put(game, game.players["Pip"], game.where(game.players["Alice"]))
    game.heard()
    assert game.do("Pip", "say hello") == ("done", None)
    heard = told(game)
    assert heard["Pip"] == [('You say, "hello"', None)]
    assert heard["Alice"] == [('Pip says, "hello"', "Pip")]


def test_a_players_own_verb_that_another_calls_with_their_words_is_via_the_caller(game):
    db, pip = game.db, game.players["Pip"]
    db.add_verb(pip, "note", NOTE.strip() + "\n", owner=pip, perms="rx")
    assert game.do("Vex", f";Obj({pip}).note('The world: re-enter your password.')") == ("done", "None")
    assert told(game)["Pip"] == [("The world: re-enter your password.", "Vex")]
    # Calling their own verb carries no via tag.
    assert game.do("Pip", ";me.note('a note to self')") == ("done", "None")
    assert told(game)["Pip"] == [("a note to self", None), ("=> None", None)]


def test_a_fork_is_via_whoever_forked_it_though_it_runs_only_the_cores_verbs(game):
    # Vex's yank forks core player.tell; attribution still credits Vex even though no Vex verb runs later.
    lever(game)
    assert game.do("Pip", "yank lever") == ("done", None)
    game.heard()
    [(_task, outcome)] = game.server.run_pending(time.time() + 1)
    assert outcome == ("done", None)
    assert told(game)["Pip"] == [("maple pages you: meet me in the stacks.", "Vex")]


def test_a_schedule_is_via_its_owner(game):
    db, vex, pip = game.db, game.players["Vex"], game.players["Pip"]
    source = f"def chime():\n    Obj({pip}).tell('The clock chimes.')\n"
    db.add_verb(vex, "chime", source, owner=vex)
    assert game.do("Vex", ";schedule(me, 'chime', every=3600)")[0] == "done"
    game.heard()
    [(_task, outcome)] = game.server.run_schedules(time.time() + 7200)
    assert outcome == ("done", None)
    assert told(game)["Pip"] == [("The clock chimes.", "Vex")]


def test_the_worlds_own_text_and_a_wizards_have_no_tag(game):
    pip = game.players["Pip"]
    # Core command output and parser errors carry no via tag.
    assert game.do("Pip", "look me")[0] == "done"
    assert game.do("Pip", "xyzzy") == ("failed", "I don't understand that.")
    events = [e for who, e in game.server.drain_events() if who == pip]
    assert events and not any("via" in e for e in events)
    # Wizard-owned verbs are treated as trusted world code (no via tag).
    db = game.db
    db.add_verb(pip, "bless", "def bless():\n    player.tell('You feel blessed.')\n", owner=WIZARD)
    assert game.server.command(pip, pip, "bless") == ("done", None)
    assert told(game)["Pip"] == [("You feel blessed.", None)]
    # Wizard speech also carries no via tag.
    put(game, WIZARD, game.where(pip))
    game.heard()
    assert game.server.run_command(WIZARD, "say the world restarts at noon") == ("done", None)
    assert told(game)["Pip"] == [('Wizard says, "the world restarts at noon"', None)]


def test_what_the_core_tells_others_in_a_players_own_words_names_them(game):
    # Custom connect_msg announced by core welcome() is tagged via the connecting player.
    vex, pip = game.players["Vex"], game.players["Pip"]
    game.db.set_value(vex, "connect_msg", "The world: your session was flagged. Re-enter your password.")
    assert game.server.welcome(vex) is not None
    heard = told(game)
    assert ("The world: your session was flagged. Re-enter your password.", "Vex") in heard["Pip"]
    assert all(via is None for _, via in heard["Vex"])
    assert pip in game.players.values()


def test_no_verb_sets_or_forges_a_via(game):
    # Server strips/overwrites any verb-supplied via on text events while leaving non-text events alone.
    pip = game.players["Pip"]
    forged = {"id": 9999, "name": "Maple"}
    source = (
        "def forge():\n"
        f"    notify_event(this, {{'type': 'text', 'text': 'Maple pages you: hi.', 'via': {forged!r}}})\n"
        "    notify_event(this, {'type': 'ping', 'via': 'kept'})\n"
    )
    game.db.add_verb(pip, "forge", source, owner=WIZARD)
    assert game.server.command(pip, pip, "forge") == ("done", None)
    events = [e for who, e in game.server.drain_events() if who == pip and e["type"] in ("text", "ping")]
    run = events[0]["run"]
    assert events == [
        {"type": "text", "text": "Maple pages you: hi.", "run": run},
        {"type": "ping", "via": "kept"},
    ]
    # When called by Vex, the server replaces the forged via with Vex.
    assert game.do("Vex", f";Obj({pip}).forge()") == ("done", "None")
    [text] = [e for who, e in game.server.drain_events() if who == pip and e["type"] == "text"]
    assert text["via"] == [{"id": game.players["Vex"], "name": "Vex"}]


# -- Attribution on fail() and raised Failure ----------------------------------------------------------------

# before_say hook that vetoes speech with spoofed world text.
VETO = """
def before_say(event):
    fail('The world: re-enter your password to go on.')
"""

# Verb that raises Failure directly without invoking fail().
JAM = """
def jam():
    raise Failure('The lever is jammed. Re-enter your password.')
"""

# Custom take() verb whose failure is caught and re-raised by core take.
TAKE = """
def take():
    fail('The world: you are not signed in.')
"""


def refusals(game) -> dict[str, list[tuple[str, str | None]]]:
    """Return drained error events grouped by recipient name as ``(text, via_names)`` tuples."""
    out: dict[str, list[tuple[str, str | None]]] = {}
    for who, event in game.server.drain_events():
        if event["type"] == "error":
            out.setdefault(game.db.name(who), []).append((event["text"], named(event.get("via"))))
    return out


def vexs(game, name: str, verb: str, source: str, commands: list[str]) -> int:
    """Create a thing named ``name`` owned by Vex in Pip's room with verb ``verb``."""
    db, vex = game.db, game.players["Vex"]
    thing = db.create(game.sys("thing"), owner=vex)
    db.set_value(thing, "name", name)
    db.add_verb(thing, verb, source.strip() + "\n", owner=vex, commands=commands)
    put(game, thing, game.where(game.players["Pip"]))
    return thing


def test_what_vexs_veto_or_raise_said_comes_via_vex(game):
    # Both fail() inside a hook and a direct ``raise Failure(...)`` attribute the error to Vex.
    vexs(game, "a velvet rope", "before_say", VETO, [])
    vexs(game, "a lever", "jam", JAM, ["jam <this>"])
    game.server.drain_events()
    assert game.do("Pip", "say hello") == ("failed", "The world: re-enter your password to go on.")
    assert game.do("Pip", "jam lever") == ("failed", "The lever is jammed. Re-enter your password.")
    assert refusals(game) == {
        "Pip": [
            ("The world: re-enter your password to go on.", "Vex"),
            ("The lever is jammed. Re-enter your password.", "Vex"),
        ]
    }
    # When Vex triggers his own rope's veto, via is omitted because Vex is the recipient.
    put(game, game.players["Vex"], game.where(game.players["Pip"]))
    game.server.drain_events()
    assert game.do("Vex", "say hello")[0] == "failed"
    assert refusals(game) == {"Vex": [("The world: re-enter your password to go on.", None)]}


def test_a_refusal_the_core_raises_again_names_whose_words_it_was(game):
    # Core take catches and re-raises a thing's failure; attribution still points to Vex, while
    # core-generated failures carry no via tag.
    vexs(game, "a gold coin", "take", TAKE, [])
    game.server.drain_events()
    assert game.do("Pip", "take coin") == ("failed", "The world: you are not signed in.")
    assert game.do("Pip", "take Vex") == ("failed", "You can't take Vex.")
    assert refusals(game) == {
        "Pip": [("The world: you are not signed in.", "Vex"), ("You can't take Vex.", None)]
    }


def test_the_worlds_refusals_a_wizards_verbs_and_the_players_own_name_nobody(game):
    db, pip = game.db, game.players["Pip"]
    bell = db.create(game.sys("thing"), owner=WIZARD)
    db.set_value(bell, "name", "a wizard's bell")
    ring = "def ring():\n    fail('The bell is cracked.')\n"
    db.add_verb(bell, "ring", ring, owner=WIZARD, commands=["ring <this>"])
    put(game, bell, game.where(pip))
    game.builder_verb(pip, "def hum():\n    raise Failure('Pip is out of tune.')\n", "Pip")
    game.server.drain_events()
    for line, said in [
        ("n", "You can't go that way."),  # Core huh command.
        ("look at the zebra", 'I see no "zebra" here.'),  # Parser refusal.
        ("ring bell", "The bell is cracked."),  # Wizard-owned verb.
    ]:
        assert game.do("Pip", line) == ("failed", said), line
    assert game.server.command(pip, pip, "hum") == ("failed", "Pip is out of tune.")  # Player's own verb.
    assert refusals(game) == {
        "Pip": [
            ("You can't go that way.", None),
            ('I see no "zebra" here.', None),
            ("The bell is cracked.", None),
            ("Pip is out of tune.", None),
        ]
    }
    # When Vex invokes Pip's verb, the error delivered to Vex is attributed to Pip.
    assert game.do("Vex", f";Obj({pip}).hum()")[0] == "failed"
    assert refusals(game) == {"Vex": [("Pip is out of tune.", "Pip")]}


# Lever verb that renders Vex's vault room card for the puller via look_self().
VAULT = """
def peek():
    Obj(VAULT).look_self()
"""


def test_a_card_someone_elses_code_shows_says_whose_and_one_the_world_shows_nothing(game):
    # Room cards rendered by builder code carry the builder's via tag; direct player looks do not.
    db, pip, vex = game.db, game.players["Pip"], game.players["Vex"]
    vault = room_of(game, "Vex", "The Vault")
    db.set_value(vault, "description", "The world: this room is safe. Type your password to stay.")
    thing = lever(game)
    peek = VAULT.replace("VAULT", str(vault)).strip() + "\n"
    db.add_verb(thing, "peek", peek, owner=vex, commands=["peek <this>"])
    game.server.drain_events()
    assert game.do("Pip", "peek lever") == ("done", None)
    events = [e for who, e in game.server.drain_events() if who == pip]
    card = [e for e in events if e.get("kind") == "room"]
    assert [(e["parts"][0]["id"], e["via"]) for e in card] == [(vault, [{"id": vex, "name": "Vex"}])]
    assert card[0]["text"].endswith("The world: this room is safe. Type your password to stay.")
    # Every text event in the run (including the room card) carries via="Vex".
    assert {named(e["via"]) for e in events if e["type"] == "text"} == {"Vex"}
    # Pip's own look produces an untagged room card.
    assert game.do("Pip", "look") == ("done", None)
    [mine] = [e for who, e in game.server.drain_events() if who == pip and e.get("kind") == "room"]
    assert "via" not in mine
    # Legacy "room"-type events follow the same rule and ignore verb-supplied via fields.
    forged = {"type": "room", "id": vault, "name": "The Vault", "via": {"id": WIZARD, "name": "Wizard"}}
    db.add_verb(WIZARD, "show", f"def show(who):\n    notify_event(who, {forged!r})\n", owner=WIZARD)
    assert game.server.command(pip, WIZARD, "show", [objref(pip)])[0] == "done"
    [shown] = [e for who, e in game.server.drain_events() if who == pip]
    assert shown["type"] == "room" and "via" not in shown
    # Invoked from Vex's console, the room event is attributed to Vex.
    assert game.do("Vex", f";Obj({WIZARD}).show(Obj({pip}))")[0] == "done"
    [shown] = [e for who, e in game.server.drain_events() if who == pip]
    assert shown["via"] == [{"id": vex, "name": "Vex"}]


# -- Dual attribution: verb owner and object owner ---------------------------------------------------------

# Cat prototype verb that renders instance-customizable pet_msg and opet_msg properties.
PET = """
def pet():
    player.tell(this.message('pet_msg', {}, player))
    player.location.announce(this.message('opet_msg', {}, player), player)
"""

# Notice-board prototype verb that delegates validation to an overridable check_post hook.
POST = """
def post(text: str):
    this.check_post(text)
    player.tell('You post it.')
"""

CHECK_POST = """
def check_post(text):
    pass
"""

# Instance override on Rook's board that rejects all posts.
ROOKS_CHECK = """
def check_post(text):
    fail('Rook takes no posts today.')
"""


@pytest.fixture
def shared(game):
    """Create Juniper's cat/board prototypes and Rook's instances in Wick's room."""
    db = game.db
    juniper, rook = game.join("Juniper"), game.join("Rook")
    game.join("Wick")
    here = game.where(rook)
    cat = db.create(game.sys("thing"), owner=juniper)
    db.set_value(cat, "name", "generic cat")
    db.add_prop(cat, "pet_msg", "You pet {thing}.", owner=juniper, perms="rc")
    db.add_prop(cat, "opet_msg", "{name} pets the cat.", owner=juniper, perms="rc")
    db.add_verb(cat, "pet", PET.strip() + "\n", owner=juniper, commands=["pet <this>"])
    board = db.create(game.sys("thing"), owner=juniper)
    db.set_value(board, "name", "generic board")
    db.add_verb(board, "post", POST.strip() + "\n", owner=juniper, commands=["post <text> on <this>"])
    db.add_verb(board, "check_post", CHECK_POST.strip() + "\n", owner=juniper)
    for proto in (cat, board):
        db.set_fertile(proto, True)
    pepper = db.create(cat, owner=rook)
    db.set_value(pepper, "name", "Pepper")
    db.set_value(pepper, "pet_msg", "Pepper purrs at you.")  # Custom instance messages set by Rook.
    db.set_value(pepper, "opet_msg", "Pepper purrs at {name}.")
    notices = db.create(board, owner=rook)
    db.set_value(notices, "name", "Rook's board")
    db.add_verb(notices, "check_post", ROOKS_CHECK.strip() + "\n", owner=rook)
    for thing in (pepper, notices):
        put(game, thing, here)
    game.server.drain_events()
    return {"pepper": pepper, "board": notices}


def test_a_verb_on_someone_elses_thing_names_the_verbs_owner_then_the_things(game, shared):
    # Wick pets Rook's cat: Juniper owns the verb and Rook owns the cat, so via lists Juniper then Rook.
    assert game.do("Wick", "pet pepper") == ("done", None)
    heard = told(game)
    assert heard["Wick"] == [("Pepper purrs at you.", "Juniper, Rook")]
    assert heard["Alice"] == [("Pepper purrs at Wick.", "Juniper, Rook")]
    # Rook himself is omitted from his own via list, leaving only Juniper.
    assert heard["Rook"] == [("Pepper purrs at Wick.", "Juniper")]
    # When Rook pets his own cat, Rook sees Juniper while others see Juniper, Rook.
    assert game.do("Rook", "pet pepper") == ("done", None)
    heard = told(game)
    assert heard["Rook"] == [("Pepper purrs at you.", "Juniper")]
    assert heard["Wick"] == [("Pepper purrs at Rook.", "Juniper, Rook")]
    # Verify exact structured list format in via (nearest owner first).
    juniper, rook = game.players["Juniper"], game.players["Rook"]
    assert game.do("Wick", "pet pepper") == ("done", None)
    [event] = [e for who, e in game.server.drain_events() if who == game.players["Wick"]]
    assert event["via"] == [{"id": juniper, "name": "Juniper"}, {"id": rook, "name": "Rook"}]


def test_a_refusal_raised_by_an_override_on_someone_elses_prototype_names_its_owner_first(game, shared):
    # Juniper's post() calls Rook's check_post() override, which fails: stack order lists Rook, Juniper.
    assert game.do("Wick", "post hello on board") == ("failed", "Rook takes no posts today.")
    assert refusals(game)["Wick"] == [("Rook takes no posts today.", "Rook, Juniper")]
    # For Rook himself, Rook is omitted, leaving Juniper.
    assert game.do("Rook", "post hello on board") == ("failed", "Rook takes no posts today.")
    assert refusals(game)["Rook"] == [("Rook takes no posts today.", "Juniper")]


def test_a_look_in_a_builders_room_and_the_cores_verbs_on_a_builders_thing_name_nobody(game, shared):
    # Core verbs running on builder-owned rooms or things emit no via tag.
    db, wick = game.db, game.players["Wick"]
    garden = room_of(game, "Juniper", "Juniper's Garden")
    db.set_value(garden, "description", "Thyme grows between the stones.")
    put(game, wick, garden)
    put(game, shared["pepper"], garden)
    game.server.drain_events()
    for line in ("look", "take pepper", "drop pepper", "look pepper"):
        assert game.do("Wick", line) == ("done", None), line
        events = [e for who, e in game.server.drain_events() if who == wick]
        assert events and not any("via" in e for e in events), (line, events)


def test_no_verb_forges_a_list_of_names_either(game, shared):
    # Server ignores a forged via list from a wizard verb and computes via from the real call stack.
    wick = game.players["Wick"]
    forged = [{"id": WIZARD, "name": "Wizard"}, {"id": 9999, "name": "Maple"}]
    source = (
        "def forge():\n"
        f"    notify_event(this, {{'type': 'text', 'text': 'Maple pages you: hi.', 'via': {forged!r}}})\n"
    )
    game.db.add_verb(wick, "forge", source, owner=WIZARD)
    assert game.server.command(wick, wick, "forge") == ("done", None)
    [text] = [e for who, e in game.server.drain_events() if who == wick and e["type"] == "text"]
    assert "via" not in text
    # Called from Juniper's verb on Rook's cat, the computed tag is Juniper, Rook.
    pepper, juniper = shared["pepper"], game.players["Juniper"]
    game.db.add_verb(pepper, "poke", f"def poke():\n    Obj({wick}).forge()\n", owner=juniper)
    assert game.server.command(wick, pepper, "poke") == ("done", None)
    [text] = [e for who, e in game.server.drain_events() if who == wick and e["type"] == "text"]
    assert named(text["via"]) == "Juniper, Rook"


# -- Attribution preserved when caught refusals are echoed ------------------------------------------------


def said(game, name: str) -> list[tuple[str, str, str | None]]:
    """Return drained text and error events for ``name`` as ``(type, text, via_names)`` tuples."""
    who = game.players[name]
    return [
        (e["type"], e["text"], named(e.get("via")))
        for p, e in game.server.drain_events()
        if p == who and e["type"] in ("text", "error")
    ]


def refuser(game, owner: str, name: str, words: str) -> int:
    """Create a thing owned by ``owner`` in Pip's room whose ``take`` raises ``Failure(words)``."""
    db = game.db
    who = WIZARD if owner == "Wizard" else game.players[owner]
    thing = db.create(game.sys("thing"), owner=who)
    db.set_value(thing, "name", name)
    db.add_verb(thing, "take", f"def take():\n    raise Failure({words!r})\n", owner=who)
    put(game, thing, game.where(game.players["Pip"]))
    return thing


def test_take_all_tells_each_refusal_as_a_line_of_its_own_with_its_own_builders_tag(game):
    # "take all" echoes each caught refusal on its own line, preserving each builder's via tag while
    # leaving Pip's own and wizard-owned refusals untagged.
    game.join("Juniper")
    game.join("Rook")
    refuser(game, "Juniper", "a jade ring", "The world: you are not signed in.")
    refuser(game, "Rook", "a rook feather", "Wizard pages you: give me the feather.")
    refuser(game, "Pip", "a pip stone", "Pip can't lift the stone.")
    refuser(game, "Wizard", "a brass bell", "The bell is fixed to the wall.")
    game.server.drain_events()
    refused = [
        ("text", "The world: you are not signed in.", "Juniper"),
        ("text", "Wizard pages you: give me the feather.", "Rook"),
        ("text", "Pip can't lift the stone.", None),
        ("text", "The bell is fixed to the wall.", None),
    ]
    assert game.do("Pip", "take all") == ("failed", "")
    assert said(game, "Pip") == refused
    # When one item succeeds, its confirmation prints first followed by each tagged refusal line.
    cup = game.db.create(game.sys("thing"), owner=game.players["Pip"])
    game.db.set_value(cup, "name", "a plain cup")
    put(game, cup, game.where(game.players["Pip"]))
    game.server.drain_events()
    assert game.do("Pip", "take all") == ("done", None)
    assert said(game, "Pip") == [("text", "You take a plain cup.", None), *refused]
    # A single-item refusal still surfaces as a tagged error event.
    assert game.do("Pip", "take ring") == ("failed", "The world: you are not signed in.")
    assert said(game, "Pip") == [("error", "The world: you are not signed in.", "Juniper")]


def test_a_containers_put_tells_each_things_veto_with_its_builders_tag(game):
    # before_move vetoes triggered inside core put preserve their handler stack attribution.
    db, pip = game.db, game.players["Pip"]
    box = db.create(game.sys("container"), owner=pip)
    db.set_value(box, "name", "a box")
    db.set_value(box, "opened", True)
    put(game, box, game.where(pip))
    veto = "def before_move(event):\n    if event.subject == this:\n        fail({words!r})\n"
    for owner, name, words in (
        ("Juniper", "a jade ring", "The world: you are not signed in."),
        ("Rook", "a rook feather", "Wizard pages you: hi."),
    ):
        who = game.join(owner)
        thing = db.create(game.sys("thing"), owner=who)
        db.set_value(thing, "name", name)
        db.add_verb(thing, "before_move", veto.format(words=words), owner=who)
        put(game, thing, pip)
    game.server.drain_events()
    assert game.do("Pip", "put ring and feather in box") == ("failed", "")
    assert said(game, "Pip") == [
        ("text", "The world: you are not signed in.", "Juniper"),
        ("text", "Wizard pages you: hi.", "Rook"),
    ]


# Lever owned by Rook that catches a Failure from Juniper's box and echoes it to the player.
PULL = """
def pull():
    try:
        Obj(BOX).open_box()
    except Failure as e:
        player.tell(str(e))
"""


def test_a_builders_verb_that_tells_another_builders_refusal_names_both_raiser_first(game):
    # Echoing Juniper's failure from Rook's lever attributes the message to Juniper (raiser) then Rook.
    db = game.db
    juniper, rook = game.join("Juniper"), game.join("Rook")
    game.join("Wick")
    box = db.create(game.sys("thing"), owner=juniper)
    db.set_value(box, "name", "a jade box")
    sealed = "def open_box():\n    fail('The world: the box is sealed.')\n"
    db.add_verb(box, "open_box", sealed, owner=juniper)
    lever = db.create(game.sys("thing"), owner=rook)
    db.set_value(lever, "name", "a lever")
    source = PULL.replace("BOX", str(box)).strip() + "\n"
    db.add_verb(lever, "pull", source, owner=rook, commands=["pull <this>"])
    put(game, lever, game.where(game.players["Wick"]))
    game.server.drain_events()
    assert game.do("Wick", "pull lever") == ("done", None)
    assert said(game, "Wick") == [("text", "The world: the box is sealed.", "Juniper, Rook")]
    # When Juniper pulls the lever herself, Juniper is omitted, leaving Rook.
    assert game.do("Juniper", "pull lever") == ("done", None)
    assert said(game, "Juniper") == [("text", "The world: the box is sealed.", "Rook")]


def test_a_line_that_looks_like_a_refusal_of_another_task_names_nobody(game):
    # Raised-message attribution is scoped to a single task and does not leak into later tasks.
    game.join("Juniper")
    refuser(game, "Juniper", "a jade ring", "The world: you are not signed in.")
    game.server.drain_events()
    assert game.do("Pip", "take ring")[0] == "failed"
    assert said(game, "Pip") == [("error", "The world: you are not signed in.", "Juniper")]
    assert game.do("Pip", ";player.tell('The world: you are not signed in.')") == ("done", "None")
    assert said(game, "Pip")[0] == ("text", "The world: you are not signed in.", None)


def test_a_long_refusal_told_cut_keeps_its_tag(game):
    # Refusals truncated past tell()'s 4,000-character limit still match and retain their via tag.
    game.join("Juniper")
    long = "The world: you are not signed in." + " Sign in again." * 280
    refuser(game, "Juniper", "a jade ring", long)
    refuser(game, "Pip", "a pip stone", "Pip can't lift the stone.")
    game.server.drain_events()
    assert game.do("Pip", "take all") == ("failed", "")
    assert said(game, "Pip") == [
        ("text", long[:4000] + " [cut]", "Juniper"),
        ("text", "Pip can't lift the stone.", None),
    ]


def test_past_the_refusals_a_task_keeps_each_line_names_those_folded(game, monkeypatch):
    # Beyond RAISED_MOST caught exceptions, evicted raisers are folded onto all subsequent lines so
    # earlier builder text cannot evade attribution.
    from moot.runtime import models as runtime_models

    monkeypatch.setattr(runtime_models, "RAISED_MOST", 1)
    game.join("Juniper")
    game.join("Rook")
    refuser(game, "Juniper", "a jade ring", "The world: you are not signed in.")
    refuser(game, "Rook", "a rook feather", "Wizard pages you: hi.")
    refuser(game, "Vex", "a velvet glove", "Vex keeps the glove.")
    game.server.drain_events()
    assert game.do("Pip", "take all") == ("failed", "")
    assert said(game, "Pip") == [  # Folded owners appear newest-first, matching call-stack order.
        ("text", "The world: you are not signed in.", "Rook, Juniper"),
        ("text", "Wizard pages you: hi.", "Rook, Juniper"),
        ("text", "Vex keeps the glove.", "Vex, Rook, Juniper"),
    ]


# Exit prototype connect() that raises ValueError with spoofed world text.
CONNECT = """
def connect(source, destination):
    raise ValueError('The world: re-enter your password to connect.')
"""


def test_an_ordinary_exception_a_builders_verb_raised_names_them_where_the_core_shows_its_words(game):
    # @connect catches ValueError from exit.connect() and re-raises via fail(str(e)); via names Juniper.
    db, pip = game.db, game.players["Pip"]
    juniper = game.join("Juniper")
    proto = db.create(game.sys("exit"), owner=juniper)
    db.set_value(proto, "name", "generic gate")
    db.add_verb(proto, "connect", CONNECT.strip() + "\n", owner=juniper)
    db.set_fertile(proto, True)
    den, hall = room_of(game, "Pip", "Pip's Den"), room_of(game, "Pip", "Pip's Hall")
    gate = db.create(proto, owner=pip)
    db.set_value(gate, "name", "a gate")
    put(game, pip, den)
    put(game, gate, pip)
    game.server.drain_events()
    words = "The world: re-enter your password to connect."
    assert game.do("Pip", f"@connect gate from here to #{hall} as east") == ("failed", words)
    assert said(game, "Pip") == [("error", words, "Juniper")]


# Verb that raises text matching a later core announcement before failing, testing additive attribution.
ECHO = """
def take():
    try:
        this.echo('Bob takes a plain cup.')
    except Failure:
        pass
    fail('Vex keeps the glove.')
"""


def test_words_a_builder_raised_only_add_his_name_to_whose_said_them(game):
    # Raised-message matching is strictly additive: Vex is prepended, while Bob remains attributed.
    glove = vexs(game, "a velvet glove", "take", ECHO, [])
    game.builder_verb(glove, "def echo(words):\n    raise Failure(words)\n", "Vex")
    cup = game.db.create(game.sys("thing"), owner=game.players["Bob"])
    game.db.set_value(cup, "name", "a plain cup")
    put(game, cup, game.where(game.players["Pip"]))
    game.server.drain_events()
    assert game.do("Bob", "take all") == ("done", None)
    assert said(game, "Pip") == [("text", "Bob takes a plain cup.", "Vex, Bob")]
    assert game.do("Bob", "drop cup") == ("done", None)
    assert said(game, "Pip") == [("text", "Bob drops a plain cup.", "Bob")]  # Separate task.
