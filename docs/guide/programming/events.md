# Events

Things that happen in the world are *events*, such as a move, an object made,
something said (`say`) or something looked at (`look`). An event goes to what
it is about, to the place where that is, and to everything else there. The
place is its room, or whoever carries it. A move goes to both ends.

An object handles an event with a verb named for it. `before_move` runs before a
move, and can stop it with `fail()`. `on_move`, `on_say` and `on_look` run
after. The verb gets the event, whose `name`, `subject` and `actor` are
attributes. The subject is what the event is about. Each thing the event carries
is an attribute too, such as a say event's `text`, or a move's `source` and
`destination`.

The actor is the object whose verb sent the event. The room sends `say` and
`look`, so a say's actor is the room, and its subject is who speaks. A say
event's `to` is the player it was said to, as in `say to Bob hello` or
`Bob, hello`. It is `None` when it was said to everyone, and for an emote. Your
`take`, `drop` and `give` move what they name, so you are the actor of those
moves. When a thing's own `take` moves it, such as an override that calls
`inherited()`, the thing is the actor of that move. An exit is the actor of a
move through it.

Here is a parrot that answers a word said near it:

```python
def on_say(event):
    """Squawk when someone mentions crackers."""
    if event.subject != this and "cracker" in event.text.lower():
        this.location.announce("The parrot squawks: CRACKER!")
```

A verb whose name starts with `on_` or `before_` handles an event, and takes the
event. When something happens, the world also calls a few verbs with other
names. These are *hooks*, which handle no event, so a hook takes the arguments
it needs. A room of yours is told when someone comes and goes, after its
`on_move`, through `entered(who)` and `left(who)`:

```python
def entered(who):
    """Greet whoever comes in."""
    who.tell("Bees hum among the roses.")
```

A player is told as they connect, and once they have gone for good, through
`came_online()` and `went_offline()`. Each of their features hears it too,
with a verb of the same name.

## Keeping things out

A room that keeps people out overrides `before_move`. It runs the room's own
checks first, with `inherited`:

```python
def before_move(event):
    """The vault lets in only whoever carries the golden key."""
    inherited(event)
    who = event.subject
    keys = [t for t in who.contents if t.name == "a golden key"]
    if event.destination == this and isa(who, sys.player) and not keys:
        fail("The vault door will not open for you.")
```

A room can keep people out, but not in. When a player moves by their own
command, the world asks neither the room they leave nor anything in it. That
covers walking out, `home`, `@go`, `@join`, and anything else their own command
does. The room's `before_move` doesn't run for it, so nothing there can refuse.
The room still hears the move after it, with `on_move`, `entered` and `left`.
The exit they walk through is still asked, so a locked door still keeps them
from walking through it. `home`, `@go` and `@join` go through no exit. This
holds in a wizard's room too. A room still keeps things in, though. Its
`before_move` still refuses a thing that would be taken from it, and a closed
container still keeps what it holds.

But a room can't keep a thing from `@eject`. The room's owner uses `@eject` to
send a thing that someone else left there back to whoever owns it, into their
hands. The world asks only the thing's owner, so neither the thing, nor the
room, nor anything in it can refuse. When the thing's owner refuses it, or is
gone, it goes nowhere. No verb of yours can make such a move. Only a wizard's
verb can, by naming the owner with `set_player()` first, which is what the
core's `@eject` does.

## Exits

A room's exits are in its `exits`. They change only through two of the room's
verbs, and nobody writes them directly, so `this.exits = ...` is refused and
says so. That way they always agree with each exit's `source`.

- `room.add_exit(way)` makes the exit `way` lead out of `room`, and takes it
  from the room it led out of before. It is for whoever can dig from the room,
  which is its owner, or anyone if the room is `buildable`. They add an exit of
  their own. A room's own `add_exit` (below) can also add an exit that belongs
  to the player who digs and leads from no room yet.
- `room.remove_exit(way)` takes it out again, so that it leads from nowhere.
  It is for the room's owner.

A wizard can do either to any room. Each raises `PermissionError` when it
refuses, saying why, and your verb can catch it.

Where an exit leads is its `destination`, which its owner sets. The exit's `use`
takes whoever goes through it, and reads the destination as they go. So a maze
of your rooms can shuffle its exits, each room taking the next one's, in one
line of a verb of yours:

```python
[room.add_exit(way) for room, way in zip(rooms, ways[1:] + ways[:1])]
```

And a door of yours whose own verb says `this.destination = somewhere` leads
somewhere new the next time anyone goes through it. [A boat made from the
room](/guide/programming/changing-rooms#a-boat-made-from-the-room) moves its
exits this way.

`way.use(who)` moves `who` with the permissions of the verb that calls it. So
your verb can walk only what is yours through an exit. But a thing's own verbs
may walk the thing. When the verb runs on the thing itself, `use` moves it with
the core's permissions. So a wanderer made from your prototype walks, no matter
who owns it:

```python
import random


def wander():
    """Walk out of here by a way at random."""
    here = this.location
    if valid(here) and isa(here, sys.room) and here.exits:
        random.choice(here.exits).use(this)
```

Its owner sets it going with a schedule. [Time](/guide/programming/time) says
how. Every room and door it meets still decides whether to let it through. A
locked room lets it in only if its owner may come in, and a locked door only
when it carries the key. A player is never walked this way. Only their own
commands move them.

Walk a thing through an exit when you want the exit's lines. The rooms say the
exit's `leave_msg` and `arrive_msg`, or their own, just as for a player, such as
*Tansy goes north.* and *Tansy arrives.* Or move it directly with
`move(this, there)` and say your own lines, because no room announces a thing
that moves itself without an exit:

```python
def slip(there):
    this.location.announce(name_of(this) + " flicks her tail and slips away.")
    move(this, there)
    there.announce(name_of(this) + " pads in.")
```

Until core 22 the rooms announced such a move too, so a builder could not give
a creature its own lines. A player who goes `home` is still announced.

`add_exit` is how a room decides who builds from it. `@dig`, `@connect` and the
objects pane all ask it, with the permissions of whoever is building, which
`caller_perms()` returns. Give a room of yours its own `add_exit` to let others
dig from it. Refuse with `fail()`, like any command, and `@dig` takes back what
it made. Call `inherited(way)` to add the exit. That runs as you, the room's
owner, with an exit that belongs to the player who digs. This one lets each
player add one door to a room of yours, in any direction:

```python
def add_exit(way):
    who = caller_perms()
    if who != owner(this):
        if owner(way) != who:
            fail("This hall takes only an exit of yours.")
        if any(owner(other) == who for other in this.exits if other != way):
            fail("This hall already has a door of yours. It takes one each.")
    inherited(way)
```

## Events of your own

You make your own events with `emit`. In a bell's verb,
`emit('ring', loud=True)` sends a `ring` event about the bell. A dog in the same
room hears it with `on_ring(event)`, where `event.loud` is true. An object hears
events from beyond its room once a verb on the object calls `subscribe('ring')`.
Then it hears those whose subject or actor is one of its owner's things.

## Handlers in order

Every event but `create` has a `before_` handler too, such as `before_say`,
`before_look`, or `before_ring` for your own `ring` event. All the `before_`
handlers run first, then all the `on_` handlers. They are asked in this order:

1. what the event is about, its `subject`, such as who speaks,
2. the place where that is, such as the room,
3. everything else in that place,
4. for a move, the other place and what is in it.

A player's own move leaves out the second and third, the room they leave and
what is in it. It asks the exit they walk through in their place.

The first `fail()` stops the event, and nothing after it hears the event. So
the subject can refuse first, then the room, then what is in the room. A
room's `before_say` that fails stops every `on_say` there. The room's `say`
tells everyone the words before it sends the event. So a veto stops the
event, not the words. To stop the words, give the room its own `say`
([Overriding a verb](/guide/programming/objects#overriding-a-verb)).

`fail('')` stops the event and says nothing. A veto does not undo what the
verb wrote before it failed. A `before_say` that adds the speaker to a list
and then fails leaves them on it.

Your player is yours, so you can give it verbs. An `on_say` on you hears what
is said wherever you are:

```python
def on_say(event):
    """Note what is said near me."""
    this.overheard = (this.overheard + [event.text])[-20:]
```

Anyone who programs can do the same. So a room whose words must stay private
gives itself a `before_say` that fails. The room is asked before what is in
it.

A handler that fails is reported to its owner, and the event goes on. A `fail()`
in a `before_` handler is a veto. The change is refused even when something
catches the `Failure`, so a verb that does
`try: move(box, here) except Failure: ...` finds the box where it was. A handler
can't wait with `suspend`, because a delivery can't be saved.
