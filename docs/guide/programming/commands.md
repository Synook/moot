# Commands

Set a verb's commands in the editor's Commands box, one pattern per line.
`@verb` takes one too, as in `@verb lamp.paint paint <this> <colour>`.

A verb's commands are patterns, such as `rub <this>` or `paint <this> <colour>`.
Each starts with a word, and then has more words and *slots*. [Slot
types](/guide/reference/slot-types) lists each kind of slot, what it matches and
what the verb gets.

Three marks give players shorter ways to type a command:

- A `*` in the first word marks where a player can cut it short. `l*ook`
  takes `l`, `lo`, `loo` and `look`.
- Words with `|` between them each fit. `put <thing> in|into <box>` takes
  `put coin into box`.
- Square brackets hold one word that a line can leave out, with `|` inside
  too. `look [at|in|on] <thing>` takes `look box` and `look on box`.

The first word has no `|` and no `[ ]`, because `help` finds and shows a command
by it, and the window completes it. So write a pattern for each first word, such
as `rub <this>` and `polish <this>`. A pattern that is wrong is refused as you
save it, and the editor says why.

Each pattern fills only the slots it names, and the parser picks the pattern.
So a verb with several patterns tells which one ran by the parameters it gets.
The room's `say` has three patterns, and only `say to <person> <text...>` fills
`person`. So `say` checks whether `person` is set. Give each parameter that a
pattern leaves out the default `None`, with `| None` after its type, such as
`person: Person | None = None` or `quick: str | None = None`. Every type of
slot takes `| None`. Without a default, a pattern that leaves it out stops the
verb with a `TypeError`. A slot that takes the rest of the line, such as
`<quick...>`, takes one word at least, so `quick` is `None` only when its
pattern did not run.

## Which command wins

A pattern without `<this>` works only on you, on the room you are in, and on
your command sets and *features* ([Features](/guide/building/sharing#features)).
Those two work wherever you are, and `this` is then the set or the feature. Your
command sets are the building, programming and admin commands your grants give
you ([Command sets](/guide/building/sharing#command-sets)). A pattern with
`<this>` works on anything in reach that has it.

When several commands fit a line, the winner is picked in this order:

1. yours come first, then your command sets', then your features', then the
   room's, then a `<this>` command of the thing named,
2. a first word typed in full beats one cut short,
3. the one on the nearer object beats one on its ancestor,
4. the one with more words wins, and a word in square brackets counts only
   when the line has it,
5. of two features, the one you added first wins,
6. of one verb's own patterns, the one it lists first wins.

So when two of a verb's own patterns fit a line, list first the one it should go
to. Your `whisper` lists `whisper to <person> <text...>` before
`whisper <text> to <person>`, so `whisper to Ann give the key to Bob` goes to
Ann, though both fit. Any other tie asks the player which command they meant.

A first word cut short never moves a command up this order. So a thing with
`l <this>` takes no `l Carol` from the room's `l*ook`. When a word cut short
fits two commands, they tie, and the player is told *"lo" is short for lock and
look. Type more of it.*

Your commands are the ones on you without `<this>`. So a thing near you can't
take a line from one of your commands, or from the room's. A thing called Carol
with `page <this> <text...>` does not catch `page Carol hi`, which still pages
Carol. In a detailed room, a thing with `look behind <this>` does not catch
`look behind painting`, which the room's `look` takes as words. A thing still
answers a word that nothing before it has, such as `rub` or `read`, or
`look behind` in a room whose `look` takes a thing alone.

`take`, `get`, `drop` and `give` are yours too, so a thing's own `take <this>`
never runs. Your `take` calls the `take` verb of each thing it takes. So a thing
changes how it is taken by overriding its `take` verb, with no pattern, and
calls `inherited()` for the core's work. `drop` and `give` work the same way.
The editor warns you as you save such a pattern, and it also warns about any
other `<this>` pattern that a command every player has would take first.

A name can mean two things, such as Carol when she and a thing called Carol
are both here. Then your command asks which you mean, and nothing runs. So
`look Carol` asks *Which "Carol" do you mean: Carol (#23) or a decoy (#24)?*

`@commands <line>` says which command a line runs, and why:

```
> @commands page Carol hi
Commands for 'page Carol hi':
  chosen: #6.page 'page <person> <text...>' on Bob (#22): beats the other 1
    with person=Carol (#23), text='hi'
  lost: #24.fake_page 'page <this> <text...>' on a decoy (#24): #6.page ('page <person> <text...>') wins: the player's beats a <this> pattern
Result: runs #6.page on Bob (#22)
```

## Asking which

A verb that takes words, with a `str` slot or `<text...>`, can find a thing
among things it chooses with `which(text, things)`. It returns the thing the
words name, or `None` when they name none, and your verb decides what `None`
means.
When the words name several, it asks the player the parser's own question and
waits for the answer, like `ask`. Then your verb carries on where it was with
the thing chosen, and nothing it did before happens again:

```python
def ring(words: str):
    """Ring one of the bells on this board."""
    bell = which(words, this.contents)
    if bell is None:
        fail("There is no bell like that on " + this.name + ".")
    player.tell("You ring " + name_of(bell) + ".")
```

With `ring <words> on <this>` as its command, `ring bell on board` asks *Which
"bell" do you mean: a brass bell (#25) or a silver bell (#26)?* The player
answers the same way they answer the parser ([Saying
less](/guide/playing/getting-about#saying-less)). A line that answers nothing
ends your verb, and runs as a command. `@abort` and ten minutes with no answer
end it too. `which` never returns `None` for those, so `None` means only that
the words named nothing.

`which` reads the words the way a slot does. It takes `my bell`, `second bell`,
`it` and `#25`. It takes `bell on shelf` when a shelf among the things shows
what it holds, and `Bob's bell` for a bell among the things that Bob carries,
when he is here. It asks only in the verb that a player's line runs, or in a
verb that runs as them or as a wizard, and never in an event handler. Anywhere
else, when the words name several, it fails with the question, just as `fail()`
would. `match_things(text, things)` reads the words the same way, but asks
nothing. It returns a list, for a verb that wants full control, such as one
that rings every bell a word names.

## A line no command fits

A line that fits no command goes to the room's `huh(line)`. The `huh` that every
room has walks the player through an exit the line names, such as `north`. A
direction with no exit that way, or its short form such as `n`, says *You can't
go that way.* The directions are the world's `sys.abbreviations`, which `@dig`
reads too. Any other line goes on to the player's own `huh`, if they have one,
or else to `sys.huh`. That one sets a message for
`@<message> <thing> is <text...>`, and fails with *I don't understand that.* for
the rest. A room of yours with its own `huh` gets every such line first, even
the names of its exits. Call `inherited(line)` for what it leaves to the core:

```python
def huh(line):
    """Answer the magic word, and pass on every other line."""
    if line.strip().lower() == "xyzzy":
        player.tell("A hollow voice says, Fool.")
        return
    inherited(line)
```

A line your `huh` passes on runs with your permissions, because you chose what
to pass. So it sets a message only where both the player and you may. Your room
lends a visitor nothing of yours. It can't change a visitor's messages either,
so a visitor sets their own in another room.

When your `huh` refuses a line with `fail()`, in words of your own, the player
can still fix it with `oops`, just as after *I don't understand that.* `oops`
puts its words in place of the line's first word. A `huh` that does what the
line asks, such as a maze's `huh` that moves the player, leaves nothing for
`oops`. So fail when the line means nothing to your room, and return when it
does.

## Orders

A line that fits no command, but starts with a name and a comma, is an *order*,
such as `Rex, sit`. The words before the comma name someone or something here,
the way a slot names it. An order to a player is said to them, through the
room's `say`. An order to a thing runs its `obey(text)`, with the words after
the comma as `text`. Every thing has one, which refuses: *Rex doesn't take
orders.* A character of yours has its own `obey`, which reads the words itself.
Here is a dog that sits, and sniffs at a thing here:

```python
def obey(text):
    """Sit when told, or sniff at a thing here: Rex, sniff the bone."""
    words = text.split(None, 1)
    if words and words[0].lower() == "sit":
        this.location.announce(name_of(this) + " sits.")
        return
    if len(words) == 2 and words[0].lower() == "sniff":
        thing = which(words[1], this.location.contents)
        if thing is not None:
            this.location.announce(name_of(this) + " sniffs " + name_of(thing) + ".")
            return
    fail(name_of(this) + " tilts its head.")
```

`obey` runs like any command, with your permissions and with the player who gave
the order as `caller`. Nothing reads the words as a command of the dog's, so no
thing acts as a player. A line whose words before the comma name nothing here
goes to `huh`, as before. `@commands Rex, sit` says what an order runs.
`help Rex` says *Rex takes orders.* and shows how to give one, *Rex, <text...>*,
because its `obey` is its own.

Before your `obey` runs, the world tells the player who gave the order what took
it: *Rex (#24, Alice's) takes your order.* Nobody else sees it, so the room
hears only what your `obey` tells it. A thing can be named like a player, or
have their name as an alias. Without this line, it could take an order meant for
that player after they had gone, and nobody would know. What your `obey` tells
the player shows *via* you, like what any verb tells.

## Regular expressions

A command's slots read a thing, a word, a number or the rest of the line.
Dice such as `3d6+2` are none of these. So take the rest of the line, and
read it with a *regular expression*, from Python's `re` module. This verb has
the command `roll <text...>`, and reads the `text` it gets:

```python
import random
import re


def roll(text):
    """Roll dice, such as 3d6+2."""
    found = re.fullmatch(r"(\d*)d(\d+)([+-]\d+)?", text.replace(" ", ""), re.IGNORECASE)
    if found is None:
        fail("That is no roll. Try: roll 3d6+2")
    count, sides, bonus = found.groups()
    count, sides = int(count or 1), int(sides)
    if not (1 <= count <= 100 and 2 <= sides <= 1000):
        fail("You can roll 1 to 100 dice of 2 to 1,000 sides.")
    rolls = [random.randint(1, sides) for _ in range(count)]
    total = sum(rolls) + int(bonus or 0)
    player.tell("You roll " + english_list([str(r) for r in rolls]) + ". The total is " + str(total) + ".")
```

Add it to yourself with `@verb me.roll roll <text...>`, and write it in the
editor. Then `roll 3d6+2` tells you something like *You roll 4, 1 and 6. The
total is 13.* `roll d20` rolls one die.

Use a slot when the words name a thing, or are a word or a number. The
parser then finds the thing, and asks which one you mean. `help` shows the
pattern too. Use a regular expression for words in a form you choose, such as
dice, a time or a list. It reads only the words your verb was given, so it
never takes a line from another command.

A slot can take a regular expression too. Then a line whose words don't fit
it goes on to the next command. When no command fits, the player is told what
to try. Annotate the slot with the expression in `Re`. With the command
`roll <dice>`:

```python
import random


def roll(dice: Re(r"(\d+)d(\d+)")):
    """Roll dice, such as roll 3d6."""
    count, sides = dice["groups"]
    rolls = [random.randint(1, int(sides)) for _ in range(min(int(count), 100))]
    player.tell("You roll " + english_list([str(r) for r in rolls]) + ".")
```

`roll 3d6` runs it, and `dice` is the match, as a dict. So `dice["groups"]`
is `['3', '6']`. The words must fit the whole expression. `(?i)` at its start
ignores case. `roll fireball` fits no command, so the player is told *I don't
understand that. Try: roll <dice>*. `@commands roll fireball` says why: *the
words do not fit dice's expression*. `help` and Tab show the slot as
`<dice>`. No verb runs while a line is read. An expression that is wrong or
too long is refused as you save the verb, and the editor says why.

The editor knows that `dice` is a `dict`, and shows each problem where you wrote
it. A slot that a line leaves out is `None`, as for any slot, so write
`dice: Re(...) | None = None` for one. Worlds before core 14 also read the long
form `Annotated[dict, Re(...)]`. Now that long form is refused, and the editor
says to write `Re(...)` alone.

[Slot types](/guide/reference/slot-types#regular-expressions-re) says what a
slot's match holds, and what its expression can't do.

In a verb, `re` is Python's own. `re.search`, `re.match`, `re.fullmatch`,
`re.findall`, `re.finditer`, `re.sub`, `re.split` and `re.escape` work just as
they do in Python, with backreferences and lookahead. A search that would
backtrack too long, as `(a+)+\1b` can, stops with `re.error`, and a verb catches
that with `except re.error`. Its time counts toward the task's 5 seconds, like
everything a verb does.
