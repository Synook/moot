# Things

How to make things, move them, set them out on a table, give them properties and messages, lock them and recycle them.

## Making things

```
> @create a brass lamp
You create a brass lamp (#34).
> @create container called a wooden box
> @create note called a shopping list
```

The kinds are `thing`, `container`, `note`, `sign` and `chatterbox`. What you
make starts in your hands. That is not a move, so nothing is asked, even of a
thing whose prototype refuses ever to be moved. `drop` it to leave it in the
room.

Anyone can pick up a thing that is not locked, and carry it off. Lock what
should stay where it is, such as a notice board, with `@lock board with here`
(Locking things, below).

To make something from any other object, a prototype in the gallery or one of
your own, name it with `from`. Give its number, or name something you carry or
that is here:

```
> @create from #17 called a green parrot
You create a green parrot (#32) from generic chatterbox (#17).
> @create from green parrot called a red parrot
```

You can make things from what is yours, and from anything that is fertile.
Everything in the gallery is fertile. What you make has everything its
prototype has, until you change it.

To change what something of yours is made from, `@chparent` it to another
prototype. Name the prototype the same way as for `@create from`:

```
> @chparent lamp to #17
You make a brass lamp (#34) a child of generic chatterbox (#17).
```

It takes the new prototype's verbs and properties. When its old prototype
gave it a property that the new one lacks, it keeps its value, so nothing is
lost. For example, a box you `@chparent` back to a plain thing keeps `opened`
and its messages, and `@chparent` tells you so.
In the objects pane, **change**, after the Parent in an object's view, does
the same. Only a wizard changes the parent of an object others are made from,
or makes a player anything but a player.

## Moving things

```
> @move lantern to here
You move a brass lantern (#34) to The Garden (#24).
> @move #34 to nowhere
You move a brass lantern (#34) to nowhere.
```

- The thing is one you carry or that is here, or its number. It can't be you.
  To move yourself, walk.
- The place is `me`, `here`, `nowhere`, a number, or something you carry or
  that is here, such as an open box.

You can move what you own, and a wizard can move anything. A locked room, a
closed box or a plain thing can refuse it ([What an object decides for
itself](/guide/building/sharing#what-an-object-decides-for-itself)). In the
objects pane, **move**, after the Location in an object's view, does the same.

## A table that shows what is on it

A thing that shows what it holds lets people name what is in it or on it by
where it is: `look note on table`, `take coin in box`, `take all from shelf`.
Its `shows_contents` decides it. Only you, as its owner, and its own verbs can
change it. A container sets it as it opens, so a container left open makes a
table:

```
> @create container called a wooden table
> @describe table as A heavy oak table.
> open table
> drop table
> @put_msg table is You put {thing} on {this}.
> @oput_msg table is {name} puts {thing} on {this}.
```

Then anyone can `put note on table`, `look on table` and `take note on table`.
`put` takes `in`, `into`, `inside`, `on` and `onto` alike. Leave the table
open. A closed table shows nothing, and nothing goes on it or comes off it.

A glass case is a *transparent* container. It shows what it holds while it is
closed too. Put in what it shows, then tick `transparent` in its form in the
objects pane:

```
> @create container called a glass case
> open case
> put medal in case
```

Then close it and lock it with a key. A container reads `transparent` as it
closes, so tick it first.

```
> close case
> @lock case with silver key
```

Everyone sees the medal. Only you and whoever carries the silver key can open
the case. A container made from the gallery can be transparent from the start.

A container locked with a key shows what it holds to everyone, while it is open
or transparent. So anyone here can look at a thing inside it, and read a note
there with `read note in case`. The lock keeps things from being taken, not
from being seen. Whoever has the key takes from it with `take coin from chest`.
Nobody else moves anything in or out of it, or opens or closes it. And anyone
who programs can read a note's text wherever it is, in a closed box or in your
hands. So a note is no place for a secret. See [Keeping a
secret](/guide/programming/permissions#keeping-a-secret).

What a container shows and what it lets through are separate settings.
`opened` says whether things go in and out. `shows_contents` says whether
people can see and name what it holds. Opening it sets `shows_contents`, and
closing it sets `shows_contents` to `transparent`. Its form in the objects pane
sets each one separately.

For a thing of yours that holds things, such as a shelf whose `before_move` lets
things on, set its `shows_contents` to true in its form in the objects pane.
Then anyone here can take what is on it, just as from the room, unless that
thing is locked. Nobody names what a player carries by where it is, such as
`take coin in Bob`, no matter what their `shows_contents` says. That rule is
only about naming. Looking at a player still lists what they carry, and anyone
who programs can list it from anywhere
([Keeping a secret](/guide/programming/permissions#keeping-a-secret)).

## Properties of your own

A *property* is a value an object keeps, such as a lamp's `lit`. Add one to
something of yours with `@property`, then the thing, a dot and its name:

```
> @property lamp.lit false
You add the property lit to a brass lamp (#34). Its value is false. Its perms are rc.
> @property lamp.owner_note "Polish it weekly." r
> @property lamp.charger #35
```

- The value is JSON: `12`, `"some text"` in double quotes, `true`, `[1, 2]`
  or `{"a": 1}`. Without a value, it is `null`.
- An object is its number, such as `#35`.
- The perms come last, letters of `r`, `w` and `c` (see
  [Who may do what](/guide/programming/permissions)). Without them, they are
  `rc`, so anyone can read it. And on each thing made from yours, that
  thing's owner owns its value.

In the objects pane, **Add property** on an object's view does the same. Its
**Type** chooses what the value is, and the box to fill in for it: Text, a
Number, True or false, a List, a Dict, an Object you find by its name or
number, or JSON as typed. It starts as Text, empty. Choose the type a verb
will use. A property added as text stays text, so a verb that sets it to
`True` fails the check. In JSON, write `true`, `false` and `null`, and an
object as `{"__obj__": 34}`. To add a verb that uses a property, see `@verb`
in [A first verb](/guide/programming/first-steps#a-first-verb).

To change a property's perms afterwards, click its perms beside it in its
object's view, such as `r`. Tick the letters you want, then choose **Save
perms**. `@property` sets them only as it adds the property. A property made
without `c` stays yours on every copy. See [Offering a prototype of your
own](/guide/building/sharing#offering-a-prototype-of-your-own).

## Messages

Rooms, exits and things say things as people use them. What they say are
their *messages*. These are properties whose names end in `_msg`, and you
change them without writing code.
`@messages` lists what something says, each as a line you can type with new
text to change it:

```
> @messages box
Messages of a wooden box (#35). Type a line with new text to change it:
@take_msg box is You take {thing}.
@otake_msg box is {name} takes {thing}.
...
> @take_msg box is You heave {thing} onto your back.
The take_msg of a wooden box (#35) is now: You heave {thing} onto your back.
> @otake box is {name} heaves {thing} onto {their} back.
```

You can leave off the `_msg`, like `@otake box is ...` above. `@take_msg box
is` with nothing after it makes the box say nothing as it is taken. You can
change only what is yours, but anyone can list the messages of anything. Each
message is in the object's form in the objects pane too, which says what it is
for.

A message is one sentence, and one line. A line break in it is a space when
it is said, and so is one in a field such as a name. To make a thing say
several lines, a programmer writes a verb. Its lines carry a tag with whose
code it is (see [Objects and their properties](/guide/programming/objects)).

Each message fills in fields, such as `{name}` for who does it and `{thing}`
for the thing. [Message fields](/guide/reference/messages) lists every message
and the fields it fills.

Every message also fills in the pronouns of whoever does it, which are
`{they}`, `{them}`, `{their}`, `{theirs}` and `{themself}`. Each has a capital
too, such as `{They}` at the start of a sentence. So when Bob's pronouns are
he, `{name} heaves {thing} onto {their} back.` reads *Bob heaves a wooden box
onto his back.* [Message fields](/guide/reference/messages#they-them-their-theirs-themself)
has a table of the words for each set of pronouns. There is no `{you}`, so the
message for whoever does it says *you* and *your* in plain words, as the
`take_msg` above does.

For example, give an exit called *a hedge* the use_msg
`You push through the hedge.` and the leave_msg
`{name} pushes through the hedge.`, and it reads as a hedge. An exit's
`arrive_msg` is unset at first, and while it is unset the next room's
`arrive_msg` is said.

The rooms say these as someone walks through an exit, and as a player goes
`home`. A thing that moves itself with no exit, such as a creature whose verb
calls `move(this, there)`, is not announced. So its verb says its own lines,
or it walks through an exit and the exit's lines are said.

A message is a property its prototype *declares*. To give a prototype of your
own a message, add a property ending in `_msg` and declare it a `str` (see
[Prototypes for the gallery](/guide/programming/objects#prototypes-for-the-gallery)).
`@property lantern.glow_msg "It glows." rc` adds one. Then `@messages` lists it
too. A programmer can make a message a verb instead, which works it out each
time it is said. So a lamp can say one thing when lit and another when dark. See
[What an object shows](/guide/programming/display).

## Locking things

You lock a thing with a *key*. Whoever carries the key, or is the key, gets
past the lock, and so do you and wizards. Here the chest is a container:

```
> @lock chest with brass key
You lock an iron chest with a brass key (#37). Only you, wizards and whoever has the key can take it or open it.
> @unlock chest
You unlock an iron chest. Anyone can take it now.
```

A locked thing can't be taken, and says its `take_failed_msg`: *You can't take
an iron chest. It is locked.* A locked container can't be opened or closed,
and nothing can be put in or taken out. It says its `open_failed_msg`. While it
shows what it holds, it shows it to everyone.

- The key is something you carry or that is here, `me`, or a number such as
  `#37`.
- Several keys go with commas between them, and any one of them works:
  `@lock chest with brass key, silver key, Bob`. Here Bob is a key himself.
- A key carried in a bag still counts.
- A thing inside another that shows what it holds, such as a note in an open
  drawer on a desk, is named by where it is or by its number: `@lock note in
  drawer on desk with here`, or `@lock #30 with here`.

A lock needs no unlocking. Whoever carries the key opens the chest with `open
chest`. `unlock chest with brass key` and `lock chest` change nothing, and say
so. A locked door is different. Its key unlocks it for everyone, and anyone can
lock it again.

`put all in chest` leaves out the chest's own key, so that nobody locks it
inside by accident. But when you name the key, it goes in:
`put brass key in chest`. So a puzzle can keep a key inside its own chest, for
players to get out some other way.

To make something nobody can carry off, lock it with something nobody can carry,
such as the room itself: `@lock statue with here`. Give it its own
`take_failed_msg`, such as *The statue is far too heavy to lift.* A container
locked this way keeps everyone else out of it too. Only you can open or close
it, or put things in and take them out.

## Recycling

`@recycle` and the name of something of yours recycles it for good, once you
type yes:

```
> @recycle red parrot
Recycle a red parrot (#33) for good? Type yes to recycle it.
> yes
You recycle a red parrot (#33).
```

What it held is left where it was. You can't recycle a player, or what others
are made from. In the objects pane, **Recycle**, behind **…** at the top of an
object's view, does the same.
