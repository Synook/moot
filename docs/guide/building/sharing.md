# Sharing

How to make things from the gallery, offer your own, and share commands with command sets and features.

## The gallery

Click in the search box at the top of the objects pane, and the gallery opens
under it. It lists the prototypes you can make things from, most used first,
with a count for each. Choose one by clicking it, or with the arrow keys and
Enter. Then choose **Create from this** and fill in its form. It is made in
your hands or here, with nothing to program. Each field says what it does.

A prototype's property without `c` stays its owner's on your copy. Only they
and wizards can change it there, and you can't. They can read and change it on
your copy at any time. Above **Create**, the form names each such property and
whose it stays, such as *The value of notes stays Juniper's on your copy.* A
prototype with none has no such line.

Any object you can make things from has Create from this. Type in the same box
to find it. **Can make from** lists them all, and **Mine** lists what you own.
Escape closes the list and keeps what you typed.

**Made from…** lists what is made from one object, however far down. Choose
**made from** or **not made from**, then a prototype. The generic room, exit,
thing and player are a tap each. Find any other object by its name or number.
So **not made from** and the generic exit lists everything but exits. A chip
under the box says what it keeps, and its cross clears it. Each of these
narrows what the others list, and what you type.

Besides the kinds that `@create` makes ([Making things](/guide/building/things#making-things)),
the gallery has the **locked door**, the **social
poses**, the **donation box**, the **echoing hall** and the **detailed room**.
It also has the prototypes other builders offer (below). A room made from the
gallery starts nowhere, in no one's hands. Connect an exit to it, or go there
with `@go` and its number.

- A **sign** shows its *text* to whoever reads it or looks at it.
- A **chatterbox** answers what is said near it. Its *replies* map a word to
  what it says back, and it says its *greeting* to whoever walks in. `{name}`
  in either is the person: `{"hello": "Hello yourself, {name}!"}`.
- A **locked door** keeps everyone but you, and whoever has its *key*, from
  going through while it is *locked*. Make one with its key set in its form.
  Hold it, and dig through it:

```
> @dig north through oak door to The Vault
> unlock oak door with brass key
> lock oak door
```

  A locked door locks only that way in. `@go`, `@join` and a verb's `move()`
  still reach the room behind it. To keep people out of a room, lock the room
  too: `@lock here with brass key`. Then only you, those you `@allow` and
  whoever has the key get in, whichever way they come. The two locks are
  separate. A room can have a locked front door and an open back door.

- The **social poses** are a feature, whose commands work for you anywhere
  once you `@add-feature` it. You can also make your own from it, with your
  own messages (see Features, below).
- A **donation box** takes anything you give it with `give coin to box`,
  while a plain thing takes nothing. It says its *thanks_msg* to the giver.
  What is given to it stays in it.
- An **echoing hall** is a room that says back to everyone in it any line that
  fits no command. It says it with its *echo_msg*, such as
  *The hall echoes: hello*. Its exits still work. Make one, or
  `@chparent here to` it.
- A **detailed room** shows more of what someone names, such as a window,
  from its *details*. See
  [A detailed room](/guide/programming/changing-rooms#a-detailed-room).

## Offering a prototype of your own

Anything of yours can be a prototype that others make things from. What they
make has everything yours has, such as its description, its messages and its
verbs. Two steps put it in the gallery:

1. `@fertile lantern` lets anyone make things from your lantern. Until then
   only you and wizards can. `PATCH /api/objects/<id>` with `{"fertile":
   true}` does the same through the editing API.
2. Set its `gallery` property to true. In the objects pane, show your
   lantern. Under **Properties**, open **Inherited**, since every object has
   `gallery`. Click the pencil on its row, tick the box, and choose **Save**.

A property without `c` keeps your value on every copy, and the copy's owner
can't change it. Your own verbs and console still can. That suits what only
your verbs should change, such as a game's score. It also suits a notice
board that others post on through your `post` verb, since your verb writes its
lines on every copy. But then the copy's owner can't clear their own board,
and you can change what is on it, so say so in its description. `@create from`
and the gallery's form tell whoever makes a copy which of its values stay
yours, and `@fertile` names each such property. When you give a property `c`,
by clicking its perms in the objects pane, each copy's owner has their own
value. Then your verbs can't change it on someone else's copy. `@property`
makes a property `rc` unless you say otherwise.

From then on it is in everyone's gallery, with a form for what it declares a
builder sets. See
[Prototypes for the gallery](/guide/programming/objects#prototypes-for-the-gallery).
What is made from it belongs to its maker. Only the prototype's own `gallery`
counts, so what is made from it is not offered in turn. Setting `gallery` to
false takes it out of the gallery again. `@infertile lantern` stops everyone but
you making things from it. What was made from it stays.

The gallery lists first what has been made from most. A new prototype starts
near the end, and rises as people make things from it. Being fertile is
enough for others to make things from it, with `@create from` or from its view
in the objects pane. The gallery is how they find it.

## Giving things to someone else

Only a wizard changes who owns something. To let another player have a thing
like yours, make it fertile with `@fertile`, and they make their own with
`@create from`. Their copy has your verbs, and its own values of each property
with `c` (Offering a prototype of your own, above).

A wizard can make someone else the owner of something with `@chown`. This is
for when a builder leaves and their rooms should go on with someone who stays.
`@toad`, beside it, leaves a former player's things to the toad.

```
> @chown #32 to Bob
Bob now owns a wooden chest (#32). So do its properties and verbs that were Alice's.
> @chown here to Bob with its things
Bob now owns The Garden (#24). So do its properties and verbs that were Alice's. So do 2 things in it that were Alice's.
```

- Its properties and verbs that were its owner's change owner too. So it works
  for the new owner as it did before. Its verbs run as them, and write what
  they wrote before.
- What on it belongs to anyone else stays theirs. What it inherits stays its
  prototype's.
- `with its things` does the same for what it holds that was its owner's, and
  what that holds. It leaves the people in it, who own themselves, and what
  they carry.
- The new owner must be able to own it all within their quota. A wizard has
  none.
- A player is never given to anyone.

A wizard's verb does the same with `chown(obj, who)`, and the editing API with
`PUT /api/objects/<id>/owner`. In the objects pane, **give to…**, after the
Owner in an object's view, has a box for *with its things*.

With two notes in your hands, `@examine note` asks which you mean, by number.
`@examine #31` shows one of them as a card, with its number, its prototype,
its owner and where it is. The window can open that card in the editor.

## Who has which command

A command belongs to the object it is about. So to change how something
works, you go to that object.

| Commands | Whose they are |
|---|---|
| `look`, `say`, `emote`, `go`, an exit's direction, `@exits` | the room you are in |
| `@lock here`, `@unlock here`, `@allow`, `@disallow` | the room you are in, for its owner |
| `@lock <thing> with <key>`, `@unlock <thing>` | the thing you name, for its owner |
| `put`, `open`, `close`, `read`, `write`, `lock`, `unlock` | a container, a note or a sign, and a locked door |
| `inventory`, `take`, `get`, `drop`, `give`, `home`, `@go`, `@who`, `@lastlog`, `page`, `whisper`, `@examine`, `@gag`, `@report`, `help` | you |
| `@dig`, `@create`, `@describe`, `@name`, `@messages`, `@recycle` and the rest | the building commands, which everyone has |
| `@verb` | the programming commands, for programmers |
| `@grant`, `@boot`, `@toad` and the rest | the admin commands, for admins and wizards |
| `wave`, `bow`, `hug` | the social poses, a feature |

`help` lists what you can type where you are, under whose it is. It names the
command sets you have last, and `help building` lists the building commands.
`help` and a command says what it does, such as `help @dig`.

When two commands fit a line, yours wins. After yours come your command sets,
then your features, then the room's, and last the commands of the thing you
name. So nothing anyone drops can take over your commands or the room's. A
thing still answers a word that nothing before it takes, such as `read`.

So a room decides how looking, talking and leaving work in it. A thing decides
how it is taken, dropped and given, because your `take` asks each thing you
name to take itself with its own `take` verb. And some commands are yours
alone. `page`, `whisper`, `@who`, `@examine`, `@gag` and `@report` work the
same in every room, and no room or thing can change them.

## Command sets

The building commands are a *command set*, a group of commands that are yours
wherever you are. Which sets you have depends on what you may do. There are
three:

- The **building commands**, such as `@dig`, `@create` and `@describe`.
  Everyone has them.
- The **programming commands**, `@verb`. The programmer grant gives them.
- The **admin commands**, such as `@grant`, `@boot` and `@toad`. The admin
  grant gives them.

A wizard has all three. `@features` lists the sets you have, and `help` lists
their commands under each set's name. A command of a set you lack says what it
takes:

```
> @boot Bob
I don't understand that. @boot is an admin command. It takes the admin grant.
```

Of the admin commands, `@chown`, `@wizard` and `@dewizard` are for wizards
alone. `help` still says what each of them does, such as `help @chown`.
[Running a world](/guide/moderating/) says what each admin command does, and how
to look after the people in a world.

## Features

A *feature* is a thing whose commands work for you anywhere:

- `@add-feature` and the thing adds it. Name it as held, here, or by its
  number.
- `@remove-feature` takes it away.
- `@features` lists yours, after your command sets.

The gallery has one, the *social poses*. Add it, and `wave`, `bow` and `hug
<person>` work for you anywhere.

You can add a feature of your own, or one that is fertile. You can also add
one whose owner has made it a feature by setting its `feature` to true, in its
form. Its owner shares its commands that way without letting anyone make
things from it.

To make a feature, give a thing verbs whose commands have no `<this>`, such as
`wave` (see [Commands](/guide/programming/commands)). Then set its feature. Or
make your own from the social poses with `@create from #16 called my poses`,
using the number the gallery shows. Add it, and change what it says with its
messages: `@owave my poses is {name} waves both arms, wildly.`

A feature's commands come after your own and your command sets, and before
the room's. So your own `say` is always yours, and a feature's `wave` comes
before a room's. When two features offer one command, the one you added first
wins. You can have twenty features at most. Command sets don't count toward
them.

A command without `<this>` on a thing you carry works only once the thing is
a feature. Until then, typing it says so:

```
> stats
I don't understand that. Your kit has a stats command. Add it as a feature to use it: @add-feature kit.
```

A game keeps what belongs to each player on a thing they carry, such as a kit.
A player can't be given a new parent, but a kit can be made from yours.
[A game's state for each player](/guide/programming/permissions#a-game-s-state-for-each-player)
shows how.

## What an object decides for itself

Some rules are for an object to decide. The world asks the object by calling
a verb of its prototype. A prototype of yours can answer differently with a
verb of the same name. See
[Overriding a verb](/guide/programming/objects#overriding-a-verb). Four rules
are worth knowing, and for two of them the gallery has a prototype that shows
how.

**What comes in.** Every move asks `before_move` of everything it concerns:
the thing moved, where it comes from, where it goes, and anything else in either
place. Any of them can refuse the move with `fail()`.

One move is different. When a player moves by their own command, by walking
out or with `home`, `@go` or `@join`, the world asks neither the room they
leave nor anything in it. So no room can keep a player in. The room still hears
the move afterwards, with `on_move`. The exit they walk through is asked
instead, so a locked door still refuses them.

So `before_move` is asked in three roles. A verb that overrides it tells the
roles apart by the move's `event.subject` (the thing moved), `event.source`
(where it comes from) and `event.destination` (where it goes). A container's
`before_move` is the example. It keeps things from going in or out while it
is closed, but it can itself be carried while closed:

```python
def before_move(event):
    """Nothing goes in or comes out while this is closed."""
    if not this.opened and this != event.subject and (this == event.destination or this == event.source):
        fail(this.name[:1].upper() + this.name[1:] + " is closed.")
```

A plain thing holds nothing, because its `before_move` is the root's, which
refuses anything that would come into it. A player takes what they are given. A
room takes what comes in, but a locked room takes only those it lets in. An open
container takes what is put in it, but never a player. One locked with a key
lets nothing in or out for whoever lacks the key.

A verb can make something in the room you are in, with `create(sys.thing,
location=here)`. In a room that is not yours, the room is asked first, as if
the thing came in. A room that refuses others' things refuses it, and nothing
is made. What you make in your hands, or in a room of yours, asks nothing.

**Giving.** `give coin to Bob` gives the coin to Bob. `give coin to box` asks
the box's `before_move`, since the box is where the coin goes. A plain thing
says *You can't give things to a wooden sign.* An open box takes the coin,
just as `put` would. The gallery's **donation box** takes anything given to
it, and thanks the giver with its `thanks_msg`, such as
*Thank you for a gold coin, Alice!* Open its `before_move` in the editor for
the pattern. It passes the roles it has no rule for on to its parent's verb,
with `inherited(event)`.

**A line no command fits.** What you type that fits no command goes to the
room's `huh`. The one every room has walks you through an exit the line names,
such as `north`. It passes any other line on to your own `huh`, if you have
one. Otherwise it goes to the world's, which sets a message for `@take_msg box
is ...` and says *I don't understand that.* to the rest. A room of yours with
its own `huh` takes every such line first, even the names of its exits. The
gallery's **echoing hall** is one. It says such lines back to everyone in it
with its `echo_msg`, *The hall echoes: hello*. To write one, see [Changing
what a room does](/guide/programming/changing-rooms).

**Coming and going.** When you connect, and you were not in the world, the
world welcomes you. Then it runs your `came_online`, which tells the connected
players in the room *Alice has connected.* Once your connection has gone for
good, your `went_offline` tells them *Alice has disconnected.* A connection
goes for good with `@quit`, a logout, a boot, or a drop that did not come back
in time. This is news of the moment. A player in the room who is not
connected is told nothing, and finds nothing waiting later, just like anything
else said to a player who is not connected. A connection that drops and comes
back in time tells no one anything. Nor does a window that takes your
connection from another.

A player prototype of yours can have its own `came_online` and tell whom it
likes. What these say are your messages `connect_msg` and `disconnect_msg`,
which you change like any other message
([Messages](/guide/building/things#messages)):

```
> @connect_msg me is {name} steps out of the shadows.
> @disconnect me is
```

The second line makes it say nothing. A feature of yours with its own
`came_online` or `went_offline` is called too as you come and go, such as a
mailbox that says how many letters wait.

## Moving things between worlds

An object, and the objects made from it, can be written out as a *package*.
A package is a JSON file another world imports, and it is owned there by
whoever imports it. Use the editing API (`GET /api/objects/<id>/export` and
`POST /api/import`), or the `python -m moot export` and `import` commands an
administrator runs.
