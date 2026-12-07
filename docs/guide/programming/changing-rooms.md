# Changing what a room does

A room owns `look`, `say`, `emote`, `go` and the lines no command fits. To
change one in a room of yours, give the room a verb of the same name. It takes
the place of the one every room has.

Stand in the room and type `@verb here.say`. Or open the room in the objects
pane and choose Override from the **…** beside the verb. Either way, the room
gets its own `say`, which passes everything on to the one every room has. So the
room works as before, and `help say` says the same.

The new verb inherits the commands of the verb it replaces, such as
`say <text...>` and `"<text...>`, and any change to them. The editor shows them
under *Commands: inherited from generic room's say (#4)*, and you can't edit
them there. Press **Inherit** beside them to give the verb its own commands,
starting from a copy. Press it again to inherit them again. Each takes effect
when you save. Open the verb in the editor, write what it does, and save it with
Ctrl+Enter. To start from the code every room has instead, choose Copy from in
the editor's **…**. Adding a verb takes the programmer grant, which [A first
verb](/guide/programming/first-steps#a-first-verb) explains.

Inside your verb, `inherited()` runs the one every room has. So your verb can
do something first, then leave the rest to it. These recipes show how. A
room's own `look_self` that calls `inherited()` shows the room's card, then
what yours tells. One that does not call it shows only your lines, and no
card.

## A detailed room

A detailed room shows more than its description. Someone types `look window`,
and sees the window, though there is no window object. The gallery's **generic
detailed room** does this, with no code. Make a room from it with Create from
this. Or turn a room of yours into one by standing in it and typing
`@chparent here to #20`, with the number the gallery shows. Then fill in its
`details` in its form in the objects pane. They are JSON, with each word someone
can look at and what they see:

```
{"window": "Rain streaks the glass.", "shelves": "Rows of books, mostly about bees."}
```

Then:

```
> look window
Rain streaks the glass.
> look at the shelves
Rows of books, mostly about bees.
> look at the ceiling
I see no "ceiling" here.
```

Case does not matter, and nor does *a*, *an* or *the* before the words. A
thing here with the same name comes first, so `look window` shows a window
object if there is one. Name the details in the room's description, so that
people know to look.

Details answer `look` alone. Any other command gets the usual reply for words
that name nothing here, so `take window` says *I see no "window" here.*

A detail that changes needs a verb. Any room can answer words its own way.
Give it a `look` whose slot is `thing: Obj | str | None = None`, and words that
name nothing here come to it as words. It passes the rest on with
`inherited(thing)`, which in a detailed room shows its details:

```python
import time


def look(thing: Obj | str | None = None):
    """Look around, or at something.

    - The clock shows the time.
    """
    if isinstance(thing, str) and thing.lower() in ("clock", "the clock"):
        player.tell("The clock says " + time.strftime("%H:%M") + ".")
        return
    return inherited(thing)
```

## A silent library

In a library nobody talks. The room's `say` is what people say with, so the
library gets its own. Type `@verb here.say` in the library, open its `say`, and
write:

```python
def say(text: str, person: Person | None = None):
    """Keep quiet: this library allows no talking."""
    fail("Shh. This is a library. Whisper instead: whisper <text> to <person>.")
```

Now `say hello`, `"hello`, `say to Bob hello` and `Bob, hello` tell the speaker
that and nothing more. `emote` still works, because it is another verb. So do
`whisper` and `page`, which are yours, not the room's. No room can stop them.

## A dark cellar

A cellar is dark until someone brings a light. Here a light is a thing whose
property `lit` is true, such as a lamp after `@property lamp.lit true`. First
give the cellar a verb that says whether a light is here, either lying here or
carried by someone here. Open the cellar in the objects pane, choose Add verb,
name it `is_lit`, and write:

```python
def is_lit():
    """Whether something lit is here, or in the hands of someone here."""
    for thing in this.contents:
        for one in [thing] + thing.contents:
            try:
                if getprop(one, "lit") is True:
                    return True
            except (AttributeError, PermissionError):
                pass
    return False
```

It has no command, so nobody types it. The cellar's other verbs ask it with
`this.is_lit()`. What a room shows comes from two of its display hooks.
`get_display_description` returns its description, and `get_display_contents`
returns what a look lists of what is in it. Give the cellar both:

```python
def get_display_description():
    """The cellar's description, or the dark without a light."""
    if this.is_lit():
        return inherited()
    return "It is pitch dark. You can't see a thing."
```

```python
def get_display_contents():
    """What is here, which nobody sees in the dark."""
    if this.is_lit():
        return inherited()
    return []
```

Without a light, whoever walks in or looks sees only the room's name and the
dark. The room card in the window shows the same. Its exits still work, so
nobody is trapped. No room can trap anyone, because a player who walks out, or
types `home`, `@go` or `@join`, always leaves.

These two change only what the room shows. What is here is still in its
`contents`, so in the dark `look bottle` still shows a bottle lying here, and
`take bottle` still takes it. Two more verbs
close that gap. In the dark, the cellar's own `look` shows only you and what
you carry. Its `before_move` keeps what lies here from being taken:

```python
def look(thing=None):
    """Look around, or at something you carry."""
    if thing in this.contents and thing != player and not this.is_lit():
        fail("It is too dark to see that.")
    return inherited(thing)
```

```python
def before_move(event):
    """Keep what lies here from being taken in the dark."""
    taken = event.source == this and event.destination in this.contents
    if taken and not this.is_lit():
        fail("You feel about in the dark, but find nothing.")
    return inherited(event)
```

So a lamp put out and dropped here stays in the dark until someone brings
another light. `@examine` still names what is here, and who. No room can hide
them from it.

## A room that describes what is in it

A room's description can name the things in it, so that a look reads as one
piece: *A study lined with books. A brass lamp hangs from a hook by the
door.* Then the lamp should not be listed again after it. Here a thing that
describes itself has a message, its `look_msg`, which the room adds to its
description. The room then leaves that thing out of what a look lists. Dig
the study, go in and describe it, then give the lamp its `look_msg`:

```
> @describe here as A study lined with books.
> @create a brass lamp
> drop lamp
> @property lamp.look_msg "A brass lamp hangs from a hook by the door."
```

A lamp whose message changes, such as when it is lit, can return it from a verb
`get_look_msg` instead, as any message can ([Message
hooks](/guide/programming/display#message-hooks)).

Then give the room three verbs. The first is a helper, which the other two ask.
It says what a thing says of itself here, or `''` for a thing that is listed as
usual. It takes only a thing of yours, so that nobody can write into your room's
description by dropping something with a `look_msg`. Take `x` off it in the
editor's perms, because only the room's own verbs call it ([Protecting helper
verbs](/guide/programming/permissions#protecting-helper-verbs)):

```python
def look_msg_of(thing):
    """What thing says of itself in this room's description, or '' for nothing."""
    if owner(thing) != owner(this):
        return ""
    return thing.message("look_msg")
```

The room's description then adds what each thing here says, and what a look
lists leaves those things out:

```python
def get_display_description():
    """The room's description, then what each thing here says of itself."""
    said = [this.look_msg_of(thing) for thing in this.contents]
    return " ".join([text for text in [inherited()] + said if text])
```

```python
def get_display_contents():
    """What a look lists here, but each thing that the description names."""
    return [thing for thing in inherited() if not this.look_msg_of(thing)]
```

The description reads `this.contents`, which is what is here, and not what a
look lists, which leaves the lamp out. Then:

```
> @create a red ball
> drop ball
> look
The Study
A study lined with books. A brass lamp hangs from a hook by the door.
You see a red ball here.
```

The lamp is still here, so `look lamp` and `take lamp` find it. Once it is
taken, it leaves the description. A thing someone else drops here is listed as
usual.

## A maze

A way out need not be an exit. In this maze each passage leads back to the
same room, and the passages shift as you take one. They are words that the
room's own `huh` reads. Dig the maze, go in, and give it its passages:

```
> @property here.passages ["left", "right", "down"]
```

What a room shows of its ways out comes from its `get_display_exits`, in the row
of exits above the command line and in `@exits`. Every room has one, which
returns its exits. The maze's adds its passages, each a dict with a `direction`:

```python
def get_display_exits():
    """The way out, then the passages as they lie now."""
    return inherited() + [{"direction": way} for way in this.passages]
```

Each passage is a chip in the row, and a click on it types its word. A line no
command fits goes to the room's `huh`. The maze's `huh` takes the passages, and
leaves the rest to `inherited(line)`, so its exits still work.

```python
def huh(line):
    """Take a passage, which leads back here."""
    way = line.strip().lower()
    if way not in this.passages:
        return inherited(line)
    this.passages = this.passages[1:] + this.passages[:1]
    player.tell("You take the " + way + " passage. It winds back to where you started.")
    this.tell_exits()
```

`this.tell_exits()` tells everyone here where they are again, with the passages
in their new order. `@exits` lists them in that order too. Without it their row
would stay as it was until they left. The row of exits keeps its own order, with
the directions first, so each chip stays in its place for someone who taps it.

```
> left
You take the left passage. It winds back to where you started.
```

## A boat made from the room

Nobody stands inside a thing. A boat that people get into is a room, so it
has `look`, `say` and the rest. It crosses between a jetty of yours and a far
shore that no exit reaches. Make the far shore from the generic room, at the
jetty:

```
> @create from #4 called The Far Shore
You create The Far Shore (#27) from generic room (#4).
It is nowhere, so nobody can reach it yet. Connect an exit to it with @connect, or go there with @go #27.
```

Then dig the boat from the jetty, and its exit `out` leads back:

```
> @dig in to The Boat
You dig in to The Boat (#28), with an exit back out.
Look does not list exits. Name them in each room's description with @describe here as ...
```

The boat crosses the water by moving its two exits. Its way in moves to the
other shore, and its way out leads there. Go in, and give the boat what it
needs. Its `shores` are the jetty and the far shore, here #24 and #27. Its
`way_in` is the exit in from the jetty. `@examine in` at the jetty gives that
exit's number, here #29:

```
> in
> @property here.shores [#24, #27]
> @property here.way_in #29
> @verb here.row row
```

Then write `row` in the editor:

```python
def row():
    """Row the boat to the other shore."""
    out = this.find_exit("out")
    near, far = this.shores
    there = far if out.destination == near else near
    there.add_exit(this.way_in)
    out.destination = there
    this.announce(player.name + " rows the boat to " + there.name + ".")
```

Anyone in the boat can type `row`, because a room's commands belong to everyone
in it. `there.add_exit` moves the way in to the other shore, so you need to be
able to dig from both shores, as you can from rooms of yours. `out` then takes
people ashore there. Describe the boat so that people know what to type:
`@describe here as A rowing boat. Type row to cross the water, and out to go ashore.`

Someone left on the far shore when the boat has gone can type `home`, which
works anywhere. To let them call the boat back, give each shore a bell whose own
command, such as `ring <this>`, moves the boat's exits just as `row` does.

## What a thing can't change

In a detailed room, a thing can't add a command that starts with `look`, such as
`look behind <this>`. That room's `look` takes any words after it, and the room
comes before the thing. Give the room a detail for it, or give the thing a
command with another word, such as `search <this>`. In any other room,
`look behind <this>` works. A thing changes how it looks through its own
`look_self` and `get_display_description`, which [What an object
shows](/guide/programming/display) explains.
