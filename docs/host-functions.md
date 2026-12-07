# Host Functions & Limits

Untrusted player code can only interact with the world through **host functions**, making them Moot's primary security boundary. This document specifies every host function's argument validation, permission checks, and side effects, along with system-wide resource limits and intentional design trade-offs.

Every host call passes through [`moot.runtime.engine`](../moot/runtime/engine.py) and [`Server.call`](../moot/world/server/host_ops.py) before dispatching:

- **Values:** Arguments are decoded by [`moot.runtime.values.decode`](../moot/runtime/values.py). Only JSON primitives/containers, `Obj` references (`{"__obj__": id}`), and `Text` values (`{"__text__": [parts]}`) cross the boundary, with at most 100 levels of nesting (`MAX_NESTING`) and 64-bit signed integers. Any other value raises `TypeError` inside the verb.
- **Signatures:** Host functions accept positional arguments only (no keyword arguments) with exact arity checking (`TypeError`). Unknown host function names raise `NameError`.
- **Time accounting:** Host execution time between sandbox steps is charged against the task's wall-clock budget (`Task.spent`).
- **Authority:** `perms` denotes the calling frame's effective permissions (the verb's owner, or whoever `set_task_perms()` set). "Controls X" means `permissions.allowed(perms, owner(X))`: `perms` either owns X or is a wizard.

Player verbs can invoke raw host functions directly (for example, `_getprop(5, "name")`) as well as through prelude builtins (`getprop`, `obj.name`), so every host function enforces full argument validation and permission checks itself. Security and behavior tests for host functions live in `tests/world/test_host_safety.py`, `tests/world/test_host_ops.py`, `tests/world/`, and `tests/core/`.

## The functions

### Properties & Verb Calls

**`_getprop(oid, name)`**
- **Arguments:** `oid` (64-bit int, valid object ID) and `name` (`str`, max `Sizes.max_name`).
- **Permissions:** Anyone if the property has `r`. Otherwise, only its effective owner (the object's owner when `c` is set) or a wizard.
- **Effect:** Returns the property's value (`id` returns the object's integer ID). Missing properties raise `AttributeError`. When `name` matches an object-taking prelude builtin (`OBJECT_BUILTINS`), the error hints to call it as a builtin (for example: `#23 has no property 'owner'. owner is a builtin, so write owner(#23) instead.`). Read-only.

**`_setprop(oid, name, value)`**
- **Arguments:** `oid` and `name` as in `_getprop`. `value` must be a valid MOO value (`editing.check_value`: finite floats, 64-bit ints, max 100 nesting levels) serializing to at most `Sizes.max_value` JSON characters. The property must already exist, or the call raises `AttributeError` explaining how to add it (`@property` or **Add property** in the Objects pane). `id` cannot be set.
- **Permissions:** Anyone if the property has `w`. Otherwise, only its effective owner or a wizard. A player's `name` and `home` are wizard-owned (`r`), so only core setters (`set_name`, `set_home`) can write them. After confirming write permission, setting a player's `name` to one that collides with another player's name (case-insensitively or under look-alike normalization in `moot.world.names`) raises `Failure` (the exception `fail()` raises) with a `Text` naming the conflicting player.
- **Effect:** Stores a local property value on `oid` while keeping the defining property's permissions. Writing `subscriptions` updates the subscription index. When a player's name changes, the server announces the rename to their room and records the old name as the task commits.

**`_callverb(oid, verb, args, kwargs)`**
- **Arguments:** `oid` (valid object ID), `verb` (`str`, max `Sizes.max_name`), `args` (`list`), and `kwargs` (`dict`). Call depth is capped at 50 frames (`RecursionError`).
- **Permissions:** Anyone if the verb has `x`. Otherwise, only the verb's owner or a wizard. Non-wizard verbs cannot pass a fabricated server event (`move` or `create`) to an event handler (`before_*`, `on_*`). They may only forward the server event currently being delivered.
- **Effect:** Pushes a new frame running as the verb's owner, with `caller_perms` set to the calling frame's `perms`.

**`_inherited(args, kwargs)`**
- **Arguments:** `args` (`list`) and `kwargs` (`dict`), as in `_callverb`.
- **Permissions:** Resolves the verb of the same name starting from the current verb definer's parent and checks the calling frame's `perms` (`x`, verb owner, or wizard). Enforces the same rule against passing fabricated server events to handlers. Raises `AttributeError` if no parent verb exists.
- **Effect:** Pushes a frame for the overridden verb on the same `this` and preserves the overriding frame's `caller`. Command guards (`caller == player`) therefore continue to hold through override chains while still rejecting indirect calls made by another verb on the player's behalf. Sets `caller_perms()` to the override's `perms` and `request_perms()` to the caller permissions of the override.

### Objects & Movement

**`_create(parent, owner, location)`**
- **Arguments:** `parent` (valid object ID or `None`), `owner` (valid object ID or `None`, defaulting to `perms`), and `location` (valid object ID with a `contents` property, or `None` for nowhere). When `location` is provided, `parent` must provide a `location` property.
- **Permissions:** `parent` must be fertile or controlled by `perms`. Passing `parent=None` requires a wizard. Naming an `owner` other than `perms` requires a wizard. The target `owner` must be below their object quota (`quota_objects`, the world's `default_quota`, or `Quotas.max_objects`, with wizards exempt). When `location` is provided, `perms` must control `location`, be `location` itself, or be located inside `location` (`Server._may_place`), and `location` must not be core-locked.
- **Effect:** Allocates a new object ID and fires `on_create` while the object is nowhere. If `location` is controlled by `perms` (or is `perms`), places the object there directly without a `move` event. If `perms` does not control `location` (for example, the room `perms` stands in), asks `location` and its contents first via `before_move` with the new object as subject (`Server._ask_place`). A veto removes the object without firing events (its ID is never reused) and raises `Failure` in the caller. If `on_create` already moved or recycled the object, that state is preserved. Used by `@create` and `POST /api/objects`.

**`_move(what, where)`**
- **Arguments:** `what` (valid object ID with a `location` property) and `where` (valid object ID with a `contents` property, or `None`). Moving an object into itself or one of its descendants raises `RecursiveMove` (checked before and again after `before_move` handlers). None of `what`, its origin, or `where` may be core-locked.
- **Permissions:** `perms` must control `what`. Any handler in the move's scope can veto with `fail()` (such as a closed container, locked door or room, or root's default `before_move`), with two anti-trapping rules:
  - **Player movement:** When moving the player the frame acts for (its own `player` or the player set by `set_player()`), the origin room and its contents are not asked, so no room can trap a player inside. In a task belonging to someone else (such as `@eject`), the moved player is not asked either. If the actor (`frame.this`) is an exit (`sys.exit`), that exit is asked in place of the origin room.
  - **Ejecting a thing:** When moving an object owned by the player named via the frame's own `set_player()` (in a task not belonging to that player) into that owner's hands or nowhere—or when a wizard verb on the object's current room sends a non-player-owned object nowhere—only the destination (`where`) is asked, and nothing inside the origin or destination is asked.
- **Effect:** Fires `before_move` (root's own `before_move` runs only for the destination), updates `location` and both `contents` lists, sends a `location` event before `on_move` if `what` is a present player (connected or in presence grace), and then fires `on_move`.

**`_recycle(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** `perms` must control `oid`. Cannot recycle `sys`, `perms` itself, a player (descendant of `sys.player` owning itself, `moot.world.names.is_player`), an object linked to a login account (even if reparented), or an object with children (`ValueError`). The player check runs before ownership checks so every caller sees the rule. All constraints are re-checked after `before_recycle` handlers.
- **Effect:** Fires `before_recycle` (vetoable) on `oid`, its location, and room contents. Moves `oid`'s contents to `oid`'s location without firing move events, removes `oid` and its verb schedules, removes a recycled exit from its source room's `exits` list (checking the core lock on that room), and fires `on_recycle` on the former location and its contents. Sends `location` events to any present players displaced to nowhere or located in a room whose `exits` changed. Matches `editing.recycle`.

**`_chparent(oid, parent)`**
- **Arguments:** `oid` (valid object ID, not `sys`) and `parent` (valid object ID or `None`). Rejects inheritance cycles and any change that makes a name both a property and a verb on `oid` or its descendants (`ValueError`, or HTTP 409 from the API).
- **Permissions:** `perms` must control `oid` and be allowed to create children of `parent` (fertile or controlled). Passing `parent=None` requires a wizard. Non-wizards cannot reparent an object that has children, nor reparent a player out of `sys.player`.
- **Effect:** Updates `oid`'s parent. Properties defined on the old ancestor chain but missing from the new chain are copied onto `oid` as local records, preserving copied values, effective owners, and permissions. Returns the list of preserved property names and rebuilds the subscription index. Matches `POST /api/objects/{id}/chparent`.

**`_chown(oid, who, contents)`**
- **Arguments:** `oid` and `who` (valid object IDs) and `contents` (`bool`). Rejects `sys` and players (`moot.world.names.is_player`, who own themselves) with `ValueError`.
- **Permissions:** Wizard verb only (`PermissionError`). `who` must have enough object quota for all transferred objects (`Server.check_object_quota`, with wizards exempt), or nothing changes.
- **Effect:** Transfers ownership of `oid`, plus its local property records and verbs owned by the old owner, to `who`. Records and verbs owned by third parties stay theirs, and inherited `c` properties follow `oid`'s new owner. When `contents` is `True`, recursively transfers contained objects owned by the old owner, skipping players and what they carry. Returns the transferred object IDs (`oid` first, or `[]` if already owned by `who`). Fires no events. Matches `@chown` and `PUT /api/objects/{id}/owner`.

**`_valid(oid)`**
- **Arguments:** `oid` (64-bit int).
- **Permissions:** Anyone.
- **Effect:** Returns `True` if `oid` refers to a valid, non-recycled object, and `False` otherwise. Read-only.

**`_parent(oid)`** and **`_children(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** Anyone.
- **Effect:** `_parent` returns `oid`'s parent reference (or `None`). `_children` returns direct child references by scanning the object database (scan time counts toward the task budget). Read-only.

**`_isa(oid, ancestor)`**
- **Arguments:** `oid` and `ancestor` (64-bit ints).
- **Permissions:** Anyone (ancestry is public).
- **Effect:** Returns `True` if both IDs are valid objects and `oid` is `ancestor` or descends from it at any depth, and `False` otherwise. The prelude wrapper `isa(obj, ancestor)` also accepts `None` for `obj` and returns `False`. Read-only.

**`_fertile(oid)`** and **`_set_fertile(oid, flag)`**
- **Arguments:** `oid` (valid object ID) and `flag` (`bool`).
- **Permissions:** Anyone may call `_fertile`. Calling `_set_fertile` requires `perms` to control `oid`.
- **Effect:** Reads or updates `oid`'s fertile flag.

### Output & Events

**`_notify(oid, text)`**
- **Arguments:** `oid` (valid object ID) and `text` (`str` or `Text` via `_text_in`, with non-`Text` dicts formatted via `str()`). Rendered length after expanding object names for `oid` must be at most `Sizes.max_notify`.
- **Permissions:** `perms` must be `oid` or a wizard. (Core's `tell` is a wizard verb that anyone may call, matching LambdaMOO.)
- **Effect:** Queues a `text` event for `oid` stamped by the server with the current `run` ID and `via` attribution list (owners of non-wizard, non-recipient verbs and objects on the call stack). Verbs cannot set either field. For a `Text`, attaches server-generated `parts` with each object named for `oid` (running `get_display_name` hooks as `_name_of` does) and tagged with its prototype-derived `kind`. Output exceeding `Sizes.max_output` between drains is dropped with a single system notice.

**`_notify_event(oid, event)`**
- **Arguments:** `oid` (valid object ID) and `event` (`dict` with a non-empty `str` `"type"`, max `Sizes.max_name`). The `"type"` cannot be reserved in `WORLD_EVENTS` (`error`, `system`, `disconnect`, `prompt`, `prompt_end`, `quota`, `changed`, `reports`, `location`, `inbox`). A `"text"` event cannot use an inbox card `kind` (`CARD_KINDS`) or include a `"card"` key. JSON size must fit `Sizes.max_event`, or `Sizes.max_value` when the event contains a server-rendered `Text` (a `"text"` event's `"text"` or a `"room"` event's `"description"`).
- **Permissions:** Wizard verb only (used by core `look` and `tell`).
- **Effect:** Queues `event` for `oid`, counting toward `Sizes.max_output`. On `"text"` and `"room"` events, the server strips any caller-supplied `run`, `via`, and `parts` and stamps its own (`_stamped`). When `"text"` is a `Text`, the server renders names for `oid` and truncates to 4,000 characters per line and 16,000 characters total so `parts` and `text` stay consistent. On `"text"` events with `kind: "room"` (room cards), the server adds live `status` to non-link player parts and `owner` (`{"id", "name"}`) to non-link thing parts (`_with_status`). On `"room"` events, a `Text` `description` is rendered for `oid` and truncated to 3,000 characters (`_event_for`).

**`_notify_room_event(room, event)`**
- **Arguments:** `room` (valid object ID) and `event` (validated identically to `_notify_event`).
- **Permissions:** Wizard verb only.
- **Effect:** Sends `event` to every connected player in `room`, counting toward each player's `Sizes.max_output`. Any `Text` inside `event` is rendered separately for each recipient.

**`_notify_location(oid)`**
- **Arguments:** `oid` (valid object ID). Prelude wrapper `notify_location(where)` requires an object (`TypeError`).
- **Permissions:** Wizard verb for any object (such as core room's `tell_exits`), or `perms == oid` for the player themselves (used on connect via `LOCATE`). Otherwise raises `PermissionError`.
- **Effect:** Sends the server's `location` event to each present player (connected or in presence grace) inside `oid`, and to `oid` itself if `oid` is a present player. Includes the room's display name (`name_of()`), exits (`exits_of()`), and other present players with their statuses, truncated to room-card limits. Runs room display hooks under the calling frame's permissions. Each player only learns their own location.

**`print()` (`Host.output`)**
- **Arguments:** Text printed by Python's `print()`. Lines exceeding `Sizes.max_notify` are truncated because `print()` cannot raise a validation error.
- **Permissions:** Delivered to the calling frame's own `player` if `perms` may notify them. Otherwise delivered to `perms`.
- **Effect:** Queues `text` output through the same channel as `_notify`.

**`_ask(oid, prompt)`**
- **Arguments:** `oid` (valid object ID, or `None` for the calling frame's `player`) and `prompt` (`str`, max `Sizes.max_notify`). Cannot be called inside an event handler (`RuntimeError`).
- **Permissions:** `oid` must be the task's active player and match the calling frame's own `player`, or `perms` must be a wizard naming `oid` (`PermissionError`). Raises `Failure` if another question is already pending for `oid`. The suspending frame's owner must be below `Quotas.max_tasks`.
- **Effect:** Suspends the task for `ASK_TIMEOUT` (600 s), storing `{"player", "text", "from", "owner"}` on the task record (`from` is `frame.this`, and `owner` is its owner at prompt time). Sends `oid` a `prompt` event with server-stamped `from` and `owner` names so the client identifies who is asking and displays world styling only for wizard-owned prompts. `oid`'s next raw line resumes the task with that text, bypassing the command parser. Typing `@abort` or hitting the timeout resumes it with `None`. Any resolution—answer, abort, timeout, or `kill_task()`—sends `{"type": "prompt_end", "task", "reason": "answered" | "aborted" | "timeout" | "killed"}`. Prelude wrappers: `ask(prompt, who=None)` and `confirm(prompt, who=None)` (`who` requires a wizard verb).

**`_fail(message)`**
- **Arguments:** `message` (`str` up to `Sizes.max_notify`, or a `Text` whose rendered length for the task's player fits `Sizes.max_notify`). Non-`Text` dicts are formatted via `str()`.
- **Permissions:** Anyone. Inside a subscriber's event handler, raises `PermissionError` instead so subscribers cannot veto events.
- **Effect:** Raises `Failure(message)` (an alias of `SystemExit`, `moot.runtime.host.FAILURE`), which unwinds frames normally and is caught by `except Failure` (not `except Exception`). Inside an in-scope `before_*` handler, vetoes the pending change even if an outer caller catches `Failure`: the host aborts the change and re-raises `Failure` at the mutation call site. Uncaught, ends the task and sends the player only the message (with `parts` for a `Text`), stamped with `via` if raised by another player's code. If a verb catches any exception and later outputs its message text (or a line of it), the server still attributes the originating code first in `via`.

**`_emit(name, data)`**
- **Arguments:** `name` (Python identifier, not a keyword, max `Sizes.max_name`) and `data` (`dict` of MOO values, max `Sizes.max_event` JSON chars). Keys in `data` must be identifiers not starting with `_` and not colliding with built-in event attributes, and `data["subject"]` must be a valid object ID. Event nesting is capped at `events.MAX_DEPTH` (8).
- **Permissions:** Anyone, except `move`, `create`, and `recycle` require a wizard verb. `subject` must be `this` or controlled by `perms` (wizards may emit for any subject).
- **Effect:** Runs `before_<name>` (vetoable) and then `on_<name>` handlers on the subject, its location, room contents, and eligible subscribers.

**`_subscribe(name)`** and **`_unsubscribe(name)`**
- **Arguments:** `name` (validated as in `_emit`). Each object can subscribe to at most `Sizes.max_subscriptions` (50) event names. If `this` does not inherit a `subscriptions` property, `_subscribe` creates one on `this`, rejecting the write if `subscriptions` is already a verb anywhere in `this`'s hierarchy (`ValueError`, `editing.check_apart`).
- **Permissions:** `perms` must control `this`. A subscribed object only receives events whose subject or actor its owner controls (wizard-owned subscribers receive all matching events).
- **Effect:** Updates `this.subscriptions` and the server's subscription index.

### Permissions, Grants & Identity

**`_owner(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** Anyone.
- **Effect:** Returns `oid`'s owner object reference. Read-only.

**`_is_wizard(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** Anyone. (Only `_set_wizard` modifies the flag.)
- **Effect:** Returns whether `oid`'s wizard flag is set. Read-only.

**`_set_wizard(oid, flag)`**
- **Arguments:** `oid` (valid object ID) and `flag` (`bool`).
- **Permissions:** Wizard verb only (checked against current `perms`, so a wizard verb that dropped permissions cannot call it). Refuses to clear the wizard flag on the last wizard or on `sys`'s owner (`ValueError`).
- **Effect:** Updates `oid`'s wizard flag.

**`_grants(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** Anyone.
- **Effect:** Returns `oid`'s active grants: `'wizard'` if the wizard flag is set, plus `'admin'` and `'programmer'` from a `grants` property only when that property's effective owner is a wizard and it does not have `w` (`moot.world.permissions`). A self-owned `grants` list grants nothing. Prelude wrapper: `has_grant(obj, name)`. Read-only.

**`_caller_perms()`**
- **Arguments:** None.
- **Permissions:** Anyone.
- **Effect:** Returns the effective permissions (`perms`) of the frame that called the current frame. Read-only.

**`_request_perms()`**
- **Arguments:** None.
- **Permissions:** Anyone.
- **Effect:** Returns the permissions of the original call the current frame is handling: normally `caller_perms()`, or inside an `_inherited` chain, the `caller_perms()` of the first override that called `inherited()`. Grants no authority on its own (verbs must still pass `set_task_perms` rules). Root's core setters write using `_request_perms()` so overrides cannot write properties their caller could not write. Read-only.

**`_set_task_perms(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** `perms` must already be `oid` (no-op) or a wizard. Checked against the frame's *current* `perms`, so a wizard verb that dropped to a player's permissions cannot re-escalate, and non-wizard verbs cannot assume `caller_perms()`.
- **Effect:** Updates only the calling frame's effective `perms`. Error tracebacks still go to the verb's owner.

**`_set_player(oid)`**
- **Arguments:** `oid` (valid player object ID: a descendant of `sys.player` that owns itself per `moot.world.names.is_player`, excluding player prototypes, toads, and children of players, else `ValueError`). Prelude wrapper `set_player(who)` requires an object (`TypeError`).
- **Permissions:** Wizard verb only (`PermissionError`), checked against the frame's *current* `perms` (so not callable after dropping permissions with `set_task_perms`).
- **Effect:** Stores `SET_PLAYER` in the calling frame's metadata (persisted across suspends). Subsequent calls made by this frame—via `_callverb`, `_inherited`, forks, event handlers, `get_display_name`, or `get_display_exits`—receive `player = oid`. Moves of `oid` by this frame use player-movement rules, and moves of `oid`'s objects into `oid`'s hands or nowhere use thing-ejection rules (`_move`). Does not change the calling frame's own `player`, `perms`, `caller`, or `caller_perms()`. Callees running for `oid` under another player's task cannot prompt via `_ask` or `_which`, and `caller != player` guards remain enforced.

**`_quota(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** Anyone.
- **Effect:** Returns `oid`'s usage and effective limits for objects and schedules. Read-only.

### Tasks & Scheduling

**`_suspend(seconds)`**
- **Arguments:** `seconds` (finite non-negative number `>= 0` fitting a `float`). Cannot be called inside a host call that executes verbs (such as an event handler).
- **Permissions:** The calling frame's owner must have fewer than `Quotas.max_tasks` (20) waiting tasks.
- **Effect:** Suspends the task and stores its snapshot in `db.tasks` and SQLite under the top frame's `perms`.

**`_fork(delay, oid, verb, args, kwargs)`**
- **Arguments:** `delay` (as in `_suspend`), `oid` and `verb` (as in `_callverb`), and `args`/`kwargs` (MOO values whose combined JSON size is at most `Sizes.max_value`).
- **Permissions:** `perms` must be allowed to call `oid:verb` both at fork time and when the task runs, and must have fewer than `Quotas.max_tasks` waiting tasks. Non-wizard verbs cannot pass fabricated server events to handlers.
- **Effect:** Persists a delayed task in `db.tasks` and SQLite owned by `perms`. When due, runs as a call made by `perms` for the forking frame's `player` (or the player set by `set_player()`).

**`_tasks()`**
- **Arguments:** None.
- **Permissions:** Anyone. Regular players see their own waiting tasks. Admins see tasks belonging to non-admin, non-wizard owners (`moderation.oversees`). Wizards see all waiting tasks.
- **Effect:** Returns the visible waiting task records (assigning an ID to any record without one).

**`_kill_task(task_id)`**
- **Arguments:** `task_id` (`str`, max `Sizes.max_name`, matching a waiting task ID).
- **Permissions:** Task owner, a wizard, or an admin overseeing a non-admin, non-wizard task owner (`moderation.oversees`).
- **Effect:** Cancels and removes the waiting task. If the task was waiting on an `ask()` or `which()` prompt, sends `prompt_end` with `"reason": "killed"`.

**`_schedule(oid, verb, every, cron)`**
- **Arguments:** `oid` and `verb` as in `_callverb`. Exactly one of `every` (positive number of seconds) or `cron` (5-field cron expression `str`, max `Sizes.max_name`) must be provided.
- **Permissions:** `perms` must own the verb `oid` resolves to, be a wizard, or control `oid` while the verb has `x` (`Server.may_schedule`). Non-wizards must specify intervals of at least `Quotas.min_interval_secs` (10 s) and stay under their schedule quota (`quota_schedules`, world `default_schedules`, or `Quotas.max_schedules`). Replacing an existing schedule on `oid:verb` does not consume a new quota slot. Permissions are re-checked on every run, and 3 consecutive failures pause the schedule (`Quotas.max_failures`).
- **Effect:** Creates or replaces the recurring schedule on `oid:verb`, owned by `perms` and counted against `perms`'s quota (the verb runs as its owner for the task's player). Returns the next run time in Unix seconds.

**`_unschedule(oid, verb)`**
- **Arguments:** `oid` and `verb` as in `_schedule`.
- **Permissions:** Schedule owner, verb owner, or a wizard.
- **Effect:** Removes the schedule for `oid:verb`.

### Introspection & Editing

**`_commands(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** Anyone. Command patterns are public. Each verb's docstring is included only if `perms` may read the verb (truncated to `Sizes.max_notify` characters).
- **Effect:** Returns the nearest command-bearing verbs on `oid`, with each pattern on its own line and readable docstrings attached. Read-only.

**`_verbs(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** Anyone. Includes only verbs `perms` can read (`r`), call (`x`), or owns (wizards see all).
- **Effect:** Returns the names of visible verbs `oid` responds to (nearest definition of each, local verbs first). Read-only.

**`_properties(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** Anyone. Includes only properties readable under `_getprop`'s rules.
- **Effect:** Returns readable property names on `oid` (including inherited properties, local records first). Read-only.

**`_property_info(oid, name)`**
- **Arguments:** `oid` (valid object ID) and `name` (`str`, max `Sizes.max_name`). Prelude wrapper `property_info(obj, name)` checks `(Obj, str)` (`TypeError`).
- **Permissions:** `perms` must be allowed to read the property under `_getprop`'s rules (`PermissionError`). Missing properties (and `id`) raise `AttributeError`.
- **Effect:** Returns `{'owner', 'perms', 'definer'}` (matching LambdaMOO's `property_info()`): effective owner on `oid` (the owner of `oid` for inherited `c` properties), permission flags, and defining object. Used by `@fertile`. Read-only.

**`_verb_info(oid, name)`**
- **Arguments:** `oid` (valid object ID) and `name` (`str`, max `Sizes.max_name`). Prelude wrapper `verb_info(obj, name)` checks `(Obj, str)` (`TypeError`).
- **Permissions:** `perms` must be able to see the verb (`r`, `x`, verb owner, or wizard, else `PermissionError`). Missing verbs raise `AttributeError`.
- **Effect:** Returns `{'owner', 'perms', 'definer', 'inherits', 'commands_from'}` (`commands_from` is the object supplying inherited commands via `commands.commands_of`, or `None`). Used by the Objects view and `@verb`. Read-only.

**`_add_property(oid, name, value, perms)`**
- **Arguments:** `oid` (valid object ID), `name` (Python identifier, not a keyword or `id`, max `Sizes.max_name`), `value` (MOO value, max `Sizes.max_value` JSON chars, matching any declared type on `oid`), and `perms` (string of `rwc` flags, else `ValueError`). Prelude wrapper `add_property(obj, name, value, perms='rc')` checks `(Obj, str)` (`TypeError`).
- **Permissions:** `perms` must control `oid` (`PermissionError`). Rejects any name already used as a property or verb on `oid`, an ancestor, or a descendant (`ValueError`). Matches `POST /api/objects/{id}/props` (`editing.add_prop`).
- **Effect:** Adds a local property on `oid` owned by `perms` (committed with the task). Adding `subscriptions` updates the subscription index.

**`_add_verb(oid, name, source, commands)`**
- **Arguments:** `oid` (valid object ID), `name` (Python identifier, not a keyword, max `Sizes.max_name`, with keyword errors suggesting a safe name like `break_it` plus command `break <this>`), `source` (`str` up to `Sizes.max_value`, or `None`), and `commands` (list of valid command pattern strings up to `Sizes.max_value` JSON chars, or `None`). Prelude wrapper `add_verb(obj, name, source, commands=None)` checks types (`TypeError`).
- **Permissions:** `perms` must hold `programmer` and control `oid` (`PermissionError`), matching `PUT /api/objects/{id}/verbs/{name}` (`editing.add_verb`). Cannot overwrite an existing local verb on `oid` (`ValueError`, edit via the editor instead) or collide with a property on `oid`, an ancestor, or a descendant. Overriding an inherited verb with `commands=None` inherits its command patterns without expanding command scope. Passing `source=None` generates a pass-through override (`editing.override_verb`) when `perms` can read the inherited verb (`PermissionError`, or `AttributeError` if not inherited), copying only literal defaults and type-name annotations so no parent code runs as `perms` (`ValueError` otherwise).
- **Effect:** Adds a local verb on `oid` owned by `perms` with `rx` permissions (or the overridden verb's permissions when `source=None`), records an initial version history entry, and skips static type checking.

**`_delete_verb(oid, name)`**
- **Arguments:** `oid` (valid object ID) and `name` (`str`, max `Sizes.max_name`). Prelude wrapper `delete_verb(obj, name)` checks `(Obj, str)` (`TypeError`).
- **Permissions:** `perms` owns the verb, owns `oid`, or is a wizard (`PermissionError`). The `programmer` grant is not required. Matches `DELETE /api/objects/{id}/verbs/{name}` (`editing.delete_verb`). Only local verbs on `oid` can be deleted. Inherited or missing verbs raise `AttributeError`.
- **Effect:** Removes the verb from `oid`. Its version history stays in the store.

**`_set_verb_perms(oid, name, perms)`**
- **Arguments:** `oid` (valid object ID), `name` (`str`, max `Sizes.max_name`), and `perms` (`str`, max `Sizes.max_name`, unique characters from `rx`, else `ValueError`). Prelude wrapper `set_verb_perms(obj, name, perms)` checks `(Obj, str, str)` (`TypeError`).
- **Permissions:** `perms` holds `programmer` and owns the verb, or is a wizard (`PermissionError`), matching `editing.set_verb_perms`. Only local verbs on `oid` can be modified (`AttributeError` if inherited or missing).
- **Effect:** Updates the verb's permission flags without changing source, commands, owner, or version history.

### Moderation, Invites & Inbox

**`_invite(uses, days, note)`**
- **Arguments:** `uses` (`int` from 1 to 1,000, or `None` for unlimited), `days` (number `> 0` and `<= 3,650`, or `None` for never expiring), and `note` (`str`, max 200 chars, per `moot.world.invites`).
- **Permissions:** `perms` must hold `admin` (a wizard verb, or one using an admin's permissions). Requires a persistent store (`ValueError` otherwise).
- **Effect:** Creates a sign-up invite in the store's `invites` table and returns `{id, code, path, url, uses_left, expires_at, note}`.

**`_boot_player(oid)`**
- **Arguments:** `oid` (valid object ID linked to an account, else `ValueError` unless `oid == perms`).
- **Permissions:** Allowed in three cases (`moot.world.moderation.check_may`): `perms == oid` (self-quit, as in `@quit` and LambdaMOO's `boot_player(player)`), `perms` holds `admin` while `oid` holds neither `wizard` nor `admin`, or `perms` is a wizard and `oid != perms`.
- **Effect:** Sends a `disconnect` event closing `oid`'s connection immediately with no grace period (WebSocket code `4002`). For self-quit, sends `"quit": true`, `"Goodbye."`, and code `4000` (matching logout). Ends any active presence grace period immediately. Returns whether `oid` was connected (including in grace).

**`_set_disabled(oid, flag, reason)`**
- **Arguments:** `oid` (as in `_boot_player`), `flag` (`bool`), and `reason` (`str`, max 200 chars, whitespace collapsed to single spaces).
- **Permissions:** Same as `_boot_player`.
- **Effect:** Updates `disabled_reason` in the store (`reason` or `""` when disabling, or `NULL` when re-enabling). Disabling closes open connections (code `4000`), invalidates active sessions, and blocks future logins.

**`_delete_player(oid, objects)`**
- **Arguments:** `oid` (as in `_boot_player`) and `objects` (`'keep'` or `'delete'`).
- **Permissions:** Same as `_boot_player`. Refuses to delete `sys`'s owner or the last wizard (`ValueError`).
- **Effect:** Deletes the account and auth identities atomically in the same transaction as the task's object changes:
  - `'keep'`: converts `oid` into a toad (`sys.thing`, named `<name> (former player)`, moved nowhere, stripped of wizard flag, grants, and `home`), keeping all owned objects and verbs so they continue running under the toad's permissions.
  - `'delete'`: recycles owned objects (transferring any object with other players' children to `sys`'s owner), returns other players' carried items to their homes, and recycles `oid`.
  - Returns `{'recycled', 'kept', 'returned', 'toad'}`.

**`_send_report(text)`**
- **Arguments:** `text` (`str`, 1 to 2,000 characters after stripping).
- **Permissions:** Restricted to the top-level frame of a player-typed command (never `;` evaluation, forks, schedules, or nested calls), running on that player (`this == player`), defined on a wizard-owned core object (`DB.is_core`), running with wizard permissions or (after `set_task_perms(player)`) the player's permissions, and passing an exact slot value bound by the command parser (`PermissionError`, `REPORT_REFUSED`). The player must have an account and may submit at most one report per minute (`PermissionError`).
- **Effect:** Records the report (with the player's current location) in the store's `reports` table, sends a one-line notice to every connected admin, and returns the report ID.

**`_manage_inbox(action, who, words, number)`**
- **Arguments:** `action` must be one of `page`, `list`, `read`, `delete`, or `report` (`ValueError`). Since core 28, `@send` and `@reply` are handled directly by the server before verb dispatch. `who` is a player ID or `None`, `words` is a `str` or `None`, and `number` is an `int` or `None`, validated per action (`ValueError`). Prelude wrapper `manage_inbox(action, who=None, words=None, number=None)` accepts an object for `who` (`TypeError`).
- **Permissions:** Restricted to the top-level frame of a player-typed command (never `;` lines, forks, schedules, welcome/event handlers, or nested calls), running on that player (`this == player`), with wizard `perms` (not after `set_task_perms`), on a core verb (`DB.is_core`), where every provided argument is a value bound by the parser to a slot on that line (`frame.meta["slots"]`). All other calls raise `PermissionError`, regardless of `perms`.
- **Effect:** Operates directly on the player's inbox in SQLite (`moot.world.messages`) so message text never enters verb code:
  - `page`: sends `words` to `who`, enforcing `Sizes.max_message`, `Sizes.messages_per_hour`, and `Sizes.max_inbox` on both inboxes (silently dropped if `who` gags the sender).
  - `list`: sends the player their inbox card.
  - `read`: sends the conversation card for `words` (from oldest unread or newest, or 20 messages before `number`, or all unread messages if `words` is omitted) and marks shown messages read.
  - `delete`: removes message `number` or the conversation named by `words` from the player's inbox.
  - `report`: reports received message `number` with reason `words`, copying the message text into the report (rate-limited to once per minute).
  - Sends confirmations directly to the player, delivers incoming lines to online recipients as world events, and emits `{"type": "inbox", "unread": n}` whenever an unread count changes. Returns the report ID for `report`, otherwise `None`.

### Search, Names & Presence

**`_name_of(oid)`**
- **Arguments:** `oid` (valid object ID). Prelude wrapper `name_of(obj)` requires an object (`TypeError`).
- **Permissions:** Anyone.
- **Effect:** Returns `oid`'s display name normalized to one line (`one_line`: line breaks collapsed to spaces, control and bidi-override characters stripped). When nothing below the root defines `get_display_name`, returns `oid`'s stored `name` (`#N` if non-string) without running a verb. Otherwise calls the nearest `get_display_name` with the caller's `perms` and `player`, cached once per `(object, player)` per task until a property write on `oid` invalidates the cache. Falls back to the stored name if the hook fails, cannot be called, or returns a non-string. However, `fail()` propagates `Failure` and resource limits abort the task. Remembers non-default display names in memory for the calling frame's player while they remain present so they can reference the object by that name.

**`_exits_of(oid)`**
- **Arguments:** `oid` (valid object ID). Prelude wrapper `exits_of(room)` requires an object (`TypeError`).
- **Permissions:** Anyone (reads public `exits`, `direction`, and `obvious` properties).
- **Effect:** Returns `[{"direction", "exit"}]` (`exit` is an object reference or `None` for non-exit ways), with directions normalized by `one_line`. When nothing below `sys.room` defines `get_display_exits`, reads valid entries from `oid.exits` whose `obvious` is not `False` without running a verb. Otherwise calls the nearest `get_display_exits` under the caller's `perms`, validating that it returns a list of valid objects with `direction` or dicts with a non-blank `str` `direction` (dropping recycled objects and extra keys). Falls back to obvious exits on errors or invalid return values, except `fail()` propagates `Failure` and resource limits abort the task.

**`_match_things(text, oids)`**
- **Arguments:** `text` (`str`, max `Sizes.max_line`) and `oids` (list of 64-bit integer object IDs, where invalid IDs match nothing). Prelude wrapper `match_things(text, things)` requires a list of objects (`TypeError`).
- **Permissions:** Anyone. Only matches `name` and `aliases` that `perms` may read (per `_getprop`). Last-shown display names and player pronouns apply only when `perms` is the calling frame's player or a wizard. Disambiguation choices from the current command line apply only when that player is also the task's player.
- **Effect:** Runs no verbs (`get_display_name` is never called). Returns the subset of `oids` matching `text` under command-slot matching rules (`commands.match_among`): full name/shown-name/alias matches before word-prefix matches (exits last), stripping leading articles (`a`, `an`, `the`), supporting `my`, ordinals, pronouns, `me`/`here`/`#N` (only within `oids`), visible container contents up to 3 levels deep when `shows_contents` is true, and possessives (`Bob's hat`, `James' hat`, or pronoun possessives when pronouns are readable) for people in reach. Preserves disambiguation order (duplicates in `oids` appear twice) and never prompts. Read-only.

**`_which(text, oids)`**
- **Arguments:** Same as `_match_things`. Prelude wrapper `which(text, things)` requires a list of objects (`TypeError`).
- **Permissions:** Matches using `_match_things` rules. When multiple unique objects match, `_which` may suspend and ask the player only if all of these hold: the task started from a player-typed line (`LINE_META`, set only by `run_command` and `evaluate`), the frame runs for that player (not overridden by `set_player()`), `caller == player` or `perms` is the player or a wizard, execution is not inside an event handler, no question is already pending for the player (else `Failure`), and the suspending frame's owner is under `Quotas.max_tasks`. Otherwise raises `Failure` with the disambiguation question.
- **Effect:** Runs no verbs. Returns the single matched object reference, or `None` if nothing matched. For multiple unique matches, suspends for `ASK_TIMEOUT` with the prompt `Which "words" do you mean: ...?` (max `Sizes.max_notify`), storing `which: {"words", "things", "known"}` and up to `ENTRIES_MOST` server-generated `choices: [{"id", "name"}]` for client buttons. The player's next line is parsed on the host (`commands.read_answer`, no verbs):
  - A valid choice resumes the task and saves the choice for `again`.
  - An invalid number, ordinal, or object ID replies with `WHICH_NOT_A_CHOICE` and keeps waiting.
  - `@abort` cancels the task unresumed.
  - Any other line cancels the task unresumed and runs as a normal command.
  - Timeout cancels the task unresumed. Every termination sends `prompt_end`. Another player's input never reaches it.

**`_in_reach(who, thing)`**
- **Arguments:** `who` and `thing` (64-bit integer object IDs, where invalid IDs return `False`). Prelude wrapper `in_reach(who, thing)` requires two objects (`TypeError`).
- **Permissions:** Anyone (reads `location`, `contents`, `exits`, and `shows_contents`, matching the command parser).
- **Effect:** Runs no verbs. Returns `True` if `thing` is in `who`'s reach (`commands.in_reach`): `who`, `who`'s inventory, `who`'s room, room contents and exits, or inside containers in reach with `shows_contents` up to 3 levels deep (never inside another player). Read-only.

**`_players()`**
- **Arguments:** None.
- **Permissions:** Anyone (exposes nothing beyond `children()` and `owner()`).
- **Effect:** Scans the database (scan time counts toward the task budget) and returns all player object IDs: objects descending from `sys.player` (directly or through a player prototype) that own themselves (`editing.players`). Excludes player prototypes (wizard-owned), toads (`sys.thing`), and objects created from players. Read-only.

**`_connected_players()`**
- **Arguments:** None.
- **Permissions:** Anyone.
- **Effect:** Returns object IDs of valid players currently considered online by the world service, including players in their presence grace period. Read-only.

**`_idle_seconds(oid)`** and **`_connected_seconds(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** Anyone.
- **Effect:** Returns seconds since `oid` last sent a command (or connected), or since `oid` connected, by the server clock (`None` if offline). Prelude wrapper `connected()` derives from `_connected_seconds`. Replacing a tab or reconnecting within a presence grace period continues both timers unbroken. Read-only.

**`_status(oid)`**
- **Arguments:** `oid` (valid object ID).
- **Permissions:** Anyone.
- **Effect:** Returns `oid`'s server-derived status (`Server.status`): `'offline'` (not connected), `'away'` (in presence grace with no open socket, or has a non-empty `away_msg` set via `@away`, which their next command clears), `'idle'` (no input for `IDLE_AFTER` = 600 s), or `'online'`. Prelude wrapper: `status()`. Also stamped onto room cards, `GET /api/me`, and admin player rows. Read-only.

### Rich Text & Formatting

**`_text_make(parts, flat)`**
- **Arguments:** `parts` (MOO value, max `Sizes.max_value` JSON chars): a `str`, an object reference, `{'obj': obj, 'capital': bool}`, `{'obj': obj, 'words': str}`, a `Text`, or a list of those (nested `Text` values are flattened via `_text_in`). Any other shape—including forged `kind` or `name` fields—raises `TypeError`. Backs prelude `Text(parts)`, `link()`, and (with `flat=True`) `one_line()` on a `Text`.
- **Permissions:** Anyone (object display names follow `_name_of` rules).
- **Effect:** When `flat` is `False`, returns `[parts, words]` where `parts` is validated and merged and `words` is rendered for the calling frame's player (players always use their written name, capitalization and link text are applied, recycled objects render as `#N`, and `get_display_name` hooks run and record shown names as in `_name_of`). When `flat` is `True`, returns `{"__text__": parts}` with string runs and link text normalized via `one_line`, without rendering names or running hooks.

**`_text_fill(template, fields, who, named)`**
- **Arguments:** `template` (`str`, max `Sizes.max_value`), `fields` (`dict` MOO value, max `Sizes.max_value`), `who` (object reference, `None`, or a value formatted via `str()`), and `named` (`bool`).
- **Permissions:** Anyone. Reads `who`'s pronouns under the calling frame's `perms` (falling back to `they` if unreadable).
- **Effect:** Fills `template` using `fill()` rules (`fill_parts`): `{name}` inserts `who` as an object, pronoun fields insert words, capitalized placeholders capitalize object names, object/link/`Text` fields embed as structured parts, string fields normalize via `one_line`, unknown placeholders remain literal, and templates wider than 200 characters remain unchanged. Field values are never re-parsed as templates. Returns `[parts, words]` when `named` is `True` (as in `_text_make`) or `{"__text__": parts}` when `False`. Backs prelude `fill()` when objects or `Text` values appear in `fields`, plus `make_text()` fallbacks.

**`_text_list(words, conjunction)`**
- **Arguments:** `words` (`list` MOO value, max `Sizes.max_value`) and `conjunction` (`str`, max `Sizes.max_name`).
- **Permissions:** Anyone.
- **Effect:** Returns `{"__text__": parts}` formatted with `english_list()` rules, keeping objects and `Text` values as structured parts and formatting other items via `str()`. Backs prelude `english_list()` when mixed with objects or `Text` values (lists of up to 400 plain objects with valid 64-bit IDs and conjunctions up to 20 chars are assembled locally in the prelude and rendered via `_text_words`).

**`_text_words(held)`**
- **Arguments:** `held` (list of lightweight part descriptors without `Obj` wrappers): `str`, 64-bit integer ID (`check_oid`, booleans rejected), `[id]` (capitalized), or `[id, words]` (link). Total size must fit `Sizes.max_value`, and invalid entries raise `TypeError`.
- **Permissions:** Anyone (object display names follow `_name_of` rules).
- **Effect:** Renders `held` into a plain string for the calling frame's player (players by written name, recycled objects as `#N`, running and caching `get_display_name` hooks and recording shown names as in `_name_of`). Used by prelude-built `Text` values and `english_list()`.

**`_text_compose(template, fields, held, who)`**
- **Arguments:** `template`, `fields`, and `who` are validated as in `_text_fill`. `held` is a `dict` mapping `Text`-valued field names to `_text_words`-format descriptor lists (with `None` placeholders in `fields`).
- **Permissions:** Anyone (`who`'s pronouns are read under the calling frame's `perms`).
- **Effect:** Fills and renders `template` as in `_text_fill(..., named=True)`, returning `[held_parts, words]` in `_text_words` format so the prelude can construct a `Text` without sending `Obj` wrappers across the sandbox boundary. Backs prelude `make_text()`.

## Runtime & Console Behavior

### Presence Grace Period

Presence is managed by `moot.world.service`. An unexpected disconnect (such as a phone switching apps or a dropped network) does not mark the player offline immediately. Intentional disconnects do: `@quit`, logout, admin boot, account deletion, or the browser console closing its page (WebSocket close code `4001`).

During the grace window (`serve --presence-grace`, default 90 seconds, `0` to disable), the player remains connected and no disconnect hook runs: `connected()` returns `True`, `connected_players()` includes them, `status()` returns `'away'`, and both `idle_seconds()` and `connected_seconds()` continue uninterrupted. Outgoing events sent during grace are buffered (up to `GRACE_EVENTS` = 500 events or `GRACE_BYTES` = 256 KiB JSON, oldest dropped first) and replayed if the player reconnects before grace expires.

If grace expires—or if the player is booted or deleted during grace—the player disconnects normally and buffered grace events are discarded. Offline players receive no output buffering (matching LambdaMOO): output sent to an offline player, including from resumed tasks, is dropped immediately. Server restarts clear all active grace periods, marking previously connected and graced players offline with `last_disconnect_time` set to shutdown time.

### Console Evaluation (`;`)

Lines starting with `;` are handled directly by `Server.evaluate` (not a host function). Players need the `programmer` grant or `wizard` flag to evaluate code. Other players see `"Only a programmer can evaluate code."`.

The code runs as a function body in a task owned by the player with their permissions, with `player`, `me`, `this`, and `here` bound. When the code ends with an expression, its value is formatted with `repr()` inside the sandbox and printed as `=> ...` (truncated to `Sizes.max_notify`). Evaluation uses the same frame limits and task budgets as verbs and cannot call `inherited()`. Error tracebacks label the frame `<eval>` numbered from line 1 of the evaluated code and omit `object`, `verb`, and `line` links. A single-line comment starting with `#<number>` (such as `;#115.wander()`) does not execute and instead tells the player to write `Obj(<number>)`.

### Error Reporting & Tracebacks

Uncaught errors send a traceback to the author of the failing frame. Tracebacks show source details only for verbs the recipient may read (their own verbs, verbs with `r`, or all verbs for wizards). Unreadable frames appear as a single line naming the verb. If the task's player is someone else, they receive only the final error line.

**Wizard-verb attribution (`Server._answerable`):** When a wizard-owned verb fails and its caller can read it (for example, a core verb), the server routes the traceback outward to the owner of the nearest non-wizard verb on the stack, skipping pass-through overrides that forwarded the call via `inherited()`. For instance, if a builder's `entered` hook calls a core room verb that raises a refusal, the builder receives the traceback rather than the wizard.

Tracebacks omit internal runtime frames, prelude builtins, and the verb-entry wrapper, keeping only verb frames (`moot.runtime.engine`). Reports exceeding `Sizes.max_report` have their middle truncated.

## Limits

Every resource bound and the configuration site that controls it:

### Verb Inputs & Queued Output (`moot.world.server.Sizes`, `Server(sizes=...)`)

| Limit | Default | When exceeded |
| --- | --- | --- |
| `max_value`: property value or `fork()` arguments as JSON | 65,536 chars | `ValueError` |
| `max_event`: event payload as JSON | 16,384 chars | `ValueError` |
| `max_notify`: `notify()` or `fail()` text (`print()` lines are truncated to this) | 4,096 chars | `ValueError` |
| `max_line`: command line (also enforced by gateway `Limits.max_line`) | 1,000 chars | player is told |
| `max_name`: property, verb, or event name, task ID, or cron expression | 100 chars | `ValueError` |
| `max_subscriptions`: event names subscribed by one object | 50 | `ValueError` |
| `max_report`: error report length | 65,536 chars | middle truncated |
| `max_output`: output queued for one player between drains | 1,048,576 chars | dropped with one notice |
| `max_message`: direct message between players (lines normalized, message stripped) | 2,000 chars | sender told (`ValueError`, HTTP 400) |
| `max_inbox`: total sent and received messages per inbox (oldest read evicted first) | 500 | sender told if all unread (`PermissionError`, HTTP 429) |
| `messages_per_hour`: direct messages sent per hour (counts gagged recipients too) | 30 | sender told when to retry (`PermissionError`, HTTP 429) |

MOO values must also contain only finite floats, 64-bit signed ints/object IDs, and at most 100 levels of list/dict nesting (`moot.runtime.values.MAX_NESTING`, `editing.MAX_NESTING`).

### Per-Owner Quotas (`moot.world.server.Quotas`)

- **Waiting tasks:** 20 per owner (`Quotas.max_tasks`), including wizards.
- **Schedule interval:** at least 10 s between runs (`Quotas.min_interval_secs`, wizards exempt).
- **Schedule pause threshold:** 3 consecutive errors pause a schedule (`Quotas.max_failures`).
- **Object quota:** per-player `quota_objects` (wizard-writable via `@quota` or the admin API), falling back to the world's `default_quota` (0 in a new world, configured via `serve --default-quota` or the admin API), or 100 (`Quotas.max_objects`) for worlds without a store, up to 1,000,000. Wizards are exempt.
- **Schedule quota:** per-player `quota_schedules` (`@quota <person> schedules is <n>` or the admin API), falling back to `default_schedules` (`serve --default-schedules` or the admin API), or 10 (`Quotas.max_schedules`) for worlds without a store, up to 1,000,000. Wizards are exempt.
- `quota()` reports effective limits for any object.

### Sandboxed Runtime (`moot.runtime.engine`, `Runtime(...)`)

- 64 MiB memory per frame (`max_memory`)
- 2 s execution time between host calls (`max_turn_duration_secs`)
- 100,000 host calls per frame (`max_suspensions`)
- 5 s wall-clock task budget between suspends, including host call time (`task_budget_secs`)
- 50 frames maximum call stack depth (`max_depth`)
- 256 cached rewritten verbs and 256 cached type-checking stubs
- 1 s timeout per static type check

### Events & Command Parser

- **Events:** max 8 nested emits (`events.MAX_DEPTH`).
- **Command patterns (`moot.world.commands`):** max 32 words and slots per pattern, max 10,000 matching steps and 100 candidate parses per pattern, max 18 digits per number.
- **Command-slot regular expressions (`moot.world.regex`, matched on the host with RE2):** max 1,000-character pattern (`MAX_PATTERN`), 128 KiB RE2 compilation memory (`MAX_MEM`), 16,384-character text per slot (`MAX_TEXT`) and shared across all regex slots on one command line (`commands.MAX_MATCHED`), 65,536-character match result (`MAX_RESULT`), and 256 cached compiled patterns (`CACHE_SIZE`). Patterns exceeding limits are rejected when saving the verb. Regular expressions inside verb bodies use Monty's sandboxed `re` module instead.

### Gateway (`moot.gateway.app.Limits`, `create_app(limits=...)`)

- 1,000-character command line (`max_line`)
- 20 commands/s sustained and 20 burst per connection
- 1,000 queued events before disconnecting a slow client
- 16 KiB max HTTP request body (256 KiB for the editing API)
- 10 s timeout waiting for the world thread
- 4 concurrent password hashes
- 10 login/sign-up attempts per minute per IP (`attempts_per_minute`) and 30 WebSocket handshakes per minute per IP (`handshakes_per_minute`, `serve --handshakes-per-minute`, returning HTTP 429 before upgrade), each tracked across up to 10,000 addresses
- 14-day session lifetime (`session_max_age`, `serve --session-days`)
- 64 KiB max WebSocket message size (uvicorn, `moot.__main__.WS_MAX_SIZE`)
- 90 s presence grace (`PRESENCE_GRACE`, `serve --presence-grace`), buffering up to 500 events (`GRACE_EVENTS`) or 256 KiB JSON (`GRACE_BYTES`), dropping oldest first with a count

### Accounts, Core Library & Service

- **Accounts (`moot.gateway.accounts`):** Logins are 2–24 ASCII letters, digits, and underscores starting with a letter. Passwords default to a 10-character minimum (admin-configurable between 8 and 128 characters, max 1,024) and cannot be common passwords, match the login, or repeat a single character.
- **Core library (`moot.core`):**
  - Player names: 2–24 characters using ASCII letters, digits, single spaces, and `- ' . _`, starting with a letter, case-insensitively unique among players (and checked for look-alikes), and not `wizard`, `me`, `here`, `sys`, or `root`.
  - `tell`: truncates lines at 4,000 characters (and blocks at 16,000).
  - Prelude `fill()`: leaves templates with a format width over 200 unchanged.
  - Chatterbox: max 300-character reply, matching at most the first 50 keywords.
  - Room card (`moot.core.places`, `look_self`): truncates descriptions to 3,000 chars, room names to 200 chars, other entries to 80 chars, and each list to 30 entries so room events stay within `Sizes.max_event`.
  - `help`: displays docstrings up to `Sizes.max_notify`.
- **World service (`moot.world.service`):** Buffers up to 200 lines per connected player before their socket subscribes (for up to 1,000 players), drops all output for offline players, and polls due tasks and schedules every 0.25 s.
- **Prompts, console, and MOTD:** `ask()` and `which()` wait 600 s (`ASK_TIMEOUT`, `moot.world.server`). Console `;` return values are truncated at `Sizes.max_notify`. The message of the day is capped at 4,000 characters (`moot.gateway.app.MAX_MOTD`).

## Intentional Design Trade-offs

These behaviors are deliberate choices rather than oversights:

- **Players can move themselves or their objects into another player:** `move()` checks control over the moved object, and root's `before_move` allows objects into players by default (the recipient can drop them). Stricter rules belong on a player prototype's destination-only `before_move`.
- **`tell` and `announce` are open to call:** Like LambdaMOO's `:tell`, any verb can send output to a player. Anti-spoofing is enforced by the server: every run carries a server-stamped `run` ID and `via` attribution list naming non-wizard, non-recipient verb and object owners, which no verb can forge. Multi-line output stays inside one attributed block.
- **Thing names and aliases are unrestricted:** Only player names follow uniqueness and look-alike rules (`moot.world.names`). Thing names may be arbitrary strings. Inline display points normalize them to one line and strip control and bidi-override characters via `one_line()`.
- **Presence and object locations are public:** `connected_players()`, `idle_seconds()`, `connected_seconds()`, `last_connect_time`, `last_disconnect_time`, `location`, and `contents` are readable by any verb (matching LambdaMOO). Locks prevent entry rather than hiding membership.
- **`ask()` reads the next raw line:** Prompts do not filter answers, so the client protects players by displaying the server-stamped `from` object and `owner` on every prompt. Only core/wizard prompts appear as world prompts, and non-wizard verbs can only prompt the task's active player.
- **Recycling a room moves occupants nowhere:** Occupants are moved to `None` without firing move events and can return using `home`.
- **Existing player names are grandfathered:** Look-alike and reserved-name checks apply on sign-up and rename. Pre-existing names remain valid until changed.
- **Package imports are bounded by request size:** `POST /api/import` validates all MOO values under the gateway's 256 KiB editing request cap rather than per-property `Sizes.max_value`.
- **Disk usage:** Individual property values, event payloads, and inbox counts are capped, while total property count per object and verb version history count are uncapped.
