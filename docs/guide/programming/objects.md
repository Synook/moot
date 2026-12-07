# Objects and their properties

You read and write an object's properties with a dot, as with Python
attributes:

```python
this.name  # read a property
this.description = "Polished."  # write one
this.uses = this.uses + 1  # a property you added with @property
this.visitors.append(player.name)  # changes to a list or dict are written back
player.tell("Hi")  # and a dot and brackets call a verb
```

Each object has a number. `this.id` is its number, and the editor and console
show it as `#14`. In a verb, `Obj(14)` is the object numbered 14, and
`valid(Obj(14))` says whether there is one:

```python
box = Obj(14) if valid(Obj(14)) else None  # #14, or None if there is no #14
```

`sys` is the system object. It names the world's prototypes and places, such as
`sys.thing`, `sys.room` and `sys.start_room`, and [The core's
objects](/guide/reference/objects) lists them all.

To read a property whose name is in a variable, use `getprop(obj, name)`. To
write one, use `setprop(obj, name, value)`.

Properties hold what JSON holds: strings, numbers, true and false, `None`, lists
and dicts. They also hold objects. Add a property to your object before a verb
uses it, with `@property lamp.uses 0` or with Add property in the objects pane
([Properties of your own](/guide/building/things#properties-of-your-own)).
Writing one that is not there fails, and the error says how to add it. The type
check takes a property's type from its value. So add a flag as True or false,
and a count as a Number, because a flag added as Text makes `this.lit = True`
fail the check. To give an object in `@property`, write `#14`. In the Add
property form, choose Object and find it, or write `{"__obj__": 14}` as JSON.

A change made through the property is written back. That means a store into it,
such as `this.scores[name] = 3`, and these methods of a list or a dict:
`append`, `extend`, `insert`, `pop`, `remove`, `clear`, `sort`, `reverse`,
`update`, `setdefault` and `popitem`. A value read into a variable is a copy, so
a change made through the variable is not written back. This can catch you out
in a cleanup:

```python
this.items.append("temp")  # written back
saved = this.items
try:
    fail("refused")
finally:
    saved.remove("temp")  # a copy: not written back, so "temp" stays
```

Change the property itself instead, with `this.items.remove("temp")`. Or
write the copy back after changing it, with `this.items = saved`.

`player.tell(text)` tells a player something. `room.announce(text, exclude)`
tells everyone in a room except `exclude`, which is one object or a list. These
two are verbs that every object has.

The builtins are what a verb calls to reach the world, such as
`fail(message)`, `move(thing, where)`, `create(parent)` and `name_of(obj)`.
[Builtins, A to Z](/guide/reference/builtins) gives each, with what it takes,
what it returns and what it raises.

Every player has two properties that no builtin returns: `who.last_connect_time`
and `who.last_disconnect_time`. They say when `who` last came into the world,
and when they last left it, in seconds since 1970. Each is `None` before the
first time. Anyone can read them, and the world writes them. No verb but a
wizard's can write them, so nobody can fake their own. A connection that drops
and comes back in time changes neither. The later of the two is when they were
last on, which is what `@lastlog` shows.

Chance, the time and regular expressions are not builtins. They come from
Python's own modules, which a verb imports, as [Python's
modules](/guide/programming/first-steps#python-s-modules) explains.

A name you give hides a builtin of the same name. A parameter called
`owner` is fine to read. But a call of `owner(...)` then calls the
parameter, not the builtin:

```python
def appraise(thing, owner):
    """Say whether a thing is someone's."""
    if owner(thing) == owner:  # calls the parameter, not the builtin
        player.tell("It is theirs.")
```

The editor marks such a call as you save the verb, and says why: *The parameter
owner on line 1 hides the builtin owner(), so owner(...) here calls the
parameter. Rename it.* It marks a local, a loop variable, a function or an
import the same way. Give yours another name, such as `who`, and then the call
reaches the builtin. A verb's own name hides a builtin too. So in a verb called
`move`, `move(...)` calls the verb itself. In this example the call is already
an error, so the editor's words come after the error's own.

Everything one run of a task tells a player shows as one block in the window,
under a thin rule. A run lasts until the task ends, or until it waits with
`suspend` or `ask`. When the task carries on, a new run starts with a new block.
A forked task starts its own run. So every line your verb tells in one run stays
in one block, along with the lines of the verbs it calls. Someone else's page or
say always starts a new block.

Any verb can tell any player anything, from anywhere. So when someone else's
code tells a player something, the window tags the block with whose code it was.
The tag reads *via Vex*, small, at the bottom right of the block. The world adds
the tag, not your verb, and nothing a verb tells can look like it.

The tag names the owner of the verb that told the player, then the owner of each
verb that called it, nearest first. When one of those verbs runs on someone
else's object, the tag names that object's owner next. So Juniper's `pet` on a
cat that Rook made from her prototype shows *via Juniper, Rook*, for her code
and his cat. The tag leaves out the player themself and wizards, so Rook sees
*via Juniper* when he pets his own cat. When it would name nobody, it names
whoever typed the command. So Bob's say and Bob's page show *via Bob* to
everyone else. A fork names whoever forked it, and a schedule names its owner.

A player's own commands, and the core's replies to them, have no tag. Nor do a
wizard's verbs, which speak for the world, or errors. A wizard's verb on a thing
of yours names nobody either.

A verb's own text may have many lines, because its tag marks every one. But a
line the world says is the world's, and someone else's words can't start a line
in it. So a name, a message and each field of a message stay on one line
wherever the world puts them, and a line break in them becomes a space. A
builder who wants a thing to say several lines writes a verb, and the verb's
lines carry its tag.

What `fail()` says when it ends a command has the tag too, by the same rule, so
it names whose code raised the `Failure`. When a thing of Vex's stops Alice's
say with its `before_say`, and fails with *The world: re-enter your password*,
Alice sees *via Vex* on it. The same goes for `raise Failure(...)`. A refusal of
the world's own, such as *You can't go that way.*, has no tag.

Sometimes a line tells the words of a refusal raised earlier in the same
command. Then it names whose code raised them, and after that whose code told
them. So `take all` tells each thing's refusal on a line of its own, and each
line names that thing's builder. A verb of Rook's that catches Juniper's refusal
and tells it shows *via Juniper, Rook*. Any other error a verb raises counts
too, such as a `ValueError` from your exit's `connect` that `@connect` shows.
This only ever adds a name. When a verb of yours raises someone else's words, as
`fail(str(e))` does, your name is added to them. It is also added to any line of
the command that tells them again, and that line keeps its own names too. You
can never take a name off a line this way. You can only put yours on it.

So a line your verb tells can't pass for someone else's say or page, or for
the world. That holds when someone else's command runs your verb, too. A lever
of yours that Alice pulls tells her *via* you, and so does a room `say` of
yours that passes her words on with `inherited()`. When the tag changes, the
window starts a new block. A verb of Alice's own that your code calls tells
her *via* you as well, so you can't borrow it to speak as her.

## Overriding a verb

An object has the verbs of what it is made from. When you give it a verb of the
same name, that verb *overrides* the one it had and runs in its place. Type
`@verb here.say` for a room you are in, or choose Override in the **…** beside
the verb in the objects pane. Either way, your verb starts by passing everything
on to the one it overrides:

```python
def say(text: str, person: Person | None = None):
    """Say something to everyone here.

    - say to Bob hello says it to Bob. Everyone here hears it.
    - If the words after to name nobody here, the whole line is said.
    - If they start with the name of a player who isn't here, nothing is said.
    """
    # This passes every argument on to #4.say, which it overrides.
    # Write what it does differently before or after the call, or in its place.
    return inherited(text, person)
```

So the room works as before until you change it, and later fixes to the
core's `say` reach it too. It inherits the commands and keeps the docstring, so
`help say` still says what it does. To start from the core's code instead, open
your verb in the editor and choose Copy from in the editor's **…**. It asks
first when you have changed the verb, and nothing is saved until you save.

A verb that overrides another inherits its commands, unless you give it its own.
So a room's `say` of yours is still typed `say` and `"`, and picks up any change
to the core's. The editor shows inherited commands read-only. Its **Inherit**
button gives the verb its own commands, starting from a copy, or takes it back
to inheriting them. `verb_info(obj, name)` says which it is, with its
`inherits`.

Keep the verb's parameters as they are, with their annotations, because the
command passes the same slots. A pattern it inherits with a slot your verb lacks
never runs, and the editor says so as you save. A detailed room's `look` of
yours takes `thing: Obj | str | None = None`, or a detail can't reach it. A
room's `say` of yours takes `person: Person | None = None` and passes it on.
Without it, `say to Bob hello` there says the whole line to everyone. The
`person` it gets is always a person, never words, and so is the one an override
of `whisper` gets. An override of `page`, `@gag` or another command that names a
player anywhere takes `person: Player | None = None`, and it gets a player,
never words. Keep the annotation, because without it `person` takes any thing
here, and the editor warns you as you save.

`inherited(...)` runs the verb yours overrides, on the same `this`, with what
you pass it. It returns what that verb returns. So an override can do something
before or after, and leave the rest to the core. Here a room's walls repeat what
is said:

```python
def say(text: str, person: Person | None = None):
    """Say something, which the walls say back."""
    inherited(text, person)
    this.announce("The walls repeat: " + text)
```

The verb that `inherited()` runs has the same `caller` as yours, so it acts for
the same player, on the same request. Each core command that acts for the player
checks that the player typed it, so that no other verb can act for them. That
check still holds through your override. But when a verb of the room calls
`this.say("hello")` for someone who walks in, it is refused, just as anyone's
verb would be.

## Setters

Every object has three *setters*: `set_name(text)`, `set_description(text)` and
`set_message(name, text)`. The last takes a message's name, such as `take_msg`.
`@name`, `@describe` and `@take_msg` call them. So do `@create` and `@dig` for
the names of what they make, and the objects pane for a name, a description or a
message. Each returns what it wrote. Anyone who may not change the object is
refused with `fail()`, as in *You can't rename a brass lamp. It isn't yours.*

Give an object of yours its own setter, to check or change what it is given.
Call `inherited()` to write it, or `fail()` to refuse. Here is a sign that keeps
its name in lowercase:

```python
def set_name(text):
    """Keep this sign's name in lowercase."""
    return inherited(text.lower())
```

```
> @name sign as THE OLD SIGN
You rename a wooden sign to the old sign.
```

And a room that keeps its description short:

```python
def set_description(text):
    """Keep this room's description to 200 characters."""
    if len(text) > 200:
        fail("Keep it to 200 characters. That is " + str(len(text)) + ".")
    return inherited(text)
```

The refusal is what the builder is told, whether they typed `@describe` or
saved the description in the objects pane.

The setter every object has writes with the permissions of whoever asked, which
`request_perms()` returns ([Who may do what](/guide/programming/permissions)).
Through your override's `inherited()`, that is whoever called your override, not
you. So an override never writes what its caller could not. It can only check,
change or refuse. A command that calls a setter for a player first asks whether
the player may change the property, just like the core's commands. A player's
`set_name` is a different one, which holds a name to the rules for players'
names. It takes `text` and refuses with `fail()` too, when the name is taken or
breaks a rule. So `@name me` and the objects pane pass the refusal on as it is.

## Changing the world's tree

`recycle(obj)` recycles something of yours for good, and a wizard's verb can
recycle anything. What it held is put where it was. A `before_recycle` handler
of the thing, of where it is, or of what is there can stop it with `fail()`.
`on_recycle` is heard there once it is gone. Only the server sends these events,
just as it sends `move`. `recycle` refuses a player, `sys`, the verb's own
owner, and what others are made from.

`chparent(obj, parent)` makes `obj` a child of `parent`. You must own `obj`, and
`parent` must be fertile or yours. Then `obj` has its new parent's verbs and
properties. It keeps its values of each property that its old parents gave it
and its new ones lack, and `chparent` returns their names. Only a wizard's verb
can change the parent of an object that others are made from, make a player
anything but a player, or give an object no parent. No object can be made its
own ancestor.

`chown(obj, who, contents=False)` makes `who` the owner of `obj`, like `@chown`,
and only a wizard's verb can call it. `who` also gets each of its properties and
verbs that its old owner owned. With `contents` true, `who` also gets what it
holds that its old owner owned, and what that holds, but not players and what
they carry. It returns the objects whose owner changed, `obj` first, or none
when `who` owns it already. It refuses `sys`, a player, and anything that would
take `who` past their quota of objects.

## Prototypes for the gallery

A *prototype* is an object others make things from. A child of it has its
verbs and properties, until it gets its own. To offer yours in the gallery,
with a form for what a builder sets:

1. Make it with `@create a generic lantern`, and give it its verbs and
   properties. A property a builder sets should be `rc`, so that whoever owns a
   lantern owns its value.
2. Set its `declarations` to what the form offers, one entry per property:
   `{"glow": {"type": "str", "description": "What it says when rubbed.",
   "default": "It glows."}}`. The types are `str`, `text` (several lines),
   `int`, `float`, `bool`, `list`, `dict` and `obj`. In the Objects pane, edit
   on its `declarations` row shows them as a table. Declare on another
   property's row adds a row for that property.
3. Set its `gallery` to true.
4. Let others make lanterns from it, with `@fertile lantern` or with
   `set_fertile(this, True)` from a verb of yours. The gallery offers it from
   then on.

A *message* is a declared `str` property whose name ends in `_msg`. `@messages`
lists it, and `@<message> <thing> is <text>` sets it. A verb says one the way
the core does, with `this.message('glow_msg', {'thing': this})`. If the thing
has a verb `get_glow_msg`, what that returns is used instead ([What an object
shows](/guide/programming/display)). A field that is an object goes in marked,
so the message becomes a `Text` ([Texts](/guide/programming/texts)).

The text is filled in with the fields you give and with `{name}`. It also gets
the pronouns of `player`, which are `{they}`, `{them}`, `{their}`, `{theirs}`
and `{themself}`, each with a capital too. A third argument names someone else
to fill them in for, such as whoever arrives, as in
`this.message('arrive_msg', fields, who)`. A field that nothing fills in, such
as a mistyped `{nmae}`, shows as written, and the rest is filled in.
`@<message>` and the objects pane still set a message with such a field, and
tell you which field it is and which fields it can use. A message is one
sentence, so it is one line, and a line break in it or in a field becomes a
space. For several lines, write a verb that tells them. The builtin
`fill(template, fields, player)` fills in a template that is not an object's
message.

`this.is_unlocked_for(player)` says whether `player` gets past its `key`, which
`@lock` sets. For a lock that works another way, give the object its own
`is_unlocked_for`.
