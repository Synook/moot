# Message fields

The messages a world starts with, and the fields each fills in.

A message is a property whose name ends in `_msg`, such as a thing's
`take_msg`. A message whose name begins with `o` is what the others in the room
see. Each message fills in `{name}` and the pronouns, and the fields its entry
names. [Messages](/guide/building/things#messages) says how to change one.

Each name that a field puts in is marked, the way the window marks names. So
`{name}` is marked as a player, and `{thing}` as a thing, even when the thing
has a player's name. A tap on one says what it names. You write the message in
words, and the world marks the names in it.

## `{name}`

Who does it, by their name as written.

## `{thing}`

The thing, by the name its `get_display_name` returns for each player who
reads the message.

## `{this}`

The container or room whose message it is.

## `{they}`, `{them}`, `{their}`, `{theirs}`, `{themself}`

The pronouns of whoever does it, which `@pronouns` sets
([Yourself](/guide/playing/yourself#your-pronouns)). Here is the word each
field gives for each set:

| Field | she | he | they | it |
| --- | --- | --- | --- | --- |
| `{they}` | she | he | they | it |
| `{them}` | her | him | them | it |
| `{their}` | her | his | their | its |
| `{theirs}` | hers | his | theirs | its |
| `{themself}` | herself | himself | themself | itself |

Someone who gives five words of their own gets those words in the same order,
so `@pronouns ze/zir/zir/zirs/zirself` makes `{their}` *zir*. Players start
with *they*. A thing that is not a player gets *it*, as when a parrot walks
through an exit.

There is no `{you}`. A field the world doesn't know stays just as you typed it,
braces and all. So a mistyped field shows, and the rest of the message still
reads. Instead, many messages come in pairs. The one for whoever does it says
*you* and *your* in plain words. The one whose name starts with `o` is what the
others in the room see. Here are `take_msg` and `otake_msg` for a box:

```
@take_msg box is You heave {thing} onto your back.
@otake_msg box is {name} heaves {thing} onto {their} back.
```

Bob's pronouns are he. When he takes the box, he reads *You heave a wooden box
onto your back.* The others see *Bob heaves a wooden box onto his back.*

## Capitals

Each field has a capitalised form for the start of a sentence, such as `{They}`,
`{Name}` and `{This}`.

## `{person}`, `{here}`, `{direction}`, `{exit}`, `{line}`

- `{person}` is the person something is given to, hugged or ejected.
- `{here}` is the room it happens in.
- `{direction}` is the direction someone goes, and `{exit}` the exit they go
  through.
- `{line}` is the line an echoing hall echoes.

Each message's entry says which of these it fills in.

## `take_msg`, `otake_msg`

On a thing. Said to whoever picks it up, and to the others there. Fields
besides `{name}` and the pronouns: `{thing}`, `{this}`.

## `take_failed_msg`

On a thing. Said to whoever lacks its key while it is locked. Fields besides
`{name}` and the pronouns: `{thing}`, `{this}`.

## `drop_msg`, `odrop_msg`

On a thing. Said to whoever puts it down, and to the others. Fields besides
`{name}` and the pronouns: `{thing}`, `{this}`.

## `give_msg`, `ogive_msg`, `receive_msg`

On a thing. Said to whoever gives it, the others, and whoever gets it. Fields
besides `{name}` and the pronouns: `{thing}`, `{person}`, `{this}`.

## `open_msg`, `oopen_msg`, `close_msg`, `oclose_msg`

On a container. Said to whoever opens or closes it, and to the others. Fields
besides `{name}` and the pronouns: `{this}`.

## `put_msg`, `oput_msg`, `remove_msg`, `oremove_msg`

On a container. Said to whoever puts something in or takes it out, and to the
others. Fields besides `{name}` and the pronouns: `{thing}`, `{this}`.

## `open_failed_msg`

On a container. Said to whoever lacks its key while it is locked. Fields
besides `{name}` and the pronouns: `{this}`.

## `arrive_msg`, `leave_msg` of a room

On a room. Said to the others there, as someone walks in or out. Fields
besides `{name}` and the pronouns: `{here}`, `{this}`, `{direction}`, `{exit}`.

## `use_msg`

On an exit. Said to whoever goes through it. Fields besides `{name}` and the
pronouns: `{direction}`, `{exit}`.

## `leave_msg`, `arrive_msg` of an exit

On an exit. Said in the rooms at each end, in place of the rooms' own. It has
the same fields as a room's. An exit's `arrive_msg` is unset at first, and while
it is unset the next room's `arrive_msg` is said.

## `locked_msg`

On a locked door. Said to whoever it keeps out. Fields besides `{name}` and the
pronouns: `{direction}`, `{exit}`.

## `connect_msg`, `disconnect_msg`

On a player. Said to the others in the room, as they connect and once they have
gone. Fields besides `{name}` and the pronouns: `{here}`.

## `thanks_msg`

On a donation box. Said to whoever gives it something. Fields besides `{name}`
and the pronouns: `{thing}`.

## `echo_msg`

On an echoing hall. Said to everyone in it, for a line that fits no command.
Fields besides `{name}` and the pronouns: `{line}`.

## `eject_msg`, `oeject_msg`, `ejected_msg`

On a room. Said to its owner, the others there, and whoever is ejected. Fields
besides `{name}` and the pronouns: `{person}`, `{here}`.

## `eject_thing_msg`, `oeject_thing_msg`, `ejected_thing_msg`

On a room. Said to its owner, the others there, and the thing's owner. Fields
besides `{name}` and the pronouns: `{thing}`, `{here}`.

## `wave_msg`, `owave_msg`, `bow_msg`, `obow_msg`

On the social poses. Said to whoever waves or bows, and to the others. No
fields but `{name}` and the pronouns.

## `hug_msg`, `ohug_msg`, `hugged_msg`

On the social poses. Said to whoever hugs, the others, and whoever is hugged.
Fields besides `{name}` and the pronouns: `{person}`.
