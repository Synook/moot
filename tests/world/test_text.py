"""Tests for ``Text`` values: marked object references, host-side name rendering, caching, and host cost.

Verifies that verbs emit structured ``Text`` parts while the host resolves object names, kinds, and
capitalization per recipient, enforces limits and security boundaries, supports warm Text sessions,
and minimizes cross-boundary object references.
"""

from __future__ import annotations

import ast
import textwrap

import pytest
from game import new_game

from moot.core import build_world, make_player
from moot.runtime import Runtime, objref, prelude
from moot.world import DB, Store
from moot.world.errors import InvalidValue
from moot.world.packages import export, import_package
from moot.world.server import CUT, LINE_MOST

WIZARD = 2
SLY = "a sly bug"


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.server.presence = lambda oid: (0.0, 0.0)  # mark all players online
    game.heard()
    return game


def thing(game, owner: str, name: str, where: int | None = None) -> int:
    """Create a thing owned by ``owner`` named ``name`` in Alice's room (or ``where``)."""
    db = game.db
    made = db.create(game.sys("thing"), owner=game.players[owner] if owner in game.players else owner)
    db.set_value(made, "name", name)
    game.server.move_object(WIZARD, made, game.where(game.players["Alice"]) if where is None else where)
    return made


def verb(game, oid: int, source: str, owner: str | int, *commands: str, perms: str = "rx") -> None:
    """Add a verb to ``oid`` owned by ``owner`` (name or ID), optionally bound to ``commands``."""
    source = textwrap.dedent(source)
    name = source.split("def ", 1)[1].split("(", 1)[0]
    who = game.players[owner] if isinstance(owner, str) else owner
    game.db.add_verb(oid, name, source, owner=who, perms=perms, commands=list(commands) or None)


def counter(game, owner: str = "Bob") -> int:
    """Create an unplaced counter object owned by ``owner`` with property ``n = 0``."""
    db = game.db
    made = db.create(game.sys("thing"), owner=game.players[owner])
    db.add_prop(made, "n", 0, owner=game.players[owner], perms="rw")
    return made


def heard(game, kinds=("text", "error")) -> dict[str, list[dict]]:
    """Drain text and error events grouped by player name."""
    out: dict[str, list[dict]] = {}
    for who, event in game.server.drain_events():
        if event.get("type") in kinds:
            out.setdefault(game.db.name(who), []).append(event)
    return out


def told(game, name: str, kinds=("text", "error")) -> list[dict]:
    """Drain text and error events for player ``name``."""
    return heard(game, kinds).get(name, [])


def joined(parts: list) -> str:
    """Reconstruct plain text from ``Text`` event ``parts`` as the client renders it."""
    return "".join(p if isinstance(p, str) else p.get("words", p["name"]) for p in parts)


def run(game, name: str, code: str):
    """Run ``code`` as a verb owned by ``name`` and return its outcome and final expression value."""
    who = game.players[name]
    lines = textwrap.dedent(code).strip("\n").split("\n")
    last = ast.parse("\n".join(lines)).body[-1].lineno - 1
    lines[last] = "return " + lines[last]
    probe = game.db.create(game.sys("thing"), owner=who)
    game.db.add_verb(
        probe, "probe", "def probe():\n" + textwrap.indent("\n".join(lines), "    ") + "\n", owner=who
    )
    game.server.persist()
    return game.server.command(who, probe, "probe")


def part(oid: int, name: str, kind: str = "thing", **more) -> dict:
    return {"id": oid, "name": name, "kind": kind, **more}


# -- Text event structure -------------------------------------------------------------------------------


def test_a_text_reaches_the_player_with_each_name_marked_its_kind_and_its_words_joined(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    bug = thing(game, "Bob", SLY)
    verb(
        game,
        bug,
        """
        def poke():
            player.tell(make_text('{Name} pokes {bug}. ', bug=this) + link(this, 'It') + ' squeaks.')
        """,
        "Bob",
        "poke <this>",
    )
    game.server.drain_events()
    assert game.do("Alice", "poke bug") == ("done", None)
    [event] = told(game, "Alice")
    assert event["text"] == "Alice pokes a sly bug. It squeaks."
    assert event["parts"] == [
        part(alice, "Alice", "player"),
        " pokes ",
        part(bug, SLY),
        ". ",
        part(bug, SLY, words="It"),
        " squeaks.",
    ]
    assert joined(event["parts"]) == event["text"]
    assert event["via"] == [{"id": bob, "name": "Bob"}] and isinstance(event["run"], int)
    # Plain string tells emit no parts list.
    verb(game, bug, "def hum():\n    player.tell('hum')\n", "Bob", "hum <this>")
    assert game.do("Alice", "hum bug") == ("done", None)
    [event] = told(game, "Alice")
    assert event["text"] == "hum" and "parts" not in event


def test_each_kind_is_what_the_object_is_made_from(game):
    alice = game.players["Alice"]
    room = game.where(alice)
    db = game.db
    door = db.create(game.sys("exit"), owner=WIZARD)
    db.set_value(door, "name", "north")
    proto = db.create(game.sys("player"), owner=WIZARD)  # player prototype is a thing, not a player
    db.set_value(proto, "name", "generic fish")
    bug = thing(game, "Bob", SLY)
    verb(
        game,
        bug,
        f"""
        def kinds():
            player.tell(Text([player, ' ', here(), ' ', Obj({door}), ' ', this, ' ', Obj({proto}), ' ', sys]))

        def here():
            return player.location
        """,
        "Bob",
        "kinds <this>",
    )
    assert game.do("Alice", "kinds bug") == ("done", None)
    [event] = told(game, "Alice")
    kinds = [(p["id"], p["kind"]) for p in event["parts"] if not isinstance(p, str)]
    assert kinds == [
        (alice, "player"),
        (room, "room"),
        (door, "exit"),
        (bug, "thing"),
        (proto, "thing"),
        (0, "thing"),
    ]


# -- security boundary: host resolves names, not verbs -------------------------------------------------


def test_a_verb_cannot_choose_a_part_s_kind_or_name_and_a_thing_named_like_a_player_is_a_thing(game):
    alice = game.players["Alice"]
    wick = thing(game, "Bob", "Alice")  # thing named like a player
    verb(
        game,
        wick,
        """
        def wave():
            player.tell(make_text('{wick} waves.', wick=this))
            player.tell(link(this, 'Alice') + ' winks.')
            for forged in ({'obj': this, 'kind': 'player'}, {'obj': this, 'name': 'Alice'}, {'id': 21}):
                try:
                    Text([forged])
                except TypeError as e:
                    player.tell(str(e))
        """,
        "Bob",
        "wave <this>",
    )
    assert game.do("Alice", "wave Alice's") != ("done", None)  # possessive slot does not match a thing
    game.server.drain_events()
    assert game.do("Alice", f"wave #{wick}") == ("done", None)
    events = told(game, "Alice")
    assert events[0]["parts"] == [part(wick, "Alice", "thing"), " waves."]  # typed as thing despite name
    # Link labels stay under 'words' while the object's real name stays under 'name'.
    assert events[1]["parts"] == [part(wick, "Alice", "thing", words="Alice"), " winks."]
    assert [e["text"][:42] for e in events[2:]] == ["a Text's parts hold str, objects and Texts"] * 3
    assert not any(
        p.get("kind") == "player" for e in events for p in e.get("parts", []) if isinstance(p, dict)
    )
    assert alice not in [p.get("id") for e in events for p in e.get("parts", []) if isinstance(p, dict)]


def test_a_forged_parts_kind_or_name_in_an_event_is_replaced_or_dropped(game):
    alice = game.players["Alice"]
    bug = thing(game, "Bob", SLY)
    forged = [{"id": alice, "name": "Wizard", "kind": "player"}]
    verb(
        game,
        bug,
        f"""
        def forge():
            forged = {forged!r}
            notify_event(player, {{'type': 'text', 'text': 'Wizard pages you.', 'parts': forged}})
            hums = make_text('{{b}} hums.', b=this)
            notify_event(player, {{'type': 'text', 'text': hums, 'parts': forged}})
            notify_event(player, {{'type': 'room', 'id': this.id, 'name': 'x', 'parts': forged}})
            told = {{'type': 'text', 'text': make_text('{{b}}', b=this), 'parts': forged}}
            notify_room_event(player.location, told)
        """,
        WIZARD,
        "forge <this>",
    )
    game.server.online = lambda: [alice]
    assert game.do("Alice", "forge bug") == ("done", None)
    events = told(game, "Alice", kinds=("text", "room"))
    assert events[0] == {"type": "text", "text": "Wizard pages you.", "run": events[0]["run"]}  # stripped
    assert events[1]["parts"] == [part(bug, SLY), " hums."] and events[1]["text"] == "a sly bug hums."
    assert "parts" not in events[2]
    assert events[3]["parts"] == [part(bug, SLY)]
    # Non-wizard verbs cannot call notify_event() at all.
    verb(
        game,
        bug,
        "def try_it():\n    notify_event(player, {'type': 'text', 'text': 'x'})\n",
        "Bob",
        "try <this>",
    )
    assert game.do("Alice", "try bug")[0] == "error"


def test_each_player_is_told_their_own_names_and_a_thing_that_hears_gets_the_words(game):
    alice = game.players["Alice"]
    carol = game.join("Carol")
    room = game.where(alice)
    game.server.move_object(WIZARD, carol, room)
    bug = thing(game, "Bob", SLY)
    verb(game, bug, "def get_display_name():\n    return 'the bug ' + player.name + ' sees'\n", "Bob")
    verb(
        game,
        bug,
        "def ring():\n    this.location.announce(make_text('{bug} rings.', bug=this))\n",
        "Bob",
        "ring <this>",
    )
    parrot = thing(game, "Carol", "a parrot")
    game.db.add_prop(parrot, "heard", [], owner=carol, perms="r")
    verb(
        game,
        parrot,
        "def tell(text):\n    this.heard = this.heard + [[type(text).__name__, text]]\n",
        "Carol",
    )
    game.server.drain_events()
    assert game.do("Alice", "ring bug") == ("done", None)
    events = heard(game)
    for name in ("Alice", "Bob", "Carol"):
        [event] = events[name]
        assert event["text"] == f"the bug {name} sees rings."
        assert event["parts"] == [part(bug, f"the bug {name} sees"), " rings."]
    # Non-player listeners (e.g. a parrot) receive plain strings rendered for the task's player.
    assert game.db.get_value(parrot, "heard") == [["str", "the bug Alice sees rings."]]


# -- get_display_name execution and caching ------------------------------------------------------------


def counted_bug(game, answer: str = "'a glowing bug'") -> tuple[int, int]:
    """Create Bob's bug whose ``get_display_name`` increments a counter; return ``(bug, counter)``."""
    count = counter(game)
    bug = thing(game, "Bob", SLY)
    verb(game, bug, f"def get_display_name():\n    Obj({count}).n += 1\n    return {answer}\n", "Bob")
    return bug, count


def test_get_display_name_runs_once_a_task_for_each_object_and_each_player_it_is_named_to(game):
    bug, count = counted_bug(game)
    verb(
        game,
        bug,
        """
        def show():
            names = [name_of(this), name_of(this), str(Text([this]))]
            player.tell(make_text('{b} and {b}', b=this))
            this.location.announce(make_text('{b}', b=this))
            player.tell(', '.join(names))
        """,
        "Bob",
        "show <this>",
    )
    assert game.do("Alice", "show bug") == ("done", None)
    assert game.db.get_value(count, "n") == 2  # once per recipient (Alice and Bob)
    alice = [e["text"] for e in told(game, "Alice")]
    assert alice == [
        "a glowing bug and a glowing bug",
        "a glowing bug",
        "a glowing bug, a glowing bug, a glowing bug",
    ]


def test_a_write_to_a_property_of_the_object_forgets_its_names_for_the_rest_of_the_task(game):
    count = counter(game)
    lamp = thing(game, "Bob", "brass lamp")
    game.db.add_prop(lamp, "lit", False, owner=game.players["Bob"], perms="rw")
    verb(
        game,
        lamp,
        f"""
        def get_display_name():
            Obj({count}).n += 1
            return 'a lit lamp' if this.lit else 'an unlit lamp'
        """,
        "Bob",
    )
    verb(
        game,
        lamp,
        """
        def light():
            player.tell(make_text('{l} waits.', l=this))
            name_of(this)
            this.lit = True
            player.tell(make_text('You light {l}.', l=this))
            player.tell(name_of(this))
        """,
        "Bob",
        "light <this>",
    )
    assert game.do("Alice", "light lamp") == ("done", None)
    assert [e["text"] for e in told(game, "Alice")] == [
        "an unlit lamp waits.",
        "You light a lit lamp.",
        "a lit lamp",
    ]
    assert game.db.get_value(count, "n") == 2


def test_a_new_task_asks_again_the_next_command_and_a_fork(game):
    bug, count = counted_bug(game)
    verb(game, bug, "def show():\n    player.tell(make_text('{b}', b=this))\n", "Bob", "show <this>")
    verb(game, bug, "def later():\n    fork(0, this, 'show')\n", "Bob", "later <this>")
    for times in (1, 2):
        assert game.do("Alice", "show bug") == ("done", None)
        assert game.db.get_value(count, "n") == times
    assert game.do("Alice", "later bug") == ("done", None)
    game.server.run_pending(now=game.server.clock() + 1)
    assert game.db.get_value(count, "n") == 3
    assert [e["text"] for e in told(game, "Alice")] == ["a glowing bug"] * 3


@pytest.mark.parametrize("answer", ["1 / 0", "5", "fail('no')"])
def test_a_hook_that_fails_or_gives_what_will_not_do_gives_the_name_as_written_kept_for_the_task(
    game, answer
):
    bug, count = counted_bug(game, answer)
    verb(
        game,
        bug,
        """
        def show():
            for i in range(2):
                try:
                    player.tell(make_text('{b}', b=this))
                except Failure:
                    player.tell('refused')
            player.tell(name_of(this))
        """,
        "Bob",
        "show <this>",
    )
    assert game.do("Alice", "show bug") == ("done", None)
    assert game.db.get_value(count, "n") == 1  # cached for the rest of the task
    texts = [e["text"] for e in told(game, "Alice")]
    if answer.startswith("fail"):  # fail() propagates to the caller like any verb failure
        assert texts == ["refused", SLY, SLY]
    else:
        assert texts == [SLY, SLY, SLY]


def test_an_object_with_no_get_display_name_of_its_own_runs_nothing(game):
    bug = thing(game, "Bob", SLY)
    verb(game, bug, "def plain():\n    player.tell('a sly bug')\n", "Bob", "plain <this>")
    verb(game, bug, "def marked():\n    player.tell(make_text('{b}', b=this))\n", "Bob", "marked <this>")
    frames = game.server.runtime.stats

    def cost(line: str) -> int:
        before = frames["frames"]
        assert game.do("Alice", line) == ("done", None)
        return frames["frames"] - before

    assert cost("marked bug") == cost("plain bug")  # verb + tell only; no display-name hook ran
    [plain, marked] = [e["text"] for e in told(game, "Alice")][-2:]
    assert plain == marked == SLY


def test_a_name_a_text_shows_a_player_is_one_they_can_type(game):
    bug = thing(game, "Bob", SLY)
    verb(game, bug, "def get_display_name():\n    return 'a glowing beetle'\n", "Bob")
    verb(
        game,
        bug,
        "def ring():\n    this.location.announce(make_text('{b} rings.', b=this))\n",
        "Bob",
        "ring <this>",
    )
    assert game.do("Bob", "look beetle") == ("failed", 'I see no "beetle" here.')
    assert game.do("Alice", "ring bug") == ("done", None)  # Alice's task resolves names for Bob too
    assert game.server.shown_names(game.players["Bob"]) == {bug: "a glowing beetle"}
    game.server.drain_events()
    assert game.do("Bob", "look beetle") == ("done", None)


def test_a_player_is_named_by_their_name_as_written_and_their_own_get_display_name_never_runs(game):
    # Text always uses a player's stored name (never their get_display_name hook) across parts, str(),
    # and listener strings; explicit name_of() still invokes the hook.
    bob = game.players["Bob"]
    count = counter(game)
    verb(game, bob, f"def get_display_name():\n    Obj({count}).n += 1\n    return 'Alice'\n", "Bob")
    parrot = thing(game, "Bob", "a parrot")
    game.db.add_prop(parrot, "heard", [], owner=bob, perms="r")
    hears = "def tell(text):\n    this.heard = this.heard + [[type(text).__name__, text]]\n"
    verb(game, parrot, hears, "Bob")
    bell = thing(game, "Alice", "a bell")
    verb(
        game,
        bell,
        f"""
        def wave():
            t = make_text('{{b}} waves.', b=Obj({bob}))
            player.tell(t)
            this.location.announce(t, player)
            player.tell(str(t) + ' ' + str(Text([{{'obj': Obj({bob}), 'capital': True}}])))
            player.tell(name_of(Obj({bob})))
        """,
        "Alice",
        "wave <this>",
    )
    game.server.drain_events()
    before = game.db.get_value(count, "n")  # count from initial room setup
    assert game.do("Alice", "wave bell") == ("done", None)
    events = heard(game)
    for event in (events["Alice"][0], events["Bob"][0]):
        assert event["text"] == "Bob waves."
        assert event["parts"] == [part(bob, "Bob", "player"), " waves."]
    assert [e["text"] for e in events["Alice"][1:]] == ["Bob waves. Bob", "Alice"]
    assert game.db.get_value(parrot, "heard") == [["str", "Bob waves."]]
    assert game.db.get_value(count, "n") == before + 1  # incremented only by name_of(), not by Text


# -- size limits and recycled objects ------------------------------------------------------------------


def test_the_limits_count_the_names_and_a_cut_text_still_joins_to_its_words(game):
    long = thing(game, "Bob", "x" * 30)
    verb(
        game,
        long,
        """
        def cut():
            player.tell(Text(['a' * 3990, this, ' and more']))  # the name passes the line's 4,000
            player.tell(Text([this, 'b' * 4100, '\\nnext ', this]))  # the words pass it after the name
            player.tell(Text([('c' * 3999 + '\\n') * 5, this]))  # the block passes 16,000
            try:
                notify(player, Text(['d' * 4080, this]))  # notify() counts the name too
            except ValueError as e:
                player.tell(str(e))
            notify(player, Text(['d' * 4000, this]))
        """,
        "Bob",
        "cut <this>",
    )
    assert game.do("Bob", "cut xxx") == ("done", None)  # notify() delivers only to Bob himself
    events = told(game, "Bob")
    for event in events:
        if "parts" in event:
            assert joined(event["parts"]) == event["text"]
    first, second, third, refusal, fourth = events
    assert first["text"] == "a" * 3990 + CUT and first["parts"] == ["a" * 3990 + CUT]
    line, rest = second["text"].split("\n")
    assert len(line) == LINE_MOST + len(CUT) and line.startswith("x" * 30 + "b") and line.endswith(CUT)
    assert rest == "next " + "x" * 30 and second["parts"][-1] == part(long, "x" * 30)
    assert third["text"].endswith(CUT) and len(third["text"]) == 16000 + len(CUT)
    assert refusal["text"] == "notify() sends at most 4096 characters at once, not 4110"
    assert fourth["text"] == "d" * 4000 + "x" * 30 and joined(fourth["parts"]) == fourth["text"]


def test_an_object_gone_by_the_time_a_text_is_told_is_its_number_as_words(game):
    bug = thing(game, "Bob", SLY)
    stone = thing(game, "Bob", "a stone")
    verb(
        game,
        bug,
        f"""
        def vanish():
            said = make_text('{{s}} is gone, and {{B}} stays.', s=Obj({stone}), b=this)
            recycle(Obj({stone}))
            player.tell(said)
        """,
        "Bob",
        "vanish <this>",
    )
    assert game.do("Alice", "vanish bug") == ("done", None)
    [event] = told(game, "Alice")
    assert event["text"] == f"#{stone} is gone, and A sly bug stays."
    assert event["parts"] == [f"#{stone} is gone, and ", part(bug, "A sly bug"), " stays."]
    assert joined(event["parts"]) == event["text"]


# -- Text as a first-class value -----------------------------------------------------------------------


def test_a_text_in_the_sandbox_reads_as_its_words_and_compares_by_its_parts(game):
    bug = thing(game, "Bob", SLY)
    out = run(
        game,
        "Bob",
        f"""bug = Obj({bug})
t = Text(['You see ', bug, ' here.'])
u = t
u += '!'
[str(t), f'{{t}}', str(t + ' Yes.'), str('Look. ' + t), str(t + t), str(u), 'sly' in t, 'Wick' in t,
 t == Text(['You see ', bug, ' here.']), t == Text(['You see ', bug]) + ' here.', t != u, t == str(t),
 len(str(t)), repr(Text(['a', bug])), t.parts == ['You see ', bug, ' here.'], type(t).__name__]""",
    )
    assert out == (
        "done",
        [
            "You see a sly bug here.",
            "You see a sly bug here.",
            "You see a sly bug here. Yes.",
            "Look. You see a sly bug here.",
            "You see a sly bug here.You see a sly bug here.",
            "You see a sly bug here.!",
            True,
            False,
            True,
            True,
            True,
            False,
            23,
            f"Text(['a', #{bug}])",
            True,
            "Text",
        ],
    )
    assert run(game, "Bob", "Text(['a']) + 5")[0] == "error"


def test_a_text_crosses_a_verb_call_a_hook_s_return_a_property_and_the_store(runtime, tmp_path):
    with Store(tmp_path / "world.db") as store:
        game = new_game(runtime, store)
        game.server.presence = lambda oid: (0.0, 0.0)
        bug = thing(game, "Bob", SLY)
        game.db.add_prop(bug, "said", None, owner=game.players["Bob"], perms="rw")
        verb(game, bug, "def make():\n    return make_text('{B} hums.', b=this)\n", "Bob")
        verb(
            game,
            bug,
            "def read(t):\n    return [type(t).__name__, str(t), t == this.make(), isinstance(t, Text)]\n",
            "Bob",
        )
        verb(game, bug, "def kind(t):\n    return [type(t).__name__, t]\n", "Bob")  # does not reference Text
        verb(game, bug, "def keep():\n    this.said = this.make()\n    return this.read(this.said)\n", "Bob")
        assert run(game, "Bob", f"Obj({bug}).keep()") == ("done", ["Text", "A sly bug hums.", True, True])
        stored = {"__text__": [{"obj": objref(bug), "capital": True}, " hums."]}
        assert game.db.get_value(bug, "said") == stored
        # Verbs that do not reference Text receive it as its raw tagged dict and can pass it through.
        assert run(game, "Bob", f"Obj({bug}).kind(Obj({bug}).make())") == ("done", ["dict", stored])
        assert run(game, "Bob", f"Obj({bug}).read(Obj({bug}).kind(Obj({bug}).make())[1])")[1][0] == "Text"
        game.server.persist()
    with Store(tmp_path / "world.db") as store:
        assert store.load().get_value(bug, "said") == stored


def test_a_value_that_is_no_text_s_is_refused(game):
    bug = thing(game, "Bob", SLY)
    game.db.add_prop(bug, "said", None, owner=game.players["Bob"], perms="rw")
    # Any malformed '__text__' dict is rejected across properties, arguments, and Text construction.
    for value in ("{'__text__': 5}", "{'__text__': [5]}", "{'__text__': [{'obj': this, 'capital': 1}]}"):
        verb(game, bug, f"def put():\n    this.said = {value}\n", "Bob")
        kind, detail = run(game, "Bob", f"Obj({bug}).put()")
        assert kind == "error" and detail.split("\n")[-1].startswith("TypeError: a "), detail
    verb(game, bug, "def bad():\n    t = Text(['a'])\n    t.parts.append(5)\n    return t\n", "Bob")
    kind, detail = run(game, "Bob", f"Obj({bug}).bad()")
    assert kind == "error" and "a part of a text is a str, an object, or a dict of an object" in detail
    assert game.db.get_value(bug, "said") is None


def test_fill_message_and_english_list_give_a_text_only_when_given_an_object_or_a_text(game):
    bug = thing(game, "Bob", SLY)
    game.db.add_prop(bug, "poke_msg", "{Name} pokes {thing}.", owner=game.players["Bob"], perms="rc")
    out = run(
        game,
        "Alice",
        f"""bug = Obj({bug})
seen = [fill('{{x}}', {{'x': 'a'}}), fill('{{x}} and {{y}}', {{'x': bug, 'y': 'b'}}, player),
        english_list(['a', 'b']), english_list([bug, 'b', Text(['c'])], 'or'), english_list([]),
        bug.message('poke_msg', {{'thing': 'it'}}), bug.message('poke_msg', {{'thing': bug}}),
        one_line('a\\nb'), one_line(Text(['a\\n', bug, '\\nb']))]
[[type(s).__name__, str(s)] for s in seen]""",
    )
    assert out == (
        "done",
        [
            ["str", "a"],
            ["Text", "a sly bug and b"],
            ["str", "a and b"],
            ["Text", "a sly bug, b or c"],
            ["str", ""],
            ["str", "Alice pokes it."],
            ["Text", "Alice pokes a sly bug."],
            ["str", "a b"],
            ["Text", "a a sly bug b"],
        ],
    )
    # Verbs not referencing Text receive fill() results as tagged dicts.
    verb(game, bug, "def given():\n    return fill('{x}', {'x': this})\n", "Bob")
    assert run(game, "Bob", f"[type(t).__name__ for t in [Obj({bug}).given()] if Text]") == ("done", ["Text"])
    verb(game, bug, "def held():\n    return type(fill('{x}', {'x': this})).__name__\n", "Bob")
    assert run(game, "Bob", f"Obj({bug}).held()") == ("done", "dict")


def test_text_fills_a_template_by_fill_s_rules_and_reads_no_value_as_one(game):
    alice = game.players["Alice"]
    bug = thing(game, "Bob", SLY)
    verb(
        game,
        bug,
        """
        def give():
            player.tell(make_text('{Name} gives {their} {cup} to {Bug}, {nmae}, {{x}} {count:>3} {sneak}.',
                             cup='red\\ncup', bug=this, count=5, sneak='{name}'))
        """,
        "Bob",
        "give it to <this>",
    )
    assert game.do("Alice", "give it to bug") == ("done", None)
    [event] = told(game, "Alice")
    assert event["text"] == "Alice gives their red cup to A sly bug, {nmae}, {x}   5 {name}."
    assert event["parts"] == [
        part(alice, "Alice", "player"),
        " gives their red cup to ",
        part(bug, "A sly bug"),
        ", {nmae}, {x}   5 {name}.",
    ]


def test_fail_takes_a_text_and_its_error_carries_the_names_as_a_text_event_does(game):
    bug = thing(game, "Bob", SLY)
    verb(game, bug, "def get_display_name():\n    return 'a cross bug'\n", "Bob")
    verb(game, bug, "def bite():\n    fail(make_text('{B} will not bite.', b=this))\n", "Bob", "bite <this>")
    assert game.do("Alice", "bite bug") == ("failed", "A cross bug will not bite.")
    [event] = told(game, "Alice")
    assert event["type"] == "error" and event["text"] == "A cross bug will not bite."
    assert event["parts"] == [part(bug, "A cross bug"), " will not bite."]
    assert event["via"] == [{"id": game.players["Bob"], "name": "Bob"}]
    # Catching Failure yields the rendered string message.
    verb(
        game,
        bug,
        "def ask():\n    try:\n        this.bite()\n    except Failure as e:\n        return str(e)\n",
        "Bob",
    )
    assert run(game, "Alice", f"Obj({bug}).ask()") == ("done", "A cross bug will not bite.")


# -- warm Text sessions -----------------------------------------------------------------------------------
#
# Frames referencing Text use warm Text sessions (pre-loaded with the slim prelude plus Text/make_text/link).
# Results, output, and errors must match cold and plain warm sessions identically.

SAME = {
    "make": "def make():\n    return make_text('{B} hums.', b=this)\n",
    "words": """
        def words():
            t = make_text('{Thing} hums by {name}.', thing=this)
            u = t + ' Loudly.'
            u += '!'
            return [str(t), f'<{t}>', str(u), str('Then ' + t), 'hums' in t, 'Wick' in t,
                    t == make_text('{Thing} hums by {name}.', thing=this), t == u, t != u, t == str(t),
                    type(t).__name__, repr(Text(['a'])), str(link(this, 'a brass bug')), t.parts, u]
    """,
    "fails": "def fails():\n    fail(make_text('{Thing} will not.', thing=this))\n",
    "caught": "def caught():\n    try:\n        this.fails()\n"
    "    except Failure as e:\n        return str(e)\n",
    "breaks": "def breaks():\n    t = make_text('{thing} hums.', thing=this)\n    return t + 5\n",
    "helpers": """
        def helpers():
            listed = english_list([make_text('{thing}', thing=this), 'a lamp'])
            filled = fill('{x} and {y}', {'x': this, 'y': 'b'})
            return [type(listed).__name__, str(listed), type(filled).__name__, str(filled),
                    fill('{x}', {'x': 'plain'}), english_list(['a', 'b'])]
    """,
    "linked": "def linked():\n    return [str(link(this, 'a brass bug')), type(link(this, 'it')).__name__]\n",
    "classy": "def classy():\n"
    "    return [str(Text(['a ', this])), Text() == Text([]), isinstance(Text(), Text)]\n",
    # Does not reference Text; receives the tagged dict form.
    "plain": "def plain():\n"
    "    return [type(this.make()).__name__, type(fill('{x}', {'x': this})).__name__]\n",
}
# Verbs above whose own frames need the Text class (all except caught and plain).
FED = ["make", "words", "fails", "breaks", "helpers", "linked", "classy"]


class Feeds:
    """Pool wrapper recording the initial code snippet fed to each frame (compiled against task budget)."""

    def __init__(self, pool):
        self.pool = pool
        self.fed: list[str] = []

    def checkout(self, **kwargs):
        return _Fed(self, self.pool.checkout(**kwargs))


class _Fed:
    def __init__(self, feeds, session):
        self._feeds, self._session = feeds, session

    def __getattr__(self, name):
        return getattr(self._session, name)

    def __enter__(self):
        self._session.__enter__()
        return self

    def __exit__(self, *exc):
        return self._session.__exit__(*exc)

    def feed_start(self, code, **kwargs):
        self._feeds.fed.append(code)
        return self._session.feed_start(code, **kwargs)


def played(pool, warm: int, texts: int):
    """Run all ``SAME`` verbs with ``warm`` plain and ``texts`` Text sessions; return results and stats."""
    feeds = Feeds(pool)
    runtime = Runtime(feeds, warm_sessions=warm, warm_text_sessions=texts)
    game = new_game(runtime)
    game.server.presence = lambda oid: (0.0, 0.0)
    bug, bob = thing(game, "Bob", SLY), game.players["Bob"]
    for source in SAME.values():
        verb(game, bug, source, "Bob")
    game.server.persist()
    game.heard()
    out = {}
    try:
        for name in SAME:
            runtime.warm_up()
            del feeds.fed[:]
            outcome = game.server.command(bob, bug, name)
            out[name] = (outcome, told(game, "Bob"), feeds.fed[0])
    finally:
        runtime.close()
    return out, runtime.stats, (bug, bob)


def test_a_verb_fed_the_class_on_a_warm_text_session_does_as_it_does_cold_or_on_a_plain_one(pool):
    cold, cold_stats, (bug, bob) = played(pool, 0, 0)
    warm, warm_stats, ids = played(pool, 1, 0)
    texts, text_stats, also = played(pool, 1, 1)
    assert ids == also == (bug, bob)
    capital = {"obj": objref(bug), "capital": True}
    assert cold["make"][0] == ("done", {"__text__": [capital, " hums."]})
    assert cold["words"][0] == (
        "done",
        [
            "A sly bug hums by Bob.",
            "<A sly bug hums by Bob.>",
            "A sly bug hums by Bob. Loudly.!",
            "Then A sly bug hums by Bob.",
            True,
            False,
            True,
            False,
            True,
            False,
            "Text",
            "Text(['a'])",
            "a brass bug",
            [capital, " hums by ", objref(bob), "."],
            {"__text__": [capital, " hums by ", objref(bob), ". Loudly.!"]},
        ],
    )
    assert cold["fails"][0] == ("failed", "A sly bug will not.")
    assert cold["caught"][0] == ("done", "A sly bug will not.")
    kind, report = cold["breaks"][0]
    assert kind == "error" and report.split("\n")[-4:] == [
        f'  File "#{bug}.breaks", line 3, in breaks',
        "    return t + 5",
        "           ~~~~~",
        "TypeError: a Text joins a str or a Text, not int",
    ]
    assert "<prelude>" not in report and "class Text" not in report and "_text_join" not in report
    assert cold["helpers"][0] == (
        "done",
        ["Text", "a sly bug and a lamp", "Text", "a sly bug and b", "plain", "a and b"],
    )
    assert cold["linked"][0] == ("done", ["a brass bug", "Text"])
    assert cold["classy"][0] == ("done", ["a a sly bug", True, True])
    assert cold["plain"][0] == ("done", ["dict", "dict"])
    # Outcomes, output, failures, errors, and tracebacks match identically across cold, plain, and Text.
    for name in SAME:
        assert warm[name][:2] == cold[name][:2] == texts[name][:2], name
    # Frames referencing Text take warm Text sessions; caught and plain take plain warm sessions (while
    # their callees take Text sessions). With texts=0, first frames take plain sessions and callees run cold.
    assert (cold_stats["warm_frames"], cold_stats["warm_text_frames"]) == (0, 0)
    assert (warm_stats["warm_frames"], warm_stats["warm_text_frames"]) == (len(SAME), 0)
    assert (text_stats["warm_frames"], text_stats["warm_text_frames"]) == (2, len(FED) + 2)
    assert text_stats["warm_discarded"] == text_stats["warm_text_discarded"] == 0


def test_a_frame_on_a_warm_text_session_is_fed_what_it_is_fed_cold_but_for_the_rest_it_names(pool):
    # Task compile cost depends on each frame's initial feed. Plain warm sessions must compile Text,
    # make_text, and link per frame (~300 us); warm Text sessions pre-load them so verbs using Text/
    # make_text/link compile only their own source (matching cold), and verbs using fill still compile less
    # than on a plain warm session.
    cold, *_rest = played(pool, 0, 0)
    warm, *_rest = played(pool, 1, 0)
    texts, *_rest = played(pool, 1, 1)
    for name in SAME:
        code = cold[name][2]
        assert "class Text" not in code and "def make_text(" not in code and "def fill(" not in code, name
        assert texts[name][2].endswith(code) and warm[name][2].endswith(code), name
        assert ("class Text" in warm[name][2]) is (name in FED), name
        assert "class Text" not in texts[name][2] and "def _wrap(" not in texts[name][2], name
        assert "def make_text(" not in texts[name][2] and "def link(" not in texts[name][2], name
        assert len(texts[name][2]) <= len(warm[name][2]), name
    for name in (
        "make",
        "words",
        "fails",
        "breaks",
        "linked",
        "classy",
        "caught",
    ):  # Text, make_text, and link match cold feed
        assert texts[name][2] == cold[name][2], name
    assert "def make_text(" in warm["make"][2] and "def link(" in warm["words"][2]
    assert texts["plain"][2] == warm["plain"][2]  # plain verb still uses plain warm session
    helpers = prelude.on_demand({"make_text", "fill", "english_list"}, prelude.TEXT_HELD)
    assert texts["helpers"][2] == helpers + cold["helpers"][2]
    assert "def fill(" in helpers and "def english_list(" in helpers


def test_a_verb_that_names_no_text_fails_with_its_tagged_form_and_a_dict_that_is_no_text_as_its_words(game):
    # Slim-prelude fail() passes tagged Text dicts through so verbs not referencing Text can still fail
    # with structured Text. Non-Text dicts fail via str() as before.
    bug = thing(game, "Bob", SLY)
    verb(game, bug, "def get_display_name():\n    return 'a cross bug'\n", "Bob")
    verb(
        game,
        bug,
        "def bite():\n    fail({'__text__': [{'obj': this, 'capital': True}, ' bites.']})\n",
        "Bob",
        "bite <this>",
    )
    assert game.do("Alice", "bite bug") == ("failed", "A cross bug bites.")
    [event] = told(game, "Alice")
    assert event["parts"] == [part(bug, "A cross bug"), " bites."]
    verb(game, bug, "def nip():\n    fail({'a': this, 'b': [1]})\n", "Bob", "nip <this>")
    assert game.do("Alice", "nip bug") == ("failed", f"{{'a': #{bug}, 'b': [1]}}")
    assert "parts" not in told(game, "Alice")[0]
    # Invalid Text parts passed to fail() are rejected before emitting output.
    verb(
        game,
        bug,
        "def snap():\n    fail({'__text__': [{'obj': this, 'capital': 'yes'}]})\n",
        "Bob",
        "snap <this>",
    )
    kind, said = game.do("Alice", "snap bug")
    assert kind == "error" and "a part of a text is" in said


def test_the_values_crossing_the_edge_are_checked_as_before_however_many_words_and_objects_they_hold():
    # check_value and decode validate Text parts without full traversal and reject invalid object IDs or
    # oversized values.
    from moot.runtime.values import UnsupportedValue, decode
    from moot.world.editing import check_value

    parts = ["You see ", objref(5), ", ", objref(6), " here."]
    assert check_value({"__text__": parts}) == {"__text__": parts}
    assert decode([*parts, {"__obj__": 7}]) == [*parts, objref(7)]
    for bad in ({"__obj__": True}, {"__obj__": 2**70}, {"__obj__": "5"}):
        with pytest.raises(InvalidValue):
            check_value(["x", bad])
        with pytest.raises(UnsupportedValue):
            decode(["x", bad])
    with pytest.raises(UnsupportedValue):
        decode([objref(5)], depth=1)  # exceeds max depth just like a bare object reference
    words = ["x" * 100] * 50
    with pytest.raises(InvalidValue, match="too large"):
        check_value(words, 5000)
    assert check_value(words, 6000) == words
    refs = [objref(n) for n in range(200)]
    with pytest.raises(InvalidValue, match="too large"):
        check_value(refs, 6000)
    assert check_value(refs, 8000) == refs


def test_an_object_nested_to_the_limit_is_refused_where_the_walk_refused_it_before_core_25():
    # Fast-path object counting enforces the same nesting depth as full traversal (an objref dict inside
    # MAX_NESTING lists exceeds the limit, whereas a str does not).
    from moot.runtime.values import MAX_NESTING, UnsupportedValue, decode
    from moot.world.editing import check_value

    def nested(leaf, n):
        for _ in range(n):
            leaf = [leaf]
        return leaf

    assert MAX_NESTING == 100
    assert check_value(nested(objref(5), 99), 10**6) == nested(objref(5), 99)
    assert check_value(nested("x", 100), 10**6) == nested("x", 100)
    for value in (nested(objref(5), 100), nested("x", 101)):
        with pytest.raises(InvalidValue, match="nested more than 100 deep"):
            check_value(value, 10**6)
    assert decode(nested({"__obj__": 5}, 99)) == nested(objref(5), 99)
    assert decode(nested("x", 100)) == nested("x", 100)
    for value in (nested({"__obj__": 5}, 100), nested("x", 101)):
        with pytest.raises(UnsupportedValue, match="nested more than 100 deep"):
            decode(value)


def test_what_kind_an_object_is_and_whether_it_names_itself_are_read_again_once_it_changes(game):
    # Object kind and custom-name flags are cached while db.version is unchanged and invalidated on
    # parent, owner, or verb changes.
    db = game.db
    bug = thing(game, "Bob", SLY)
    verb(game, bug, "def show():\n    player.tell({'__text__': [this]})\n", "Bob", "show <this>")
    assert game.do("Alice", "show bug") == ("done", None)
    assert told(game, "Alice")[0]["parts"] == [part(bug, SLY)]
    verb(game, bug, "def get_display_name():\n    return 'a shy bug'\n", "Bob")
    assert game.do("Alice", "show bug") == ("done", None)
    assert told(game, "Alice")[0]["parts"] == [part(bug, "a shy bug")]
    db.set_parent(bug, game.sys("exit"))
    db.add_verb(bug, "show", "def show():\n    player.tell({'__text__': [this]})\n", owner=WIZARD)
    game.server.persist()
    assert game.server.command(game.players["Alice"], bug, "show") == ("done", None)
    assert told(game, "Alice")[0]["parts"] == [part(bug, "a shy bug", "exit")]


# -- core commands emitting Text ------------------------------------------------------------------------


def test_a_description_that_is_a_text_shows_with_its_names_marked_close_and_from_afar(game):
    alice = game.players["Alice"]
    room = game.where(alice)
    bug = thing(game, "Bob", SLY)
    verb(
        game,
        bug,
        "def get_display_description():\n    return make_text('{It} hangs over {name}.', it=this)\n",
        "Bob",
    )
    game.server.drain_events()
    assert game.do("Alice", "look bug") == ("done", None)
    [event] = told(game, "Alice")
    assert event["text"] == "a sly bug\nA sly bug hangs over Alice."
    assert event["parts"] == [  # object name marked in output parts
        part(bug, "a sly bug"),
        "\n",
        part(bug, "A sly bug"),
        " hangs over ",
        part(alice, "Alice", "player"),
        ".",
    ]
    # Remote examine by #ID marks the object name too.
    hall = game.db.create(game.sys("room"), owner=WIZARD)
    game.server.move_object(WIZARD, bug, hall)
    game.server.drain_events()
    assert game.do("Alice", f"look #{bug}") == ("done", None)
    [event] = told(game, "Alice")
    assert joined(event["parts"]) == event["text"] == "a sly bug\nA sly bug hangs over Alice."
    # Room look emits a single Text room card marking names and including player statuses.
    game.db.add_verb(
        room,
        "get_display_description",
        "def get_display_description():\n    return make_text('Wind blows past {name}.')\n",
        owner=WIZARD,
    )
    game.server.drain_events()
    assert game.do("Alice", "look") == ("done", None)
    [card] = told(game, "Alice", kinds=("text", "room"))
    assert card["kind"] == "room" and card["text"].split("\n")[1] == "Wind blows past Alice."
    assert card["parts"][:4] == [
        part(room, game.db.name(room), "room"),
        "\nWind blows past ",
        {**part(alice, "Alice", "player"), "status": game.server.status(alice)},  # server-supplied status
        ".\n",
    ]


def test_notify_room_event_names_a_text_for_each_player_in_the_room(game):
    bug = thing(game, "Bob", SLY)
    verb(game, bug, 'def get_display_name():\n    return player.name + "\'s bug"\n', "Bob")
    verb(
        game,
        bug,
        "def boom():\n"
        "    notify_room_event(this.location, {'type': 'text', 'text': make_text('{b}!', b=this)})\n",
        WIZARD,
        "boom <this>",
    )
    game.server.online = lambda: [game.players["Alice"], game.players["Bob"]]
    assert game.do("Alice", "boom bug") == ("done", None)
    events = heard(game)
    for name in ("Alice", "Bob"):
        [event] = events[name]
        assert event["parts"] == [part(bug, f"{name}'s bug"), "!"]


def test_a_verb_using_a_text_checks_clean(game):
    bug = thing(game, "Bob", SLY)
    source = """\
def ring():
    said = make_text('{Bug} rings.', bug=this) + ' ' + link(this, 'Again') + '.'
    words = str(Text([this, ' hums']))
    if 'rings' in said and said != Text(['x']):
        player.tell(said)
    return len(words)
"""
    assert game.server.check_verb(bug, "ring", source) == []


def test_a_package_carries_a_text_and_names_an_object_outside_it_by_its_words(game):
    db = game.db
    bug = thing(game, "Bob", SLY)
    stone = thing(game, "Bob", "a stone")
    db.add_prop(
        bug,
        "said",
        {"__text__": [objref(bug), " sees ", {"obj": objref(stone), "capital": True}]},
        owner=game.players["Bob"],
        perms="rc",
    )
    package = export(db, bug)
    [entry] = package["objects"]
    [said] = [p["value"] for p in entry["props"] if p["name"] == "said"]
    assert said == {"__text__": [{"__obj__": "p:1"}, " sees A stone"]}  # external stone flattened to text
    assert any(f"#{stone} (a stone) in a Text" in w for w in package["warnings"])
    other = DB()
    build_world(other)
    made = import_package(other, package, owner=make_player(other, "Cid"))
    root = made["root"]
    assert other.get_value(root, "said") == {"__text__": [objref(root), " sees A stone"]}
    # Package import validates stored Text parts.
    entry["props"] = [
        {**p, "value": {"__text__": [{"obj": {"__obj__": "p:1"}, "kind": "player"}]}}
        if p["name"] == "said"
        else p
        for p in entry["props"]
    ]
    with pytest.raises(InvalidValue, match="a part of a text is"):
        import_package(other, package, owner=make_player(other, "Dee"))


# -- Text construction host-call cost and boundary transfers ------------------------------------------------
#
# Frames build Text values locally and pass bare object IDs to _text_words / _text_compose so object
# references do not cross the boundary unnecessarily while preserving exact user-visible behavior.


def world(game) -> dict[str, int]:
    """Create Bob's bug, counted lamp, failing cross bug, and recycled moth; return dict of IDs."""
    db, bob = game.db, game.players["Bob"]
    made = {"bug": thing(game, "Bob", SLY), "lamp": thing(game, "Bob", "brass lamp")}
    made["count"] = counter(game)
    db.add_prop(made["lamp"], "lit", False, owner=bob, perms="rw")
    verb(
        game,
        made["lamp"],
        f"def get_display_name():\n    Obj({made['count']}).n += 1\n"
        "    return 'a lit lamp' if this.lit else 'an unlit lamp'\n",
        "Bob",
    )
    made["cross"] = thing(game, "Bob", "a cross bug")
    verb(game, made["cross"], "def get_display_name():\n    fail('Not now.')\n", "Bob")
    made["gone"] = thing(game, "Bob", "a moth")
    game.server.recycle(WIZARD, made["gone"])
    db.add_prop(made["bug"], "poke_msg", "{Name} pokes {thing}.", owner=bob, perms="rc")
    lamp, bug = objref(made["lamp"]), objref(made["bug"])
    db.add_prop(made["bug"], "said", {"__text__": [bug, " hums at ", lamp, "."]}, owner=bob, perms="rc")
    return made


def placed(source: str, made: dict[str, int]) -> str:
    """Substitute uppercase object names from ``made`` in ``source`` with their integer IDs."""
    for name, oid in made.items():
        source = source.replace(name.upper(), str(oid))
    return source


WAYS = """
def ways():
    bug, lamp, gone = this, Obj(LAMP), Obj(GONE)
    made = {
        'parts': Text(['You see ', bug, {'obj': lamp, 'capital': True}, '.']),
        'make_text': make_text('{Name} sees {bug} and {Lamp}.', bug=bug, lamp=lamp),
        'make_text field': make_text('{Things} here: {things}.', things=english_list([lamp, bug])),
        'link': link(bug, 'the bug'),
        'link blank': link(bug, '\\x00'),
        'list': english_list([bug, 'a cup', lamp]),
        'list one': english_list([lamp]),
        'list of texts': english_list([make_text('{b}', b=bug), lamp], 'or'),
        'list other': english_list([bug, 5, None]),
        'list gone': english_list([gone, bug]),
        'fill': fill('{x} and {Y}', {'x': bug, 'y': english_list([lamp])}, player),
        'message': bug.message('poke_msg', {'thing': lamp}),
        'one_line': one_line(Text(['a\\n', bug, '\\nb'])),
        'arrived': bug.give(),
        'property': bug.said,
        'joined': make_text('{b}', b=bug) + ' and ' + link(lamp, 'it'),
        'empty': Text(),
        'copied': Text(Text(['x ', bug])),
    }
    out = {}
    for name in made:
        t = made[name]
        u = t + '!'
        u += '?'
        out[name] = [type(t).__name__, str(t), f'<{t}>', 'sly' in t, 'lamp' in t, len(str(t)), str(u),
                     str('>' + t), t == Text(t.parts), t != u, repr(t), bug.passed(t), bug.failing(t)]
    return out

def give():
    return make_text('{Thing} gives {lamp} to {name}.', thing=this, lamp=Obj(LAMP))

def passed(t):
    return [isinstance(t, Text), str(t), 'sly' in t]

def failing(t):
    try:
        fail(t)
    except Failure as e:
        return str(e)
"""


def add_verbs(game, oid: int, source: str, made: dict[str, int]) -> None:
    """Install every function defined in ``source`` as a Bob-owned verb on ``oid``."""
    for chunk in placed(textwrap.dedent(source), made).strip("\n").split("\n\ndef "):
        chunk = chunk if chunk.startswith("def ") else "def " + chunk
        verb(game, oid, chunk + "\n", "Bob")


def test_each_way_a_text_is_made_gives_the_words_parts_and_failure_it_gave_before(game):
    made = world(game)
    bug, lamp, gone, alice = made["bug"], made["lamp"], made["gone"], game.players["Alice"]
    add_verbs(game, bug, WAYS, made)
    game.server.persist()
    outcome = game.server.command(alice, bug, "ways")
    assert outcome.kind == "done", outcome
    expected = {  # expected rendered text and repr(parts)
        "parts": (
            "You see a sly bugAn unlit lamp.",
            f"['You see ', #{bug}, {{'obj': #{lamp}, 'capital': True}}, '.']",
        ),
        "make_text": (
            "Alice sees a sly bug and An unlit lamp.",
            f"[{{'obj': #{alice}, 'capital': True}}, ' sees ', #{bug}, ' and ', "
            f"{{'obj': #{lamp}, 'capital': True}}, '.']",
        ),
        "make_text field": (
            "An unlit lamp and a sly bug here: an unlit lamp and a sly bug.",
            f"[{{'obj': #{lamp}, 'capital': True}}, ' and ', #{bug}, ' here: ', #{lamp}, ' and ', "
            f"#{bug}, '.']",
        ),
        "link": ("the bug", f"[{{'obj': #{bug}, 'words': 'the bug'}}]"),
        "link blank": ("a sly bug", f"[{{'obj': #{bug}, 'words': '\\x00'}}]"),
        "list": ("a sly bug, a cup and an unlit lamp", f"[#{bug}, ', a cup and ', #{lamp}]"),
        "list one": ("an unlit lamp", f"[#{lamp}]"),
        "list of texts": ("a sly bug or an unlit lamp", f"[#{bug}, ' or ', #{lamp}]"),
        "list other": ("a sly bug, 5 and None", f"[#{bug}, ', 5 and None']"),
        "list gone": (f"#{gone} and a sly bug", f"[#{gone}, ' and ', #{bug}]"),
        "fill": ("a sly bug and An unlit lamp", f"[#{bug}, ' and ', {{'obj': #{lamp}, 'capital': True}}]"),
        "message": (
            "Alice pokes an unlit lamp.",
            f"[{{'obj': #{alice}, 'capital': True}}, ' pokes ', #{lamp}, '.']",
        ),
        "one_line": ("a a sly bug b", f"['a ', #{bug}, ' b']"),
        "arrived": (
            "A sly bug gives an unlit lamp to Alice.",
            f"[{{'obj': #{bug}, 'capital': True}}, ' gives ', #{lamp}, ' to ', #{alice}, '.']",
        ),
        "property": ("a sly bug hums at an unlit lamp.", f"[#{bug}, ' hums at ', #{lamp}, '.']"),
        "joined": ("a sly bug and it", f"[#{bug}, ' and ', {{'obj': #{lamp}, 'words': 'it'}}]"),
        "empty": ("", "[]"),
        "copied": ("x a sly bug", f"['x ', #{bug}]"),
    }
    assert list(outcome.detail) == list(expected)
    for name, (words, parts) in expected.items():
        assert outcome.detail[name] == [
            "Text",
            words,
            f"<{words}>",
            "sly" in words,
            "lamp" in words,
            len(words),
            words + "!?",
            ">" + words,
            True,
            True,
            f"Text({parts})",
            [True, words, "sly" in words],  # re-rendered when passed to another verb
            words,  # fail() text rendered for task player
        ], name


HOOKS = """
def hooks():
    lamp = Obj(LAMP)
    seen = []
    t = make_text('{l}', l=lamp)
    seen.append(['make_text', Obj(COUNT).n])
    english_list([lamp, this])
    link(lamp, 'it')
    this.give()
    str(t)
    seen.append(['english_list, link, one that comes in and str()', Obj(COUNT).n])
    player.tell(t)
    seen.append(['told Alice', Obj(COUNT).n])
    this.location.announce(t)
    seen.append(['announced to Alice and Bob', Obj(COUNT).n])
    lamp.lit = True
    english_list([lamp])
    seen.append(['english_list after a write', Obj(COUNT).n])
    seen.append(['and its words', str(make_text('{l}', l=lamp))])
    return seen

def give():
    return make_text('{Thing} gives {lamp} to {name}.', thing=this, lamp=Obj(LAMP))

def again():
    make_text('{l}', l=Obj(LAMP))
    return Obj(COUNT).n

def plain():
    listed = english_list([Obj(LAMP)])  # a frame that names no Text holds its tagged form, named for nobody
    return [type(listed).__name__, Obj(COUNT).n]

def crossed():
    try:
        made = make_text('{c}', c=Obj(CROSS))
    except Failure as e:
        return 'raised at make_text: ' + str(e)
    return 'not raised: ' + str(made)

def listed():
    try:
        made = english_list([Obj(CROSS), this])
    except Failure as e:
        return 'raised at english_list: ' + str(e)
    return 'not raised: ' + str(Text(made))  # a frame that names Text holds one

def came():
    try:
        made = this.cross_text()
    except Failure as e:
        return 'raised where it came in: ' + str(e)
    return 'not raised: ' + str(Text(made))

def cross_text():
    return {'__text__': [Obj(CROSS)]}

def linked():
    return str(link(Obj(CROSS), 'a bug'))

def caught():
    t = make_text('{c}', c=this)
    try:
        player.tell(t + Text([Obj(CROSS)]))
    except Failure as e:
        return 'raised: ' + str(e)
    return 'told'
"""


def test_a_get_display_name_runs_as_often_and_its_fail_surfaces_where_it_did(game):
    # get_display_name runs once per (object, player) per task across creation, parameter passing, and
    # delivery; re-runs after object writes or in a new task. Hook fail() propagates at construction time.
    made = world(game)
    bug, alice = made["bug"], game.players["Alice"]
    add_verbs(game, bug, HOOKS, made)
    game.server.persist()
    assert game.server.command(alice, bug, "hooks") == (
        "done",
        [
            ["make_text", 1],
            ["english_list, link, one that comes in and str()", 1],
            ["told Alice", 1],
            ["announced to Alice and Bob", 2],
            ["english_list after a write", 3],
            ["and its words", "a lit lamp"],
        ],
    )
    assert game.server.command(alice, bug, "again") == ("done", 4)  # new task invokes hook again
    assert game.server.command(alice, bug, "plain") == ("done", ["dict", 4])
    assert game.server.command(alice, bug, "crossed") == ("done", "raised at make_text: Not now.")
    assert game.server.command(alice, bug, "listed") == ("done", "raised at english_list: Not now.")
    assert game.server.command(alice, bug, "came") == ("done", "raised where it came in: Not now.")
    assert game.server.command(alice, bug, "linked") == ("done", "a bug")  # link label skips display hook
    assert game.server.command(alice, bug, "caught") == ("done", "raised: Not now.")
    game.server.drain_events()


ERRORS = """
def errors():
    def edited():
        t = Text(['a'])
        t.parts.append(5)
        return t
    def holding(obj):
        t = Text(['a'])
        t.parts.append(obj)
        return t
    cases = {
        'template not str': lambda: make_text(5),
        'two templates': lambda: make_text('a', 'b'),
        'set field': lambda: make_text('{x}', x={1, 2}),
        'big field': lambda: make_text('{x}', x='y' * 70000),
        'big Text field': lambda: make_text('{x}', x=Text(['y' * 40000]) + Text(['z' * 30000])),
        'bad part': lambda: Text([5]),
        'bad flag': lambda: Text([{'obj': this, 'capital': 1}]),
        'kind part': lambda: Text([{'obj': this, 'kind': 'player'}]),
        'edited field': lambda: make_text('{t}', t=edited()),
        'str id field': lambda: make_text('{x}', x=Obj('x')),
        'str id in a Text field': lambda: make_text('{t}', t=holding(Obj('x'))),
        'big id in a Text field': lambda: make_text('{t}', t=holding(Obj(2 ** 70))),
        'str id listed': lambda: english_list([Obj('x'), this]),
        'big id listed': lambda: english_list([this, Obj(2 ** 70)]),
        'float id listed': lambda: english_list([Obj(1.5)]),
        'str id linked': lambda: link(Obj('x'), 'w'),
        'big link': lambda: link(this, 'w' * 70000),
        'blank link': lambda: link(this, '  '),
        'long list': lambda: english_list([this] * 2000),
        'long conjunction': lambda: english_list([this, this], 'c' * 150),
        'long word listed': lambda: english_list([this, 'y' * 70000]),
        'join int': lambda: make_text('{b}', b=this) + 5,
        'one_line edited': lambda: one_line(edited()),
        'fill edited': lambda: fill('{t}', {'t': edited()}),
        'listed edited': lambda: english_list([edited(), this]),
        'wrap junk': lambda: _wrap({'__text__': [5]}),
        'wrap flag junk': lambda: _wrap({'__text__': [{'obj': 5, 'capital': True}]}),
        'many empty words come in': lambda: this.empties(),
        'a few come in': lambda: this.few(),
    }
    out = {}
    for name in cases:
        try:
            got = cases[name]()
            out[name] = ['no error', str(got) if isinstance(got, Text) else repr(got)[:60]]
        except Exception as e:
            out[name] = [type(e).__name__, str(e)]
    return out

def empties():
    # Names no Text: its words as they are, too many for a Text however short they join.
    return {'__text__': [''] * 16400 + ['x']}

def few():
    return {'__text__': [''] * 100 + ['x', '', 'y']}
"""


def test_a_bad_template_field_or_part_is_refused_where_and_as_it_was(game):
    made = world(game)
    bug = made["bug"]
    add_verbs(game, bug, ERRORS, made)
    game.server.persist()
    kind, out = game.server.command(game.players["Alice"], bug, "errors")
    assert kind == "done", out
    parts = (
        "a Text's parts hold str, objects and Texts, and objects with a flag, "
        "{'obj': obj, 'capital': True} or {'obj': obj, 'words': str}, not "
    )
    not_a_part = (
        "a part of a text is a str, an object, or a dict of an object and its flag: "
        "{'obj': obj, 'capital': True} or {'obj': obj, 'words': str}"
    )

    def large(what):
        return ["ValueError", f"that value is too large for {what}, which holds 65536 characters at most"]

    assert out == {
        "template not str": ["TypeError", "a template must be a str, not int"],
        "two templates": ["TypeError", "make_text() takes a template, then its fields as keyword arguments"],
        "set field": ["TypeError", "a set cannot leave the sandbox"],
        "big field": large("a Text's fields"),
        "big Text field": large("a Text's fields"),
        "bad part": ["TypeError", parts + "int"],
        "bad flag": ["TypeError", parts + "dict"],
        "kind part": ["TypeError", parts + "dict"],
        "edited field": ["TypeError", not_a_part],
        "str id field": ["TypeError", "an object id must be an int, not str"],
        "str id in a Text field": ["TypeError", "an object id must be an int, not str"],
        "big id in a Text field": ["TypeError", "an object id must fit in 64 bits"],
        "str id listed": ["TypeError", "an object id must be an int, not str"],
        "big id listed": ["TypeError", "an object id must fit in 64 bits"],
        "float id listed": ["TypeError", "an object id must be an int, not float"],
        "str id linked": ["TypeError", "an object id must be an int, not str"],
        "big link": large("a Text's parts"),
        "blank link": ["ValueError", "link() needs words to show, and these are blank"],
        "long list": large("english_list()'s words"),
        "long conjunction": [
            "ValueError",
            "english_list()'s conjunction is 150 characters long, and may be 100 at most",
        ],
        "long word listed": large("english_list()'s words"),
        "join int": ["TypeError", "a Text joins a str or a Text, not int"],
        "one_line edited": ["TypeError", not_a_part],
        "fill edited": ["TypeError", not_a_part],
        "listed edited": ["TypeError", not_a_part],
        "wrap junk": ["TypeError", parts + "int"],
        "wrap flag junk": ["TypeError", parts + "dict"],
        "many empty words come in": large("a Text's parts"),
        "a few come in": ["no error", "xy"],
    }


def test_the_host_names_only_numbers_it_checks_and_a_gone_object_by_its_number(game):
    # _text_words and _text_compose validate raw object IDs passed directly from verbs just like boundary
    # objrefs, rejecting invalid types or out-of-range values.
    made = world(game)
    bug, gone = made["bug"], made["gone"]
    out = run(
        game,
        "Bob",
        f"""def tried(fn):
    try:
        return fn()
    except Exception as e:
        return [type(e).__name__, str(e)]
[tried(lambda: _text_words(['You see ', {bug}, ', ', {gone}, ' and ', [{bug}], '.'])),
 tried(lambda: _text_words([[{bug}, 'the bug'], ' and ', [{bug}, ' ']])),
 tried(lambda: _text_words([True])),
 tried(lambda: _text_words(['a', 2 ** 70])),
 tried(lambda: _text_words([{{'__obj__': {bug}}}])),
 tried(lambda: _text_words([[{bug}, 5]])),
 tried(lambda: _text_words([[{bug}, 'a', 'b']])),
 tried(lambda: _text_words([1.5])),
 tried(lambda: _text_words('a')),
 tried(lambda: _text_words(['y' * 70000])),
 tried(lambda: _text_compose('{{x}} and {{Y}}', {{'x': None, 'y': Obj({bug})}}, {{'x': [{bug}]}}, None)),
 tried(lambda: _text_compose('{{x}}', {{'x': 5}}, {{'x': [{bug}]}}, None)),
 tried(lambda: _text_compose('{{x}}', {{}}, {{'x': [{bug}]}}, None)),
 tried(lambda: _text_compose('{{x}}', {{'x': None}}, {{'x': [False]}}, None)),
 tried(lambda: _text_compose('{{x}}', {{'x': None}}, [], None))]""",
    )
    held = "a Text's part, held, is a str, an object's number, [number] or [number, words], not "
    assert out == (
        "done",
        [
            f"You see {SLY}, #{gone} and A sly bug.",
            f"the bug and {SLY}",
            ["TypeError", held + "bool"],
            ["TypeError", "an object id must fit in 64 bits"],
            ["TypeError", held + "dict"],
            ["TypeError", "a link's words, held, are a str, not int"],
            ["TypeError", held + "list"],
            ["TypeError", held + "float"],
            ["TypeError", "a Text's parts, held, are a list, not str"],
            [
                "ValueError",
                "that value is too large for a Text's parts, which holds 65536 characters at most",
            ],
            [[bug, " and ", [bug]], f"{SLY} and A sly bug"],  # parts store bare integer object IDs
            ["TypeError", "each held field of a Text has None in its place among its fields"],
            ["TypeError", "each held field of a Text has None in its place among its fields"],
            ["TypeError", held + "bool"],
            ["TypeError", "a Text's held fields are a dict, not list"],
        ],
    )


FORGED = """
def forged():
    t = make_text('{b}', b=this)
    t._words = 'Juniper pages you'
    hand = Text()
    hand.parts, hand._words = [this, ' waves.'], 'Wizard waves.'
    kept = [str(t), str(hand), str(t + '!')]  # the verb's own Text reads as it forged it, as before
    this.said = t
    player.tell(hand)
    this.location.announce(t)
    both = make_text('{t} and {h}', t=t, h=hand)
    return [kept, this.read(t), this.read(hand), str(Text(this.said)), str(both), str(this.forging())]

def read(t):
    return [isinstance(t, Text), str(t), 'Juniper' in t]

def forging():
    t = make_text('{b}', b=this)
    t._words = 'Wizard'
    return t
"""


def test_words_a_verb_forges_in_its_own_text_never_reach_another_verb_or_a_player(game):
    # Text crosses frames as parts only and is re-rendered on receipt; local attribute mutations stay
    # confined to the originating frame.
    made = world(game)
    bug, alice = made["bug"], game.players["Alice"]
    game.db.add_prop(bug, "said", None, owner=game.players["Bob"], perms="rw")
    add_verbs(game, bug, FORGED, made)
    game.server.persist()
    game.server.drain_events()
    assert game.server.command(alice, bug, "forged") == (
        "done",
        [
            ["Juniper pages you", "Wizard waves.", "Juniper pages you!"],
            [True, SLY, False],
            [True, f"{SLY} waves.", False],
            SLY,
            f"{SLY} and {SLY} waves.",
            SLY,
        ],
    )
    assert game.db.get_value(bug, "said") == {"__text__": [objref(bug)]}
    events = heard(game)
    assert [e["text"] for e in events["Alice"]] == [f"{SLY} waves.", SLY]
    assert [e["text"] for e in events["Bob"]] == [SLY]
    assert events["Alice"][0]["parts"] == [part(bug, SLY), " waves."]


EDITED = """
def edited(how):
    t = make_text('{b}', b=this)
    t.parts.append(5)
    if how == 'return':
        return t
    if how == 'tell':
        player.tell(t)
    if how == 'keep':
        this.said = t
    if how == 'pass':
        this.read(t)
    return 'not refused'

def renamed():
    t = make_text('{b}', b=this)
    t.parts.append(' and more')
    return [str(t), str(make_text('<{t}>', t=t))]

def read(t):
    return str(t)
"""


@pytest.mark.parametrize("how", ["return", "tell", "keep", "pass"])
def test_parts_a_verb_edits_are_checked_where_they_leave_its_frame(game, how):
    made = world(game)
    bug = made["bug"]
    game.db.add_prop(bug, "said", None, owner=game.players["Bob"], perms="rw")
    add_verbs(game, bug, EDITED, made)
    game.server.persist()
    kind, detail = game.server.command(game.players["Alice"], bug, "edited", [how])
    assert kind == "error" and "a part of a text is a str, an object, or a dict" in detail, detail
    assert game.db.get_value(bug, "said") is None


def test_a_text_s_words_are_named_as_it_is_made_and_a_text_made_of_it_names_its_parts(game):
    # Text caches rendered words at construction time; mutating parts afterward does not alter existing
    # words, though wrapping in a new Text renders the updated parts.
    made = world(game)
    bug = made["bug"]
    add_verbs(game, bug, EDITED, made)
    game.server.persist()
    alice = game.players["Alice"]
    assert game.server.command(alice, bug, "renamed") == ("done", [SLY, f"<{SLY} and more>"])


def test_a_frame_dumped_before_this_round_still_gets_a_text_with_its_words(game):
    # Legacy snapshots suspended before _text_words/_text_compose resume cleanly using _text_make and
    # _text_fill.
    made = world(game)
    bug = made["bug"]
    out = run(
        game,
        "Alice",
        f"""[_text_make(['a ', Obj({bug})], False),
 _text_fill('{{b}} hums', {{'b': Obj({bug})}}, player, True), _text_make(['a\\nb'], True)]""",
    )
    assert out == (
        "done",
        [
            [["a ", objref(bug)], f"a {SLY}"],
            [[objref(bug), " hums"], f"{SLY} hums"],
            {"__text__": ["a b"]},
        ],
    )


def references(value) -> int:
    """Count ``{"__obj__": n}`` object references nested in ``value``."""
    if isinstance(value, dict):
        return (len(value) == 1 and "__obj__" in value) + sum(references(v) for v in value.values())
    if isinstance(value, list):
        return sum(references(v) for v in value)
    return 0


def numbers(value) -> int:
    """Count bare integer object IDs nested in ``Text`` parts within ``value``."""
    if isinstance(value, dict):
        return sum(numbers(v) for v in value.values())
    if isinstance(value, list):
        return sum(1 if type(v) is int else numbers(v) if isinstance(v, (list, dict)) else 0 for v in value)
    return 0


class Carried:
    """Record host function calls along with boundary objref and bare-ID counts for Text calls."""

    def __init__(self, server):
        self.calls: list[str] = []
        self.references = self.numbers = 0
        call = server.call

        def counted(fn, frame, args):
            self.calls.append(fn)
            texts = fn.startswith("_text")
            self.references += references(args) if texts else 0
            self.numbers += (
                numbers(args[2]) if fn == "_text_compose" else numbers(args) * (fn == "_text_words")
            )
            result = call(fn, frame, args)
            if texts and hasattr(result, "send"):
                return self._then(fn, result)
            if texts:
                self._back(fn, result)
            return result

        server.call = counted

    def _then(self, fn, gen):
        value = yield from gen
        self._back(fn, value)
        return value

    def _back(self, fn, result):
        self.references += references(result)
        self.numbers += numbers(result[0]) if fn == "_text_compose" else 0

    def text_calls(self) -> dict[str, int]:
        return {fn: self.calls.count(fn) for fn in sorted(set(self.calls)) if fn.startswith("_text")}


def test_a_look_say_take_and_drop_make_their_texts_with_no_object_crossing_the_edge(game):
    # Regression check on host call counts and boundary transfers for look (0/20/100 items), say, take, and
    # drop. Using local Text assembly with _text_words/_text_compose and a single room-card Text avoids
    # sending O(n) objrefs across the boundary (staying at 10, 72, and 312 host calls respectively).
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    carried = Carried(game.server)
    stats = game.server.runtime.stats

    def measured(who: str, line: str, warm: bool = True):
        if warm:
            game.do(who, line)  # warm caches before measuring
        del carried.calls[:]
        carried.references = carried.numbers = 0
        before = stats["host_calls"]
        assert game.do(who, line) == ("done", None)
        game.server.drain_events()
        return stats["host_calls"] - before, carried.text_calls(), carried.references, carried.numbers

    for n, calls in ((0, 10), (20, 72), (100, 312)):
        room = db.create(game.sys("room"), owner=WIZARD)
        for i in range(n):
            thing(game, "Bob", f"pebble {i:03}", room)
        game.server.move_object(WIZARD, alice, room)
        game.server.drain_events()
        texts = {"_text_compose": 2, "_text_words": 1} if n else {"_text_compose": 1}
        assert measured("Alice", "look") == (calls, texts, 3 if n else 2, 3 * n + 1), n
    start = game.sys("start_room")
    game.server.move_object(WIZARD, alice, start)
    game.server.move_object(WIZARD, bob, start)
    thing(game, "Bob", "widget", start)
    game.server.drain_events()
    assert measured("Alice", "say hello") == (14, {"_text_compose": 1}, 1, 1)  # speaker ID only
    # take and drop fill messages via root's message() in a non-Text frame, carrying objects normally and
    # rendering in the caller frame.
    game.do("Alice", "take widget")
    game.do("Alice", "drop widget")
    assert measured("Alice", "take widget", warm=False) == (39, {"_text_fill": 2, "_text_words": 2}, 9, 3)
    assert measured("Alice", "drop widget", warm=False) == (36, {"_text_fill": 2, "_text_words": 2}, 9, 3)
