# What an object shows

When the world shows an object, it asks the object what to show, through a verb
whose name starts with `get_display_`. These are the *display* hooks. Each is
`get_display_<what>()`, and it returns what a look shows without telling anybody
anything. The core already gives each hook a version that returns the property
as written. Every object has `get_display_name` and `get_display_description`,
rooms and players have `get_display_contents`, and rooms have
`get_display_exits`. Give an object of yours its own to show it your way.

A display hook decides only what a look shows. The truth is in the properties,
which are `name`, `description`, `contents` and `exits`. So code that acts on an
object reads the property, never the hook. Beside the display hooks are the
*message* hooks, such as `get_take_msg`, which return a message in place of its
property (below).

One verb does tell, and that is `look_self()`. The room's `look` runs it on what
you look at, and on the room when you look around. It also runs on a room you
walk into. Every object has one. It tells the player the object's name, then its
description, each as its display hook returns it. A room's `look_self` goes on
with what is here, a player's with how they are and what they carry, and a
container's with what is in it.

## The display hooks

- `get_display_name` is how the object appears wherever the world shows it. That
  is in what is here and what someone carries, when someone looks at it, in
  `@examine`, on the room card, and as `{thing}` in a message. Its `name` stays
  as it is. Whoever says or does something is named by their `name` as written
  instead. That covers speech, poses, arrivals and departures, `page` and
  `@who`, and `{name}` in a message. A player's name is unique, so no
  `get_display_name` can pass off what one player says or does as another's.

  The world asks `get_display_name` only when something wants to show or use the
  name, and reading the line you type never asks it. A command finds the object
  by its `name`, by its `aliases`, and by the last name it showed you. So once
  you have seen *a lit lamp*, `take lit lamp` and `take brass lamp` both find
  it. A name that changes each time it is shown answers only to the newest. If
  your `get_display_name` fails, the name as written is shown.

  A verb of yours asks for a name the way the world's verbs do, with
  `name_of(thing)`. That counts as showing it to the player the task runs for.
  For the many objects that keep the `get_display_name` every object has, it
  runs no verb. A look names each person by their `name` as written too. So a
  player's own `get_display_name` shows only in `@examine`, and commands never
  learn another name for a player from a look.

  Here is a lamp with its own property `lit`, true or false:

```python
def get_display_name():
    """The lamp's name, and whether it is lit."""
    return "a lit lamp" if this.lit else this.name
```

- `get_display_description` is its description wherever the world shows it. That
  is what `look` shows after its name, and on the room card. Every object has
  one, which returns its `description` as written. Its `look_self` asks it, so
  your own `get_display_description` shows however the object is looked at. Here
  is the lamp again:

```python
def get_display_description():
    """The lamp's description, and whether it is lit."""
    return this.description + (" It is lit." if this.lit else " It is cold.")
```

  A room of yours can name its ways out after its description. Others may dig
  doors after you write the description, and this names each one as it comes:

```python
def get_display_description():
    """The hall's description, then its doors."""
    doors = [way.direction for way in this.exits if way.obvious]
    if not doors:
        return this.description
    return this.description + " Doors lead " + english_list(doors) + "."
```
- `get_display_contents`, on a room, returns what a look lists of what is here.
  That is the things and the people in it, in order, except the player looking.
  The room's `look_self` names each thing by its `get_display_name`, as in
  `You see a brass lamp here.`, and each person by their name, as in
  `Bob is here.` Those lines are the room's card in the window, so what yours
  leaves out is not on the card. But it is still here. It is in the room's
  `contents`, and a command still finds it by name. So code that acts on what is
  here, such as a verb that counts who is in the room, reads `this.contents`,
  never `this.get_display_contents()`.

  On a player, it returns what they carry, which looking at them lists under
  `Carrying:`.

  To leave a thing out of a look, you need no code. Every thing has `obvious`,
  just like an exit. Untick it in the thing's form in the objects pane, and the
  thing is no longer in `look`, on the room's card or in what Tab offers. Here
  is a trapdoor under a rug. Make both, drop them in a room of yours, untick
  obvious on the trapdoor, and describe the rug:

```
> @create a trapdoor
> drop trapdoor
> @create a rug
> drop rug
> @describe rug as A threadbare rug. One corner is turned up.
> look
The Study
A room like any other.
You see a rug here.
> look trapdoor
a trapdoor
You see nothing special.
```

  `look trapdoor`, `open trapdoor` and `take trapdoor` still find it, because it
  is still here. Only a thing that belongs to the room's owner, or to a wizard,
  is left out this way. A thing of anyone else's is always listed, so nobody can
  leave a hidden thing in your room to listen to what is said there. `Carrying:`
  follows the same rule, because a player owns themself. It leaves out a hidden
  thing of theirs or of a wizard's, and lists anyone else's. The objects pane
  still lists every thing in the room, because it shows what is really there.

- `get_display_exits`, on a room, returns its ways out, in order. The row of
  exits above the command line shows them, and `@exits` lists them. Every room
  has one, which returns its exits except the hidden ones. A way out need not be
  an exit. A dict such as `{"direction": "down"}` is a way that your room's own
  `huh` takes, like the passages in [A
  maze](/guide/programming/changing-rooms#a-maze). Its chip runs `down` as if it
  were typed. If yours fails, or returns anything else, the room's exits show
  instead. Call `this.tell_exits()` when what it returns changes while people
  are here, and their row of exits shows the change.

- `look_self` is how looking at the object shows it. Give an object of yours its
  own to show more. Call `inherited()` first to show what it shows now, then
  tell the rest. In a room, `inherited()` tells the whole room as one card, and
  your lines show after it as a block:

```python
def look_self():
    """The room as any room shows it, then the draught."""
    inherited()
    player.tell("A cold draught blows from the north.")
```

  A `look_self` that tells its own lines and calls no `inherited()` shows only
  those. In a room, there is then no room card, only your lines. Only the
  world's own look makes a card, so a line of yours that reads like one is still
  a block with your tag. Either way the window knows which room you are in,
  because the world tells it that separately from what any look shows. So the
  row of exits stays right. On a thing or a player, what `inherited()` tells and
  what you tell after it show as one block, because one run tells them all.

So change the text with `get_display_description`, what is listed with
`get_display_contents`, and the rest with `look_self`. To change `look` itself,
give the room its own `look`. With `thing: Obj | str | None = None`, it also
gets the words that name nothing here, like a detailed room's `look`. A thing
can add a command that starts with `look`, such as `look behind <this>`, but not
in a room whose `look` takes words, because the room's command comes first.

To call a display hook from code, give it nothing, as in
`here.get_display_name()` or `lamp.get_display_description()`. Like every verb
you call, it already has `player`, the player your task runs for. So
`here.get_display_name(me)` is a `TypeError`.

Until core 17 the display hooks were `get_name`, `get_description`,
`get_contents` and `get_exits`. The upgrade to core 17 renamed every verb of
those names, and every call of them, so an old name does nothing now.

## Message hooks

A message, such as a thing's `take_msg`, is said the same way, through the
object's `message(name, fields)`. When the object has a verb named `get_` plus
the message's name, what that verb returns is the message. It is filled in just
as the property would be, with the fields the saying verb gives and the name and
pronouns of whoever does it. So the lamp can say something else when it is lit:

```python
import random


def get_take_msg(fields):
    """What whoever picks up the lamp is told: of its light, if it is lit."""
    if this.lit:
        return "You take {thing}. Its light swings across the walls."
    return random.choice(["You take {thing}.", "You pick up {thing}, which is cold."])
```

`fields` is what the saying verb passed. For `take`, that is `thing`, the lamp
itself, and `this`, where it was. Each is an object, so the message marks its
name, and each player who sees it is shown the name they would see. The message
you return can name them, along with `{name}` and the pronouns of whoever does
it. A value that is not a string, or an empty one, says nothing, just like an
empty message. The same works for any message, such as `get_arrive_msg` on a
room, `get_use_msg` on an exit, or `get_otake_msg` for what the others see. A
verb of yours gets a message the way the world's verbs do.
`this.message('glow_msg', {'thing': this})` returns the text filled in, as a
`Text` that marks the lamp's name, or `''` when it says nothing ([Prototypes for
the gallery](/guide/programming/objects#prototypes-for-the-gallery)).

## A name is a property or a verb

A name is a property or a verb, not both. `this.lit` reads a property and
`this.rub()` calls a verb, so an object with both under one name would answer
the wrong one. So a new property is refused when its name is a verb of the
object, of what it is made from, or of what is made from it. A new verb whose
name is such a property is refused too, and the refusal says "open is a verb of
this object already, and a name is a property or a verb, not both". So is a new
parent from `chparent`, or an imported package, that would give an object both.
That is why a container's flag is `opened` and its command `open`. It is also
why a room's exits are its `exits` and `@exits` is its verb `show_exits`.

## What no hook changes

Some views always show what is really so, and no hook changes them:

- `@who`, which names each player and where they are,
- looking at a player,
- `whisper` and `page`,
- the owner `@examine` shows.

Each player shows there by their own name, which no room or thing can change.
So everyone can always tell who they are with, and gagging and reporting
work. A room can show a stranger in someone's place, or leave someone out of
`look`, as a dark room does. But `@who` and `@examine` still tell the truth.

`@examine` shows a description the same way `look` does, through
`get_display_description`. So an object's code chooses those words, and they can
look like anything, even like `@examine`'s own lines. That is why the window
shows them as a quote, set apart from what `@examine` says itself.
