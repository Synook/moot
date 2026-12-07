# Slot types

What each kind of command slot matches, and what the verb gets.

A verb's commands are patterns. Each starts with a word, and then has more words
and *slots*. A slot's type is the annotation on its parameter, as in
`def paint(colour: str)`.

| Pattern | Matches | The verb gets |
|---|---|---|
| `rub <this>` | `rub lamp` | `this` is the lamp |
| `throw <thing> at <target>` | `throw ball at bob` | `thing` and `target`, things in reach |
| `paint <this> <colour>` | `paint door red` | `colour: str`, a word or words |
| `roll <this> <times>` | `roll die 3` | `times: int`, a number |
| `look <thing>` | `look window` | in a detailed room, a thing in reach, or else the words (below) |
| `shout <text...>` | `shout Hello, all!` | `text`, the rest of the line |
| `"<text...>` | `"hello` | a first word that is one mark needs no space |
| `l*ook [at] <thing>` | `l box`, `look at box` | `thing`, however the line is cut short |
| `polish <things>` | `polish all`, `polish lamp and rock` | `things: list[Obj]`, a list of things (below) |
| `hug <person>` | `hug bob`, `hug me` | `person: Person`, a person here (below) |
| `page <person> <text...>` | `page Ann Lee hi` | `person: Player`, a player anywhere, by name (below) |
| `roll <dice>` | `roll 3d6` | `dice: Re(r"(\d+)d(\d+)")`, the match as a dict (below) |

## Things, with no annotation

A slot with no annotation takes a thing in reach. That is you, what you carry,
the room, what is in it and its exits. By its number, such as `#12`, it takes
any object at all, wherever it is. So a verb that acts on a thing where it is
checks that the thing is near, which is why `take #12` can say it is not here.

A parameter with no annotation is an `Obj`, whether a slot fills it or another
verb passes it in. If a helper verb `take_passage(way)` uses `way` as words, as
in `"You take the " + way`, the editor tells you so: *`way` has no annotation,
so it is an `Obj`. For words, write `way: str`.*

### Short forms

A thing's slot takes a few short forms too, and your verb gets the thing they
name. The words may drop `a`, `an` or `the`, and start with `my` or with an
ordinal such as `second`. `it`, `them`, `him` and `her` name what the player's
last command named ([Saying less](/guide/playing/getting-about#saying-less)).
When the words name nothing, the world quotes them without the article, the way
it looked for them. So `open the drawer` says *I see no "drawer" here.*

Some patterns have an optional word in square brackets, such as the `at` in
`l*ook [at] <thing>`. When the only word left for the slot is that word, and it
names nothing, it counts as the optional word and the slot gets nothing. So
`look at` says *I don't understand that.* and what to try, just like `take` on
its own. A thing called *at* still takes it.

### Things inside things

A slot's words may name a thing inside another by saying where it is, such as
`note on desk`, `coin in box` or `ring in drawer on desk`. The words that say
where are `in`, `inside`, `on` and `from`. The whole words are tried first, so a
thing here called *ring on a chain* is found by its full name. Only when they
name nothing are they split at the last of those words. Then the outer thing
must show what it holds, which means its `shows_contents` is true and it is not
a player. A container sets `shows_contents` as it opens, and as it closes sets
it to its `transparent`. Only its owner and its own verbs change it. A name
takes three steps at most, and no verb runs while a line is read. A pattern's
own words split the line first. So `put <thing> in <this>` reads
`put note in box on table` as the note and `box on table`.

A thing named by where it is keeps its own commands, so `read note on desk` runs
the note's `read <this>`. Its `<this>` takes the line only when the line says
where it is, and it ranks last, like any thing's command. The builtin
`in_reach(who, thing)` says whether `who` could name a thing, either here or
inside something that shows what it holds. The core's `take` checks this, and so
should any verb that acts on a thing where it is. Then the verb accepts
everything a slot can name.

### Possessives

A slot's words may also name what someone here carries, such as `Bob's hat`, or
`James' hat` for a name that ends in s. Only a person has possessives, and only
a slot that takes a thing reads one. Your verb gets the hat even though it is
not in reach, just as it gets `#12`. So `look Bob's hat` shows its name and
description, and `take Bob's hat` says *Bob has a red hat.* A `<this>` reads no
possessive, so `read Bob's diary` never runs the diary's `read`.

## Words, `str`

A slot annotated `str` takes a word or words. `paint <this> <colour>`, with
`def paint(colour: str)`, gives `colour` *red* for `paint door red`.

## Numbers, `int`

A slot annotated `int` takes a number. `roll <this> <times>`, with
`def roll(times: int)`, gives `times` *3* for `roll die 3`.

## The rest of the line, `<text...>`

A slot written with `...`, such as `<text...>`, takes the rest of the line, one
word at least. `shout <text...>` gives `text` *Hello, all!* for `shout Hello,
all!`. A first word that is one mark needs no space, so `"<text...>` takes
`"hello`.

## Things or words, `Obj | str`

A slot annotated `Obj | str` takes the thing its words name. When they name
nothing in reach, it takes the words instead. That is how a detailed room's
`look` shows a detail ([A detailed
room](/guide/programming/changing-rooms#a-detailed-room)). The `look` that every
room has takes only a thing, so in an ordinary room `look window` says *I see no
"window" here.*

## People, `Person`

A slot annotated `Person` takes a person here, which is a player or you. Its
words name them the way a thing's words name a thing, such as `bob`, `him` or
`me`. They never name a thing, so `hug rock` says *I see nobody called "rock"
here.* When two people have the name, the player is asked which one. Your verb
gets the person as an object. Write `person: Person | None = None` for a slot
that a line may leave out. When the words name nobody here, no thing's own
command takes the line instead. So a thing called Bob gets no `whisper` meant
for Bob once he has left, though a command of the room's still can.

When the words are the full name of a player who isn't here, the line is
refused, and the player is told *Bob isn't here.* That holds for every `Person`
slot, yours too, and for a slot that takes a thing, such as the one in
`give key to Bob`. It even beats your verb's other patterns that would take the
line without the slot. So the room's `say to Bob hi` says nothing while Bob is
away, though `say <text...>` would have said *to Bob hi*. Only a full name
counts, so `say to be or not to be` is said, unless someone is called *be*. A
thing here called *bob* still takes a slot that takes a thing, as in `look bob`,
because the words name it here.

A person's name can have spaces, such as *Ann Lee*. So a `Person` slot right
before `<text...>` takes the most words that name one person, not the fewest.
The room's `say to <person> <text...>` reads `say to Ann Lee hello` as Ann Lee
and *hello*, and your `whisper to <person> <text...>` reads a whisper the same
way. When no words name a person here, the command does not fit, and the line
goes on to the next one. So `say to be or not to be` is said whole, by
`say <text...>`, and `say to Ann hi` says *Ann isn't here.* while Ann is away.
`"` has no person slot, so `"to Ann and Bob` is said as written. `@commands`
shows how a line splits.

## Players, `Player`

A slot annotated `Player` takes a player anywhere, connected or not. Its words
are their full name in any case and spacing, or `me`, or their number, such as
`#12`. Nothing else names them, neither the start of a name nor a thing. So a
command that acts on a player wherever they are acts on the one named in full.
Your verb gets the player as an object. When no player has the name, the line is
refused, and the player is told the names of a few who are connected, as in
*There is no player called bo. Connected now: Bob and Carol.* No thing's own
command takes the line instead.

Right before `<text...>`, a `Player` slot takes the most words that name a
player, just as a `Person` slot does. So `page <person> <text...>` reads
`page Ann Lee hello` as Ann Lee and *hello*. When a pattern has a word after the
name, put it last as a slot such as `<grant...>`, the way
`@grant <person> <grant...>` does. Then the name takes the most words there too.
Write `person: Player | None = None` for a slot that a line may leave out. Tab
completes the slot with the names of the players connected.

## Lists of things, `list[Obj]`

A slot annotated `list[Obj]`, such as `<things>`, takes a list, and your verb
gets a list of things. The player can type:

- one thing, or several with `and` or commas between them,
- `all`: everything here but you and the room, people and exits too,
- `all but X` or `all except X`: the same, without what `X` names,
- `all from box`, `all in box` or `all on table`: what it holds, while it shows
  what it holds,
- `them`: what your last command named.

A list holds 50 things at most. Your verb does each thing in turn, and leaves
out of `all` what it would not do. When the player typed `all`, `argstr` starts
with `all`. The core's `take` leaves out anything that is not a thing, and
anything you already have. A `fail()` for one thing stops the whole line. So a
verb that does several things catches `Failure` for each one, and tells the
refusals after what it did. The core's `take` works this way.

## Regular expressions, `Re`

A slot's match is a dict, while `re.search()` returns a match object. With
`dice: Re(r"(?P<count>\d*)d(?P<sides>\d+)")`, `roll 3d6` gives:

```python
{"start": 0, "end": 3, "text": "3d6", "groups": ["3", "6"], "named": {"count": "3", "sides": "6"}}
```

`start` and `end` are where the match is in the words, counted in characters.
`text` is what it matched, which for a slot is all the words. `groups` holds the
text of each group, or `None` for a group that matched nothing. `named` holds
the groups that have names. A match from `re` has the same, which `m.start()`,
`m.end()`, `m.group(0)`, `m.groups()` and `m.groupdict()` return.

A slot's expression is matched as the line is read, before any verb runs. So it
runs on RE2, whose time grows only with the words and the expression. A few
things differ from `re` in a verb:

- An expression can't refer back to a group, such as `\1`.
- An expression can't look ahead or behind, such as `(?=`. Match that text
  too, and use a group for the part you want.
- `\d`, `\w`, `\s` and `\b` know only ASCII. `\pL` matches any letter, and
  `\p{Nd}` any digit.
- `\z` is the end of the words, which Python writes `\Z`.

An expression is at most 1,000 characters, and compiles to at most 128 KiB. A
counted repeat copies what it repeats, so write `\pL+` rather than
`\pL{2,24}`. A line's expressions match at most 16,384 characters in all.
