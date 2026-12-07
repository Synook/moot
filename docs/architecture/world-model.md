# World Model, Security, and Core Library

The world layer ([`moot/world/`](../../moot/world/)) implements Moot's prototype-based object system, permission checks, event dispatch, rich text, messaging, moderation, and verb editing. The core library ([`moot/core/`](../../moot/core/)) and optional bundled packages ([`moot/bundled/`](../../moot/bundled/)) define the default prototypes and commands installed into a world.

## Objects, Properties, and Inheritance

Implemented in [`moot/world/db.py`](../../moot/world/db.py) and [`moot/world/values.py`](../../moot/world/values.py):

- Every world entity—rooms, exits, things, players, command sets, and `sys` (`#0`)—is an object identified by a monotonically allocated integer ID (`#0`, `#1`, ...). Deleted IDs are never reused.
- **Single-parent prototype inheritance**: each object has an optional `parent` (`None` for `#0` `sys` and `#1` `root`). Reading a property or resolving a verb walks up the ancestor chain (`DB.ancestors`).
- **Properties**: defined on an ancestor with permissions (`r` read, `w` write, `c` change-owner-on-child) and an owner. Writing a property on a child stores a local override while inheriting the defining property's permissions; `c` makes the child's owner the effective owner of its override.
- **Declarative properties (`declarations`)**: prototypes can declare typed fields (`str`, `text`, `int`, `float`, `bool`, `list`, `dict`, `obj`) with descriptions so the web client generates no-code Settings/Messages forms automatically.
- **Name uniqueness**: an object's property names and verb names are disjoint across its ancestor/descendant hierarchy (`editing.check_apart`).

## Permissions, Grants, and `via` Attribution

Implemented in [`moot/world/permissions.py`](../../moot/world/permissions.py), [`moot/world/server/host_ops.py`](../../moot/world/server/host_ops.py), and [`moot/world/server/output.py`](../../moot/world/server/output.py):

- **Verb authority**: a verb executes with its **owner's** permissions (`perms`), not the caller's. Wizards control all objects; non-wizards control only objects they own.
- **Grants**: `wizard` is a dedicated object flag (`_set_wizard` only); `admin` and `programmer` live in a wizard-owned, non-writable `grants` property. Grants automatically attach core command sets (building, programming, admin) without lengthening player inheritance chains.
- **`set_task_perms(oid)`**: allows a wizard-owned verb to drop privileges to a player's permissions (checked against current `perms`, so a verb cannot re-escalate).
- **`set_player(who)`**: allows a wizard-owned verb to set the `player` global for subsequent callees/forks (e.g., showing a room to a player moved by an admin command) without altering the calling frame's own `player` or authority.
- **Server-stamped `via` tags**: every text/card/error event delivered to a player is stamped on the host with the owners of non-wizard, non-recipient verbs (and objects they run on) in the active call stack (or the originating stack of a caught/re-raised exception). No verb can set or spoof `via`.

For the complete host-function permission table and resource limits, see [`docs/host-functions.md`](../host-functions.md).

## World Server Architecture (`moot/world/server/`)

[`Server`](../../moot/world/server/server.py) composes domain mixins over a shared typed base ([`base.py`](../../moot/world/server/base.py)):

| Module | Responsibility |
|---|---|
| [`server.py`](../../moot/world/server/server.py) | `Server` class assembly, initialization, and host-call table wiring. |
| [`types.py`](../../moot/world/server/types.py) | `Sizes`, `Quotas`, `Recall`, `HOST_CALLS`, constants, and argument validation helpers. |
| [`dispatch.py`](../../moot/world/server/dispatch.py) | Command entrypoints, server-handled commands (`@send`/`@reply`/`oops`), task execution, and persistence commit. |
| [`output.py`](../../moot/world/server/output.py) | Event stamping (`run`, `via`, `parts`), outbox buffering, location updates, and error formatting. |
| [`host_ops.py`](../../moot/world/server/host_ops.py) | Frame startup, property reads/writes, `notify`/`notify_event`, `create`/`move`, and player presence queries. |
| [`tree_ops.py`](../../moot/world/server/tree_ops.py) | Object graph queries (`parent`, `children`, `isa`), permissions/grants, and `set_task_perms`/`set_player`. |
| [`editing.py`](../../moot/world/server/editing.py) | In-world verb/property introspection and mutation host functions (`add_property`, `add_verb`, `delete_verb`, etc.). |
| [`text.py`](../../moot/world/server/text.py) | Rich `Text` construction, `get_display_name` caching, object kind tagging, `match_things()`, and `which()`. |
| [`events.py`](../../moot/world/server/events.py) | `emit()`, `before_*` veto handling, `on_*` notifications, and `subscribe`/`unsubscribe`. |
| [`console.py`](../../moot/world/server/console.py) | Interactive `ask()` prompts, `;` code evaluation, and `print()` capture. |
| [`admin_ops.py`](../../moot/world/server/admin_ops.py) | Invites, moderation (`boot_player`, `set_disabled`, `delete_player`), `@report`, and inbox actions. |
| [`scheduling.py`](../../moot/world/server/scheduling.py) | `suspend()`, `fork()`, `tasks()`, `kill_task()`, `schedule()`/`unschedule()`, and due-work stepping. |

## Events (`moot/world/events.py`)

World state changes (`move`, `create`, `recycle`) and builder-defined events (`emit(name, data)`) dispatch in two phases up to `events.MAX_DEPTH` (8):

1. **`before_<event>` (vetoable)**: delivered to objects in scope (subject, origin/destination rooms and their contents; root's own `before_move` runs only on the destination). Raising `fail()` vetoes the change, even if a caller catches `Failure`. Subscribers cannot veto.
2. **`on_<event>` (post-change)**: delivered to in-scope objects and explicit subscribers (a subscriber only receives events whose subject or actor its owner controls, unless wizard-owned).

**Movement safety invariants**:

- A player's own movement (`go`, `home`, `@join`) never asks the origin room or its contents, so no builder's room can trap a player; only the exit traversed and the destination are asked.
- `@eject` moves a player or an unwanted object back to its owner's hands (or nowhere) asking only the destination, preventing trapped objects or players from blocking ejection.
- `on_` prefixes are reserved for event handlers; core lifecycle hooks use `entered`, `left`, `came_online`, and `went_offline`.

## Rich `Text` Values & Room Cards

To prevent text spoofing while supporting clickable object chips in the browser, verbs construct structured text using `make_text()`, `english_list()`, and `link()`:

- Inside a `Text`, objects are referenced by ID rather than plain strings. When the server renders a `Text` for a recipient player, the server looks up each object's display name (caching `get_display_name` once per object/player per task until that object mutates), stamps its prototype-derived `kind` (`player`, `room`, `exit`, `thing`), and strips control/bidi-override characters via `one_line()`.
- Players are always named by their unique written name inside `Text` parts so no `get_display_name` hook can impersonate another player.
- Room looks emit a single wizard-only `text` event with `kind: "room"` (rendered as a room card) with server-stamped player online statuses. Current location and exits are delivered separately via server-generated `location` events so overriding `look_self` cannot stale the UI exits bar.

## Direct Messages, Reports, and Moderation

- **Private messages** ([`moot/world/messages.py`](../../moot/world/messages.py)): stored in SQLite tables outside the object database so no verb (not even a wizard's) can read private messages. `@send` and `@reply` are handled directly by the server before command dispatch so no verb or unlocked core can intercept message text. Gagged senders receive normal confirmation while their messages are silently dropped.
- **Reports** ([`moot/world/moderation.py`](../../moot/world/moderation.py)): `@report` and `@report message` are rate-limited to once per minute and strictly restricted to the player's own top-level core command frame with parser-bound arguments. Reported messages copy their text into the report for admin review.
- **Player naming** ([`moot/world/names.py`](../../moot/world/names.py)): player names are 2–24 ASCII characters, case-insensitively unique, and checked against Unicode/ASCII look-alikes (`confusables`).

## Editing, Formatting, and Static Type Checking

- **Outside-world editing** ([`moot/world/editing.py`](../../moot/world/editing.py)): backs the browser's Objects pane and Verb/Text editors with the same permission rules as in-world host functions, plus setter hook invocation and automatic version history.
- **Static type checking** ([`moot/world/typecheck/`](../../moot/world/typecheck/)): runs `ty` against the author's original verb source (not the rewritten source) paired with generated stubs for `this` and prelude builtins, plus AST checks for global reassignment and shadowed builtins ([`shadowing.py`](../../moot/world/typecheck/shadowing.py)).
- **Formatting** ([`moot/world/formatting.py`](../../moot/world/formatting.py)): runs Ruff server-side on demand (`POST /api/format`).

## Core Library & Bundled Packages

- **Core library** ([`moot/core/`](../../moot/core/)): installed by [`world.py`](../../moot/core/world.py) (`CORE_VERSION = 32`). Includes `sys` ([`system.py`](../../moot/core/system.py)), `root` ([`root.py`](../../moot/core/root.py)), `room`/`exit` ([`places/`](../../moot/core/places/)), `thing` ([`things.py`](../../moot/core/things.py)), `player` ([`player/`](../../moot/core/player/)), and grant-attached command sets ([`sets/`](../../moot/core/sets/)).
- **Core lock**: core objects are locked by default (even against wizards) so worlds customize behavior via child prototypes and take upgrades cleanly. Wizards can toggle the lock in the Admin pane or CLI (changes are audit-logged).
- **Bundled packages** ([`moot/bundled/`](../../moot/bundled/)): optional prototypes (`containers`, `doors`, `notes`, `details`, `poses`, `examples`) packaged and upgraded via [`moot/world/packages.py`](../../moot/world/packages.py).
