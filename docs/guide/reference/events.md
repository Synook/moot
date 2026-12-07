# Events and hooks

The events the world sends, and the verbs it calls by name.

An object handles an event with a verb named for it. `before_<name>` runs
before the change, and can stop it with `fail()`. `on_<name>` runs after it.
An object with no `on_<name>` hears it in `on_event(event)`, if it has one.
[Events](/guide/programming/events) says who hears an event, and in what
order.

Every event has a `name`, a `subject` and an `actor`, which is the object whose
verb sent it. Anything else it carries is an attribute too, such as `event.text`
on a say event. Only the world sends `move`, `create` and `recycle`.

A hook is a verb that the world and the core call by name when something
happens. A hook doesn't handle an event, so it takes the arguments it needs. To
change what a hook does, give an object of yours a verb of the same name, and
call `inherited()` for the rest. [The core's objects](/guide/reference/objects)
lists every verb each object has.

## `move`

Something moves, through a command or `move()`. Its subject is what moves. It
carries `source`, where it comes from, and `destination`, where it goes.

- `before_move` can refuse it. Every move asks the `before_move` of the thing
  moved, of where it comes from and where it goes, and of what is in either
  place.
- A player's own move asks neither the room they leave nor what is in it. The
  exit they walk through is asked instead.
- Your `take`, `drop` and `give` move what they name, so you are the actor of
  those moves. An exit is the actor of a move through it.

## `say`

Someone says or emotes something, through the room's `say` or `emote`. Its
subject is who speaks, and its actor the room.

- It carries `text`, what is said, and `emote`, which is true for an emote.
- Its `to` is the player it was said to, as in `say to Bob hello` or
  `Bob, hello`. It is `None` when it was said to everyone, and for an emote.
- The room's `say` tells everyone the words before it sends the event. So a
  veto stops the event, not the words.

## `look`

Someone looks at something, through the room's `look`. Its subject is what is
looked at, and its actor the room. It carries nothing more.

## `create`

`create()` makes an object. Its subject is the new object, and it carries
`parent`, what the object is made from.

- It has no `before_create`, only `on_create`. The new object hears it before it
  is anywhere.

## `recycle`

`recycle()` recycles an object. Its subject is the object, and it carries
`location`, where it was.

- A `before_recycle` of the thing, of where it is, or of what is there can stop
  it with `fail()`. `on_recycle` is heard there once it is gone.

## Events of your own

A verb sends one with `emit(name, **data)`, such as `emit('ring', loud=True)`.
Its subject is `this`, or the `subject` it names, and each keyword it gives is
an attribute, such as `event.loud`.

- An object hears one from beyond its room after `subscribe(name)`, but only
  when its subject or actor is one of its owner's things.

## `entered(who)`, `left(who)`

On a room. Called when someone arrives, or leaves, after the room's `on_move`.

## `came_online()`, `went_offline()`

On a player, and on each of their features. Called when they connect, and once
their connection has gone for good.

## `look_self()`

On any object. Called when someone looks at it, or walks into the room. It
tells the player what they see.

## `get_display_name()`, `get_display_description()`

On any object. Called when the world shows its name, or its description. Each
returns what is shown, and tells nobody anything.

## `get_display_contents()`

On a room or a player. Called when a look lists what is here, or what they
carry.

## `get_display_exits()`

On a room. Called when the row of exits and `@exits` show its ways out.

## `get_take_msg(fields)`, and `get_` before any message

On any object. Called when the message is said, in place of its property.

## `huh(line)`

On a room, a player and `sys`. Called for a line that fits no command. The
room's runs first, then the player's, then `sys.huh`.

## `obey(text)`

On a thing. Called when someone gives it an order, as in `Rex, sit`.

## `add_exit(way)`, `remove_exit(way)`

On a room. Called when an exit is added to it, or taken out of it. `@dig`,
`@connect` and the objects pane ask its `add_exit`, which decides who builds
from the room.

## `use(who)`

On an exit. Called when someone goes through it.

## `connect(source, destination)`

On an exit. Called when `@connect` connects it.

## `set_name(text)`, `set_description(text)`, `set_message(name, text)`

On any object. Called when `@name`, `@describe`, a message's command or the
objects pane changes it.

## `is_unlocked_for(who)`

On any object. Called when its lock asks whether `who` gets past its `key`.

## `take()`, `drop()`, `give(person)`

On a thing. Called when your `take`, `drop` or `give` takes, drops or gives it.

## `tell(text)`

On any object. Called when something is told to it, such as when `announce()`
tells everything in a room.
