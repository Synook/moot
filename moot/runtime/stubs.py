"""Type-checker stub declarations for the sandboxed verb prelude.

Used by ``moot.world.typecheck`` to type-check player verbs against ``Obj``,
all prelude builtins (``BUILTIN_STUBS``), and frame globals (``GLOBAL_STUBS``).
"""

from __future__ import annotations

# What PRELUDE gives verb code, as stub declarations for the type checker
# (moot.world.typecheck, which adds the properties and verbs of the objects a
# verb can see). A builtin added to PRELUDE needs its signature here too, and
# tests/world/test_editing.py checks that every public name PRELUDE defines is declared.
#
# OBJ_STUB is the head of Obj's class body, and the checker appends the root
# object's properties and verbs to it. It declares none of the methods the
# rewriter calls (_get, _set and _call). That is because every method of an Obj
# in verb source is a verb, so obj.get('name') is a call of a verb named get. The
# checker types it as that verb, just as the rewriter runs it
# (moot.runtime.rewriter). An Obj may be any object, with its own properties and
# verbs, so any attribute it is not known to have is Any. The classes of the
# objects the checker knows exactly (this, player and sys) turn that off
# (moot.world.typecheck.STRICT).
OBJ_STUB = """
class Obj:
    id: int
    def __init__(self, id: int) -> None: ...
    def __call__(self, verb: str, *args: Any, **kwargs: Any) -> Any: ...
    def __eq__(self, other: object) -> bool: ...
    def __ne__(self, other: object) -> bool: ...
    def __hash__(self) -> int: ...
    def __repr__(self) -> str: ...
    def __getattr__(self, name: str) -> Any: ...
    def __setattr__(self, name: str, value: Any) -> None: ...
"""

BUILTIN_STUBS = """
# Python builtins and exceptions documented for players or missing from Monty 1.7.0's checker.
class PermissionError(OSError):
    '''Raised when a verb may not do what it asks, such as `#3 may not move #5`.

    - A builtin raises it with words that say who may not do what.
    - A full quota of objects, tasks or schedules raises it too.
    - So do `open()` and `os.listdir()`, because a verb reads no files.
    '''
class FileNotFoundError(OSError):
    '''Python's error for a file that is not there.

    - No builtin raises it, because a verb reads no files.
    '''
class ImportError(Exception):
    '''Python's error for an import that fails.

    - An import of a module that a verb can't use raises `ModuleNotFoundError`, which is one.
    '''
class ModuleNotFoundError(ImportError):
    '''Raised by an import of a module that a verb can't use, such as `string`.

    - [Python's modules](/guide/programming/first-steps#python-s-modules) lists those it can use.
    - The editor marks such an import as you save the verb.
    '''
class UnicodeDecodeError(ValueError):
    '''Raised when `bytes.decode()` meets bytes that are not text in their encoding.'''
class UnboundLocalError(NameError):
    '''Raised when a function reads a local variable before it sets it.'''
# What fail() raises, which except Failure catches. In Monty it is SystemExit by another name.
class Failure(SystemExit):
    '''What `fail()` raises. A verb that means to carry on catches it with `except Failure`.

    - `except Exception` does not catch it, so a broad `except` never swallows a refusal.
    - `raise Failure(message)` does the same as `fail(message)`.
    - When nothing catches it, it ends the command, and the player is told its message alone.
    - A veto by `fail()` in a `before_` handler stands, even when something catches it.
    '''
def getattr(obj: object, name: str, default: Any = ..., /) -> Any:
    '''Python's own `getattr`. It reads no property of an object, so use `getprop()` for that.

    - `getattr(here, 'id')` returns the object's number.
    - For any other name on an object, it returns `default`, or raises `AttributeError` without a
      default.
    '''
def setattr(obj: object, name: str, value: Any, /) -> None:
    '''Python's own `setattr`. It writes no property of an object, so use `setprop()` for that.

    - Nothing it sets on an object is kept, or seen by another verb.
    '''
def hasattr(obj: object, name: str, /) -> bool:
    '''Python's own `hasattr`. It finds no property of an object, so use `properties()` for that.

    - `'lit' in properties(lamp)` says whether you can read the lamp's `lit`.
    '''
def map(function: Any, iterable: Any, /, *iterables: Any) -> Any:
    '''Python's own `map`. It calls a function on each item of an iterable.

    - `list(map(str, [1, 2]))` returns `['1', '2']`.
    '''
def filter(function: Any, iterable: Any, /) -> Any:
    '''Python's own `filter`. It keeps each item of an iterable that a function says yes to.

    - `list(filter(None, [0, 1, 2]))` returns `[1, 2]`.
    '''
def format(value: object, format_spec: str = "", /) -> str:
    '''Python's own `format`. It writes a value as a format spec says.

    - `format(3.14159, '.2f')` returns `'3.14'`.
    '''

class Event:
    name: str
    actor: Obj
    subject: Obj
    data: dict[str, Any]
    def __getattr__(self, name: str) -> Any: ...

# What types a command's slot. It is only ever an annotation, which Monty never runs
# (moot.world.commands), so it is not a prelude builtin and a frame is fed nothing for it. Person is
# a person in reach and Player is a player anywhere, by name. The verb gets either as an Obj. Each is
# declared with type, so code that uses it as a value is an error. Re is a regular expression that
# the slot's words match, and the verb gets the match as a dict (moot.world.regex). It is written
# Annotated[dict, Re(r'(\\d+)d(\\d+)')], or Re(...) alone, which the checker reads in full
# (moot.world.typecheck.annotate).
type Person = Obj
type Player = Obj
from typing import Annotated as Annotated
class Re:
    def __init__(self, expression: str, /) -> None: ...

def notify(who: Obj, text: object) -> None:
    '''Sends text straight to a player's window, as one block. Most verbs use `who.tell(text)`.

    - `who` is the player. A verb may notify only its owner, but a wizard's verb may notify anyone.
    - `text` is a `str` or a `Text`. Anything else is told in the words `str()` returns for it.
    - It returns `None`.
    - It raises `PermissionError` for anyone but the verb's owner, unless the verb is a wizard's.
    - It raises `ValueError` for a text too long to send at once.
      [Limits](/guide/reference/limits) says how long.
    '''
def notify_event(who: Obj, event: dict[str, Any]) -> None:
    '''Sends `event`, a dict, straight to a player's window. Only a wizard's verb can.

    - Unlike an event of `emit()`, no verb hears it. Only the window reads it.
    - `event` has a `type`, in the form the window reads. The core's `look` sends a room's card
      this way, and its `tell` sends `{'type': 'text', 'text': 'Hello.'}`.
    - The world stamps what no verb sets, such as whose code sent it.
    - It raises `PermissionError` unless the verb is a wizard's.
    - It raises `ValueError` for an event whose type the world keeps for itself, or one too large.
    '''
def notify_room_event(room: Obj, event: dict[str, Any]) -> None:
    '''Sends `event` straight to the window of each connected player in a room. Only a wizard's
    verb can.

    - `event` is checked the same way as for `notify_event()`.
    - It raises `PermissionError` unless the verb is a wizard's.
    '''
def notify_location(where: Obj) -> None:
    '''Tells the window of each player in `where` which room they are in, so that their row of exits
    stays right.

    - The players see no text. Only their windows read it.
    - `where` is a room, or a player to tell just that player.
    - A room's `tell_exits` calls it, and any verb may call that.
    - It raises `PermissionError` unless the verb is a wizard's, or `where` is its owner.
    - It raises `TypeError` for anything but an object.
    '''
def suspend(seconds: float = 0) -> None:
    '''Waits `seconds`, then carries on where it was, even across a restart.

    - The task waits without holding the world. Use it in place of `time.sleep()`.
    - What the verb tells after it shows as a new block in the window.
    - It counts toward your tasks waiting. A full quota raises `PermissionError`.
    - An event handler can't wait, so there it raises `RuntimeError`.
    - It raises `ValueError` when `seconds` is below zero or endless.
    '''
def create(parent: Obj | None, owner: Obj | None = None, location: Obj | None = None) -> Obj:
    '''Makes a new object of yours, a child of `parent`, such as `create(sys.thing)`.

    - `parent` is what it is made from, which must be fertile or yours. Only a wizard's verb can
      give `None`.
    - Only a wizard's verb can give `owner`, to make the object someone else's.
    - `location` is where it starts. That can be your hands, a place of yours, or the room you are
      in.
    - Starting there is not a move, so nothing is asked.
    - But when the room you are in is not yours, it is asked first, as if the thing came in.
    - It returns the new object, which counts toward your quota of objects.
    - It raises `PermissionError` for a parent you can't make from, another owner, a place that is
      not yours, or a full quota.
    - It raises the room's `Failure` when the room refuses it. Then nothing is made.
    '''
def fertile(obj: Obj) -> bool:
    '''Says whether anyone may make things from `obj`.'''
def set_fertile(obj: Obj, flag: bool) -> None:
    '''Lets anyone make things from `obj`, or stops them, like `@fertile` and `@infertile`.

    - It raises `PermissionError` for an object that is not yours, unless the verb is a wizard's.
    '''
def move(what: Obj, where: Obj | None) -> None:
    '''Moves something of yours into `where`, or nowhere with `None`.

    - The move asks the `before_move` of each object it concerns, so rooms, containers and doors
      can refuse it.
    - A refusal raises the `Failure` that its `fail()` raised, and nothing moves.
    - It raises `PermissionError` for a thing that is not yours, unless the verb is a wizard's.
    - It raises `ValueError` for a move into itself, or into what is inside it.
    '''
def valid(obj: object) -> bool:
    '''Says whether `obj` is an object that still exists, such as `valid(Obj(14))`.

    - It returns `False` once the object is recycled, and for anything that is not an object.
    '''
def parent(obj: Obj) -> Obj | None:
    '''Returns what `obj` is made from, or `None` for an object made from nothing.'''
def isa(obj: Obj | None, ancestor: Obj) -> bool:
    '''Says whether `obj` is `ancestor` or is made from it, such as `isa(thing, sys.player)`.

    - It returns `False` for `None` and for something recycled.
    - It raises `TypeError` for anything else that is not an object.
    '''
def children(obj: Obj) -> list[Obj]:
    '''Returns the objects made from `obj` itself, not those made from them.'''
def owner(obj: Obj) -> Obj:
    '''Returns who owns `obj`. A player owns themself.'''
def is_wizard(obj: Obj) -> bool:
    '''Says whether `obj` is a wizard.'''
def set_wizard(obj: Obj, flag: bool) -> None:
    '''Makes `obj` a wizard, or a player like any other. Only a wizard's verb can.

    - It raises `PermissionError` unless the verb is a wizard's.
    - It raises `ValueError` for the last wizard, and for the wizard who owns the core.
    '''
def grants(obj: Obj) -> list[str]:
    '''Returns the grants `obj` holds, of `'wizard'`, `'admin'` and `'programmer'`.'''
def has_grant(obj: Obj, name: str) -> bool:
    '''Says whether `obj` holds the grant `name`. A wizard holds every grant.'''
def set_task_perms(who: Obj) -> None:
    '''Makes the rest of your verb run with `who`'s permissions.

    - A verb can take only its owner's permissions, but a wizard's verb can take anyone's.
    - It raises `PermissionError` for anyone else.
    '''
def set_player(who: Obj) -> None:
    '''Makes `who` the `player` of the verbs your verb calls next. Only a wizard's verb can.

    - Your verb's own `player` stays as it was.
    - It raises `PermissionError` unless the verb is a wizard's.
    - It raises `ValueError` for anything that is not a player.
    '''
def caller_perms() -> Obj:
    '''Returns whose permissions the verb that called yours ran with.

    - For a typed command, that is the player.
    - A room's `add_exit` reads it to know who is building.
    '''
def request_perms() -> Obj:
    '''Returns who asked for what your verb does.

    - That is `caller_perms()`. But in a verb that `inherited()` runs, it is whoever called the
      override.
    - The setters that every object has write with these permissions.
    '''
def inherited(*args: Any, **kwargs: Any) -> Any:
    '''In a verb that overrides another, runs the one it overrides, on the same `this`.

    - It passes on what you give it, and returns what that verb returns.
    - The verb it runs has the same `caller` as yours, so it acts for the same player.
    - It raises `AttributeError` when no object above has a verb of that name.
    '''
def fail(message: object) -> NoReturn:
    '''Stops the command here and tells the player why.

    - It raises `Failure(message)`, which a verb that means to carry on catches.
    - `message` is a `str` or a `Text`. `fail('')` stops and says nothing.
    - In a `before_` handler, it refuses the change, even when something catches it.
    - It raises `ValueError` for a message too long to tell.
    '''
def getprop(obj: Obj, name: str) -> Any:
    '''Reads the property `name` of `obj`, for a name held in a variable.

    - `getprop(lamp, 'lit')` reads what `lamp.lit` reads.
    - It raises `AttributeError` for a property that is not there.
    - It raises `PermissionError` for one you can't read.
    - It raises `TypeError` for anything but an object.
    '''
def setprop(obj: Obj, name: str, value: Any) -> None:
    '''Writes the property `name` of `obj`, for a name held in a variable.

    - `setprop(lamp, 'lit', True)` writes what `lamp.lit = True` writes.
    - `value` is anything JSON holds, and objects and `Text`s too.
    - It raises `AttributeError` for a property that is not there, and says how to add it.
    - It raises `PermissionError` for one you can't write.
    - It raises `ValueError` for a value too large to keep.
    '''
def emit(name: str, /, **data: Any) -> None:
    '''Sends an event of your own about `this`, such as `emit('ring', loud=True)`.

    - Each keyword is an attribute of the event, so a dog's `on_ring(event)` reads `event.loud`.
    - `subject=` names what else it is about. It must be an object of yours, but a wizard's verb
      can name anything.
    - All the `before_` handlers run first, then all the `on_` handlers.
    - It raises `ValueError` for a name that is not an identifier, or data too large.
    - Unless the verb is a wizard's, it raises `PermissionError` for a subject that is not yours,
      and for the names `move`, `create` and `recycle`.
    '''
def subscribe(name: str) -> None:
    '''Lets `this` hear events called `name` from beyond its room.

    - It hears only those whose subject or actor is one of its owner's things.
    - Call it in a verb on the object that hears.
    - It raises `PermissionError` for an object that is not yours.
    - It raises `ValueError` when the object already hears as many names as it may.
    '''
def unsubscribe(name: str) -> None:
    '''Stops `this` hearing events called `name` from beyond its room.

    - It raises `PermissionError` for an object that is not yours.
    '''
def fork(delay: float, obj: Obj, verb: str, /, *args: Any, **kwargs: Any) -> str:
    '''Runs a verb later, in a new task. `fork(300, this, 'cool')` runs `this.cool()` in five
    minutes.

    - The arguments after `verb` are passed to the verb.
    - It returns the task's id, which `kill_task(id)` takes to cancel it.
    - It counts toward your tasks waiting. A full quota raises `PermissionError`.
    - It raises `PermissionError` for a verb you may not call.
    - It raises `ValueError` for arguments too large to keep.
    '''
def kill_task(task_id: str) -> None:
    '''Cancels a waiting task, by the id `fork()` returns or `tasks()` lists.

    - You can cancel your own, and a wizard can cancel anyone's.
    - An admin can cancel those of players who are neither wizards nor admins.
    - It raises `ValueError` for no task waiting with that id.
    - It raises `PermissionError` for someone else's.
    '''
def tasks() -> list[dict[str, Any]]:
    '''Lists your waiting tasks, the soonest first.

    - Each is `{'id', 'kind', 'obj', 'verb', 'resume_at', 'owner', 'player'}`.
    - A wizard's verb lists everyone's.
    - An admin's lists those of players who are neither wizards nor admins.
    '''
def schedule(obj: Obj, verb: str, every: float | None = None, cron: str | None = None) -> float:
    '''Runs `obj.verb()` again and again, like the editor's Schedule.

    - Give `every` in seconds, or give `cron`, five fields in UTC such as `'0 9 * * 1-5'`.
    - It replaces the verb's schedule on `obj`, if it has one.
    - It returns when the verb runs next, in seconds since 1970, like `time.time()`.
    - It raises `PermissionError` for a verb you may not schedule there, or a full quota.
    - It raises `TypeError` for both `every` and `cron`, or neither.
    - It raises `ValueError` for a cron that is wrong, or one that runs too often.
    '''
def unschedule(obj: Obj, verb: str) -> bool:
    '''Stops the schedule of `obj.verb`. It returns whether there was one.

    - The schedule's owner, the verb's owner and a wizard may stop it.
    - It raises `PermissionError` for anyone else.
    '''
def quota(obj: Obj) -> dict[str, dict[str, Any]]:
    '''Says how many objects, tasks and schedules `obj` has, and how many it can have.

    - It returns `{'objects', 'tasks', 'schedules'}`, each `{'used', 'limit'}`.
    - `limit` is `None` where there is no limit, such as for a wizard's objects.
    '''
def commands(obj: Obj) -> list[dict[str, Any]]:
    '''Lists the commands `obj` offers, with their docstrings.

    - Each is `{'verb', 'definer', 'patterns', 'doc'}`.
    - `doc` is `''` for a verb you can't read.
    '''
def invite(uses: int | None = 1, days: float | None = None, note: str = "") -> dict[str, Any]:
    '''Makes an invite to sign up, like `@invite`. Only an admin's verb can.

    - `uses` is how many people it lets in, or `None` for anyone with the link.
    - `days` is how long it lasts, or `None` for ever. `note` says what it is for.
    - It returns `{'id', 'code', 'path', 'url', 'uses_left', 'expires_at', 'note'}`.
    - It raises `PermissionError` in a verb without the admin grant.
    - It raises `ValueError` for too many uses or days, or a note too long.
    '''
def boot_player(who: Obj) -> bool:
    '''Closes `who`'s connection, like `@boot`. It returns whether they were connected.

    - A verb can boot whoever it runs as. That is how `@quit` works.
    - An admin's verb can boot a player who is neither a wizard nor an admin.
    - A wizard's verb can boot anyone else.
    - It raises `PermissionError` for anyone else.
    - It raises `ValueError` for anything no account logs in as.
    '''
def set_disabled(who: Obj, flag: bool, reason: str = "") -> None:
    '''Disables `who`'s account, or enables it again, like `@disable` and `@enable`.

    - While it is disabled, they are disconnected and can't log in.
    - `reason` is kept for the admins.
    - It raises `PermissionError` and `ValueError` in the same cases as `boot_player()`.
    '''
def delete_player(who: Obj, objects: str = "keep") -> dict[str, Any]:
    '''Deletes `who`'s account for good, like `@toad`.

    - With `'keep'`, their player becomes a toad, which keeps all they made.
    - With `'delete'`, what they own is recycled, then their player.
    - It returns `{'recycled', 'kept', 'returned', 'toad'}`.
    - It raises `PermissionError` and `ValueError` in the same cases as `boot_player()`.
    '''
def report(text: str) -> int:
    '''Files a report for the admins. Only the core's `@report` can.

    - In any other verb, even a wizard's, it raises `PermissionError`. So no other verb can file a
      report for anyone.
    '''
def manage_inbox(
    action: str, who: Obj | None = None, words: str | None = None, number: int | None = None
) -> int | None:
    '''Lists, reads, deletes and reports the messages in the inbox of the player who typed the line.
    Only the core's message commands can.

    - It also leaves a page in the inbox of a player who is not connected.
    - In any other verb, even a wizard's, it raises `PermissionError`. So no other verb can read a
      message.
    '''
def verbs(obj: Obj) -> list[str]:
    '''Lists the names of the verbs on `obj` that you can read or call, inherited ones too.'''
def properties(obj: Obj) -> list[str]:
    '''Lists the names of the properties of `obj` you can read, inherited ones too.

    - A property without `r` is left out, unless you own it.
    '''
def property_info(obj: Obj, name: str) -> dict[str, Any]:
    '''Says who owns a property on `obj`, its perms and what defines it.

    - It returns `{'owner': #18, 'perms': 'rc', 'definer': #26}`.
    - It raises `AttributeError` for a property that is not there.
    - It raises `PermissionError` for one you can't read.
    '''
def verb_info(obj: Obj, name: str) -> dict[str, Any]:
    '''Says who owns a verb that `obj` has, its perms and what defines it.

    - It returns `{'owner': #2, 'perms': 'rx', 'definer': #4, 'inherits', 'commands_from'}`.
    - `inherits` says whether it inherits its commands, and `commands_from` names the verb they come
      from.
    - It raises `AttributeError` for a verb that is not there.
    - It raises `PermissionError` for one you can neither read nor call.
    '''
def add_property(obj: Obj, name: str, value: Any, perms: str = "rc") -> None:
    '''Adds a property to something of yours, owned by you, like `@property`.

    - `perms` are letters of `r`, `w` and `c`.
    - It raises `PermissionError` for an object that is not yours.
    - It raises `ValueError` for a name it has already, as a property or a verb.
    '''
def add_verb(obj: Obj, name: str, source: str | None, commands: list[str] | None = None) -> None:
    '''Adds a verb to something of yours, owned by you, with its source and its command patterns.

    - With `None` for its source, it overrides a verb that `obj` inherits, like `@verb`.
    - It takes the programmer grant.
    - It raises `PermissionError` without the grant, or for an object that is not yours.
    - It raises `ValueError` for a verb that `obj` has already, or for a pattern that is wrong or
      can't be read, such as one with a slot the verb has no parameter for.
    '''
def delete_verb(obj: Obj, name: str) -> None:
    '''Removes a verb that `obj` has itself, like `@rmverb obj.name`.

    - The verb must be yours, or `obj` must be. A wizard's verb can remove any verb.
    - It raises `AttributeError` for a verb `obj` only inherits.
    - It raises `PermissionError` for anyone else's.
    '''
def set_verb_perms(obj: Obj, name: str, perms: str) -> None:
    '''Sets the perms of a verb that `obj` has itself, like the perms in the editor.

    - `set_verb_perms(this, 'rub', 'x')` hides its source.
    - The verb must be yours, and it takes the programmer grant.
    - It raises `PermissionError` otherwise, and `ValueError` for perms that are not `r` and `x`.
    '''
def name_of(obj: Obj) -> str:
    '''Returns what the object's `get_display_name` returns, or its `name` if that verb raises an
    error or doesn't return a string.

    - It also returns the `name` when your verb may not call that verb.
    - The result is one line, so a line break in it becomes a space.
    - A `fail()` in that verb still reaches your verb, just like one in any verb you call.
    - It runs that verb once a task for each player, and later calls reuse its answer. The task
      asks again only after the object itself changes, or after the task waits, as in
      `suspend()`.
    - So a name that depends on another object, such as whether its room is dark, can be out of
      date. [When get_display_name runs](/guide/programming/texts#when-get-display-name-runs)
      says more.
    - The world remembers the name for your verb's `player`, so they can type it to mean the
      object.
    - [What an object shows](/guide/programming/display) says more.
    - It raises `TypeError` for anything but an object.
    '''
# A Text holds a verb's own words, objects, and objects with a flag. When it is told, the world puts
# in each object's name for each player who reads it.
class Text:
    '''Your words, with the objects they name marked. When it is told, the world puts in each
    object's name for each player who reads it.

    - Each name is what `name_of()` returns for that player, but a player is named by their name as
      written.
    - The window marks each name, and a player can tap it.
    - `parts` is a list of `str`s, objects, and objects with a flag, such as
      `{'obj': bug, 'capital': True}`.
    - `t + 'x'`, `'x' + t` and `t + t2` return a `Text`. `str(t)` returns its words.
    - `len(t)` does not work. Write `len(str(t))`.
    - [Texts](/guide/programming/texts) says more.
    '''
    parts: list[Any]
    def __init__(self, parts: Any = None, /) -> None: ...
    def __add__(self, other: str | Text, /) -> Text: ...
    def __radd__(self, other: str, /) -> Text: ...
    def __contains__(self, item: str, /) -> bool: ...
    def __eq__(self, other: object, /) -> bool: ...
    def __ne__(self, other: object, /) -> bool: ...
def make_text(template: str, /, **fields: Any) -> Text:
    '''Makes a `Text` from a template, and fills it in like `fill()`.

    - `make_text('{Name} rings {bell}.', bell=this)` marks the player's name and the bell's.
    - `{name}` is the player, and it is marked. The pronouns `{they}`, `{them}`, `{their}`,
      `{theirs}` and `{themself}` are plain words, with capitals such as `{They}`.
    - A field that is an object, a `link()` or a `Text` goes in marked.
    - A field that is a `str` goes in as words, on one line.
    '''
def link(obj: Obj, words: str) -> Text:
    '''Makes a `Text` that shows an object in your own words, such as `link(lever, 'the lever')`.

    - A tap on it in the window gives the object's real name.
    - It raises `ValueError` for blank words, and `TypeError` for anything but an object.
    '''
def exits_of(room: Obj) -> list[dict[str, Any]]:
    '''Returns a room's ways out, as its `get_display_exits` returns them.

    - Each is `{'direction': 'north', 'exit': #14}`, with `None` for a way that is not an exit.
    - It returns the room's exits except the hidden ones when that verb raises an error, returns
      anything but a list of ways, or is one your verb may not call.
    - A `fail()` in that verb still reaches your verb.
    - It raises `TypeError` for anything but an object.
    '''
def fill(template: object, fields: dict[str, Any] | None, who: Obj | None = None) -> str:
    '''Fills in a message. `fill('{name} waves.', {}, player)` returns `Alice waves.`

    - It adds the name of `who` as written, as `{name}`, to the fields you give.
    - It adds their pronouns too: `{they}`, `{them}`, `{their}`, `{theirs}` and `{themself}`.
    - Each field has a capital for the start of a sentence, such as `{Name}` and `{They}`.
    - Each field goes in as one line.
    - A field it has no value for, such as `{nmae}` or `{you}`, stays as written.
    - When a field is an object or a `Text`, it returns a `Text`.
    '''
def one_line(text: object) -> str:
    '''Returns `text` as one line.

    - Each run of line breaks becomes a space, and other control characters are taken out.
    - Use it to put someone else's words inside a line of yours.
    - It takes a `Text` too, and then returns a `Text`.
    '''
def english_list(words: Any, conjunction: str = "and") -> str:
    '''Joins words the way a sentence lists them. For `['a', 'b', 'c']` it returns `a, b and c`.

    - When an object or a `Text` is among them, it returns a `Text`.
    '''
def match_things(text: str, things: list[Obj]) -> list[Obj]:
    '''Returns those of `things` that `text` names, the same way a command's slot finds a thing.

    - It reads `the lamp`, `my lamp`, `second lamp`, `it`, `#12` and `note on desk`.
    - It matches by name, by alias, and by the last name the thing's `get_display_name` returned
      for `player`.
    - That last name and `it` count only in a verb that runs as `player`, or as a wizard.
    - It asks nothing, and runs no verb.
    - It raises `TypeError` for a list with anything but objects in it.
    '''
def which(text: str, things: list[Obj]) -> Obj | None:
    '''Returns the one thing of `things` that `text` names, or `None` when it names none.

    - When it names several, it asks the player which one. Then it waits for the answer and
      returns that thing.
    - It asks only in the verb that a player's line runs. Anywhere else, when it names several, it
      fails with the question.
    - A line that answers nothing ends the verb, and runs as a command.
    - [Commands](/guide/programming/commands) says more.
    '''
def in_reach(who: Obj, thing: Obj) -> bool:
    '''Says whether `who` could name `thing` in a command.

    - That is themself, what they carry, the room, what is in it and its exits.
    - It is also what is inside a thing there that shows what it holds.
    - It raises `TypeError` for anything but objects.
    '''
def ask(prompt: object, who: Obj | None = None) -> str | None:
    '''Asks the player a question, waits, and returns their next line as the answer.

    - It returns `None` when they type `@abort`, or answer nothing in ten minutes.
    - A wizard's verb can ask anyone, with `who=`.
    - It counts toward your tasks waiting, like `suspend()`.
    - It raises `Failure` when the player is already being asked something.
    - It raises `PermissionError` for anyone else, and `RuntimeError` in an event handler.
    '''
def confirm(prompt: object, who: Obj | None = None) -> bool:
    '''Asks like `ask()`, and says whether the answer was `yes`, `y` or `true`.'''
def recycle(obj: Obj) -> None:
    '''Recycles something of yours for good. What it held is put where it was.

    - A `before_recycle` handler can stop it with `fail()`.
    - It raises `PermissionError` for something that is not yours.
    - It raises `ValueError` for a player, `sys`, yourself, or what others are made from.
    '''
def chparent(obj: Obj, parent: Obj | None) -> list[str]:
    '''Makes something of yours from another parent, like `@chparent`.

    - It keeps its values of the properties that the old parent gave it and the new one lacks.
    - It returns the names of those properties.
    - It raises `PermissionError` for something not yours, or a parent you can't make things from.
    - It raises `ValueError` where `obj` would be its own ancestor.
    '''
def chown(obj: Obj, who: Obj, contents: bool = False) -> list[Obj]:
    '''Makes `who` the owner of `obj`, and of the verbs and properties on it that its owner owned.
    Only a wizard's verb can.

    - With `contents`, `who` also gets what it holds that its owner owned.
    - It returns the objects whose owner changed, `obj` first.
    - It raises `PermissionError` unless the verb is a wizard's, or when it would take `who` past
      their quota.
    - It raises `ValueError` for `sys` or a player.
    '''
def connected_players() -> list[Obj]:
    '''Returns the players connected now.'''
def players() -> list[Obj]:
    '''Returns every player, whichever prototype each is made from.'''
def connected(who: Obj) -> bool:
    '''Says whether `who` is connected now.'''
def idle_seconds(who: Obj) -> float | None:
    '''Returns how long since `who` typed a line, or `None` when they are not connected.'''
def connected_seconds(who: Obj) -> float | None:
    '''Returns how long since `who` connected, or `None` when they are not connected.'''
def status(who: Obj) -> str:
    '''Returns `who`'s status, which is `'online'`, `'idle'`, `'away'` or `'offline'`.

    - Idle means no line typed for ten minutes.
    - Away means their connection dropped a moment ago, or they said so with `@away`.
    '''
"""

# The globals every frame binds (FRAME_GLOBALS), except this and player. The checker works out their
# classes, as it does for sys.
GLOBAL_STUBS = """
caller: Obj
argstr: str
verb: str
"""
