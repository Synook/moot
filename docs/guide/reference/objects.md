# The core's objects

The objects every world starts with, as `sys` names them, with their commands, verbs and
properties.

The core is what every world starts with. Its objects are named in `sys`. Their commands, verbs,
properties and messages are the core's API, which the guides document. Object numbers are not
part of it, because they differ from world to world. So name the core's objects by `sys`.

The core's objects are locked. Nobody changes them, not even a wizard, until a wizard unlocks
the core. To change what one does, make an object of yours from it and give that object its
own verb. Every room you dig is made from `sys.room`, so a room of yours is already such an
object. The packages a world starts with add more objects, which come after the core's here.
Their objects are not locked.

## `sys`

The system object. It names the world's prototypes and places, such as `sys.thing`.

Its other verbs:

- `check_quota(who, count: int = 1)`: Fail if who cannot own count more objects, explaining why.
- `huh(line)`: Handle an input line that no command matched.
- `welcome(who)`: Welcome a newly connected player and show them their current room.
- `read_as(who, thing, name: str)`: Return thing's property name read with who's permissions, or None on error.

Its properties, each with its perms:

- `name`, `r`: What everyone calls it.
- `kinds`, `r`: The prototype for each kind that `@create` makes, such as `container`.
- `opposites`, `r`: The opposite of each direction, such as `south` for `north`. `@dig` names the exit back with it.
- `abbreviations`, `r`: The short form of each direction, such as `n` for `north`.

## `sys.root`

What every object is made from.

Its other verbs:

- `tell(text)`: Do nothing, because most objects don't hear messages.
- `look_self()`: Display this object to the player looking at it (like LambdaMOO's look_self).
- `get_display_description()`: Return the description players see when looking at this object.
- `announce(text, exclude=None)`: Send text to every object inside this one, except exclude.
- `announce_text(text, exclude=None)`: Send a Text value to every object inside this one, except exclude.
- `is_unlocked_for(who)`: Return whether who satisfies this object's key lock.
- `get_display_name()`: Return the name players see for this object.
- `message(name: str, fields: object = None, who=None)`: Return this object's message template for name (such as take_msg), formatted for who.
- `before_move(event)`: Refuse moves into this object unless it is a player.
- `set_name(text: str)`: Rename this object if the caller has permission.
- `set_description(text: str)`: Set this object's description if the caller has permission.
- `set_message(name, text)`: Set one of this object's message properties if the caller has permission.

Its properties, each with its perms:

- `name`, `rc`: What everyone calls it, such as a brass lamp.
- `aliases`, `rc`: Other words for it, such as lamp for a brass lamp.
- `description`, `rc`: What someone sees when they look at it.
- `declarations`, `rc`: The properties a builder sets in a form on each object made from it.
- `gallery`, `rc`: Whether the gallery offers it as a prototype.
- `location`, `r`: Where it is, which is a room, whoever carries it, or `None` for nowhere.
- `contents`, `r`: What is in it, in order. The world writes it as things move.

## `sys.thing`

The generic thing, which everything you carry is made from. It is made from `sys.root`.

Its commands: [`@lock`](/guide/reference/commands#lock-2), [`@unlock`](/guide/reference/commands#unlock-2).

Its other verbs:

- `take()`: Pick up this thing (called by the player's take command for each target).
- `drop()`: Put down this thing (called by the player's drop command for each target).
- `give(person)`: Give this thing to person (called by the player's give command for each target).
- `obey(text: str)`: Act on an order that a player gives this thing, such as "Rex, sit".

Its properties, each with its perms:

- `key`, `rc`: Its key, which is an object or a list of them, or `None` for no key. Whoever carries the key gets past its lock.
- `feature`, `rc`: Whether anyone can @add-feature it to use its commands anywhere.
- `shows_contents`, `rc`: Whether people can name what is on it or in it, such as note on table.
- `obvious`, `rc`: Whether a look around lists it.

Its messages: `take_msg`, `otake_msg`, `drop_msg`, `odrop_msg`, `take_failed_msg`, `give_msg`, `ogive_msg`, `receive_msg`. [Message fields](/guide/reference/messages) says what each fills in.

## `sys.room`

The generic room, which every room you dig is made from. It is made from `sys.root`.

Its commands: [`look`](/guide/reference/commands#look), [`say`, `"`](/guide/reference/commands#say), [`emote`, `:`](/guide/reference/commands#emote), [`go`](/guide/reference/commands#go-2), [`@lock`](/guide/reference/commands#lock), [`@unlock`](/guide/reference/commands#unlock), [`@allow`](/guide/reference/commands#allow), [`@disallow`](/guide/reference/commands#disallow), [`@eject`](/guide/reference/commands#eject), [`@exits`](/guide/reference/commands#exits).

Its other verbs:

- `huh(line)`: Handle an input line that no command matched in this room.
- `look_self()`: Show this room to the player looking at it.
- `get_display_contents()`: Return the objects and players that look_self() should list in this room.
- `get_display_exits()`: Return the visible exits from this room, in order.
- `find_exit(name, exact=False)`: Return the exit from this room matching name, or None.
- `before_move(event)`: Let exits veto outgoing moves and block unauthorized entry when locked.
- `admits(who)`: Return whether who is allowed to enter this room.
- `on_move(event)`: Announce arrivals and departures, then call entered() or left().
- `entered(who)`: Hook called by on_move() after who arrives here. Override on your room to react.
- `left(who)`: Hook called by on_move() after who leaves here. Override on your room to react.
- `tell_exits()`: Refresh the exit bar for every player in this room.
- `add_exit(way)`: Attach exit way as an outgoing exit from this room.
- `remove_exit(way)`: Remove exit way from this room's exits.

Its properties, each with its perms:

- `exits`, `r`: Its exits, which only its `add_exit` and `remove_exit` change.
- `buildable`, `r`: Whether anyone may dig from it.
- `locked`, `rc`: Whether only you, wizards and those you @allow can come in.
- `allowed`, `rc`: The players it lets in while it is locked.
- `key`, `rc`: Its key, which is an object or a list of them, or `None` for no key. Whoever carries the key gets past its lock.

Its messages: `arrive_msg`, `leave_msg`, `eject_msg`, `oeject_msg`, `ejected_msg`, `eject_thing_msg`, `oeject_thing_msg`, `ejected_thing_msg`. [Message fields](/guide/reference/messages) says what each fills in.

## `sys.exit`

The generic exit, which every exit is made from. It is made from `sys.root`.

Its other verbs:

- `use(who)`: Move who through this exit using the caller's permissions.
- `before_move(event)`: Hook called by the source room's before_move() before someone leaves through this exit.
- `connect(source, destination)`: Connect this exit from source to destination if the caller has permission.

Its properties, each with its perms:

- `direction`, `rc`: The word that takes people through it, such as north.
- `source`, `r`: The room it leads from, which only a room's `add_exit` and `remove_exit` change.
- `destination`, `rc`: The room it leads to.
- `obvious`, `rc`: Whether @exits lists it.

Its messages: `use_msg`, `leave_msg`, `arrive_msg`. [Message fields](/guide/reference/messages) says what each fills in.

## `sys.player`

The generic player, which every player is made from. It is made from `sys.root`.

Its commands: [`i`, `inventory`](/guide/reference/commands#i-inventory), [`take`, `get`](/guide/reference/commands#take-get), [`drop`](/guide/reference/commands#drop), [`give`](/guide/reference/commands#give), [`home`](/guide/reference/commands#home), [`@go`](/guide/reference/commands#go), [`@addroom`](/guide/reference/commands#addroom), [`@rmroom`](/guide/reference/commands#rmroom), [`@rooms`](/guide/reference/commands#rooms), [`@join`](/guide/reference/commands#join), [`@sethome`](/guide/reference/commands#sethome), [`@who`](/guide/reference/commands#who), [`@lastlog`](/guide/reference/commands#lastlog), [`@grants`](/guide/reference/commands#grants), [`@examine`](/guide/reference/commands#examine), [`@gag`](/guide/reference/commands#gag), [`@ungag`](/guide/reference/commands#ungag), [`@gags`](/guide/reference/commands#gags), [`@report`](/guide/reference/commands#report), [`@pronouns`](/guide/reference/commands#pronouns), [`@add-feature`](/guide/reference/commands#add-feature), [`@remove-feature`](/guide/reference/commands#remove-feature), [`@features`](/guide/reference/commands#features), [`page`](/guide/reference/commands#page), [`whisper`](/guide/reference/commands#whisper), [`@send`](/guide/reference/commands#send), [`@reply`](/guide/reference/commands#reply), [`@inbox`, `@mail`](/guide/reference/commands#inbox-mail), [`@read`](/guide/reference/commands#read), [`@delete`](/guide/reference/commands#delete), [`@report`](/guide/reference/commands#report-2), [`@away`](/guide/reference/commands#away), [`@back`](/guide/reference/commands#back), [`@quit`](/guide/reference/commands#quit), [`help`](/guide/reference/commands#help).

Its other verbs:

- `tell(text)`: Deliver text to this player as a single block, dropping output from gagged players.
- `set_home(room)`: Set this player's home room.
- `set_name(text: str)`: Rename this player and return the new name.
- `look_self()`: Show this player's description, presence status, and carried items to the viewer.
- `get_display_contents()`: Return the carried objects shown when someone looks at this player.
- `on_move(event)`: Show this player their new location after they move.
- `came_online()`: Run when this player enters the world with no other active connection.
- `went_offline()`: Run when this player's final connection ends permanently.

Its properties, each with its perms:

- `home`, `r`: The room `home` takes them to, which only `set_home` changes.
- `quota_objects`, `r`: How many objects they may own, or `None` for the world's default.
- `quota_schedules`, `r`: How many schedules they may have, or `None` for the world's default.
- `grants`, `r`: Their grants, `admin` and `programmer`, which only a wizard's verb changes.
- `gagged`, `c`: The players they gag. Only they can read it.
- `pronouns`, `rc`: Your pronouns, such as she, he, they, it or ze/zir/zir/zirs/zirself.
- `features`, `rc`: Their features, whose commands are theirs anywhere.
- `rooms`, `c`: The rooms `@go` takes them to by name. Only they can read it.
- `last_connect_time`, `r`: When they last came into the world, in seconds since 1970, or `None`.
- `last_disconnect_time`, `r`: When they last left it, in seconds since 1970, or `None`.

Its messages: `away_msg`, `connect_msg`, `disconnect_msg`. [Message fields](/guide/reference/messages) says what each fills in.

## `sys.start_room`

The first room, where new players start. It is made from `sys.room`.

## `sys.nowhere`

Where players wait while they are not connected. It is made from `sys.room`.

## `sys.building`

The building commands, a command set everyone has. It is made from `sys.root`.

Its commands: [`@dig`](/guide/reference/commands#dig), [`@create`](/guide/reference/commands#create), [`@create`](/guide/reference/commands#create-2), [`@move`](/guide/reference/commands#move), [`@connect`](/guide/reference/commands#connect), [`@describe`](/guide/reference/commands#describe), [`@name`](/guide/reference/commands#name), [`@quota`](/guide/reference/commands#quota), [`@fertile`](/guide/reference/commands#fertile), [`@infertile`](/guide/reference/commands#infertile), [`@messages`](/guide/reference/commands#messages), [`@chparent`](/guide/reference/commands#chparent), [`@recycle`](/guide/reference/commands#recycle), [`@rmverb`](/guide/reference/commands#rmverb), [`@property`](/guide/reference/commands#property).

## `sys.programming`

The programming commands, a command set the programmer grant gives. It is made from `sys.root`.

Its commands: [`@verb`](/guide/reference/commands#verb).

## `sys.admin`

The admin commands, a command set the admin grant gives. It is made from `sys.root`.

Its commands: [`@grant`](/guide/reference/commands#grant), [`@revoke`](/guide/reference/commands#revoke), [`@wizard`](/guide/reference/commands#wizard), [`@dewizard`](/guide/reference/commands#dewizard), [`@invite`](/guide/reference/commands#invite), [`@boot`](/guide/reference/commands#boot), [`@disable`](/guide/reference/commands#disable), [`@enable`](/guide/reference/commands#enable), [`@toad`](/guide/reference/commands#toad), [`@chown`](/guide/reference/commands#chown).

## `sys.container`

The generic container, from a package that a world starts with. It is made from `sys.thing`.

Its commands: [`put`](/guide/reference/commands#put), [`take`, `get`](/guide/reference/commands#take-get-2), [`open`](/guide/reference/commands#open), [`close`](/guide/reference/commands#close), [`unlock`](/guide/reference/commands#unlock-3), [`lock`](/guide/reference/commands#lock-3).

Its other verbs:

- `look_self()`: Show this container's description, contents, and open or locked state.
- `before_move(event)`: Block moves into or out of this container when closed, locked, or moving a player in.
- `set_up()`: Sync shows_contents with the container's opened and transparent properties.

Its properties, each with its perms:

- `opened`, `rc`: Whether it is open, so that things can go in and out.
- `transparent`, `rc`: Whether people can see what is in it while it is closed, such as a glass case.

Its messages: `open_msg`, `oopen_msg`, `close_msg`, `oclose_msg`, `put_msg`, `oput_msg`, `remove_msg`, `oremove_msg`, `open_failed_msg`. [Message fields](/guide/reference/messages) says what each fills in.

## `sys.note`

The generic note, from a package that a world starts with. It is made from `sys.thing`.

Its commands: [`read`](/guide/reference/commands#read-2), [`write`](/guide/reference/commands#write).

Its other verbs:

- `look_self()`: Show this note's description, then mention if anything is written on it.

Its properties, each with its perms:

- `text`, `rc`: What is written on it, which anyone can read and add to.

## `sys.sign`

The generic sign, from a package that a world starts with. It is made from `sys.thing`.

Its commands: [`read`](/guide/reference/commands#read-3).

Its other verbs:

- `look_self()`: Show this sign's description followed by its text, if any.

Its properties, each with its perms:

- `text`, `rc`: What the sign says when someone reads it or looks at it.

## `sys.locked_door`

The generic locked door, from a package that a world starts with. It is made from `sys.exit`.

Its commands: [`unlock`](/guide/reference/commands#unlock-4), [`lock`](/guide/reference/commands#lock-4).

Its other verbs:

- `before_move(event)`: Block passage through this locked door unless the mover owns it or carries its key.

Its properties, each with its perms:

- `locked`, `rc`: Whether only you and whoever has its key can go through.
- `key`, `rc`: The thing that unlocks it.

Its messages: `locked_msg`. [Message fields](/guide/reference/messages) says what each fills in.

## `sys.pose_feature`

The social poses, from a package that a world starts with. It is made from `sys.thing`.

Its commands: [`wave`](/guide/reference/commands#wave), [`bow`](/guide/reference/commands#bow), [`hug`](/guide/reference/commands#hug).

Its messages: `wave_msg`, `owave_msg`, `bow_msg`, `obow_msg`, `hug_msg`, `ohug_msg`, `hugged_msg`. [Message fields](/guide/reference/messages) says what each fills in.

## `sys.chatterbox`

The generic chatterbox, from a package that a world starts with. It is made from `sys.thing`.

Its other verbs:

- `on_say(event)`: Reply when someone in the room says or emotes a keyword from this.replies.
- `on_move(event)`: Speak this.greeting when a player enters this chatterbox's room.

Its properties, each with its perms:

- `replies`, `rc`: The words it listens for in its room, each with the reply it says.
- `greeting`, `rc`: What it says to each player who walks into its room.

## `sys.donation_box`

The generic donation box, from a package that a world starts with. It is made from `sys.thing`.

Its other verbs:

- `before_move(event)`: Accept objects moved into this box and thank the giver.

Its messages: `thanks_msg`. [Message fields](/guide/reference/messages) says what each fills in.

## `sys.echoing_hall`

The generic echoing hall, from a package that a world starts with. It is made from `sys.room`.

Its other verbs:

- `huh(line)`: Echo unmatched input back to everyone in the room (e.g., "The hall echoes: hello").

Its messages: `echo_msg`. [Message fields](/guide/reference/messages) says what each fills in.

## `sys.detailed_room`

The generic detailed room, from a package that a world starts with. It is made from `sys.room`.

Its commands: [`look`](/guide/reference/commands#look-2).

Its properties, each with its perms:

- `details`, `rc`: Words someone can look at here, such as window, each with what they see.
