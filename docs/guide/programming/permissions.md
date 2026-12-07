# Who may do what

A verb runs with its owner's permissions, whoever types it. Yours can change
what you own and nothing else, and a wizard's can change anything. Besides
being a wizard, a player can have *grants*:

- `programmer`, to add and change verbs,
- `admin`, to look after players, their quotas and grants, and invites.

`grants(obj)` lists what someone has, and `has_grant(obj, name)` asks about one.
A wizard has every grant. An admin's verb can call `boot_player(who)`,
`set_disabled(who, flag, reason)` and `delete_player(who, objects='keep')`,
which do what `@boot`, `@disable` and `@toad` do. Only the core's `@report`
files a report, as the player who typed it. So `report(text)` in any other verb,
even a wizard's, is a `PermissionError`, and no other verb can file a report for
anyone.

Three builtins tell and change whose permissions are at work:

- `caller_perms()` is whose permissions the verb that called yours ran with.
  For a typed command, that is the player. A room's `add_exit` reads it to
  know who is building.
- `request_perms()` is who asked for what your verb does. That is
  `caller_perms()`, but in a verb that `inherited()` runs, it is whoever called
  the override. The setters write with these permissions.
- `set_task_perms(who)` makes the rest of your verb run as `who`. A verb can
  take only its owner's permissions, but a wizard's verb can take anyone's.

`player` is who your verb acts for. A command's verb gets the player who typed
it, and each verb it calls gets the same player, passed on from its caller. No
verb of yours can change it. A wizard's verb can, with `set_player(who)`, for
the verbs it calls next, while its own `player` stays as it was. The core does
this when someone else moves a player, such as with a wizard's `@move` or a
room's `@eject`. Then the room they arrive in shows itself to them with its own
`look_self`, just as when they walk in. A verb called this way asks nobody
anything, because that player typed no line. Its caller is still the verb that
called it, so the guard below still refuses it.

## Errors and refusals

When a verb fails, whoever wrote it is told, with a traceback. The editor's link
opens the verb at the line. Anyone else who ran it sees only the last line. When
your verb calls one of the core's and lets its error go, you are told, not the
wizard. That happens, for example, with a room's `entered` that has the room say
something, which the core refuses.

`fail(message)` is not an error. It raises `Failure(message)`, which unwinds the
verbs that called yours like any exception, until one catches it with
`except Failure`. When none does, the command ends and the player is told the
message, with no traceback for anyone. `except Exception` does not catch it, so
a broad `except` around other work never swallows a refusal by mistake:

```python
def try_the_door(door):
    try:
        door.use(player)
    except Failure as refusal:
        player.tell("You knock instead. " + str(refusal))
```

## Perms

A property's perms are letters:

- `r`: anyone can read it.
- `w`: anyone can write it.
- `c`: on each object made from this one, that object's owner owns the value.

A verb's perms are `r`, which lets anyone read its source, and `x`, which lets
anyone run it. A new verb is `rx`, and a new property `rc`, like the core's own.
Change a verb's perms in the editor, or with `set_verb_perms(obj, name, perms)`
in code.

A property without `r` hides its value, not its name. `properties(obj)`
leaves it out. But the objects pane lists it as unreadable, and reading it
says *#18.word is not readable by #30*. So give a secret a plain name.

A verb runs as its owner, whoever calls it, so verbs are how your objects let
others change them. A verb of your prototype runs as you on everything made from
it, whoever owns that thing. There it changes any property whose value you own,
such as one that is `r` and not `rc`. It can't change a property with `c` on a
copy someone else owns, because the copy's owner owns that value. So a lamp's
`light` that sets `lit` works on Bob's copy only while `lit` has no `c`. Others'
verbs call it, and change only what it lets them. A game's state for each
player, below, shows this at work.

That is the copy trap too. On a copy of your object, a property without `c` is
still yours. So the copy's owner can't change it with their own verbs, but you
can from your console. Give a property `c` unless only your verbs should change
it. A notice board that others post on through your `post` is one such case. Its
lines have no `c`, so that your verb can write them on each copy. Then a copy's
owner can't clear their own board, and you can change what is on it, so say so
in its description. `@create from` tells whoever makes a copy which values stay
yours, and `@fertile` names each property that has no `c`. To change a
property's perms afterwards, click its perms beside it in the objects pane and
tick the letters. `property_info(obj, name)` says whose it is.

## Acting for the player

A command that changes things should act only for the player who typed it, just
like the core's commands:

```python
def wave():
    """Wave the flag."""
    if caller != player:
        raise PermissionError("Only you may wave it for yourself.")
    ...
```

This guard stops another object's verb from calling yours for the player.
It does not stop the player's own code. At the console, `caller` is the
player too. So any programmer can call your verb from a `;` line, as if they
typed its command. Keep what must stay secret out of your verbs' reach
(Keeping a secret, below).

## Protecting helper verbs

Any verb can call a verb of yours that has `x`, with any arguments. It runs
as you, whoever calls it. So a verb that anyone can run can change whatever
you own. Three things keep it safe:

- Check its arguments. Refuse what it was not written for.
- Take `x` off a helper that only your own verbs call. Your verbs can still
  call it, and nobody else's can. Untick `x` in the editor's perms, or call
  `set_verb_perms(this, 'name', 'r')`.
- When it matters who asks, check `caller`, `caller_perms()` or the guard.

Here is a purse that only its owner's verbs may pay from:

```python
def pay(amount: int):
    """Pay amount coins out of this purse, for its owner's own verbs."""
    if caller_perms() != owner(this):
        raise PermissionError("Only the purse's owner can pay from it.")
    if not isinstance(amount, int) or amount < 1 or amount > this.coins:
        raise ValueError("The purse can't pay that.")
    this.coins = this.coins - amount
    return amount
```

`player` tells you who your verb acts for, not who called it. Any verb in a
player's task has them as `player`, even a stranger's verb. A caller can't set
it, and only a wizard's `set_player()` can.

## A game's state for each player

Only a wizard makes a player anything but a player. So a game keeps what
belongs to each player on a thing each one carries, such as a kit. Make your
kit a prototype, and give it properties and a command:

```
> @create a generic adventurer's kit
> @property kit.health 20 r
> @property kit.strength 12 r
> @verb kit.stats stats
> @fertile kit
```

Each player makes their own kit from yours with `@create from #22 called my
kit`. Then `@add-feature my kit` makes it a feature. Its `stats` then works
anywhere, and shows the kit it is on:

```python
def stats():
    """Show your health and strength."""
    player.tell("Health " + str(this.health) + ", strength " + str(this.strength) + ".")
```

The kit's `health` is `r`, not `rc`, so you own its value on every kit. Nobody
else writes it, not even the kit's owner. A verb of the kit changes it,
running as you whoever calls it:

```python
def take_damage(amount):
    """Lose health, down to none, and return how much is left."""
    this.health = max(0, this.health - amount)
    return this.health
```

Anyone's monster finds the kit a player carries, and calls its verb:

```python
import random


def fight_back():
    """Hit someone here who carries a kit."""
    for who in this.location.contents:
        for kit in who.contents:
            if "take_damage" in verbs(kit):
                left = kit.take_damage(random.randint(1, 4))
                who.tell(name_of(this) + " hits you. Your health is " + str(left) + ".")
                return
```

Anyone's verb can call `take_damage`. A kit that matters checks `caller`, the
object whose verb called it. `isa(caller, Obj(23))` says whether it is one of
your monsters.

## Keeping a secret

Anyone who programs can read every object's `name`, `aliases`, `contents` and
`location`, and where an exit leads, from anywhere. That includes what a player
carries, such as `Obj(56).contents`, and who and what is in a room nobody can
walk into. They can read every property with `r` too, such as a description or a
note's `text`. So a secret never goes in them, or in where a thing is. Keep it
in a property of your own without `r`, which only you and your verbs read:

```
> @property box.combination 4711 c
```

Then show it through a hook. Your `get_display_name` or
`get_display_description` returns it to whom you choose, and the property's
own value stays hidden. Hide those verbs' source too, with
`set_verb_perms(box, 'get_display_description', 'x')` or in the editor. The
verbs still run, for anyone.

A thing that shows what it holds lets anyone there name what is inside it and
use its commands. That includes a locked container that is open or transparent.
So a note in a locked glass case can still be read, with `read note in case`. A
lock keeps things from being taken, but it hides nothing.
