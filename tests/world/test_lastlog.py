"""Tests for player ``last_connect_time``/``last_disconnect_time``, ``@who``, offline look, and ``@lastlog``.

Covers wizard-only write protection on timestamp properties, relative/absolute date formatting, scaling across
500+ players, and help/completion entries.
"""

from __future__ import annotations

import calendar
import time

import pytest
from game import new_game

from moot.core import make_player
from moot.gateway.api import offered_commands
from moot.runtime import Runtime
from moot.world import Server, editing
from moot.world.errors import AlreadyDefined, PermissionDenied
from moot.world.server import LAST_CONNECT, LAST_DISCONNECT, write_time

WIZARD = 2
HOUR, DAY = 3600, 86400


@pytest.fixture
def game(runtime):
    return new_game(runtime)


def present(game, *names: str, since: float | None = None) -> None:
    """Mark only the named players as connected since ``since`` seconds ago and active."""
    at = time.time() - HOUR if since is None else since
    online = {game.players[name]: (at, time.time()) for name in names}
    game.server.online = lambda: list(online)
    game.server.presence = online.get


def was_on(game, name: str, connect: float | None = None, disconnect: float | None = None) -> list:
    """Set ``last_connect_time`` and/or ``last_disconnect_time`` for ``name`` relative to now."""
    now, who = time.time(), game.players[name]
    for prop, ago in ((LAST_CONNECT, connect), (LAST_DISCONNECT, disconnect)):
        if ago is not None:
            assert write_time(game.db, who, prop, now - ago)
    return [game.db.get_value(who, prop) for prop in (LAST_CONNECT, LAST_DISCONNECT)]


def date(when: int) -> str:
    """Format epoch ``when`` matching core verbs (``Tue Nov 3 14:03 UTC``, with year if not current)."""
    moment = time.gmtime(when)
    year = "" if moment.tm_year == time.gmtime().tm_year else f" {moment.tm_year}"
    return time.strftime(f"%a %b {moment.tm_mday}{year} %H:%M UTC", moment)


def said(game, name: str, line: str) -> list[str]:
    """Run ``line`` as ``name`` and return the output lines sent to them."""
    assert game.do(name, line) == ("done", None), line
    return [part for text in game.heard().get(name, []) for part in text.split("\n")]


# -- timestamp properties and write permissions --------------------------------------------------------


def test_each_player_has_both_times_from_the_generic_player_anyones_to_read_and_the_worlds_to_write(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    generic = game.sys("player")
    for name in (LAST_CONNECT, LAST_DISCONNECT):  # wizard-owned 'r', initially None
        assert db.objects[generic]["props"][name] == {"value": None, "owner": WIZARD, "perms": "r"}
        assert db.get_value(alice, name) is None and name not in db.objects[alice]["props"]
    # write_time stores whole Unix seconds as a wizard-owned property record.
    assert write_time(db, alice, LAST_CONNECT, 1_762_178_580.9)
    assert db.objects[alice]["props"][LAST_CONNECT] == {"value": 1_762_178_580, "owner": WIZARD, "perms": "r"}
    # Any player can read the timestamps from verbs and the editor.
    assert game.server.evaluate(bob, f"Obj({alice}).last_connect_time") == ("done", "1762178580")
    assert editing.read_prop(db, bob, alice, LAST_CONNECT)["value"] == 1_762_178_580
    game.heard()
    # Non-wizards cannot write timestamp properties via console, verbs, setprop(), or editing API.
    for who, target in ((alice, alice), (alice, bob), (bob, alice)):
        for code in (
            f"Obj({target}).last_connect_time = 1",
            f"setprop(Obj({target}), 'last_disconnect_time', 1)",
        ):
            kind, detail = game.server.evaluate(who, code)
            assert kind == "error" and "PermissionError" in detail, code
            assert f"#{target}." in detail and f"is not writable by #{who}" in detail
        for name in (LAST_CONNECT, LAST_DISCONNECT):
            with pytest.raises(PermissionDenied):
                editing.write_prop(db, who, target, name, 1)
            with pytest.raises(PermissionDenied):
                editing.check_write(db, who, target, name, 1)
    fake = "def fake():\n    this.last_connect_time = 1\n    player.last_disconnect_time = 1\n"
    game.builder_verb(alice, fake, owner="Alice")  # Alice's verb on herself
    outcome = game.server.command(alice, alice, "fake")
    assert (
        outcome.kind == "error"
        and f"#{alice}.last_connect_time is not writable by #{alice}" in outcome.detail
    )
    game.heard()
    assert db.get_value(alice, LAST_CONNECT) == 1_762_178_580 and db.get_value(alice, LAST_DISCONNECT) is None
    # Wizard verbs can write timestamp properties.
    assert game.server.evaluate(WIZARD, f"Obj({alice}).last_disconnect_time = 5")[0] == "done"
    assert db.get_value(alice, LAST_DISCONNECT) == 5
    # Players cannot shadow timestamp properties with local properties or verbs.
    with pytest.raises(AlreadyDefined):
        editing.add_prop(db, alice, alice, LAST_CONNECT, 1, perms="rw")
    with pytest.raises(AlreadyDefined, match="a name is a property or a verb, not both"):
        editing.add_verb(db, alice, alice, LAST_DISCONNECT, "def last_disconnect_time():\n    return 1\n")


def test_the_world_writes_only_a_player_and_takes_back_a_record_of_the_name_a_player_had_before(game):
    db, alice = game.db, game.players["Alice"]
    generic = game.sys("player")
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    for what in (generic, lamp, 999, game.sys("start_room")):  # non-player targets are ignored
        assert not write_time(db, what, LAST_CONNECT, 100.0), what
    # write_time normalizes any pre-existing player-owned record to wizard-owned 'r'.
    db.objects[alice]["props"][LAST_DISCONNECT] = {"value": 7, "owner": alice, "perms": "rw"}
    assert write_time(db, alice, LAST_DISCONNECT, 200.0)
    assert db.objects[alice]["props"][LAST_DISCONNECT] == {"value": 200, "owner": WIZARD, "perms": "r"}
    assert game.server.evaluate(alice, "me.last_disconnect_time = 1")[0] == "error"
    # Older cores lacking the property declaration on sys.player skip writing safely.
    del db.objects[generic]["props"][LAST_CONNECT]
    assert not write_time(db, alice, LAST_CONNECT, 300.0) and LAST_CONNECT not in db.objects[alice]["props"]


# -- @who ----------------------------------------------------------------------------------------------


def test_who_leads_each_line_with_how_long_since_they_connected(game):
    db = game.db
    game.join("Carol")
    start = game.sys("start_room")
    now = time.time()
    online = {game.players["Alice"]: (now - 3 * HOUR - 60, now), game.players["Bob"]: (now - 45, now - 700)}
    game.server.online = lambda: list(online)
    game.server.presence = online.get
    assert said(game, "Alice", "@who") == [
        f"Alice: on 3h, online, in The First Room (#{start}).",
        f"Bob: on 45s, idle 11m, in The First Room (#{start}).",  # uses compact duration units
        f"Carol: offline, in The First Room (#{start}).",  # offline omits connected duration
    ]
    assert db.get_value(game.players["Carol"], LAST_CONNECT) is None


def test_who_with_a_name_shows_that_player_connected_or_when_they_were_last_on_or_that_they_never_were(game):
    db, bob = game.db, game.players["Bob"]
    game.join("Carol")
    db.set_value(bob, "pronouns", "he")
    present(game, "Alice")
    start = game.sys("start_room")
    # @who <player> shows the live status line for connected players.
    assert said(game, "Bob", "@who alice") == [f"Alice: on 1h, online, in The First Room (#{start})."]
    # For offline players, @who <player> shows the most recent timestamp with relative and UTC date.
    _connect, disconnect = was_on(game, "Bob", connect=3 * DAY + 2 * HOUR, disconnect=3 * DAY + 60)
    assert said(game, "Alice", "@who Bob") == [
        f"Bob is not connected. He was last on 3 days ago, {date(disconnect)}."
    ]
    # Uses the target player's pronouns.
    connect, _disconnect = was_on(game, "Carol", connect=5 * HOUR)  # connect time without disconnect time
    assert said(game, "Alice", "@who Carol") == [
        f"Carol is not connected. They were last on 5 hours ago, {date(connect)}."
    ]
    # Players who have never connected say so explicitly.
    game.join("Dan")
    assert said(game, "Alice", "@who Dan") == ["Dan has never connected."]
    # Unknown player names return standard Player-slot refusal.
    assert game.do("Alice", "@who Nobody") == ("failed", "There is no player called Nobody.")


# -- looking at a player -------------------------------------------------------------------------------


def test_looking_at_a_player_who_is_not_connected_says_when_they_were_last_on(game):
    db, bob = game.db, game.players["Bob"]
    db.set_value(bob, "pronouns", "he")
    game.join("Carol")
    present(game, "Alice")
    assert said(game, "Alice", "look Bob")[-1] == "He is not connected."  # never connected
    was_on(game, "Bob", connect=3 * DAY + HOUR, disconnect=3 * DAY + 60)
    assert said(game, "Alice", "look Bob")[-1] == "He is not connected. He was last on 3 days ago."
    was_on(game, "Carol", disconnect=40)
    assert said(game, "Alice", "look Carol")[-1] == "They are not connected. They were last on just now."
    # Connected players keep their live online status line.
    was_on(game, "Alice", connect=HOUR)
    assert said(game, "Bob", "look Alice")[-1] == "They are online."


# -- @lastlog ------------------------------------------------------------------------------------------


def test_lastlog_lists_who_was_on_in_the_last_day_then_the_week_and_how_many_before_that(game):
    for name in ("Carol", "Dan", "Eve", "Fay"):
        game.join(name)
    present(game, "Alice")  # currently online
    was_on(game, "Bob", connect=4 * HOUR, disconnect=3 * HOUR)
    was_on(game, "Carol", connect=2 * DAY + 10, disconnect=2 * DAY)
    was_on(game, "Dan", disconnect=10 * DAY)  # disconnect time only (from account migration)
    was_on(game, "Eve", connect=6 * DAY + 23 * HOUR)
    # Players who never connected are omitted from @lastlog lists and counts.
    assert said(game, "Bob", "@lastlog") == [
        "On in the last day:",
        "  Alice: on now",
        "  Bob: 3 hours ago",
        "Also on in the last week:",
        "  Carol: 2 days ago",
        "  Eve: 6 days ago",
        "1 player was last on before that.",
        "Type @lastlog and a name to see one player.",
    ]
    # With zero recent logins, @lastlog reports none in the last week plus earlier count.
    present(game)
    for name, ago in (("Alice", 8 * DAY), ("Bob", 9 * DAY), ("Carol", 30 * DAY), ("Eve", 400 * DAY)):
        was_on(game, name, connect=ago + HOUR, disconnect=ago)
    assert said(game, "Bob", "@lastlog") == [
        "No one was on in the last week.",
        "5 players were last on before that.",
        "Type @lastlog and a name to see one player.",
    ]
    # With logins only in the last week, omit the earlier-count footer.
    for name, ago in (("Alice", 4 * DAY), ("Bob", 2 * DAY), ("Carol", 3 * DAY), ("Dan", 2 * DAY + 30)):
        was_on(game, name, connect=ago + HOUR, disconnect=ago)
    was_on(game, "Eve", connect=DAY + 60, disconnect=DAY + 1)
    assert said(game, "Bob", "@lastlog") == [
        "On in the last week:",
        "  Eve: 1 day ago",
        "  Bob: 2 days ago",
        "  Dan: 2 days ago",
        "  Carol: 3 days ago",
        "  Alice: 4 days ago",
        "Type @lastlog and a name to see one player.",
    ]


def test_lastlog_lists_the_most_recent_first_names_thirty_at_most_and_counts_the_rest(game):
    names = [f"Day{n:02d}" for n in range(35)] + [f"Week{n:02d}" for n in range(32)]
    for name in names:
        game.join(name)
    present(game, "Alice", "Day34")  # online players listed first by ID
    for n in range(34):
        was_on(game, f"Day{n:02d}", disconnect=(34 - n) * 60 + 30)  # higher numbers are more recent
    for n in range(32):
        was_on(game, f"Week{n:02d}", disconnect=DAY + n * HOUR)
    lines = said(game, "Bob", "@lastlog")
    day = lines.index("On in the last day:")
    week = lines.index("Also on in the last week:")
    assert lines[day + 1 : day + 4] == ["  Alice: on now", "  Day34: on now", "  Day33: 1 minute ago"]
    assert lines[day + 30] == "  Day06: 28 minutes ago" and lines[day + 31] == "  and 6 more."  # 6 of 36
    assert week == day + 32
    assert lines[week + 1] == "  Week00: 1 day ago" and lines[week + 30] == "  Week29: 2 days ago"
    assert lines[week + 31 :] == ["  and 2 more.", "Type @lastlog and a name to see one player."]


def test_lastlog_with_a_name_says_when_they_last_connected_and_disconnected_or_that_they_are_on_now(game):
    db, bob = game.db, game.players["Bob"]
    db.set_value(bob, "pronouns", "he")
    for name in ("Carol", "Dan"):
        game.join(name)
    present(game, "Alice")
    connect, disconnect = was_on(game, "Bob", connect=3 * DAY + 2 * HOUR, disconnect=3 * DAY + 60)
    assert said(game, "Alice", "@lastlog bob") == [
        f"Bob last connected 3 days ago, {date(connect)}.",
        f"He last disconnected 3 days ago, {date(disconnect)}.",
    ]
    # @lastlog <player> for an online player shows their connect time once recorded.
    assert said(game, "Bob", "@lastlog Alice") == ["Alice is on now."]  # no connect timestamp yet
    connect, _disconnect = was_on(game, "Alice", connect=HOUR + 60, disconnect=2 * DAY)
    assert said(game, "Bob", "@lastlog Alice") == [
        f"Alice is on now. They connected 1 hour ago, {date(connect)}."
    ]
    # Handles disconnect-only timestamps (migrated accounts) and never-connected players.
    _connect, disconnect = was_on(game, "Carol", disconnect=400 * DAY)
    assert said(game, "Alice", "@lastlog Carol") == [
        f"Carol last disconnected 400 days ago, {date(disconnect)}."
    ]
    assert f" {time.gmtime(disconnect).tm_year} " in date(disconnect)  # includes year for previous years
    assert said(game, "Alice", "@lastlog Dan") == ["Dan has never connected."]
    assert game.do("Alice", "@lastlog Nobody") == ("failed", "There is no player called Nobody.")


def test_a_date_gives_its_day_as_a_plain_number_and_its_year_when_it_is_not_this_one(game):
    # Single-digit days render without leading space padding (e.g. 'Mon Nov 3 2025').
    bob = game.players["Bob"]
    present(game, "Alice")
    monday = 1_762_178_580  # Mon Nov 3 2025 14:03 UTC
    this_year = calendar.timegm((time.gmtime().tm_year, 1, 5, 9, 7, 0, 0, 0, 0))
    weekday = time.strftime("%a", time.gmtime(this_year))
    for when, shown in (
        (monday, "Mon Nov 3 2025 14:03 UTC"),
        (monday + 10 * DAY, "Thu Nov 13 2025 14:03 UTC"),
        (this_year, f"{weekday} Jan 5 09:07 UTC"),  # current year omits year
    ):
        assert write_time(game.db, bob, LAST_DISCONNECT, when)
        assert date(when) == shown
        [lastlog] = said(game, "Alice", "@lastlog Bob")
        assert lastlog.startswith("Bob last disconnected ") and lastlog.endswith(f", {shown}."), lastlog
        [who] = said(game, "Alice", "@who Bob")
        assert who.startswith("Bob is not connected. ") and who.endswith(f", {shown}."), who
        assert "  " not in lastlog + who


def test_lastlog_reads_a_world_of_500_players_well_inside_a_tasks_budget(pool, check_pool, game):
    # @lastlog completes within a 1-second budget even across 500+ players.
    db = game.db
    now = time.time()
    for n in range(498):
        who = make_player(db, f"Many{n:03d}")
        write_time(db, who, LAST_CONNECT, now - n * 1800 - 600)
        write_time(db, who, LAST_DISCONNECT, now - n * 1800)
    assert len(editing.players(db)) == 501  # 501 players including Wizard, Alice, Bob
    runtime = Runtime(pool, check_pool=check_pool, task_budget_secs=1.0)
    server = Server(db, runtime)
    online = {game.players["Alice"]: (now - 60, now)}
    server.online = lambda: list(online)
    server.presence = online.get
    calls = runtime.stats["host_calls"]
    started = time.perf_counter()
    assert server.run_command(game.players["Alice"], "@lastlog") == ("done", None)
    took = time.perf_counter() - started
    lines = [part for _who, text in server.drain() for part in text.split("\n")]
    assert lines[:3] == ["On in the last day:", "  Alice: on now", "  Many000: just now"]
    assert "  and 19 more." in lines and "  and 258 more." in lines  # caps at 30 per bucket (49/288 total)
    assert lines[-2:] == [
        "162 players were last on before that.",
        "Type @lastlog and a name to see one player.",
    ]
    assert runtime.stats["host_calls"] - calls < 1_200 and took < 1.0


# -- Tab completion and help ---------------------------------------------------------------------------


def test_the_command_list_gives_who_and_lastlog_a_player_slot_which_tab_completes(game):
    listed = {c["pattern"]: c["slots"] for c in offered_commands(game.db, game.players["Alice"])}
    assert listed["@who"] == {} and listed["@who <person>"] == {"person": "player"}
    assert listed["@lastlog"] == {} and listed["@lastlog <person>"] == {"person": "player"}
    assert said(game, "Alice", "help @lastlog") == [
        "List who was on in the last day, then in the last week.",
        "    @lastlog",
        "    @lastlog <person>",
        "    - Each list starts with the most recent, and names 30 at most.",
        "    - A player who is connected now shows as on now.",
        "    - With a name, it shows when that player last connected and disconnected.",
    ]
