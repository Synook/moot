# Getting about

How to go from room to room, make a home, and take, drop and give things, in as few words as you like.

Looking at a room does not list its exits. A good room's description names
them, such as *A gravel path leads north*. The window also shows them as a row
of chips above the command line. When neither does, ask:

```
> @exits
Obvious exits:
    north to The Garden (#14)
    east to The Shed (#20)
```

To go through an exit, type its direction, such as `north`. Its short form,
`n`, works too, and so does `go north`. Where no exit goes that way, each of
them says so:

```
> n
You can't go that way.
```

A builder can hide an exit, so that `@exits` leaves it out. It still works for
whoever types its direction.

To go straight to a room, give `@go` its number, such as `@go #14`. To reach
rooms you visit often by name, keep a list of them. `@addroom` adds the room
you are in, and `@addroom #14` adds any room. `@rooms` lists them, and
`@rmroom garden` takes one off. `@go` then takes a name from your list, in
full or by the start of its words:

```
> @addroom
You add The Garden (#14) to your rooms.
> @rooms
The Garden (#14)
> @go gard
> @join bob
```

`@join` takes you to wherever someone is. When several rooms on your list
start the same, `@go` asks which you mean, and waits for your answer. A room
you go to this way lets you in as if you walked in. So a locked room lets you
in only if it is yours, if it allows you, or if you carry its key.

No room can keep you in. Walking out, `home`, `@go` and `@join` always leave
the room you are in, whoever built it. A locked door can still refuse to let
you through it, but `home`, `@go` and `@join` go through no door. The room
you go to can still keep you out.

A room's owner can make you leave it with `@eject`. You are told who did, and
from where. You go home, or to the first room when your home is that room or
you have none. You see where you arrive, as when you walk in:

```
Vex ejects you from The Parlour.
The First Room
A bare room. Anyone can @dig an exit from it.
```

If neither your home nor the first room takes you, you go nowhere. Type
`home` to leave.

A room's owner can also eject a thing of yours that you left in their room.
It comes back into your hands, wherever you are, and you are told so:

```
Vex ejects a notice from lark from The Parlour. You have it now.
```

## A home of your own

You begin with no home. Making one is a good first task:

```
> @dig north to My Den
You dig north to My Den (#14), with an exit back south.
> north
> @sethome
My Den is your home now.
```

From then on, `home` takes you back from anywhere. Until you have one, `home`
takes you to the first room. Your home must be your own room, or one whose
owner lets you in with `@allow`. Digging counts against your quota, and so
does anything else that makes an object. [Your
quota](/guide/building/rooms#your-quota) says more.

## Things

| Type | What happens |
|---|---|
| `take rock`, or `get the rock` | You pick it up. |
| `drop rock` | You put it down here. |
| `give rock to Bob` | You give it to someone here. When they are not connected, they find it on their return, and you are told so. An open box or a donation box takes it too, but most things take nothing. |
| `put rock in box`, `take rock from box` | You put it in a container, or take it out. The container must be open. |
| `take all`, `drop rock and lamp` | You take or drop several things at once. See Several things at once, below. |
| `look note on desk`, `take coin in box` | You name a thing inside another by where it is. See Things inside things, below. |
| `read note`, `write remember the milk on note` | You read a note or a sign, or write on a note. |

Things can have their own commands, and `help` with the thing's name lists
them. A thing can be locked: *You can't take the chest. It is locked.* Whoever
carries its key can take it, or open it, and so can its owner. Nothing needs
unlocking. Carry the key and type `open chest`. Without the key, you can't
open or close a locked box. Nor can you put things in or take them out.

## Saying less

You can name a thing in fewer words:

- Leave out `a`, `an` or `the`. `take the rock` takes *a grey rock*. When
  nothing here has the name, the world leaves it out too: `open the drawer`
  says *I see no "drawer" here.*
- `my` names only what you carry. `drop my lamp` drops yours, not one here.
- `Bob's hat` names a hat that Bob carries, when Bob is here. `James' hat`
  works too, for a name that ends in s. `look Bob's hat` shows it. `take
  Bob's hat` says *Bob has a red hat.*
- `his hat`, `her hat` and `their hat` name a hat carried by whoever `him`,
  `her` or `them` names for you. `her` alone is still the person.
- An ordinal, such as `second` or `2nd`, picks one of several things with the
  same name. `take second note` takes the second note the world would list.
- `it` is the last thing a command of yours named. `them` is every thing it
  named, such as the coin and the box of `put coin in box`.
- `him`, `her` and `them` are the last player you named who goes by each.
  Someone who goes by *they* is `them` until you name a thing.

A pronoun names a thing only while it is here, and each player has their
own. Only people have possessives, so `their hat` names nothing while `them`
names things. What is in a box or on a table is named by
where it is (Things inside things, below).

`again` does your last line again, as if you typed it now. So does `g`. If
the world has changed, it may turn out otherwise. A line that failed can work
the second time, such as `take box` once someone drops a box. `@commands
again` shows what `again` would do.

When a name fits two things, the world asks which you mean:

```
> take note
Which "note" do you mean: a yellow note (#24) or a blue note (#25)?
> 2
You take a blue note.
```

Your next line can answer it with:

- its place in the list, such as `2` or `second`,
- the thing's own number, such as `#25`,
- words that fit only one of them, such as `blue`.

A line that starts with a command is a new command instead, such as `take
yellow note`. The question lasts for that one line.

In the window, each thing the question offers is also a button under it. A
tap on one answers for you, as if you typed its name. The console shows the
line as yours. Where two things share a name, each button shows the thing's
number, and a tap answers with the number.

Some commands ask which you mean as they go, such as `@go` when two rooms on
your list start the same. Then the command waits for your answer, and carries
on with the one you chose:

```
> @go garden
Which "garden" do you mean: The Garden (#24) or The Gardener's Hut (#25)?
> 2
The Gardener's Hut
...
```

The same answers work, and so do the buttons under the question. A line that
answers nothing ends the question, and runs as a command. `@abort` ends it
too, and so do ten minutes with no answer.

## Several things at once

`take`, `drop`, `give` and a box's `put` each take several things:

- `take rock and lamp`, or `take rock, lamp and box`.
- `take all` takes everything here that you can carry. People and exits stay
  where they are.
- `take all but lamp` leaves the lamp. So does `take all except lamp`.
- `take all from box` takes what is in the box. `all in box` and `all on
  table` work too.
- `drop all`, `give all to Bob` and `put all in box` do it with what you carry.
  `put all` keeps back the box's own key, so that you don't lock it inside.
  Name the key to put it in.

You get each thing in turn, then what could not go and why:

```
> take all
You take a brass lamp.
You take a grey rock.
You can't take an iron chest. It is locked.
```

Afterwards `them` is all the things you named, and `it` the last of them. A
line can name 50 things at most.

## Things inside things

A note on a desk is not in your hands or in the room, so `take note` does not
find it. Say where it is instead: `take note on desk`, `look coin in box`,
`read note in drawer on desk`. `in`, `on`, `inside` and `from` all work.

You can name what is on a table or in an open box this way. A closed box shows
nothing of what it holds, so nobody can name what is inside. A glass case shows
what it holds while it is closed too. A box locked with a key still shows what
it holds while it is open, or while it is a glass case. Anyone can look at a
thing inside it, or read a note there. Only its owner and whoever has the key
can take from it or put things in. They take with `take coin from box`.

```
> look on table
a wooden table
A heavy oak table.
It contains a yellow note.
> take note on table
You take a yellow note from a wooden table.
```
