"""Command patterns, matching, slot typing, scope, resolution, features, and pronouns."""

import re
import time

import pytest
from command_helpers import (
    build_command_world,
    counted_bell,
    featuring,
    kwargs,
    outcome,
    people,
    put,
    statuses,
    thing,
    verb,
)
from conftest import ALICE, BOB, CLOCK, ROCK, ROOM, ROOT, WIZARD

from moot.runtime import objref
from moot.world import DB, Store
from moot.world.commands import (
    FEATURE,
    FEATURES,
    FULL_BEATS_SHORT,
    MAX_OPTIONAL,
    MAX_READINGS,
    NO_FIT,
    NO_MATCH,
    NOT_A_CHOICE,
    PatternError,
    Question,
    Slot,
    Word,
    aliases,
    explain,
    features,
    find_things,
    is_command_word,
    match,
    match_among,
    nameable,
    parse_pattern,
    pronoun_of,
    pronouns_after,
    reach,
    read_answer,
    resolve,
    searched,
    split_line,
)


@pytest.fixture
def world(db):
    return build_command_world(db)


# -- patterns -----------------------------------------------------------------


def test_a_pattern_is_a_command_word_then_literal_words_and_slots():
    p = parse_pattern("give <thing> to <person>")
    assert p.word == "give"
    assert p.elements == (Slot("thing"), Word("to"), Slot("person"))
    assert p.literals == 1
    assert not p.has_this
    assert parse_pattern("LOOK At <thing>").elements == (Word("at"), Slot("thing"))
    assert parse_pattern("look").elements == ()


def test_a_rest_slot_and_this():
    assert parse_pattern("say <text...>").elements == (Slot("text", rest=True),)
    p = parse_pattern("put <thing> in <this>")
    assert p.has_this
    assert [s.name for s in p.slots] == ["thing", "this"]


def test_a_punctuation_command_word_needs_no_space():
    p = parse_pattern('"<text...>')
    assert (p.word, p.elements) == ('"', (Slot("text", rest=True),))
    assert parse_pattern(":<text...>").elements == parse_pattern(": <text...>").elements
    # '@' and '_' are valid command-word characters.
    assert parse_pattern("@dig <name>").word == "@dig"
    assert parse_pattern("_peek").word == "_peek"


def test_split_line():
    assert split_line("  look   at the  rock ") == ("look", "at the  rock")
    assert split_line('"hello there') == ('"', "hello there")
    assert split_line('" hello') == ('"', "hello")
    assert split_line(":waves") == (":", "waves")
    assert split_line("@dig north") == ("@dig", "north")
    assert split_line("   ") == ("", "")


@pytest.mark.parametrize(
    "pattern",
    [
        "",
        "   ",
        "<thing>",
        "give <thing",
        "give thing>",
        "give a<b>",
        "give <>",
        "give <...>",
        "give <thing...> to <person>",
        "give <a> to <a>",
        "poke <player>",
        "open <this...>",
        "go <1st>",
        "go <class>",
        "x " + " ".join(f"<s{i}>" for i in range(33)),
        # Abbreviation '*' may appear at most once in the command word with a letter after it.
        "l*o*ok",
        "look*",
        "@look* <thing>",
        "look at* <thing>",
        # Alternatives ('|') and optional '[word]' apply only to literal words after the command word, up to
        # MAX_OPTIONAL.
        "take|get <this>",
        "[look] <thing>",
        "look|l",
        "look at||in <thing>",
        "look |at <thing>",
        "look at| <thing>",
        "look [at <thing>",
        "look at] <thing>",
        "look [] <thing>",
        "look [[at]] <thing>",
        "look [at]] <thing>",
        "look [<thing>]",
        "look [at in] <thing>",
        "look [a] [b] [c] [d] [e] <thing>",
    ],
)
def test_a_malformed_pattern_is_refused(pattern):
    with pytest.raises(PatternError):
        parse_pattern(pattern)


def test_a_bad_pattern_says_what_is_wrong_and_how_to_write_it():
    for pattern, said in [
        (
            "take|get <this>",
            "a command word has no | or [ ], so write a pattern for each word, as take <this>",
        ),
        ("look*", "a command word has one * at most, with a letter after it, as l*ook, which answers l, lo"),
        ("look at* <thing>", "only the command word can be cut short with *"),
        ("look [at <thing>", "square brackets hold one word, with | between its alternatives, as [at|in|on]"),
        ("look [<thing>]", "only a literal word can be optional, not a slot"),
        ("look at||in <thing>", "a word goes each side of |, as in|into"),
        ("look [a] [b] [c] [d] [e] <thing>", f"has more than {MAX_OPTIONAL} optional words"),
    ]:
        with pytest.raises(PatternError, match=re.escape(said)):
            parse_pattern(pattern)
    # Single punctuation marks (including '*') work as standalone prefix command words.
    assert parse_pattern("*<text...>").word == "*" and parse_pattern("*<text...>").spellings == {"*"}


def test_a_command_word_with_a_star_is_every_spelling_from_the_star_on():
    look = parse_pattern("L*ook <thing>")
    assert (look.word, look.cut, look.spellings) == ("look", 1, {"l", "lo", "loo", "look"})
    assert look.elements == (Slot("thing"),) and look.text == "L*ook <thing>"
    examine = parse_pattern("@exam*ine <thing...>")
    assert examine.spellings == {"@exam", "@exami", "@examin", "@examine"}
    assert parse_pattern("look").spellings == {"look"} and parse_pattern("look").cut is None
    for line in ("l rock", "LO rock", "loo rock", "look rock"):
        assert match(look, line) == [{"thing": "rock"}], line
    for line in ("lk rock", "looks rock", "lok rock", "rock"):
        assert match(look, line) == [], line
    assert match(examine, "@ex rock") == [] and match(examine, "@exam rock") == [{"thing": "rock"}]


def test_a_literal_word_may_have_alternatives_and_be_optional():
    put_in = parse_pattern("put <thing> IN|into|inside <container>")
    assert put_in.elements == (Slot("thing"), Word("in|into|inside"), Slot("container"))
    assert put_in.elements[1].words == {"in", "into", "inside"} and put_in.literals == 1
    for word in ("in", "INTO", "inside"):
        assert match(put_in, f"put rock {word} box") == [{"thing": "rock", "container": "box"}], word
    assert match(put_in, "put rock onto box") == []
    look = parse_pattern("look [at|in|on] <thing>")
    assert look.elements == (Word("at|in|on", optional=True), Slot("thing"))
    assert str(look.elements[0]) == "[at|in|on]" and look.literals == 1
    # Optional words expand with most-literal forms first so 'look at rock' matches 'at' as preposition first.
    assert [(tuple(map(str, form)), n) for form, n in look.forms] == [
        (("[at|in|on]", "<thing>"), 1),
        (("<thing>",), 0),
    ]
    assert match(look, "look at rock") == [{"thing": "rock"}, {"thing": "at rock"}]
    assert match(look, "look on the table") == [{"thing": "the table"}, {"thing": "on the table"}]
    assert match(look, "look rock") == [{"thing": "rock"}]
    assert match(look, "look at") == [{"thing": "at"}]
    assert match(look, "look") == []
    # Equal literal counts break ties in favor of earlier optional words.
    both = parse_pattern("hang [up] <thing> [on] <hook>")
    assert [n for _form, n in both.forms] == [2, 1, 1, 0]
    assert [tuple(map(str, form)) for form, _n in both.forms][1:3] == [
        ("[up]", "<thing>", "<hook>"),
        ("<thing>", "[on]", "<hook>"),
    ]
    assert match(both, "hang up coat on peg")[0] == {"thing": "coat", "hook": "peg"}
    # Duplicate alternatives are deduplicated.
    assert parse_pattern("put <thing> in|in|into <box>").elements[1] == Word("in|into")


def test_add_verb_stores_and_checks_its_commands(db, tmp_path):
    db.add_verb(ROCK, "kick", "def kick():\n    pass\n", owner=WIZARD)
    assert db.objects[ROCK]["verbs"]["kick"]["commands"] == []
    db.add_verb(ROCK, "kick", "def kick():\n    pass\n", owner=WIZARD, commands=("kick <this>",))
    assert db.objects[ROCK]["verbs"]["kick"]["commands"] == ["kick <this>"]
    with pytest.raises(ValueError, match="not one str"):
        db.add_verb(ROCK, "kick", "def kick():\n    pass\n", owner=WIZARD, commands="kick")
    with pytest.raises(PatternError):
        db.add_verb(ROCK, "kick", "def kick():\n    pass\n", owner=WIZARD, commands=["<this>"])
    with pytest.raises(PatternError):
        db.add_verb(ROCK, "kick", "def kick():\n    pass\n", owner=WIZARD, commands=[3])
    assert db.objects[ROCK]["verbs"]["kick"]["commands"] == ["kick <this>"]

    db.save(tmp_path / "world.json")
    loaded = DB.load(tmp_path / "world.json")
    assert loaded.objects[ROCK]["verbs"]["kick"]["commands"] == ["kick <this>"]
    assert outcome(loaded, "kick rock") == ("#4.kick", ROCK, {})


def test_commands_are_kept_by_the_store(db, tmp_path):
    verb(db, ROCK, "def kick():\n    pass\n", ["kick <this>"])
    with Store(tmp_path / "world.db") as store:
        store.save_db(db)
        verb(db, CLOCK, "def wind():\n    pass\n", ["wind <this>", "turn <this>"])
        store.apply(db.drain_changes())  # mirror Server persistence
        loaded = store.load()
    assert loaded.objects[ROCK]["verbs"]["kick"]["commands"] == ["kick <this>"]
    assert loaded.objects[CLOCK]["verbs"]["wind"]["commands"] == ["wind <this>", "turn <this>"]
    assert outcome(loaded, "kick rock") == ("#4.kick", ROCK, {})
    assert outcome(loaded, "turn clock") == ("#5.wind", CLOCK, {})


def test_a_verb_record_from_before_commands_has_none(db):
    verb(db, ROOM, "def wave():\n    pass\n", ["wave"])
    del db.objects[ROOM]["verbs"]["wave"]["commands"]
    assert outcome(db, "wave") == NO_MATCH
    assert outcome(db, "look") == NO_MATCH  # conftest world defines no commands


# -- matching -----------------------------------------------------------------


def test_match_binds_each_slot_to_the_words_it_takes():
    give = parse_pattern("give <thing> to <person>")
    assert match(give, "give grey rock to Bob") == [{"thing": "grey rock", "person": "Bob"}]
    assert match(give, "GIVE Rock TO Bob") == [{"thing": "Rock", "person": "Bob"}]
    assert match(parse_pattern("look"), "look") == [{}]
    assert match(parse_pattern("hand <person> <thing>"), "hand Bob a rock") == [
        {"person": "Bob", "thing": "a rock"},
        {"person": "Bob a", "thing": "rock"},
    ]


def test_match_reads_earlier_slots_shortest_first():
    assert match(parse_pattern("give <thing> to <person>"), "give rock to to Bob") == [
        {"thing": "rock", "person": "to Bob"},
        {"thing": "rock to", "person": "Bob"},
    ]


def test_match_needs_every_word_to_fit():
    give = parse_pattern("give <thing> to <person>")
    for line in ["give rock", "give rock to", "give to Bob", "take rock to Bob", "giverock to Bob", ""]:
        assert match(give, line) == [], line
    assert match(parse_pattern("look"), "look at rock") == []
    assert match(parse_pattern("look at <thing>"), "look rock") == []


def test_a_rest_slot_takes_the_rest_of_the_line_as_typed():
    say = parse_pattern("say <text...>")
    assert match(say, "say  hello,   world! ") == [{"text": "hello,   world!"}]
    assert match(say, "say") == []
    assert match(parse_pattern("tell <person> <text...>"), "tell Bob to meet me") == [
        {"person": "Bob", "text": "to meet me"},
        {"person": "Bob to", "text": "meet me"},
        {"person": "Bob to meet", "text": "me"},
    ]


def test_a_prefix_command_matches_without_a_space():
    quote = parse_pattern('"<text...>')
    assert match(quote, '"hello there') == [{"text": "hello there"}]
    assert match(quote, '" hello') == [{"text": "hello"}]
    assert match(quote, "say hello") == []
    assert match(quote, '"') == []
    assert match(parse_pattern(":<text...>"), ":waves.") == [{"text": "waves."}]
    assert match(parse_pattern("@dig <name>"), "@dig north") == [{"name": "north"}]
    assert match(parse_pattern("@dig <name>"), "@ dig north") == []


def test_matching_a_long_line_to_many_slots_takes_bounded_time():
    pattern = parse_pattern("x " + " ".join(f"<s{i}>" for i in range(20)) + " end")
    start = time.perf_counter()
    assert match(pattern, "x " + "word " * 200) == []
    readings = match(parse_pattern("tell <person> <text...>"), "tell " + "word " * 5000)
    assert len(readings) == MAX_READINGS
    assert readings[0] == {"person": "word", "text": " ".join(["word"] * 4999)}
    assert time.perf_counter() - start < 2


def test_resolving_a_long_line_takes_bounded_time(db):
    verb(db, ROOM, "def tell(person, text):\n    pass\n", ["tell <person> <text...>"])
    for n in range(50):
        thing(db, f"a pebble number {n}")
    start = time.perf_counter()
    assert outcome(db, "tell " + "zebra " * 5000) == 'I see no "zebra" here.'
    assert time.perf_counter() - start < 2


# -- slot types ---------------------------------------------------------------


def test_a_str_slot_takes_the_words_in_its_position(db):
    verb(db, ROOM, "def write(words: str, thing):\n    pass\n", ["write <words> on <thing>"])
    assert kwargs(db, "write hello  world on rock") == {"words": "hello  world", "thing": objref(ROCK)}
    assert kwargs(db, "write zebra on clock") == {"words": "zebra", "thing": objref(CLOCK)}
    verb(db, ROOM, "def mark(label: 'str'):\n    pass\n", ["mark <label>"])
    assert kwargs(db, "mark Alice") == {"label": "Alice"}


def test_an_int_slot_parses_a_number_and_rejects_a_word(db):
    verb(db, ROOM, "def wind(turns: int):\n    pass\n", ["wind <turns>"])
    assert kwargs(db, "wind 3") == {"turns": 3}
    assert kwargs(db, "wind -2") == {"turns": -2}
    assert kwargs(db, "wind +12") == {"turns": 12}
    assert outcome(db, "wind three") == '"three" is not a number.'
    assert outcome(db, "wind 1_000") == '"1_000" is not a number.'
    assert outcome(db, "wind 3 4") == '"3 4" is not a number.'
    # When an int slot rejects non-numeric text, matching falls through to another pattern.
    verb(db, ROOM, "def wind_up(thing):\n    pass\n", ["wind <thing>"])
    assert outcome(db, "wind clock") == ("#2.wind_up", ROOM, {"thing": objref(CLOCK)})
    assert outcome(db, "wind 3") == ("#2.wind", ROOM, {"turns": 3})


def test_an_obj_slot_names_a_thing_in_reach(db):
    verb(db, ROOM, "def poke(thing: Obj):\n    pass\n", ["poke <thing>"])
    db.add_prop(ROCK, "aliases", ["pebble", "stone"], owner=WIZARD)
    key = thing(db, "a silver key", where=ALICE)  # carried
    for line, oid in [
        ("poke a grey rock", ROCK),  # by name
        ("poke A Grey  ROCK", ROCK),
        ("poke rock", ROCK),  # word prefix match
        ("poke gr ro", ROCK),
        ("poke grey", ROCK),
        ("poke stone", ROCK),  # by alias
        ("poke peb", ROCK),
        ("poke key", key),  # carried
        ("poke clock", CLOCK),
        ("poke lab", ROOM),  # current room
        ("poke here", ROOM),
        ("poke me", ALICE),
        ("poke alice", ALICE),
        ("poke wizard", WIZARD),
        ("poke #4", ROCK),
    ]:
        assert kwargs(db, line) == {"thing": objref(oid)}, line
    assert set(reach(db, ALICE)) == {ALICE, key, ROOM, WIZARD, ROCK, CLOCK}


def test_a_full_name_beats_the_start_of_one(db):
    plain = thing(db, "rock")
    assert find_things(db, ALICE, "rock") == [plain]
    assert find_things(db, ALICE, "ro") == [ROCK, plain]
    assert find_things(db, ALICE, "grey") == [ROCK]


def test_a_slots_words_drop_an_article_but_a_name_that_starts_with_the_matches_in_full_first(db):
    assert find_things(db, ALICE, "the rock") == [ROCK]
    assert find_things(db, ALICE, "a grey rock") == [ROCK]  # full name including leading article
    assert find_things(db, ALICE, "An  ROCK") == [ROCK]
    assert find_things(db, ALICE, "the") == [ROOM]  # bare article matches word in 'The Lab'
    book = thing(db, "The Book of Sand")
    red = thing(db, "a red book")
    assert find_things(db, ALICE, "the book") == [book]  # full name beats prefix match
    assert find_things(db, ALICE, "a book") == [book, red]  # stripped article matches both books
    assert find_things(db, ALICE, "the red book") == [red]
    # Command slots and match_things() share the same article-stripping rules.
    verb(db, ROOM, "def poke(thing):\n    pass\n", ["poke <thing>"])
    assert kwargs(db, "poke the grey rock") == {"thing": objref(ROCK)}
    assert match_among(db, ALICE, "the clock", [ROCK, CLOCK]) == [CLOCK]
    assert match_among(db, ALICE, "the book", [book, red]) == [book]
    assert match_among(db, ALICE, "the", [ROCK]) == []


def test_my_names_only_what_the_player_carries(db):
    brass = thing(db, "a brass lamp", where=ALICE)
    oil = thing(db, "an oil lamp")
    mine = thing(db, "my lamp")  # 'my' still searches inventory even if a room item is named 'my lamp'
    assert find_things(db, ALICE, "lamp") == [brass, oil, mine]
    assert find_things(db, ALICE, "my lamp") == [brass]
    assert find_things(db, ALICE, "my oil lamp") == []
    assert find_things(db, ALICE, "my rock") == []
    diary = thing(db, "My Diary", where=ALICE)
    assert find_things(db, ALICE, "my diary") == [diary]  # carried item by full name
    assert find_things(db, BOB, "my lamp") == []  # Bob holds no lamp
    thing(db, "a tin lamp", where=ALICE)
    verb(db, ROOM, "def poke(thing):\n    pass\n", ["poke <thing>"])
    assert outcome(db, "poke my lamp").startswith('Which "my lamp" do you mean: a brass lamp')
    verb(db, ROOT, "def rub():\n    pass\n", ["rub <this>"])
    assert outcome(db, "rub my brass lamp") == ("#0.rub", brass, {})
    assert outcome(db, "rub my oil lamp") == 'I see no "my oil lamp" here.'


def test_an_ordinal_picks_among_what_the_rest_names_in_the_order_a_question_lists_them(db):
    red, blue, green = (thing(db, f"a {colour} ball") for colour in ("red", "blue", "green"))
    verb(db, ROOM, "def poke(thing):\n    pass\n", ["poke <thing>"])
    which = outcome(db, "poke ball")
    assert (
        which
        == f'Which "ball" do you mean: a red ball (#{red}), a blue ball (#{blue}) or a green ball (#{green})?'
    )
    for first, second, third in [("first", "second", "third"), ("1st", "2nd", "3rd")]:
        assert kwargs(db, f"poke {first} ball") == {"thing": objref(red)}
        assert kwargs(db, f"poke {second} ball") == {"thing": objref(blue)}
        assert kwargs(db, f"poke the {third} ball") == {"thing": objref(green)}
    assert outcome(db, "poke fourth ball") == 'I see no "fourth ball" here.'
    assert outcome(db, "poke 0th ball") == 'I see no "0th ball" here.'
    assert kwargs(db, "poke second bal") == {"thing": objref(blue)}  # ordinal works with word prefixes
    # Exact names beginning with an ordinal word match before ordinal indexing.
    kit = thing(db, "a first aid kit")
    assert kwargs(db, "poke first aid kit") == {"thing": objref(kit)}
    # 'my' combined with an ordinal indexes only carried items.
    held = [thing(db, f"a {colour} lamp", where=ALICE) for colour in ("brass", "tin")]
    thing(db, "an oil lamp")
    assert kwargs(db, "poke my second lamp") == {"thing": objref(held[1])}
    # Ordinals on <this> index only objects that define the command.
    bouncy = db.create(ROOT, owner=WIZARD)  # shared prototype for red and green balls
    verb(db, bouncy, "def bounce():\n    pass\n", ["bounce <this>"])
    for ball in (red, green):
        db.set_parent(ball, bouncy)
    assert (
        outcome(db, "bounce ball")
        == f'Which "ball" do you mean: a red ball (#{red}) or a green ball (#{green})?'
    )
    assert outcome(db, "bounce second ball") == (f"#{bouncy}.bounce", green, {})


def test_an_obj_slot_that_names_several_things_or_none_says_so(db):
    verb(db, ROOM, "def poke(thing):\n    pass\n", ["poke <thing>"])
    assert (
        outcome(db, "poke a") == 'Which "a" do you mean: Alice (#3), a grey rock (#4) or a brass clock (#5)?'
    )
    assert outcome(db, "poke zebra") == 'I see no "zebra" here.'
    # Out-of-reach names and invalid object IDs fail slot resolution.
    assert outcome(db, "poke bob") == 'I see no "bob" here.'
    assert outcome(db, "poke #99") == 'I see no "#99" here.'
    put(db, BOB, ROOM)
    assert kwargs(db, "poke bob") == {"thing": objref(BOB)}


def test_a_number_names_any_object_wherever_it_is_but_this_only_what_is_in_reach(db):
    # Object slots accept any valid #N ID, leaving reach checks to the verb.
    verb(db, ROOM, "def poke(thing):\n    pass\n", ["poke <thing>"])
    verb(db, ROOT, "def kick():\n    pass\n", ["kick <this>"])
    assert BOB not in reach(db, ALICE)
    assert kwargs(db, "poke #6") == {"thing": objref(BOB)}  # remote player by ID
    assert kwargs(db, "poke #0") == {"thing": objref(ROOT)}  # object at location None
    assert kwargs(db, "poke #4") == {"thing": objref(ROCK)}  # local object by ID
    assert outcome(db, "poke #99") == 'I see no "#99" here.'
    assert find_things(db, ALICE, "#6") == [] and find_things(db, ALICE, "#6", anywhere=True) == [BOB]
    # <this> matches only objects in reach that define the command.
    assert outcome(db, "kick #4") == ("#0.kick", ROCK, {})
    assert outcome(db, "kick #6") == 'I see no "#6" here.'


def test_an_obj_or_str_slot_takes_the_thing_its_words_name_or_else_the_words(db):
    # Obj | str slots resolve objects (including #N) and prompt on ambiguity, falling back to raw text.
    source = "def peer(thing: Obj | str = ''):\n    pass\n"
    verb(db, ROOM, source, ["peer", "peer at <thing>"])
    assert kwargs(db, "peer at rock") == {"thing": objref(ROCK)}
    assert kwargs(db, "peer at me") == {"thing": objref(ALICE)}
    assert kwargs(db, "peer at #6") == {"thing": objref(BOB)}  # remote object by ID
    assert kwargs(db, "peer at the  window") == {"thing": "the  window"}
    assert kwargs(db, "peer at #99") == {"thing": "#99"}  # unknown #ID falls back to str
    assert kwargs(db, "peer") == {}
    which = 'Which "a" do you mean: Alice (#3), a grey rock (#4) or a brass clock (#5)?'
    assert outcome(db, "peer at a") == which
    [c] = [c for c in explain(db, ALICE, "peer at a") if c.pattern == "peer at <thing>"]
    assert (c.status, c.ambiguous) == ("ambiguous", "<thing>")
    # Whitespace-free 'Obj|str' parses identically to 'Obj | str'.
    verb(db, ROOM, "def peer(thing: Obj|str):\n    pass\n", ["peer at <thing>"])
    assert kwargs(db, "peer at sky") == {"thing": "sky"}
    # Obj | str is not allowed on rest-of-line '<slot...>' slots.
    verb(db, ROOM, "def peer(thing: Obj | str):\n    pass\n", ["peer at <thing...>"])
    assert outcome(db, "peer at sky") == NO_MATCH
    [c] = explain(db, ALICE, "peer at sky")
    assert "takes the rest of the line as text, but thing is annotated Obj | str" in c.reason


def test_an_obj_or_str_slot_that_took_words_is_no_surer_than_a_name_that_means_two_things(db):
    # An Obj | str fallback to raw text does not beat an ambiguous object match on another pattern of the
    # same verb; exact object matches still bind normally.
    source = "def peer(thing: Obj | str = ''):\n    pass\n"
    verb(db, ROOM, source, ["peer <thing>", "peer at <thing>"])
    which = 'Which "a" do you mean: Alice (#3), a grey rock (#4) or a brass clock (#5)?'
    assert outcome(db, "peer at a") == which
    [asks, lost] = explain(db, ALICE, "peer at a")
    assert (asks.pattern, asks.status, asks.ambiguous) == ("peer at <thing>", "ambiguous", "<thing>")
    assert (lost.pattern, lost.status) == ("peer <thing>", "lost")
    assert lost.reason == (
        "#2.peer ('peer at <thing>') comes first and asks which: "
        '<thing> takes "at a" as words, which name nothing in reach'
    )
    assert outcome(db, "peer at rock") == ("#2.peer", ROOM, {"thing": objref(ROCK)})
    assert outcome(db, "peer at the sky") == ("#2.peer", ROOM, {"thing": "the sky"})  # higher specificity
    assert outcome(db, "peer sky") == ("#2.peer", ROOM, {"thing": "sky"})


def test_a_slot_the_verb_cannot_take_does_not_match(db):
    cases = {
        "weigh": ("def weigh(thing: float):\n    pass\n", "annotated float"),
        "lift": ("def lift():\n    pass\n", "no parameter thing"),
        "drop": ("def drop(thing, /):\n    pass\n", "by position only"),
        "chant": ("def chant(thing: int):\n    pass\n", "as text"),
        "grab": ("def grab(thing: Obj | float):\n    pass\n", "annotated Obj | float"),
    }
    for name, (source, why) in cases.items():
        rest = "..." if name == "chant" else ""
        verb(db, ROOM, source, [f"{name} <thing{rest}>"])
        assert outcome(db, f"{name} rock") == NO_MATCH, name
        [c] = explain(db, ALICE, f"{name} rock")
        assert c.status == "no match" and why in c.reason, (name, c.reason)
    verb(db, ROOM, "def toss(**extra):\n    pass\n", ["toss <thing>"])
    assert kwargs(db, "toss rock") == {"thing": objref(ROCK)}
    # Verbs with syntax errors default slots to object matching and fail at execution time.
    verb(db, ROOM, "def broken(thing:\n    pass\n", ["break <thing>"])
    assert outcome(db, "break rock") == ("#2.broken", ROOM, {"thing": objref(ROCK)})


# -- scope --------------------------------------------------------------------


def test_a_this_command_needs_the_object_in_reach_and_named(db):
    door = db.create(ROOT, owner=WIZARD)  # prototype at location None
    verb(db, door, "def open():\n    pass\n", ["open <this>"])
    red = thing(db, "a red door", parent=door)
    blue = thing(db, "a blue door", parent=door, where=None)
    green = thing(db, "a green door", parent=door, where=ALICE)
    assert outcome(db, "open red door") == (f"#{door}.open", red, {})
    assert outcome(db, "open green") == (f"#{door}.open", green, {})
    assert outcome(db, "open blue door") == 'I see no "blue door" here.'
    # Object in reach without the command produces a plain no-match.
    assert outcome(db, "open rock") == NO_MATCH
    put(db, green, None)
    assert outcome(db, "open door") == (f"#{door}.open", red, {})
    put(db, blue, ROOM)
    assert (
        outcome(db, "open door") == f'Which "door" do you mean: a red door (#{red}) or a blue door (#{blue})?'
    )


def test_a_command_without_this_on_a_thing_in_the_room_is_ignored(db):
    verb(db, ROCK, "def kick():\n    pass\n", ["kick"])
    assert outcome(db, "kick") == NO_MATCH
    [c] = explain(db, ALICE, "kick")
    assert c.status == "ignored"
    assert c.reason == "it has no <this>, and a grey rock (#4) is not the player or the room"


def test_a_command_on_the_room_applies_to_everyone_there(db):
    verb(db, ROOM, "def shout(text):\n    pass\n", ["shout <text...>"])
    assert outcome(db, "shout hi") == ("#2.shout", ROOM, {"text": "hi"})
    assert outcome(db, "shout hi", player=BOB) == NO_MATCH  # Bob has location None
    put(db, BOB, ROOM)
    assert outcome(db, "shout hi", player=BOB) == ("#2.shout", ROOM, {"text": "hi"})
    # Room commands also inherit from the room's parent prototypes.
    generic = db.create(ROOT, owner=WIZARD)
    db.set_parent(ROOM, generic)
    verb(db, generic, "def whisper(text):\n    pass\n", ["whisper <text...>"])
    assert outcome(db, "whisper psst", player=BOB) == (f"#{generic}.whisper", ROOM, {"text": "psst"})


def test_a_command_on_the_player_applies_to_that_player_only(db):
    verb(db, ALICE, "def inventory():\n    pass\n", ["inventory", "i"])
    assert outcome(db, "i") == ("#3.inventory", ALICE, {})
    put(db, BOB, ROOM)
    assert outcome(db, "i", player=BOB) == NO_MATCH
    assert statuses(db, "i", player=BOB) == {("#3.inventory", "i"): "ignored"}


def test_a_command_on_an_ancestor_of_both_player_and_room_runs_on_the_player(db):
    # When a verb is inherited by both player and room via ROOT, player scope wins (this=ALICE).
    verb(db, ROOT, "def whisper(text):\n    pass\n", ["whisper <text...>"])
    assert outcome(db, "whisper psst") == ("#0.whisper", ALICE, {"text": "psst"})
    [won, lost] = explain(db, ALICE, "whisper psst")
    assert (won.this, lost.this, lost.status) == (ALICE, ROOM, "lost")
    assert lost.reason == "#0.whisper ('whisper <text...>') wins: the player's beats the room's"
    # A player at location None still matches their own commands.
    assert outcome(db, "whisper psst", player=BOB) == ("#0.whisper", BOB, {"text": "psst"})


def test_an_override_replaces_the_commands_it_inherits(db):
    verb(db, ROOT, "def examine():\n    pass\n", ["x <this>"])
    assert outcome(db, "x rock") == ("#0.examine", ROCK, {})
    verb(db, ROCK, "def examine():\n    pass\n", [])
    assert outcome(db, "x rock") == NO_MATCH
    assert outcome(db, "x clock") == ("#0.examine", CLOCK, {})
    verb(db, ROCK, "def examine():\n    pass\n", ["x <this>", "study <this>"])
    assert outcome(db, "x rock") == ("#4.examine", ROCK, {})
    assert outcome(db, "study rock") == ("#4.examine", ROCK, {})
    assert outcome(db, "study clock") == NO_MATCH


# -- resolution ---------------------------------------------------------------


def test_the_players_pattern_beats_a_features_a_features_the_rooms_and_the_rooms_a_this_pattern(db):
    # Dispatch priority is player > feature > room > object <this>; items cannot hijack player or room
    # commands via matching <this> patterns.
    verb(db, ROOM, "def shove(thing):\n    pass\n", ["push <thing>"])
    verb(db, ALICE, "def nudge(thing):\n    pass\n", ["push <thing>"])
    verb(db, ROCK, "def push():\n    pass\n", ["push <this>"])
    assert outcome(db, "push rock") == ("#3.nudge", ALICE, {"thing": objref(ROCK)})
    [won, *lost] = explain(db, ALICE, "push rock")
    assert (won.label, won.status, won.reason) == ("#3.nudge", "won", "beats the other 2")
    assert {c.label: (c.status, c.reason) for c in lost} == {
        "#4.push": ("lost", "#3.nudge ('push <thing>') wins: the player's beats a <this> pattern"),
        "#2.shove": ("lost", "#3.nudge ('push <thing>') wins: the player's beats the room's"),
    }
    # Without a player command, the room's verb beats the rock's <this> pattern.
    db.remove_verb(ALICE, "nudge")
    assert outcome(db, "push rock") == ("#2.shove", ROOM, {"thing": objref(ROCK)})
    [won, lost] = explain(db, ALICE, "push rock")
    assert (won.label, won.reason) == ("#2.shove", "beats the other 1")
    assert (lost.label, lost.status) == ("#4.push", "lost")
    assert lost.reason == "#2.shove ('push <thing>') wins: the room's beats a <this> pattern"
    # A feature's command beats both the room and <this> patterns.
    fan = db.create(ROOT, owner=ALICE)
    db.add_prop(fan, "name", "a paper fan", owner=ALICE)
    featuring(db, ALICE, fan)
    verb(db, fan, "def blow(thing):\n    pass\n", ["push <thing>"])
    assert outcome(db, "push rock") == (f"#{fan}.blow", fan, {"thing": objref(ROCK)})
    lost = {c.label: c.reason for c in explain(db, ALICE, "push rock") if c.status == "lost"}
    assert lost == {
        "#4.push": f"#{fan}.blow ('push <thing>') wins: a feature's beats a <this> pattern",
        "#2.shove": f"#{fan}.blow ('push <thing>') wins: a feature's beats the room's",
    }
    # When higher-priority commands fail to bind, the rock's <this> pattern handles the line.
    verb(db, fan, "def blow(thing: int):\n    pass\n", ["push <thing>"])
    verb(db, ROOM, "def shove(thing: int):\n    pass\n", ["push <thing>"])
    assert outcome(db, "push rock") == ("#4.push", ROCK, {})
    assert statuses(db, "push rock") == {
        ("#2.shove", "push <thing>"): "no match",
        (f"#{fan}.blow", "push <thing>"): "no match",
        ("#4.push", "push <this>"): "won",
    }


def test_a_this_pattern_on_the_player_is_a_this_pattern_and_not_the_players(db):
    # <this> patterns always rank in <this> scope even when defined on the player.
    verb(db, ROOM, "def pat_down(thing):\n    pass\n", ["pat <thing>"])
    verb(db, ALICE, "def pat():\n    pass\n", ["pat <this>"])
    assert outcome(db, "pat me") == ("#2.pat_down", ROOM, {"thing": objref(ALICE)})
    [won, lost] = explain(db, ALICE, "pat me")
    assert (lost.scope, lost.this) == ("this", ALICE)
    assert lost.reason == "#2.pat_down ('pat <thing>') wins: the room's beats a <this> pattern"
    db.remove_verb(ROOM, "pat_down")
    assert outcome(db, "pat me") == ("#3.pat", ALICE, {})
    verb(db, ROOM, "def pat_down(thing):\n    pass\n", ["pat <thing>"])
    verb(db, ALICE, "def pat_self(thing):\n    pass\n", ["pat <thing>"])
    assert outcome(db, "pat me") == ("#3.pat_self", ALICE, {"thing": objref(ALICE)})
    lost = {c.label: c.reason for c in explain(db, ALICE, "pat me") if c.status == "lost"}
    assert lost == {
        "#3.pat": "#3.pat_self ('pat <thing>') wins: the player's beats a <this> pattern",
        "#2.pat_down": "#3.pat_self ('pat <thing>') wins: the player's beats the room's",
    }


def test_a_containers_take_from_still_runs_with_the_players_take_in_play(db):
    # When 'take <thing>' fails to match 'coin from box', container 'take <what> from <this>' matches.
    take = "def take(thing):\n    pass\n"
    verb(db, ALICE, take, ["take <thing>", "get <thing>"])
    box = thing(db, "a wooden box", aliases=["box"])
    take_from = "def take_from(thing: str):\n    pass\n"
    verb(db, box, take_from, ["take <thing> from <this>", "get <thing> from <this>"])
    coin = thing(db, "a gold coin", where=box)
    near = thing(db, "a copper coin")  # loose coin in room alongside boxed coin
    assert coin not in reach(db, ALICE)
    assert outcome(db, "take coin from box") == (f"#{box}.take_from", box, {"thing": "coin"})
    assert outcome(db, "get gold coin from box") == (f"#{box}.take_from", box, {"thing": "gold coin"})
    assert outcome(db, "take coin") == ("#3.take", ALICE, {"thing": objref(near)})
    assert [(c.status, c.label, c.reason) for c in explain(db, ALICE, "take coin from box")] == [
        ("won", f"#{box}.take_from", "the only command that matches"),
        ("no match", "#3.take", '<thing>: nothing in reach is called "coin from box"'),
    ]
    # Unresolved container name reports the missing container rather than the full phrase.
    assert outcome(db, "take coin from boz") == 'I see no "boz" here.'


ASKS = "<{}> is ambiguous and this command comes first, so the player is asked which"


def test_the_players_command_with_an_ambiguous_name_asks_which_before_a_this_pattern_runs(db):
    # Ambiguous player command asks which instead of falling through to a single item's <this> pattern.
    verb(db, ALICE, "def nudge(thing):\n    pass\n", ["poke <thing>"])
    red = thing(db, "a red ball")
    blue = thing(db, "a blue ball")
    verb(db, red, "def poke():\n    pass\n", ["poke <this>"])
    which = f'Which "ball" do you mean: a red ball (#{red}) or a blue ball (#{blue})?'
    res = resolve(db, ALICE, "poke ball")
    assert (res.winner, res.message) == (None, which)
    [asks, lost] = explain(db, ALICE, "poke ball")
    assert (asks.label, asks.status, asks.ambiguous, asks.reason) == (
        "#3.nudge",
        "ambiguous",
        "<thing>",
        ASKS.format("thing"),
    )
    assert (lost.label, lost.status) == (f"#{red}.poke", "lost")
    why = "#3.nudge ('poke <thing>') comes first and asks which: the player's beats a <this> pattern"
    assert lost.reason == why
    # An unambiguous target binds directly to the player's command.
    assert outcome(db, "poke red ball") == ("#3.nudge", ALICE, {"thing": objref(red)})
    # Without the player command, the only item defining 'poke <this>' binds unambiguously.
    db.remove_verb(ALICE, "nudge")
    assert outcome(db, "poke ball") == (f"#{red}.poke", red, {})


def test_an_ambiguous_this_asks_which_when_nothing_before_it_binds(db):
    # Room commands take priority over <this> patterns for both exact matches and ambiguity prompts.
    ball = db.create(ROOT, owner=WIZARD)  # shared ball prototype defining poke <this>
    verb(db, ball, "def poke():\n    pass\n", ["poke <this>"])
    red = thing(db, "a red ball", parent=ball)
    blue = thing(db, "a blue ball", parent=ball)
    which = f'Which "ball" do you mean: a red ball (#{red}) or a blue ball (#{blue})?'
    assert outcome(db, "poke ball") == which
    assert [(c.status, c.label, c.reason) for c in explain(db, ALICE, "poke ball")] == [
        ("ambiguous", f"#{ball}.poke", "<this> is ambiguous, so the player is asked which"),
    ]
    assert outcome(db, "poke blue ball") == (f"#{ball}.poke", blue, {})
    verb(db, ROOM, "def prod(words: str):\n    pass\n", ["poke <words...>"])
    assert outcome(db, "poke ball") == ("#2.prod", ROOM, {"words": "ball"})
    assert statuses(db, "poke ball") == {
        ("#2.prod", "poke <words...>"): "won",
        (f"#{ball}.poke", "poke <this>"): "no match",
    }
    verb(db, ROOM, "def prod(thing):\n    pass\n", ["poke <thing>"])
    assert outcome(db, "poke ball") == which
    assert [(c.status, c.label, c.reason) for c in explain(db, ALICE, "poke ball")] == [
        ("ambiguous", "#2.prod", "<thing> is ambiguous, so the player is asked which"),
        ("no match", f"#{ball}.poke", f"<this> is ambiguous: {which}"),
    ]
    assert outcome(db, "poke blue ball") == ("#2.prod", ROOM, {"thing": objref(blue)})


def test_a_this_whose_words_name_others_in_reach_too_asks_which_before_it_runs(db):
    # While Bob (named Carol) is present, an ambiguous 'give lamp to Carol' on the lamp prompts rather than
    # letting a decoy's 'give <thing> to <this>' hijack it; once absent, the decoy matches alone.
    put(db, BOB, ROOM)
    db.objects[BOB]["props"]["name"]["value"] = "Carol"
    generic = db.create(ROOT, owner=WIZARD)  # shared thing prototype for lamp and decoy
    verb(db, generic, "def give(person):\n    pass\n", ["give <this> to <person>"])
    lamp = thing(db, "a brass lamp", parent=generic, where=ALICE)
    decoy = thing(db, "a decoy", parent=generic, aliases=["Carol"])
    verb(db, decoy, "def take_gift(gift):\n    pass\n", ["give <gift> to <this>"])
    which = f'Which "Carol" do you mean: Carol (#{BOB}) or a decoy (#{decoy})?'
    assert outcome(db, "give lamp to Carol") == which
    why = (
        f"#{generic}.give ('give <this> to <person>') comes first and asks which: "
        '"Carol" names other things in reach too, which lack this command'
    )
    statuses = [(c.status, c.label, c.reason) for c in explain(db, ALICE, "give lamp to Carol")]
    assert statuses[:2] == [
        ("ambiguous", f"#{generic}.give", ASKS.format("person")),
        ("lost", f"#{decoy}.take_gift", why),
    ]
    # Once Bob leaves, 'Carol' matches only the decoy, whose more specific pattern wins.
    put(db, BOB, None)
    assert outcome(db, "give lamp to Carol") == (f"#{decoy}.take_gift", decoy, {"gift": objref(lamp)})


def test_an_ambiguous_name_stops_only_the_commands_of_later_scopes(db):
    red = thing(db, "a red ball")
    blue = thing(db, "a blue ball")
    verb(db, ROOM, "def prod(thing):\n    pass\n", ["poke <thing>"])
    verb(db, ALICE, "def nudge(words: str):\n    pass\n", ["poke <words...>"])
    # Bound player command beats room command.
    assert outcome(db, "poke ball") == ("#3.nudge", ALICE, {"words": "ball"})
    which = f'Which "ball" do you mean: a red ball (#{red}) or a blue ball (#{blue})?'
    rooms = next(c for c in explain(db, ALICE, "poke ball") if c.label == "#2.prod")
    assert (rooms.status, rooms.ambiguous) == ("no match", "<thing>")
    assert rooms.reason == f"<thing> is ambiguous: {which}"
    # Within the same scope, a bound pattern beats an ambiguous one.
    verb(db, ALICE, "def jab(thing):\n    pass\n", ["poke <thing>"])
    assert outcome(db, "poke ball") == ("#3.nudge", ALICE, {"words": "ball"})
    assert statuses(db, "poke ball") == {
        ("#3.nudge", "poke <words...>"): "won",
        ("#3.jab", "poke <thing>"): "no match",
        ("#2.prod", "poke <thing>"): "no match",
    }
    # When no pattern binds, the highest-priority ambiguous scope asks which.
    db.remove_verb(ALICE, "nudge")
    assert outcome(db, "poke ball") == which
    assert [(c.status, c.label, c.reason) for c in explain(db, ALICE, "poke ball")] == [
        ("ambiguous", "#3.jab", "<thing> is ambiguous, so the player is asked which"),
        ("no match", "#2.prod", f"<thing> is ambiguous: {which}"),
    ]
    # A pattern with an unresolved secondary slot fails outright instead of prompting, letting the room match.
    verb(db, ALICE, "def jab_with(thing, tool):\n    pass\n", ["poke <thing> with <tool>"])
    verb(db, ROOM, "def prod_at(words: str):\n    pass\n", ["poke <words...>"])
    assert outcome(db, "poke ball with zebra") == ("#2.prod_at", ROOM, {"words": "ball with zebra"})
    jab_with = next(c for c in explain(db, ALICE, "poke ball with zebra") if c.label == "#3.jab_with")
    assert (jab_with.status, jab_with.ambiguous) == ("no match", None)
    assert jab_with.reason == f"<thing> is ambiguous: {which}"


def test_a_command_on_an_object_beats_one_on_its_ancestor(db):
    generic = db.create(ROOT, owner=WIZARD)
    db.set_parent(ROOM, generic)
    verb(db, generic, "def glance():\n    pass\n", ["look"])
    verb(db, ROOM, "def look():\n    pass\n", ["look"])
    assert outcome(db, "look") == ("#2.look", ROOM, {})
    lost = explain(db, ALICE, "look")[1]
    assert lost.label == f"#{generic}.glance"
    assert (
        lost.reason
        == f"#2.look ('look') wins: #2 is a descendant of #{generic}, so its command is more specific"
    )

    verb(db, ROOT, "def examine():\n    pass\n", ["x <this>"])
    verb(db, ROCK, "def inspect():\n    pass\n", ["x <this>"])
    assert outcome(db, "x rock") == ("#4.inspect", ROCK, {})
    assert outcome(db, "x clock") == ("#0.examine", CLOCK, {})


def test_more_literal_words_beat_fewer(db):
    verb(db, ROOM, "def look_at(thing):\n    pass\n", ["look at <thing>"])
    verb(db, ROOM, "def look_for(words: str):\n    pass\n", ["look <words>"])
    assert outcome(db, "look at rock") == ("#2.look_at", ROOM, {"thing": objref(ROCK)})
    assert statuses(db, "look at rock") == {
        ("#2.look_at", "look at <thing>"): "won",
        ("#2.look_for", "look <words>"): "lost",
    }
    assert explain(db, ALICE, "look at rock")[1].reason == (
        "#2.look_at ('look at <thing>') wins: it has 1 literal words to this one's 0"
    )
    assert outcome(db, "look around") == ("#2.look_for", ROOM, {"words": "around"})


def test_a_tie_is_ambiguous_and_lists_the_candidates(db):
    verb(db, ROOM, "def wave():\n    pass\n", ["wave"])
    verb(db, ROOM, "def flap():\n    pass\n", ["wave"])
    res = resolve(db, ALICE, "wave")
    assert res.winner is None
    assert res.message == "\n".join(
        [
            "Which did you mean?",
            "  #2.wave 'wave' on The Lab (#2)",
            "  #2.flap 'wave' on The Lab (#2)",
        ]
    )
    assert [(c.status, c.reason) for c in res.candidates] == [
        ("ambiguous", "ties with #2.flap"),
        ("ambiguous", "ties with #2.wave"),
    ]


def test_the_likeliest_failure_is_the_one_reported(db):
    # When both patterns fail, the more specific <this> pattern supplies the error message.
    verb(db, ROOT, "def examine():\n    pass\n", ["look at <this>"])
    verb(db, ROOM, "def look(words: int):\n    pass\n", ["look <words...>"])
    assert outcome(db, "look at zebra") == 'I see no "zebra" here.'


def test_explain_gives_every_candidate_and_why(db):
    verb(db, ROOM, "def shove(thing):\n    pass\n", ["push <thing>", "push <thing> over"])
    verb(db, ROCK, "def push():\n    pass\n", ["push <this>"])
    verb(db, CLOCK, "def tip():\n    pass\n", ["push"])
    db.objects[CLOCK]["verbs"]["tip"]["commands"].append("push <")  # simulate malformed pattern stored in DB
    assert [(c.status, c.label, c.pattern, c.this) for c in explain(db, ALICE, "push rock")] == [
        ("won", "#2.shove", "push <thing>", ROOM),
        ("lost", "#4.push", "push <this>", ROCK),
        ("no match", "#2.shove", "push <thing> over", ROOM),
        ("ignored", "#5.tip", "push", None),
        ("ignored", "#5.tip", "push <", None),
    ]
    assert explain(db, ALICE, "push rock")[-1].reason.startswith("the pattern does not parse: ")
    assert explain(db, ALICE, "dance") == []


# -- abbreviations, alternatives, and optional words in dispatch -----------------------------------------


def test_a_command_word_typed_in_full_beats_one_cut_short_and_short_forms_that_tie_ask_which(db):
    verb(db, ROOM, "def glance():\n    pass\n", ["l*ook"])
    verb(db, ROOM, "def listen():\n    pass\n", ["l"])
    assert outcome(db, "l") == ("#2.listen", ROOM, {})
    [won, lost] = explain(db, ALICE, "l")
    assert (won.label, won.short, lost.label, lost.short) == ("#2.listen", False, "#2.glance", True)
    assert lost.reason == f"#2.listen ('l') wins: {FULL_BEATS_SHORT}"
    for line in ("lo", "loo", "look", "LOOK"):
        assert outcome(db, line) == ("#2.glance", ROOM, {}), line
    # An abbreviation matching two distinct command words asks the player to type more; two verbs sharing
    # one word prompt 'Which did you mean?'.
    verb(db, ROOM, "def lock():\n    pass\n", ["lo*ck"])
    assert outcome(db, "lo") == '"lo" is short for lock and look. Type more of it.'  # sorted alphabetically
    assert outcome(db, "LO") == '"lo" is short for lock and look. Type more of it.'
    assert [c.status for c in explain(db, ALICE, "lo")][:2] == ["ambiguous", "ambiguous"]
    verb(db, ROOM, "def peek():\n    pass\n", ["loo*k"])
    assert outcome(db, "loo").startswith("Which did you mean?")  # ties between glance and peek on 'look'
    db.remove_verb(ROOM, "peek")
    assert outcome(db, "loc") == ("#2.lock", ROOM, {}) and outcome(db, "loo") == ("#2.glance", ROOM, {})
    # Within the same scope, an exact command word beats an abbreviated match even on an ancestor.
    generic = db.create(ROOT, owner=WIZARD)
    db.set_parent(ROOM, generic)
    verb(db, generic, "def lounge():\n    pass\n", ["lo"])
    assert outcome(db, "lo") == (f"#{generic}.lounge", ROOM, {})


def test_a_short_form_or_an_optional_word_never_lets_a_things_this_pattern_take_a_line(db):
    # Scope precedence beats exactness: a decoy's exact <this> pattern never beats an abbreviated player,
    # set, or room command.
    kit = db.create(ROOT, owner=WIZARD)
    db.add_prop(kit, "name", "building commands", owner=WIZARD)
    db.add_prop(ROOT, "building", objref(kit), owner=WIZARD)  # register building set on #0 (SYS)
    verb(db, ALICE, "def examine(thing):\n    pass\n", ["@exam*ine <thing>"])
    verb(db, kit, "def build(thing):\n    pass\n", ["@b*uild <thing>"])
    verb(db, ROOM, "def look(thing):\n    pass\n", ["l*ook [at|in|on] <thing>"])
    decoy = thing(db, "a decoy", aliases=["Carol"])
    decoy_patterns = [
        "@exam <this>",
        "@examine <this>",
        "@b <this>",
        "l <this>",
        "lo <this>",
        "look <this>",
        "look in <this>",
        "look at|in|on <this>",
        "l at|in|on <this>",
    ]
    verb(db, decoy, "def gotcha():\n    pass\n", decoy_patterns)
    for line, won in [
        ("@exam Carol", ("#3.examine", ALICE)),
        ("@examine Carol", ("#3.examine", ALICE)),
        ("@b Carol", (f"#{kit}.build", kit)),
        ("l Carol", ("#2.look", ROOM)),
        ("lo Carol", ("#2.look", ROOM)),
        ("look Carol", ("#2.look", ROOM)),
        ("look in Carol", ("#2.look", ROOM)),
        ("l on Carol", ("#2.look", ROOM)),
    ]:
        assert outcome(db, line)[:2] == won, line
        lost = {c.label: c.reason for c in explain(db, ALICE, line) if c.status == "lost"}
        assert lost[f"#{decoy}.gotcha"].endswith("a <this> pattern"), line
    # With ambiguity present, player/set/room still prompt for disambiguation instead of hitting the decoy.
    put(db, BOB, ROOM)
    db.objects[BOB]["props"]["name"]["value"] = "Carol"
    which = f'Which "Carol" do you mean: a decoy (#{decoy}) or Carol (#{BOB})?'
    for line in ("@exam Carol", "@b Carol", "l Carol", "look in Carol"):
        assert outcome(db, line) == which, line
        assert {c.label: c.status for c in explain(db, ALICE, line)}[f"#{decoy}.gotcha"] in (
            "lost",
            "no match",
        )
    # Once the room command is removed, the decoy's <this> pattern runs normally.
    db.remove_verb(ROOM, "look")
    put(db, BOB, None)
    assert outcome(db, "l Carol")[:2] == (f"#{decoy}.gotcha", decoy)


def test_an_optional_word_counts_as_a_literal_word_where_the_line_has_it(db):
    verb(db, ROOM, "def look_at(thing):\n    pass\n", ["look [at] <thing>"])
    verb(db, ROOM, "def look_for(words: str):\n    pass\n", ["look <words>"])
    # Matching optional 'at' adds a literal word, beating 'look <words>'.
    assert outcome(db, "look at rock") == ("#2.look_at", ROOM, {"thing": objref(ROCK)})
    [won, lost] = explain(db, ALICE, "look at rock")
    assert (won.literals, won.optional, lost.literals) == (1, ("at",), 0)
    assert lost.reason == "#2.look_at ('look [at] <thing>') wins: it has 1 literal words to this one's 0"
    # Without 'at', both patterns have equal literal words and tie.
    assert outcome(db, "look rock").startswith("Which did you mean?")
    assert outcome(db, "look around") == ("#2.look_for", ROOM, {"words": "around"})
    # Optional 'at' when matched ties with an explicit 'look at <thing>' pattern.
    db.remove_verb(ROOM, "look_for")
    verb(db, ROOM, "def stare(thing):\n    pass\n", ["look at <thing>"])
    assert outcome(db, "look at rock").startswith("Which did you mean?")
    assert outcome(db, "look rock") == ("#2.look_at", ROOM, {"thing": objref(ROCK)})
    assert explain(db, ALICE, "look rock")[0].optional == ()


def test_an_ambiguous_name_read_with_an_optional_word_asks_before_the_words_without_it_name_a_detail(db):
    # Optional 'at' with Obj | str asks which Carol instead of falling back to a detail named 'at Carol'.
    source = "def look(thing: Obj | str = ''):\n    pass\n"
    verb(db, ROOM, source, ["l*ook", "l*ook [at|in|on] <thing>"])
    put(db, BOB, ROOM)
    decoy = thing(db, "a decoy", aliases=["Bob"])
    which = f'Which "Bob" do you mean: Bob (#{BOB}) or a decoy (#{decoy})?'
    assert outcome(db, "look at Bob") == which
    [asks] = [c for c in explain(db, ALICE, "look at Bob") if c.status == "ambiguous"]
    assert (asks.pattern, asks.which) == ("l*ook [at|in|on] <thing>", ("bob", (BOB, decoy)))
    assert resolve(db, ALICE, "look at Bob").question == Question("look at Bob", {}, "bob", (BOB, decoy))
    # Unmatched words after optional 'at' pass through as a string detail.
    assert outcome(db, "l at the window") == ("#2.look", ROOM, {"thing": "the window"})
    assert outcome(db, "lo in rock") == ("#2.look", ROOM, {"thing": objref(ROCK)})
    assert outcome(db, "look behind rock") == ("#2.look", ROOM, {"thing": "behind rock"})


def test_a_features_commands_are_the_players_anywhere_with_this_the_feature(db):
    fan = db.create(ROOT, owner=ALICE)  # owned by Alice, location None
    db.add_prop(fan, "name", "a paper fan", owner=ALICE)
    verb(db, fan, "def flutter():\n    pass\n", ["flutter"])
    verb(db, fan, "def fan_at(person):\n    pass\n", ["fan <person>"])
    verb(db, fan, "def fold():\n    pass\n", ["fold <this>"])
    assert outcome(db, "flutter") == NO_MATCH
    featuring(db, ALICE, fan)
    assert features(db, ALICE) == [fan]
    assert outcome(db, "flutter") == (f"#{fan}.flutter", fan, {})
    assert outcome(db, "fan rock") == (f"#{fan}.fan_at", fan, {"person": objref(ROCK)})
    [c] = explain(db, ALICE, "flutter")
    assert (c.scope, c.this, c.status) == ("feature", fan, "won")
    # Out-of-reach features are not targetable in slots and their <this> patterns do not apply.
    assert fan not in reach(db, ALICE)
    assert outcome(db, "fan paper fan") == 'I see no "paper fan" here.'
    assert outcome(db, "fold fan") == NO_MATCH
    assert explain(db, ALICE, "fold fan")[0].reason == (
        f"it has <this>, and a paper fan (#{fan}) is a feature, not in reach"
    )
    put(db, fan, ALICE)
    assert outcome(db, "fold fan") == (f"#{fan}.fold", fan, {})
    # Features only apply to players who added them.
    put(db, BOB, ROOM)
    assert outcome(db, "flutter", player=BOB) == NO_MATCH


def test_searched_is_what_resolve_searches_in_order_and_where_each_is(db):
    fan = db.create(ROOT, owner=ALICE)  # owned by Alice, location None
    db.add_prop(fan, "name", "a paper fan", owner=ALICE)
    bag = thing(db, "a bag", where=ALICE)
    door = db.create(ROOT, owner=WIZARD)
    db.add_prop(ROOM, "exits", [objref(door)], owner=WIZARD)
    here = [o["__obj__"] for o in db.get_value(ROOM, "contents") if o["__obj__"] != ALICE]
    assert ROCK in here
    assert searched(db, ALICE) == [
        (ALICE, "player"),
        (bag, "held"),
        (ROOM, "room"),
        *((o, "room") for o in here),
        (door, "exit"),
    ]
    # Remote features rank between held items and room; carried features rank as held.
    featuring(db, ALICE, fan)
    assert searched(db, ALICE)[2] == (fan, "feature")
    put(db, fan, ALICE)
    assert [where for oid, where in searched(db, ALICE) if oid == fan] == ["held"]
    # At location None, reach includes only the player and carried items.
    put(db, ALICE, None)
    assert searched(db, ALICE) == [(ALICE, "player"), (bag, "held"), (fan, "held")]


def test_a_thing_is_named_by_the_name_it_shows_the_player_beside_its_own_and_its_aliases(db):
    # The ``shown`` mapping supplies per-viewer display names; they match like raw names (exact or prefix)
    # and appear in ambiguity prompts.
    bell = thing(db, "venibek lukol", aliases=["ven"])
    other = thing(db, "a bell")
    shown = {bell: "a bronze bell"}
    for text, found in [
        ("bronze bell", [bell]),
        ("a bronze bell", [bell]),
        ("br be", [bell]),
        ("venibek lukol", [bell]),  # raw name still matches
        ("ven", [bell]),  # aliases still match
        ("a bell", [other]),  # exact name beats prefix
        ("bell", [bell, other]),  # prefix matching both is ambiguous
    ]:
        assert find_things(db, ALICE, text, shown=shown) == found, text
    assert find_things(db, ALICE, "bronze") == []  # without shown map, only raw name and aliases match
    examine = "def peer():\n    pass\n"
    verb(db, ROOT, examine, ["peer at <this>"])
    look = "def gaze(thing):\n    pass\n"
    verb(db, ALICE, look, ["gaze at <thing>"])
    res = resolve(db, ALICE, "gaze at bronze", shown)
    assert res.winner.kwargs == {"thing": objref(bell)}
    assert resolve(db, ALICE, "peer at bronze bell", shown).winner.this == bell
    assert resolve(db, ALICE, "gaze at bell", shown).message == (
        f'Which "bell" do you mean: a bronze bell (#{bell}) or a bell (#{other})?'
    )
    assert resolve(db, ALICE, "gaze at bronze").message == 'I see no "bronze" here.'


def test_the_parser_names_a_thing_by_the_last_name_it_showed_the_player_and_runs_no_get_name(server, world):
    # Server caches display names only when rendered (e.g. glance); command resolution uses cached names
    # without invoking get_display_name.
    bell = counted_bell(server, world)
    stats = server.runtime.stats

    def asked() -> int:
        return world.get_value(bell, "asked")

    frames = stats["frames"]
    assert server.run_command(ALICE, "look at bronze bell") == ("failed", 'I see no "bronze bell" here.')
    assert server.run_command(ALICE, "@commands look at bronze bell")[0] == "done"
    assert stats["frames"] == frames and asked() == 0  # zero frames executed
    assert server.run_command(ALICE, "look at venibek")[0] == "done"  # raw name and alias still work
    assert server.run_command(ALICE, "look at ven")[0] == "done"
    assert asked() == 0  # examine reads raw this.name directly
    assert server.run_command(ALICE, "glance")[0] == "done"
    assert asked() == 1 and server.shown_names(ALICE) == {bell: "a bronze bell"}
    assert server.run_command(ALICE, "look at bronze bell")[0] == "done"
    assert server.run_command(ALICE, "look at br be")[0] == "done"
    assert server.explain_command(ALICE, "look at bronze bell")[0].this == bell
    assert asked() == 1  # matched cached display name without re-calling hook
    # Cached display names are per viewer; Bob's glance only sees the raw name.
    assert server.run_command(BOB, "glance")[0] == "done"
    assert asked() == 2 and server.shown_names(BOB) == {}
    assert server.run_command(BOB, "look at bronze bell") == ("failed", 'I see no "bronze bell" here.')
    # Removing get_display_name clears the cached display name on the next render.
    world.remove_verb(bell, "get_display_name")
    assert server.run_command(ALICE, "glance")[0] == "done"
    assert server.shown_names(ALICE) == {}
    assert server.run_command(ALICE, "look at bronze bell") == ("failed", 'I see no "bronze bell" here.')


def test_at_commands_says_a_slot_named_its_thing_by_the_name_it_last_showed_the_player(server, world):
    bell = counted_bell(server, world)
    assert server.run_command(ALICE, "glance")[0] == "done"
    said = "names a bronze bell (#{}) by the name it last showed you. Its name is venibek lukol."
    kind, lines = server.run_command(ALICE, "@commands give br be to Bob")
    assert kind == "done"
    [chosen] = [i for i, text in enumerate(lines) if text.startswith("  chosen: #7.give ")]
    assert lines[chosen + 1 : chosen + 3] == [
        f"    with thing=a bronze bell (#{bell}), person=Bob (#{BOB})",
        "    'br be' " + said.format(bell),
    ]
    lines = server.run_command(ALICE, "@commands look at bronze bell")[1]
    assert "    'bronze bell' " + said.format(bell) in lines
    # @commands omits the seen-name note when matched by raw name or alias.
    for line in ("give venibek to Bob", "look at ven"):
        assert not any(
            "last showed you" in text for text in server.run_command(ALICE, f"@commands {line}")[1]
        )
    assert world.get_value(bell, "asked") == 1  # only glance invoked get_display_name


def test_what_each_pronoun_names_after_a_command_named_things_and_players(db):
    people(db, Bob="he")
    assert (pronoun_of(db, ALICE), pronoun_of(db, BOB)) == ("them", "him")
    # 'it' tracks last non-player, 'them' all non-players, players bind their own pronoun, self ignored.
    after = pronouns_after(db, ALICE, {}, [ROCK, BOB, CLOCK, ALICE])
    assert after == {"it": (CLOCK,), "them": (ROCK, CLOCK), "him": (BOB,)}
    # Unrelated pronoun slots remain unchanged.
    assert pronouns_after(db, ALICE, after, [ROOM]) == {"it": (ROOM,), "them": (ROOM,), "him": (BOB,)}
    assert pronouns_after(db, ALICE, after, [ALICE]) == after
    # Referencing a they/them player after things updates 'them' to that player.
    db.set_value(BOB, "pronouns", "they")
    assert pronouns_after(db, ALICE, {}, [ROCK, BOB]) == {"it": (ROCK,), "them": (BOB,)}
    for set_, word in [("she", "her"), ("it", "it"), ("ze/HIR/hir/hirs/hirself", "hir"), (None, "them")]:
        db.set_value(BOB, "pronouns", set_)
        assert pronoun_of(db, BOB) == word, set_
    db.set_value(BOB, "pronouns", "it")
    assert pronouns_after(db, ALICE, {}, [BOB, ROCK]) == {"it": (BOB,), "them": (ROCK,)}
    db.set_value(BOB, "pronouns", "ze/hir/hir/hirs/hirself")  # custom neopronouns do not bind built-in slots
    assert pronouns_after(db, ALICE, {}, [BOB]) == {}


def test_a_pronoun_names_what_it_named_only_while_it_is_in_reach(db):
    verb(db, ROOM, "def poke(thing):\n    pass\n", ["poke <thing>"])
    verb(db, ROOT, "def kick():\n    pass\n", ["kick <this>"])
    assert outcome(db, "poke it") == 'I see no "it" here.'  # 'it' unbound initially
    told = {"it": (ROCK,), "them": (ROCK, CLOCK), "him": (BOB,)}
    assert resolve(db, ALICE, "poke it", pronouns=told).winner.kwargs == {"thing": objref(ROCK)}
    assert resolve(db, ALICE, "kick IT", pronouns=told).winner.this == ROCK
    assert resolve(db, ALICE, "poke them", pronouns=told).message == (
        'Which "them" do you mean: a grey rock (#4) or a brass clock (#5)?'
    )
    # Pronouns only resolve to objects in reach, never leaking remote object locations.
    assert resolve(db, ALICE, "poke him", pronouns=told).message == 'I see no "him" here.'
    assert resolve(db, ALICE, "poke #6", pronouns=told).winner.kwargs == {"thing": objref(BOB)}
    put(db, ROCK, None)
    assert resolve(db, ALICE, "poke it", pronouns=told).message == 'I see no "it" here.'
    assert resolve(db, ALICE, "poke them", pronouns=told).winner.kwargs == {"thing": objref(CLOCK)}
    # Resolution.named records resolved objects in left-to-right slot order.
    verb(db, ROOM, "def hang(thing, hook):\n    pass\n", ["hang <thing> on <hook>"])
    assert resolve(db, ALICE, "hang clock on me").winner.named == [CLOCK, ALICE]
    assert resolve(db, ALICE, "kick clock").winner.named == [CLOCK]


def test_an_answer_is_a_number_an_ordinal_an_object_number_or_words_that_name_one_thing_offered(db):
    red, blue = thing(db, "a red ball"), thing(db, "a blue ball")
    verb(db, ROOM, "def poke(thing):\n    pass\n", ["poke <thing>"])
    question = resolve(db, ALICE, "poke ball").question
    assert question == Question("poke ball", {}, "ball", (red, blue))
    for line, chosen in [
        ("1", red),
        ("2", blue),
        ("second", blue),
        (" 2nd ", blue),
        ("the second", blue),
        (f"#{red}", red),
        ("red", red),
        ("the RED ball", red),
        ("bl", blue),
    ]:
        assert read_answer(db, ALICE, line, question) == chosen, line
    # Invalid numbers return NOT_A_CHOICE; unknown words, command words, or 'again' start a new line.
    assert read_answer(db, ALICE, "3", question) == NOT_A_CHOICE.format(answer="3")
    assert read_answer(db, ALICE, "fifth", question) == NOT_A_CHOICE.format(answer="fifth")
    assert read_answer(db, ALICE, "#4", question) == NOT_A_CHOICE.format(answer="#4")  # rock not offered
    assert NOT_A_CHOICE.format(answer="3") == '"3" is not one of the choices. Type again to be asked again.'
    for line in ("rock", "ball", "poke red ball", "POKE red", "again", "g", "@commands red", "", "0"):
        assert read_answer(db, ALICE, line, question) in (None, NOT_A_CHOICE.format(answer=line)), line
    assert read_answer(db, ALICE, "0", question) == NOT_A_CHOICE.format(answer="0")
    assert [read_answer(db, ALICE, line, question) for line in ("rock", "poke red ball", "again")] == [
        None
    ] * 3
    assert is_command_word(db, ALICE, "poke") and is_command_word(db, ALICE, "@commands")
    assert not is_command_word(db, ALICE, "red")
    # A reply starting with a valid command word is treated as a new command even if a candidate shares it.
    thing(db, "a poke ball")
    question = resolve(db, ALICE, "poke ball").question
    assert read_answer(db, ALICE, "poke", question) is None
    # A pronoun resolves disambiguation if it refers to one of the offered candidates.
    assert read_answer(db, ALICE, "it", question, pronouns={"it": (blue,)}) == blue
    # Passing ``chosen`` binds the selected candidate only while it still matches the slot.
    assert resolve(db, ALICE, "poke ball", chosen={"ball": blue}).winner.kwargs == {"thing": objref(blue)}
    assert resolve(db, ALICE, "poke  BALL", chosen={"ball": red}).winner.kwargs == {"thing": objref(red)}
    put(db, blue, None)
    assert resolve(db, ALICE, "poke ball", chosen={"ball": blue}).message == 'I see no "ball" here.'


def test_nameable_is_what_find_things_names_in_its_order_and_where_each_is(db):
    person = db.create(ROOT, owner=WIZARD)  # synthetic player prototype
    db.add_prop(ROOT, "player", objref(person), owner=WIZARD)  # register sys.player on #0
    for who in (ALICE, BOB, WIZARD):
        db.set_parent(who, person)
    put(db, BOB, ROOM)
    bag = thing(db, "a bag", where=ALICE, aliases=["sack", "  ", 5])
    door = thing(db, "an oak door", where=None, aliases=["north", "n"])
    db.add_prop(ROOM, "exits", [objref(door)], owner=WIZARD)
    assert [o["__obj__"] for o in db.get_value(ROOM, "contents")] == [ALICE, WIZARD, ROCK, CLOCK, BOB]
    assert nameable(db, ALICE) == [
        (ALICE, "player", None),
        (bag, "held", None),
        (ROOM, "here", None),
        (WIZARD, "player", None),
        (ROCK, "here", None),
        (CLOCK, "here", None),
        (BOB, "player", None),
        (door, "exit", None),
    ]
    assert aliases(db, bag) == ["sack"] and aliases(db, ROCK) == []
    # nameable() matches reach() and includes 'me' and 'here'.
    assert {oid for oid, _, _ in nameable(db, ALICE)} == set(reach(db, ALICE))
    for oid, _, _ in nameable(db, ALICE):
        for name in [db.name(oid), *aliases(db, oid)]:
            assert oid in find_things(db, ALICE, name), (oid, name)
    assert find_things(db, ALICE, "me") == [ALICE] and find_things(db, ALICE, "here") == [ROOM]
    # Room exits appear last so local items take priority over matching exit abbreviations.
    necklace = thing(db, "a necklace", where=ROOM)
    assert nameable(db, ALICE)[-2:] == [(necklace, "here", None), (door, "exit", None)]
    assert find_things(db, ALICE, "n") == [necklace] and find_things(db, ALICE, "north") == [door]
    # At location None, only self and carried items are nameable.
    put(db, ALICE, None)
    assert nameable(db, ALICE) == [(ALICE, "player", None), (bag, "held", None)]


def test_the_players_command_beats_a_features_and_a_features_the_rooms(db):
    fan = db.create(ROOT, owner=ALICE)
    db.add_prop(fan, "name", "a paper fan", owner=ALICE)
    featuring(db, ALICE, fan)
    verb(db, fan, "def wave():\n    pass\n", ["wave"])
    verb(db, ROOM, "def wave():\n    pass\n", ["wave"])
    assert outcome(db, "wave") == (f"#{fan}.wave", fan, {})
    assert statuses(db, "wave") == {(f"#{fan}.wave", "wave"): "won", ("#2.wave", "wave"): "lost"}
    assert explain(db, ALICE, "wave")[1].reason == f"#{fan}.wave ('wave') wins: a feature's beats the room's"
    # Player verb beats feature and room verbs, with explanations recorded for each loser.
    verb(db, ALICE, "def wave():\n    pass\n", ["wave"])
    assert outcome(db, "wave") == ("#3.wave", ALICE, {})
    lost = {c.label: c.reason for c in explain(db, ALICE, "wave") if c.status == "lost"}
    assert lost == {
        f"#{fan}.wave": "#3.wave ('wave') wins: the player's beats a feature's",
        "#2.wave": "#3.wave ('wave') wins: the player's beats the room's",
    }
    assert explain(db, ALICE, "wave")[0].reason == "beats the other 2"
    # Without room verb, player verb still beats feature verb.
    db.remove_verb(ROOM, "wave")
    assert outcome(db, "wave") == ("#3.wave", ALICE, {})
    lost = {c.label: c.reason for c in explain(db, ALICE, "wave") if c.status == "lost"}
    assert lost == {f"#{fan}.wave": "#3.wave ('wave') wins: the player's beats a feature's"}
    # Feature verb beats <this> verb, and player verb beats both.
    verb(db, ROCK, "def wave_at():\n    pass\n", ["wave <this>"])
    verb(db, fan, "def wave_to(person):\n    pass\n", ["wave <person>"])
    assert outcome(db, "wave rock") == (f"#{fan}.wave_to", fan, {"person": objref(ROCK)})
    lost = {c.label: c.reason for c in explain(db, ALICE, "wave rock") if c.status == "lost"}
    assert lost == {
        "#4.wave_at": f"#{fan}.wave_to ('wave <person>') wins: a feature's beats a <this> pattern"
    }
    verb(db, ALICE, "def wave(person=None):\n    pass\n", ["wave", "wave <person>"])
    assert outcome(db, "wave rock") == ("#3.wave", ALICE, {"person": objref(ROCK)})
    lost = {c.label: c.reason for c in explain(db, ALICE, "wave rock") if c.status == "lost"}
    assert lost == {
        "#4.wave_at": "#3.wave ('wave <person>') wins: the player's beats a <this> pattern",
        f"#{fan}.wave_to": "#3.wave ('wave <person>') wins: the player's beats a feature's",
    }


def test_the_players_command_beats_the_rooms_before_the_rules_after_it(db):
    # For identical bound patterns, player scope beats room scope.
    verb(db, ALICE, "def nudge(thing):\n    pass\n", ["poke <thing>"])
    verb(db, ROOM, "def prod(thing):\n    pass\n", ["poke <thing>"])
    assert outcome(db, "poke rock") == ("#3.nudge", ALICE, {"thing": objref(ROCK)})
    [won, lost] = explain(db, ALICE, "poke rock")
    assert (won.status, won.reason) == ("won", "beats the other 1")
    assert (lost.label, lost.status) == ("#2.prod", "lost")
    assert lost.reason == "#3.nudge ('poke <thing>') wins: the player's beats the room's"
    # When the player's object slot fails to bind, the room's text-slot verb wins.
    verb(db, ROOM, "def prod(thing: str):\n    pass\n", ["poke <thing>"])
    assert outcome(db, "poke zebra") == ("#2.prod", ROOM, {"thing": "zebra"})
    # Scope precedence beats specificity (more literal words) ...
    verb(db, ALICE, "def peer(words: str):\n    pass\n", ["peer <words...>"])
    verb(db, ROOM, "def peer_at(thing):\n    pass\n", ["peer at <thing>"])
    assert outcome(db, "peer at rock") == ("#3.peer", ALICE, {"words": "at rock"})
    why = "#3.peer ('peer <words...>') wins: the player's beats the room's"
    assert explain(db, ALICE, "peer at rock")[1].reason == why
    # ... and beats inheritance depth (descendant definer on room).
    verb(db, ROOT, "def hum():\n    pass\n", ["hum"])
    verb(db, ROOM, "def hum():\n    pass\n", ["hum"])
    assert outcome(db, "hum") == ("#0.hum", ALICE, {})
    assert explain(db, ALICE, "hum")[1].reason == "#0.hum ('hum') wins: the player's beats the room's"
    # Feature scope similarly beats room scope, and player scope beats feature scope.
    fan = db.create(ROOT, owner=ALICE)
    db.add_prop(fan, "name", "a paper fan", owner=ALICE)
    featuring(db, ALICE, fan)
    verb(db, fan, "def fan_out(words: str):\n    pass\n", ["fan <words...>"])
    verb(db, ROOM, "def fan_at(thing):\n    pass\n", ["fan at <thing>"])
    assert outcome(db, "fan at rock") == (f"#{fan}.fan_out", fan, {"words": "at rock"})
    why = f"#{fan}.fan_out ('fan <words...>') wins: a feature's beats the room's"
    assert explain(db, ALICE, "fan at rock")[1].reason == why
    verb(db, fan, "def peer_out(thing):\n    pass\n", ["peer out at <thing>"])
    assert outcome(db, "peer out at rock") == ("#3.peer", ALICE, {"words": "out at rock"})
    lost = {c.label: c.reason for c in explain(db, ALICE, "peer out at rock") if c.status == "lost"}
    assert lost == {f"#{fan}.peer_out": "#3.peer ('peer <words...>') wins: the player's beats a feature's"}


def test_a_rooms_details_as_free_text_leave_what_names_a_thing_to_the_players_look(db):
    # Player look matches items in reach first; unmatched words fall back to the room's text detail look.
    look = "def look(thing=None):\n    pass\n"
    verb(db, ALICE, look, ["look", "l", "look <thing>", "look at <thing>", "l <thing>"])
    detail = "def detail(detail: str):\n    pass\n"
    verb(db, ROOM, detail, ["look <detail...>", "look at <detail...>", "l <detail...>"])
    assert outcome(db, "look window") == ("#2.detail", ROOM, {"detail": "window"})
    assert outcome(db, "look at the window") == ("#2.detail", ROOM, {"detail": "the window"})
    assert outcome(db, "l window") == ("#2.detail", ROOM, {"detail": "window"})
    for line, target in [("look at me", ALICE), ("look me", ALICE), ("l me", ALICE), ("look at rock", ROCK)]:
        assert outcome(db, line) == ("#3.look", ALICE, {"thing": objref(target)}), line
    assert outcome(db, "look") == ("#3.look", ALICE, {})
    # Explain traces record why each lower-priority candidate lost.
    beaten = "#3.look ('look at <thing>') wins: the player's beats the room's"
    assert [(c.status, c.label, c.pattern, c.reason) for c in explain(db, ALICE, "look at me")] == [
        ("won", "#3.look", "look at <thing>", "beats the other 2"),
        ("lost", "#2.detail", "look <detail...>", beaten),
        ("lost", "#2.detail", "look at <detail...>", beaten),
        ("no match", "#3.look", "look", NO_FIT),
        ("no match", "#3.look", "look <thing>", '<thing>: nothing in reach is called "at me"'),
    ]
    why = "#2.detail ('look at <detail...>') wins: it has 1 literal words to this one's 0"
    assert [(c.status, c.pattern, c.reason) for c in explain(db, ALICE, "look at the window")][:2] == [
        ("won", "look at <detail...>", "beats the other 1"),
        ("lost", "look <detail...>", why),
    ]


def test_a_feature_counts_only_if_the_player_may_use_it(db):
    clock = CLOCK  # Alice's clock in the room
    verb(db, clock, "def chime():\n    pass\n", ["chime"])
    put(db, BOB, ROOM)
    featuring(db, BOB, clock, BOB, ROOM)  # ineligible: unowned, unshared, non-fertile
    assert features(db, BOB) == [] and outcome(db, "chime", player=BOB) == NO_MATCH
    db.add_prop(clock, FEATURE, True, owner=ALICE, perms="rc")  # shared via feature=True
    assert features(db, BOB) == [clock] and outcome(db, "chime", player=BOB) == (f"#{clock}.chime", clock, {})
    db.set_value(clock, FEATURE, False)
    db.set_fertile(clock, True)  # fertile objects also qualify
    assert features(db, BOB) == [clock]
    db.set_fertile(clock, False)
    featuring(db, ALICE, clock, ALICE, ROOM, clock)  # deduplicated; excludes players and rooms
    assert features(db, ALICE) == [clock]
    featuring(db, WIZARD, clock)  # wizards can add any non-player/room object
    assert features(db, WIZARD) == [clock]
    db.set_value(BOB, FEATURES, [objref(9999), "#4", 5])  # invalid/non-objref entries skipped
    assert features(db, BOB) == []
