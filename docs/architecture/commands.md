# Command Parser (`moot/world/commands/`)

Moot parses player input on the host **without executing any player verb code** until a single winning command is chosen. Every command pattern is declarative, making it inspectable for `help`, error explanations, and Tab completion.

## Module Layout

The parser is structured as an acyclic package under [`moot/world/commands/`](../../moot/world/commands/):

- [`models.py`](../../moot/world/commands/models.py) — Resolution data structures (`How`, `Candidate`, `Question`, `Resolution`).
- [`patterns.py`](../../moot/world/commands/patterns.py) — Command pattern syntax parser, validator, slot types (`Pattern`, `Slot`, `KINDS`), limits, and signature inference (`Re(...)`, `Person`, `Player`, `Obj`, `list[Obj]`, `Obj | str`, `int`, `str`, `| None`).
- [`matching.py`](../../moot/world/commands/matching.py) — Object name/alias/display-name/pronoun/possessive/container matching (`match_among`, `in_reach`).
- [`binding.py`](../../moot/world/commands/binding.py) — Pattern-to-input token matching, slot binding, regex slot matching (via RE2 in [`moot/world/regex.py`](../../moot/world/regex.py)), list splitting, and step/budget caps.
- [`hints.py`](../../moot/world/commands/hints.py) — Near-miss diagnostics, spelling suggestions (`oops`), and ambiguity questions (`which`).
- [`explain.py`](../../moot/world/commands/explain.py) — Human-readable command summaries for `help` and `/api/commands`.
- [`resolver.py`](../../moot/world/commands/resolver.py) — Scope collection, precedence ordering, and final dispatch resolution (`resolve`).

## Pattern Syntax & Slots

A verb declares one or more command patterns (or inherits its parent verb's patterns when `commands` is `None`). Patterns mix literal words, alternatives (`a|b`), optional clauses (`[with <tool>]`), and typed slots:

| Slot | Parameter annotation | Behavior |
|---|---|---|
| `<this>` | implicit (bound as `this`) | Matches the object defining or inheriting the verb. |
| `<thing>` / `<obj>` | `Obj` (or unannotated) | Matches one object in reach (inventory, room, exits, visible container contents). |
| `<things>` | `list[Obj]` | Matches a comma/`and`-separated list or `all` / `all except ...`. |
| `<person>` | `Person` | Matches a player in the same room (takes the longest matching name before `<text...>`). |
| `<player>` | `Player` | Matches any player in the world by exact full name (never prefix-guessed, to protect irreversible commands like `@toad`). |
| `<int>` | `int` | Parses bounded integers (up to 18 digits). |
| `<text>` / `<text...>` | `str` | Matches one word or the remainder of the line. |
| `<slot>` with `Re(...)` | `Re(r"...")` | Matches a bounded [RE2](https://github.com/google/re2) regular expression (linear-time, no backtracking) and passes the match dict. |

Any slot annotation may include `| None` for optional slots omitted from the command.

## Reach, Containers, Pronouns, and Possessives

- **Reach**: includes the player, inventory, the current room, its exits, other objects/players in the room, and visible contents of open/transparent containers (referenced via prepositions like `key in desk`).
- **Hidden objects (`obvious = False`)**: omitted from room looks and Tab completion, but only when the object is owned by the enclosing room/holder's owner or a wizard (preventing invisible eavesdroppers dropped in another player's room).
- **Display names**: the last name returned by `get_display_name` for a player is remembered for matching in subsequent commands.
- **Pronouns & `again`**: each player's recent matched objects populate pronouns (`it`, `him`, `her`, `them`) and possessives (`his hat`, `their key`, which only fill slots and never trigger commands on another player's carried items).
- **Orders & `oops`**: `dog, sit` dispatches to a target's `obey` verb (refused by default on things; speech to players). When no command matches (`huh`), the failed line is saved so `oops <word>` corrects a typo and replays it.

## Resolution Precedence & Ties

Commands are gathered from scopes in strict precedence order so dropped objects cannot shadow player commands:

1. Player's own verbs and attached command sets (building, programming, admin)
2. Player's features (e.g., social poses)
3. Inventory items
4. Current room and its exits
5. Other objects in the room
6. `sys` fallback

Within a scope:

- Multiple patterns on the **same verb** that match resolve to the first listed pattern.
- Ambiguous ties across **different objects or verbs** never silently pick an arbitrary winner—the parser asks the player a disambiguation question (answered on the next line or by clicking a choice button in the web console).
- If a `<person>` slot fails because the named player is not present in the room, that specific failure takes precedence over unrelated `<this>` commands so e.g. `say to Ann hi` after Ann leaves does not fall through to an object named `Ann` or broadcast `to Ann hi` to the room.

## Resource Bounds

Patterns are bounded to at most 32 tokens, matching to 10,000 steps and 100 candidate parses per pattern, and regex slots to a shared 16,384-character budget per input line with RE2's 128 KiB compilation memory limit ([`moot/world/regex.py`](../../moot/world/regex.py)).
