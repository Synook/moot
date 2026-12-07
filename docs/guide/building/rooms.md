# Rooms and exits

How to dig rooms, connect their exits, describe them, hide exits, and lock a room.

## Your quota

Every room, exit and thing you make is an object you own. The world limits how
many objects you can own, and that limit is your quota. A world may start
everyone with some, or with none. The top of the window shows yours, such as
*3 of 10 objects*. With none, ask a wizard or an admin for some. To see it at
the console:

```
> @quota me
Your quota is 10 objects. You own 3.
Your quota is 10 schedules, the world's default. You have 0.
```

Recycling something you own frees its place. Wizards have no quota. A wizard
or an admin sets anyone's quota with `@quota <person> is <n>`. They set how
many schedules someone can have with `@quota <person> schedules is <n>`. A
schedule is a verb that runs by itself, which [Time](/guide/programming/time)
explains.

## Digging rooms

You can dig from the first room, from your own rooms, and from rooms whose
owner lets others dig (below):

```
> @dig north to The Garden
You dig north to The Garden (#24), with an exit back south.
Look does not list exits. Name them in each room's description with @describe here as ...
```

That makes three objects: the room, the exit there and the exit back. The
directions are:

- `north`, `south`, `east` and `west`,
- the four between them, such as `northeast`,
- `up`, `down`, `in` and `out`.

All but `in` and `out` have a short form, such as `n`, `ne` or `u`. A short
form takes the exit that goes that way, no matter what the exit is called.
Where no exit goes that way, each of those with a short form says *You can't
go that way.* A wizard can add more to `sys.abbreviations`, such as `in`,
`out`, `fore` and `aft`. Any other word is a direction too, and the exit back
is then `back`:

```
> @dig hatch to The Cellar
You dig hatch to The Cellar (#24). The exit back is called back.
...
```

A room you can't dig from says so, and nothing is made:

```
> @dig east to The Shed
You can't dig from The Garden. It isn't yours. Ask its owner to let you, or dig from a room of yours.
```

To come back to the rooms you build, keep a list of them. `@addroom` adds the
room you are in, and `@rooms` lists them. Then `@go garden` takes you to one
by its name, from anywhere. `@rmroom garden` takes one off the list. These are
your own commands, and [Getting about](/guide/playing/getting-about) says more
about them.

## A room others build from

A room decides who digs from it with a verb, `add_exit`. `@dig`, `@connect`
and the objects pane all ask it, as whoever is building. The one every room
has lets its owner and wizards add exits. It also lets anyone add one if the
room is `buildable`. A wizard sets that, and the first room is buildable.

A hall of yours that others build homes off needs its own `add_exit`. This
one lets each player add one door of their own, in any direction. Open the
hall in the objects pane, choose Add verb, name it `add_exit`, and paste this
in place of its code:

```python
def add_exit(way):
    """Let each player add one door of their own to this hall."""
    who = caller_perms()
    if who != owner(this):
        if owner(way) != who:
            fail("This hall takes only an exit of yours.")
        if any(owner(other) == who for other in this.exits if other != way):
            fail("This hall already has a door of yours. It takes one each.")
    inherited(way)
```

`caller_perms()` is whoever is building. `fail()` refuses, in the hall's
words, and `@dig` takes back what it made. `inherited(way)` adds the exit with
the `add_exit` that every room has. A second door is refused:

```
> @dig west to My Shed
This hall already has a door of yours. It takes one each.
```

Others dig their doors after you write the hall's description. To name them
there too, give the hall its own `get_display_description`.
[The display hooks](/guide/programming/display#the-display-hooks) shows how.

## Connecting exits

`@dig` connects the exits it makes. `@connect` connects any other exit of
yours, such as a locked door or an exit made with a form. It also rewires an
exit you dug:

```
> @create from #5 called a hatch
You create a hatch (#30) from generic exit (#5).
> @connect hatch from here to #27 as down
You connect a hatch (#30) from The First Room (#7) to The Cellar (#27), going down.
> @connect hatch to The Garden
```

- The exit is one you hold or that is here, an exit from the room you are in, or
  its number.
- A room is `here`, a number, or the name of a room of yours.
- You can connect from any room you can dig from, to any room.
- Without `from`, the exit keeps the room it leads from. Only its *destination*,
  where it leads, changes, and its form shows that too.
- `as` and a direction at the end gives the exit its direction, the word that
  takes people through it. An exit made with `@create from` has none until you
  give it one.

So anyone can connect an exit of theirs into a room of yours, as you can into
theirs. Only the room's own lock keeps them out (Locking a room, below).

An exit is in no room's contents. Once connected, it leaves your hands, and
you reach it from its room by its direction. In the objects pane, an exit's
view shows where it leads, with **Change** to connect it elsewhere. It also
shows the room it leads from, its *From*. Choose a room there to make the exit
lead from that room. Choose none to make it lead from no room, which takes it
out of its room's exits.

A room's exits are its `exits`, a list in its view. Each exit names the room
it leads from, its `source`. The two always agree, because nobody writes
either. Exits are added to a room and taken out of it only through the room's
`add_exit` and `remove_exit`, which `@dig`, `@connect` and an exit's From ask.
A room's owner, or a wizard, takes an exit out of it. An exit's owner moves it
from one room to another. Writing a room's `exits` in its view, or in a verb,
is refused, and says so.

## Describing

A room is mostly its description. Looking at a room does not list its exits,
so name them in the description:

```
> north
> @describe here as A walled garden. A gravel path leads south, back to the first room.
You describe The Garden.
```

`@describe` works on anything of yours you can name: `@describe south as A
gravel path.`, `@describe me as ...`, `@describe lamp as ...`. `@name lamp as
the old brass lamp` renames something. An exit is called by its direction
until you name it: `@name south as archway`. Its direction stays south, so
`south` and `archway` both go through it, and `@exits` lists it as south.
Since `@exits` lists the exits anyone can see, it is a good check that your
description tells the truth.

An object's `aliases` are other words for it that commands take, such as
`["lamp", "lantern"]`. Set them in its form in the objects pane. Anyone can
read a name and its aliases.

`@describe`, `@name`, the commands that set messages such as `@take_msg`, and
the objects pane all ask the thing to make the change, so the thing has the
last word. A thing of yours can check what it is given, change it or
refuse it, and [Setters](/guide/programming/objects#setters) shows how.

To show more than the description when someone looks, such as whether a lamp
is lit, give it a verb. See [What an object
shows](/guide/programming/display).

A look shows a room as a card in the window: its name, its description, then
what is here and who. The card says whose each thing is, so a thing's name
can't claim to be someone else's. A thing may have any name, a player's too,
and the card marks it as a thing. The world cuts a look at 16,000
characters, and each line of it at 4,000. So a very long description pushes
what is here and who off the end of the card. Keep a room's description short,
and put more in details or things to look at.

## Hidden exits and things

An exit is *obvious* unless you say otherwise. Untick obvious in its form, and
`@exits` no longer lists it, nor does the row of exits above the command line.
It still works for whoever types its direction. So a secret door is a hidden
exit and a description that hints at it.

A thing is obvious too. Untick obvious in its form, and a look around no
longer lists it, nor does the room card, nor Tab. It is still there, so
`look trapdoor` and `open trapdoor` find it by its name. Only a thing of
yours, in a room of yours, can be hidden this way. A thing someone else leaves
in your room is always listed. So nobody can hide something in your room to
listen to what is said there.
[The display hooks](/guide/programming/display#the-display-hooks) has an
example, a trapdoor under a rug.

## Locking a room

```
> @lock here
The Garden is locked. Only you and those you @allow can come in.
> @allow Bob here
> @disallow Bob here
> @lock here with brass key
> @unlock here
```

A locked room lets in its owner, wizards and the players it allows. Locked
with a key, it also lets in whoever carries the key. So one brass key can open
a locked door, a chest and a room. `@unlock here` takes the key away too. A
room that allows you in can be your home.

Locking keeps people out, but whoever is there already stays. To make someone
leave, eject them:

```
> @eject Bob
You eject Bob from The Garden.
```

Bob goes home, or to the first room. Nothing in the room can keep him in, and
nor can he. Lock the room first, and he can't walk back in. You can't eject a
wizard, an admin or yourself, and only the room's owner can eject anyone. The
room tells Bob and everyone there what happened in three messages, which you
can change like any other message. `eject_msg` is what you are told,
`oeject_msg` what the others see, and `ejected_msg` what Bob is told. Each
fills `{name}` with you and `{person}` with whom you eject:

```
> @ejected_msg here is {name} shows you the door of {here}.
```

Eject a thing someone else left in your room the same way:

```
> @eject a notice from lark
You eject a notice from lark from The Garden.
```

It goes back to its owner, into their hands, wherever they are, and what it
holds goes with it. Nothing in the room can keep it, and nor can the thing.
Its own code can still bring it back. Then `@eject` says so, and tells you
to lock the room and eject it again. When its owner is gone, it goes nowhere.
You can't eject a thing of yours, because you can take it or `@move` it. Nor
can you eject a wizard's thing.

`@eject` reads its words as a person first, even when they are only the start of
a name, or the full name of someone who isn't here. So eject a thing whose name
looks like a person's by its number, such as `@eject #31`. An exit is not a
thing, so to take someone's exit out of your room, choose none as its From in
the objects pane. Three more messages say what happened to a thing.
`eject_thing_msg` is what you are told, `oeject_thing_msg` what the others see,
and `ejected_thing_msg` what its owner is told. Each fills `{thing}` with the
thing.
