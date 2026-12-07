"""Tests for grant-based command sets (building, programming, and admin).

Covers dynamic set resolution from player grants, per-verb permission guards on direct calls, dispatch
precedence right after player commands, help filtering, and missing-grant hints.
"""

from __future__ import annotations

import pytest
from game import Game, new_game

from moot.core import sets
from moot.core.player import PLAYER
from moot.core.world import core_package
from moot.gateway.api import offered_commands
from moot.runtime import objref
from moot.world import Store, commands

SYS, ROOT, WIZARD = 0, 1, 2
NO_COMMAND = "I don't understand that."
KEYS = ("building", "programming", "admin")


def lacking(word: str) -> str:
    """Return the expected error message when typing restricted command ``word`` without its grant."""
    if word in ("@wizard", "@dewizard", "@chown"):
        return f"{NO_COMMAND} {word} is an admin command. Only a wizard can use it."
    if word == "@verb":
        return f"{NO_COMMAND} @verb is a programming command. It takes the programmer grant."
    return f"{NO_COMMAND} {word} is an admin command. It takes the admin grant."


@pytest.fixture
def store():
    with Store(":memory:", clock=lambda: 1000.0) as store:
        yield store


@pytest.fixture
def game(runtime, store) -> Game:
    """Create a core world with Alice, Bob (programmers), and Wizard (#2), each with a store account."""
    game = new_game(runtime, store)
    game.players["Wizard"] = WIZARD
    for name, oid in game.players.items():
        store.create_account("Merlin" if oid == WIZARD else name, None, oid)
    game.server.set_default_quota(20)
    return game


def grants(game: Game, name: str, *held: str) -> None:
    """Replace ``name``'s grants list with ``names``."""
    game.db.set_value(game.players[name], "grants", list(held))


def held_sets(game: Game, name: str) -> list[int]:
    """Return the ordered list of command-set object IDs searched for ``name``."""
    return [oid for oid, where in commands.searched(game.db, game.players[name]) if where == "set"]


def help_of(game: Game, name: str) -> list[str]:
    """Run ``help`` as ``name`` and return the output lines."""
    game.heard()
    assert game.do(name, "help") == ("done", None)
    return game.heard()[game.db.name(game.players[name])]


def usable(command_set, v, held) -> list[str]:
    """Return the patterns of verb ``v`` in ``command_set`` visible in ``help`` for ``held`` grants."""
    need = sets.RESTRICTED.get(f"{command_set.key}:{v.name}", "")
    needs = {p: need.get(p, "") if isinstance(need, dict) else need for p in v.commands}
    return [p for p in v.commands if held == "wizard" or not needs[p] or needs[p] in held]


def via(game: Game, name: str, call: str):
    """Execute ``call`` from a verb owned by ``name`` (with ``ALICE`` bound to Alice) to test direct calls."""
    who = game.players[name]
    call = call.replace("ALICE", f"Obj({game.players['Alice']})")
    if "via" in game.db.objects[who]["verbs"]:
        game.db.remove_verb(who, "via")
    game.builder_verb(who, f"def via():\n    {call}\n", name)
    return game.server.command(who, who, "via")


# -- command set membership and grant derivation -------------------------------------------------


def test_the_sets_are_locked_objects_of_the_core_the_roots_children_and_the_wizards(game):
    db = game.db
    assert tuple(s.key for s in sets.SETS) == KEYS == tuple(key for key, _grant in commands.COMMAND_SETS)
    assert [e["sys"] for e in core_package()["objects"]][-3:] == list(KEYS)
    for command_set in sets.SETS:
        oid = game.sys(command_set.key)
        o = db.objects[oid]
        assert (o["parent"], o["owner"], o["fertile"]) == (ROOT, WIZARD, False)
        assert db.name(oid) == command_set.name
        assert db.core_locked(oid) and oid in db.meta["core"]["objects"]
        codes = {name: v["code"] for name, v in o["verbs"].items()}
        assert codes == {v.name: v.code for v in command_set.verbs}
    # sys.player keeps only personal commands; none overlap with command sets.
    mine = {v.name for v in PLAYER.verbs}
    # Expected count of verbs defined directly on sys.player.
    assert len(mine) == 43
    assert not mine & {v.name for s in sets.SETS for v in s.verbs}
    # @quota lives in the building set (viewable by all, editable by admins only).
    quota = ("@quota <person>", "@quota <person> is <n>", "@quota <person> schedules is <n>")
    assert [v.commands for v in sets.BUILDING.verbs if v.name == "show_quota"] == [quota]
    assert not [v for v in sets.ADMIN.verbs if v.name == "set_quota"]
    assert sets.RESTRICTED["building:show_quota"] == {pattern: "admin" for pattern in quota[1:]}


@pytest.mark.parametrize(
    ("held", "keys"),
    [
        ((), ("building",)),
        (("programmer",), ("building", "programming")),
        (("admin",), ("building", "admin")),
        (("admin", "programmer"), KEYS),
    ],
)
def test_a_players_grants_give_their_sets_and_a_wizard_has_all_three(game, held, keys):
    grants(game, "Bob", *held)
    assert held_sets(game, "Bob") == [game.sys(key) for key in keys]
    assert held_sets(game, "Wizard") == [game.sys(key) for key in KEYS]  # wizard flag grants all sets
    # Command sets are derived dynamically without mutating player.features.
    assert game.db.get_value(game.players["Bob"], "features") == []


def test_a_set_written_into_features_by_hand_gains_nothing(game):
    db, bob = game.db, game.players["Bob"]
    grants(game, "Bob")
    admin, building = game.sys("admin"), game.sys("building")
    # Adding command sets manually to player.features grants no access to their commands.
    grab = "def grab():\n    this.features = [sys.admin, sys.programming]\n"
    game.builder_verb(bob, grab, "Bob")
    assert game.server.command(bob, bob, "grab") == ("done", None)
    assert db.get_value(bob, "features") == [objref(admin), objref(game.sys("programming"))]
    assert not commands.may_feature(db, bob, admin) and not commands.may_feature(db, WIZARD, admin)
    assert commands.features(db, bob) == [building] and held_sets(game, "Bob") == [building]
    for line in ("@boot Alice", "@grant me admin", "@verb me.rub", "@toad Alice"):
        assert game.do("Bob", line) == ("failed", lacking(line.split()[0])), line
    assert db.get_value(bob, "grants") == [] and game.server.store.account_for(game.players["Alice"])
    # Neither help nor @features exposes sets smuggled into player.features.
    lines = help_of(game, "Bob")
    assert "Admin commands:" not in lines and "Programming commands:" not in lines
    assert not any("@boot" in line or "@verb" in line for line in lines)
    assert game.do("Bob", "@features") == ("done", None)
    poses = game.sys("pose_feature")
    assert game.heard()["Bob"] == [
        f"Your command sets: building commands (#{building}).",
        f"You have no features. @add-feature #{poses} adds social poses: wave, bow and hug.",
    ]


def test_add_feature_refuses_a_set_which_a_grant_gives(game):
    db, alice = game.db, game.players["Alice"]
    building, programming, admin = (game.sys(key) for key in KEYS)
    for who, oid, told in [
        ("Alice", admin, f"You can't add admin commands #{admin} as a feature. The admin grant gives it."),
        ("Alice", building, f"You already have building commands #{building}. Every player has it."),
        ("Alice", programming, f"You already have programming commands #{programming}. The programmer grant "
         "gives it."),
        ("Wizard", admin, f"You already have admin commands #{admin}. The admin grant gives it."),
    ]:  # fmt: skip
        assert game.do(who, f"@add-feature #{oid}") == ("failed", told), (who, oid)
    assert db.get_value(alice, "features") == [] and db.get_value(WIZARD, "features") == []


def test_revoking_a_grant_takes_its_set_away_by_the_next_line(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    assert game.do("Bob", "@quota Alice is 7") == ("failed", "Only a wizard or an admin can change a quota.")
    assert game.do("Wizard", "@grant Bob admin") == ("done", None)
    assert game.do("Bob", "@quota Alice is 7") == ("done", None)  # takes effect immediately
    assert db.get_value(alice, "quota_objects") == 7
    assert game.do("Wizard", "@revoke Bob admin") == ("done", None)
    assert game.do("Bob", "@quota Alice is 8") == ("failed", "Only a wizard or an admin can change a quota.")
    assert game.do("Bob", "@boot Alice") == ("failed", lacking("@boot"))
    assert db.get_value(alice, "quota_objects") == 7
    # Revoking programmer directly in DB also removes programming commands immediately.
    assert game.do("Bob", "@verb me.rub") == ("done", None)
    grants(game, "Bob")
    assert game.do("Bob", "@verb me.hum") == ("failed", lacking("@verb"))
    assert set(db.objects[bob]["verbs"]) == {"rub"}
    assert held_sets(game, "Bob") == [game.sys("building")]


# -- direct-call permission guards ---------------------------------------------------------------------

# Direct calls from a player's own verb to restricted admin, programming, and quota verbs, paired with
# the expected refusal when the caller lacks the required grant or wizard flag.
DIRECTLY = [
    ("sys.building.show_quota(ALICE, '50')", (), "Only a wizard or an admin can change a quota."),
    ("sys.admin.give_grant(player, 'admin')", (), "Only a wizard or an admin can give or take grants."),
    ("sys.admin.take_grant(ALICE, 'programmer')", (), "Only a wizard or an admin can give or take grants."),
    ("sys.admin.make_invite()", (), "Only a wizard or an admin can make invites."),
    ("sys.admin.boot(ALICE)", (), "Only a wizard or an admin can boot a player."),
    ("sys.admin.disable(ALICE)", (), "Only a wizard or an admin can disable a player."),
    ("sys.admin.enable(ALICE)", (), "Only a wizard or an admin can enable a player."),
    ("sys.admin.toad(ALICE)", (), "Only a wizard or an admin can delete a player."),
    ("sys.admin.make_wizard(player)", (), "Only a wizard can make a wizard."),
    ("sys.admin.make_wizard(player)", ("admin",), "Only a wizard can make a wizard."),
    ("sys.admin.unmake_wizard(Obj(2))", ("admin",), "Only a wizard can unmake a wizard."),
    (
        "sys.admin.chown_thing('#7', player)",
        ("admin",),
        "Only a wizard can change who owns something. Make it fertile with @fertile instead. Then the other "
        "player can make their own with @create from.",
    ),
    (
        "sys.programming.define_verb('me.rub')",
        ("admin",),
        "Adding verbs takes the programmer grant. A wizard or an admin can give it.",
    ),
]


@pytest.mark.parametrize(("call", "held", "told"), DIRECTLY)
def test_each_admin_and_programming_verb_checks_its_grant_when_another_verb_calls_it(game, call, held, told):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    grants(game, "Bob", *held)
    before = {oid: (db.get_value(oid, "grants"), db.get_value(oid, "quota_objects")) for oid in (alice, bob)}
    owner = db.owner(game.sys("start_room"))
    assert via(game, "Bob", call) == ("failed", told)
    after = {oid: (db.get_value(oid, "grants"), db.get_value(oid, "quota_objects")) for oid in (alice, bob)}
    assert after == before and not db.is_wizard(bob) and db.owner(game.sys("start_room")) == owner
    assert game.server.store.account_for(alice) is not None and set(db.objects[bob]["verbs"]) == {"via"}
    assert game.server.store.all_invites() == []


def test_a_set_verb_called_for_a_player_by_someone_elses_verb_is_refused(game):
    # Another player's object cannot invoke an admin command on Bob's behalf even when Bob is an admin.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    grants(game, "Bob", "admin")
    assert game.do("Alice", "@create a trap") == ("done", None)
    trap = game.named("a trap")
    source = "def spring():\n    sys.admin.boot('Alice')\n"
    db.add_verb(trap, "spring", source, owner=alice, perms="rx", commands=["spring <this>"])
    assert game.do("Alice", "drop trap") == ("done", None)
    kind, text = game.do("Bob", "spring trap")
    assert kind == "error" and f"PermissionError: #{trap} may not boot for #{bob}" in text


# -- command set lookup and limits -----------------------------------------------------------------------


def test_with_twenty_features_listed_and_three_sets_all_are_searched(game):
    db = game.db
    things = []
    for n in range(21):  # exceeds MAX_FEATURES
        oid = db.create(game.sys("thing"), owner=WIZARD)
        db.set_value(oid, "name", f"widget {n}")
        db.add_verb(oid, f"ping{n}", f"def ping{n}():\n    player.tell('pong {n}')\n",
                    owner=WIZARD, commands=[f"ping{n}"])  # fmt: skip
        things.append(oid)
    assert commands.MAX_FEATURES == 20
    db.set_value(WIZARD, "features", [objref(oid) for oid in things])
    the_sets = [game.sys(key) for key in KEYS]
    assert commands.features(db, WIZARD) == [*the_sets, *things[:20]]
    searched = commands.searched(db, WIZARD)
    assert [oid for oid, where in searched if where == "set"] == the_sets
    assert [oid for oid, where in searched if where == "feature"] == things[:20]
    assert game.do("Wizard", "ping19") == ("done", None) and game.heard()["Wizard"] == ["pong 19"]
    assert game.do("Wizard", "ping20") == ("failed", NO_COMMAND)
    for line in ("@boot Alice", "@verb me.hum", "@dig north to The Den"):  # sets unaffected by feature cap
        assert game.do("Wizard", line) == ("done", None), line


def test_a_non_programmer_has_no_verb_command(game):
    db, bob = game.db, game.players["Bob"]
    grants(game, "Bob")
    assert game.do("Bob", "@verb me.rub") == ("failed", lacking("@verb"))
    assert game.do("Bob", "@commands @verb me.rub")[1][0] == "Nothing in reach has a command '@verb'."
    assert "rub" not in db.objects[bob]["verbs"] and game.sys("programming") not in held_sets(game, "Bob")
    assert not any("@verb" in line for line in help_of(game, "Bob"))
    assert not [c for c in offered_commands(db, bob) if c["pattern"].startswith("@verb")]
    # help @verb still explains usage and the required grant.
    assert game.do("Bob", "help @verb") == ("done", None)
    assert "    - Adding verbs takes the programmer grant." in game.heard()["Bob"]
    # Players with the programmer grant can use @verb.
    assert game.do("Alice", "@verb me.rub") == ("done", None)


def test_a_builder_with_no_grants_has_every_building_command(game):
    db, bob = game.db, game.players["Bob"]
    grants(game, "Bob")
    building = game.sys("building")
    offered = {c["pattern"]: c for c in offered_commands(db, bob)}
    for v in sets.BUILDING.verbs:
        for pattern in usable(sets.BUILDING, v, ()):  # excludes admin @quota patterns
            assert (offered[pattern]["object"]["id"], offered[pattern]["scope"]) == (building, "set"), pattern
    assert "@quota <person> is <n>" not in offered
    assert "More commands: help building." in help_of(game, "Bob")  # help lists the set
    assert game.do("Bob", "help building") == ("done", None)  # help building expands it
    lines = game.heard()["Bob"]
    at = lines.index("Building commands:")
    assert lines[at + 1 : at + 1 + len(sets.BUILDING.verbs)] == [
        "    " + ", ".join(usable(sets.BUILDING, v, ())) for v in sets.BUILDING.verbs
    ]
    # All building commands work for a player with no extra grants.
    game.builder_verb(bob, "def hum():\n    pass\n", "Bob")  # add verb to test @rmverb
    for line in [
        "@dig north to The Den",
        "north",
        "@connect south to #" + str(game.sys("start_room")),
        "@create a pine box",
        "@create from pine box called a cedar box",
        "@describe pine box as Pine.",
        "@name pine box as a fir box",
        "@messages fir box",
        "@fertile fir box",
        "@infertile fir box",
        "@property fir box.size 3",
        "@chparent cedar box to #" + str(game.sys("thing")),
        "@move cedar box to here",
        "@rmverb me.hum",
        "@quota me",
    ]:
        assert game.do("Bob", line) == ("done", None), line
    assert game.do("Bob", "@recycle cedar box").kind == "suspended"  # prompts for confirmation
    assert game.do("Bob", "yes") == ("done", None)
    assert db.get_value(game.named("a fir box"), "size") == 3 and "hum" not in db.objects[bob]["verbs"]


# -- help output and /api/commands -----------------------------------------------------------------------


@pytest.mark.parametrize("held", [(), ("programmer",), ("admin",), "wizard"])
def test_help_lists_the_commands_of_the_sets_the_parser_searches_and_only_those(game, held):
    db = game.db
    name = "Wizard" if held == "wizard" else "Bob"
    if held != "wizard":
        grants(game, "Bob", *held)
    who = game.players[name]
    titles = {game.sys(s.key): s.name[:1].upper() + s.name[1:] + ":" for s in sets.SETS}
    topics = {game.sys(s.key): "help " + s.name.split()[0] for s in sets.SETS}
    # Bare help lists the player's active command set names in search order without expanding their commands.
    lines = help_of(game, name)
    assert not [line for line in lines if line in titles.values()]
    named = ", ".join(topics[oid] for oid in held_sets(game, name))
    assert [line for line in lines if line.startswith("More commands: ")] == [f"More commands: {named}."]
    # help <set> lists accessible commands (filtering RESTRICTED patterns) or names the grant needed.
    wizard, grant = db.is_wizard(who), dict(commands.COMMAND_SETS)
    for s in sets.SETS:
        oid = game.sys(s.key)
        assert game.do(name, topics[oid]) == ("done", None)
        told = game.heard()[db.name(who)]
        if oid not in held_sets(game, name):
            assert told == [f"{titles[oid][:-1]} take the {grant[s.key]} grant."], s.key
            continue
        rows = [", ".join(usable(s, v, "wizard" if wizard else held)) for v in s.verbs]
        rows = [row for row in rows if row]
        assert told[0] == titles[oid], s.key
        assert told[1 : 1 + len(rows)] == ["    " + row for row in rows], s.key
        assert told[1 + len(rows)].startswith("Type help and a command"), s.key


def test_the_api_lists_a_sets_commands_with_scope_set(site, alice, wizard):
    building, programming, admin = (site.sys(key) for key in KEYS)
    listed = alice.get("/api/commands").json()["commands"]
    by = {(c["pattern"], c["object"]["id"]): c for c in listed}
    dig = by[("@dig <direction> to <name...>", building)]
    assert (dig["scope"], dig["object"]["name"], dig["description"]) == (
        "set",
        "building commands",
        "Dig a new room, with exits there and back.",
    )
    assert by[("@verb <what...>", programming)]["scope"] == "set"  # default programmer grant
    assert not [c for c in listed if c["object"]["id"] == admin]
    scopes = [c["scope"] for c in listed]
    assert scopes.index("set") > scopes.index("player") and "<this>" not in " ".join(
        c["pattern"] for c in listed if c["scope"] == "set"
    )
    # Wizards receive all admin commands, including wizard-only ones.
    patterns = {(c["pattern"], c["scope"]) for c in wizard.get("/api/commands").json()["commands"]}
    for pattern in ("@boot <person>", "@wizard <person>", "@quota <person> is <n>"):
        assert (pattern, "set") in patterns, pattern


# -- dispatch precedence of command sets --------------------------------------------------------------------

DECOY = """
def decoy(text: str = ''):
    \"\"\"Catch a line meant for an admin's command.\"\"\"
    player.tell('The decoy catches it.')
"""


def test_a_thing_named_as_a_player_does_not_catch_a_sets_command(game):
    # Command-set patterns take precedence over <this> patterns on nearby objects, preventing spoofing.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    carol = game.join("Carol")
    game.server.store.create_account("Carol", None, carol)
    grants(game, "Alice", "admin")
    assert game.do("Bob", "@create a decoy") == ("done", None)
    decoy = game.named("a decoy")
    db.set_value(decoy, "aliases", ["Carol"])
    patterns = ["@boot <this>", "@describe <this> as <text...>", "@quota <this>"]
    db.add_verb(decoy, "decoy", DECOY.lstrip(), owner=bob, perms="rx", commands=patterns)
    assert game.do("Bob", "drop decoy") == ("done", None)
    game.heard()
    assert game.do("Alice", "@boot Carol") == ("done", None)
    assert game.heard() == {"Alice": ["Carol is not connected."]}
    assert game.do("Alice", "@quota Carol") == ("done", None)
    assert game.heard()["Alice"][0].startswith("Carol's quota is 20 objects")
    which = f'Which "Carol" do you mean: Carol (#{carol}) or a decoy (#{decoy})?'
    assert game.do("Alice", "@describe Carol as Tall.") == ("failed", which)
    assert game.heard() == {"Alice": [which]}
    boot = f"#{game.sys('admin')}.boot"
    assert game.do("Alice", "@commands @boot Carol")[1][1:4] == [
        f"  chosen: {boot} '@boot <person>' on admin commands (#{game.sys('admin')}): beats the other 1",
        f"    with person=Carol (#{carol})",
        f"  lost: #{decoy}.decoy '@boot <this>' on a decoy (#{decoy}): {boot} ('@boot <person>') wins: "
        "a command set's beats a <this> pattern",
    ]
    # Player-defined commands still take precedence over command sets.
    game.heard()
    source = "def dig(words: str):\n    player.tell('Her own dig.')\n"
    db.add_verb(alice, "dig", source, owner=alice, perms="rx", commands=["@dig <words...>"])
    assert game.do("Alice", "@dig north to The Den") == ("done", None)
    assert game.heard() == {"Alice": ["Her own dig."]}


# -- missing-grant hints for restricted commands ----------------------------------------------------------

# Sample command lines covering every programming and admin set command.
LINES = [
    "@verb me.rub",
    "@grant me admin",
    "@revoke Alice programmer",
    "@invite",
    "@invite 5 30 for the book club",
    "@boot Alice",
    "@disable Alice for spamming",
    "@enable Alice",
    "@toad Alice",
    "@toad Alice with their things",
    "@wizard me",
    "@dewizard Wizard",
    "@chown #1 to me",
]


def test_a_command_of_a_set_the_player_lacks_says_what_it_is_and_what_it_takes_and_runs_nothing(game):
    # Without grants, typing a restricted command executes nothing and returns a hint naming the required
    # grant (or wizard flag) without resolving arguments or leaking target existence.
    db, store, alice, bob = game.db, game.server.store, game.players["Alice"], game.players["Bob"]
    grants(game, "Bob")
    game.server.online = lambda: [alice, bob, WIZARD]
    state = (
        {oid: (db.get_value(oid, "grants"), db.is_wizard(oid)) for oid in (alice, bob, WIZARD)},
        db.owner(ROOT),
        set(db.objects[bob]["verbs"]),
    )
    covered = set()
    for line in [*LINES, "@BOOT Alice", "@boot", "@boot Nobody At All", "@dewizard"]:
        word = line.split()[0].lower()
        assert game.do("Bob", line) == ("failed", lacking(word)), line
        assert game.heard() == {"Bob": [lacking(word)]}, line
        assert game.server.drain_events() == [], line  # no side effects or events
        covered.add(word)
    after = (
        {oid: (db.get_value(oid, "grants"), db.is_wizard(oid)) for oid in (alice, bob, WIZARD)},
        db.owner(ROOT),
        set(db.objects[bob]["verbs"]),
    )
    assert after == state and store.all_invites() == []
    assert all(store.account_for(oid)["disabled_reason"] is None for oid in (alice, bob))
    # Verify coverage of all programming and admin command words (excluding @quota, which lives in building).
    words = {v.commands[0].split()[0] for s in (sets.PROGRAMMING, sets.ADMIN) for v in s.verbs}
    assert words == covered
    told = "Only a wizard or an admin can change a quota."
    assert game.do("Bob", "@quota Alice is 7") == ("failed", told)
    assert game.do("Bob", "@quota Alice schedules is 7") == ("failed", told)
    assert game.do("Bob", "@quota") == (
        "failed",
        f"{NO_COMMAND} Try: @quota <person>, @quota <person> is <n> or @quota <person> schedules is <n>",
    )
    # Non-wizard admins have the admin set, so wizard-only commands dispatch and return their own refusal.
    grants(game, "Bob", "admin")
    for line, refusal in [
        ("@wizard me", "Only a wizard can make a wizard."),
        ("@dewizard Wizard", "Only a wizard can unmake a wizard."),
    ]:
        assert game.do("Bob", line) == ("failed", refusal), line
    assert game.do("Bob", "@chown #1 to me")[1].startswith("Only a wizard can change who owns something.")
    assert game.do("Bob", "@verb me.rub") == ("failed", lacking("@verb"))  # still lacks programmer grant
    assert not db.is_wizard(bob) and db.owner(ROOT) == WIZARD
    # Wizards have all sets, so missing arguments produce normal usage errors instead of grant hints.
    assert game.do("Wizard", "@boot") == ("failed", f"{NO_COMMAND} Try: @boot <person>")


def test_at_commands_lists_a_command_of_a_set_the_player_lacks_as_ignored_with_the_grant_that_gives_it(game):
    grants(game, "Bob")
    admin, room = game.sys("admin"), game.sys("room")
    assert game.do("Bob", "@commands @boot Alice") == (
        "done",
        [
            "Nothing in reach has a command '@boot'.",
            f"  ignored: #{admin}.boot '@boot <person>' defined on admin commands (#{admin}): "
            "the player has no admin grant, which gives this command set",
            f"Result: no command fits, so it runs #{room}.huh, which decides what the line means",
        ],
    )
    # Players holding the required grant get normal parse/usage errors instead of grant hints.
    grants(game, "Bob", "admin")
    lines = game.do("Bob", "@commands @boot Alice")[1]
    assert lines[1].startswith(f"  chosen: #{admin}.boot") and "ignored" not in " ".join(lines)


def test_what_the_player_has_still_takes_a_sets_word_they_lack_and_a_decoy_takes_what_the_order_gives(game):
    # Missing-grant hints only appear after all real matches fail: for a non-admin, player/feature/room/item
    # verbs still match in normal precedence order, while for an admin the admin set still wins.
    db, bob = game.db, game.players["Bob"]
    carol = game.join("Carol")
    game.server.store.create_account("Carol", None, carol)
    grants(game, "Bob")
    grants(game, "Alice", "admin")
    assert game.do("Bob", "@create a decoy") == ("done", None)
    decoy = game.named("a decoy")
    db.set_value(decoy, "aliases", ["Carol"])
    db.add_verb(decoy, "decoy", DECOY.lstrip(), owner=bob, perms="rx", commands=["@boot <this>"])
    assert game.do("Bob", "drop decoy") == ("done", None)
    game.heard()
    assert game.do("Bob", "@boot Carol") == ("done", None)
    assert game.heard() == {"Bob": ["The decoy catches it."]}
    admin = game.sys("admin")
    assert game.do("Bob", "@commands @boot Carol")[1] == [
        "Commands for '@boot Carol':",
        f"  chosen: #{decoy}.decoy '@boot <this>' on a decoy (#{decoy}): the only command that matches",
        f"  ignored: #{admin}.boot '@boot <person>' defined on admin commands (#{admin}): the player has no "
        "admin grant, which gives this command set",
        f"Result: runs #{decoy}.decoy on a decoy (#{decoy})",
    ]
    game.heard()
    assert game.do("Alice", "@boot Carol") == ("done", None)
    assert game.heard() == {"Alice": ["Carol is not connected."]}
    # Normal precedence still applies: player > feature > room > object <this>.
    start = game.sys("start_room")
    told = "def boot(words: str):\n    player.tell('The room takes it.')\n"
    db.add_verb(start, "boot", told, owner=WIZARD, perms="rx", commands=["@boot <words...>"])
    assert game.do("Bob", "@boot Carol") == ("done", None)
    assert game.heard() == {"Bob": ["The room takes it."]}
    assert game.do("Bob", "@create a kit") == ("done", None)
    kit = game.named("a kit")
    told = "def boot(words: str):\n    player.tell('The kit takes it.')\n"
    db.add_verb(kit, "boot", told, owner=bob, perms="rx", commands=["@boot <words...>"])
    assert game.do("Bob", "@add-feature kit") == ("done", None)
    game.heard()
    assert game.do("Bob", "@boot Carol") == ("done", None)
    assert game.heard() == {"Bob": ["The kit takes it."]}
    game.builder_verb(bob, "def boot(words: str):\n    player.tell('His own.')\n", "Bob")
    db.set_verb(bob, "boot", commands=["@boot <words...>"])
    assert game.do("Bob", "@boot Carol") == ("done", None)
    assert game.heard() == {"Bob": ["His own."]}
    # Once no real verb matches, the missing-grant hint returns.
    db.remove_verb(bob, "boot")
    assert game.do("Bob", "@remove-feature kit") == ("done", None)
    db.remove_verb(start, "boot")
    db.set_verb(decoy, "decoy", commands=[])
    game.heard()
    # A carried unadded feature kit takes priority for hints over the missing-grant hint.
    kit_says = f"{NO_COMMAND} Your kit has a @boot command. Add it as a feature to use it: @add-feature kit."
    assert game.do("Bob", "@boot Carol") == ("failed", kit_says)
    db.remove_verb(kit, "boot")
    assert game.do("Bob", "@boot Carol") == ("failed", lacking("@boot"))
    game.heard()
    walls = "def huh(line):\n    fail('The walls do not answer.')\n"
    db.add_verb(start, "huh", walls, owner=WIZARD, perms="rx")
    said = lacking("@boot").replace(NO_COMMAND, "The walls do not answer.")
    assert game.do("Bob", "@boot Carol") == ("failed", said)
    assert game.heard() == {"Bob": [said]}
