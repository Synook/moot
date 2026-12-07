# Writing for Players

This guide covers every piece of text a player reads: in-game messages, errors, UI labels, hints, command help, and guides. It applies to both the server and the browser client.

Code comments, docstrings, and developer documentation that players do not see follow [CONTRIBUTING.md](../CONTRIBUTING.md): write them in clear, concise, modern technical English. Builders *do* read comments and docstrings inside verb code in the editor, so those follow [Comments in verb code](#comments-in-verb-code) below.

## Goals & Tone

Aim for text that is simple, clear, and natural—like a helpful person explaining the game. Connect related ideas with linking words (*because*, *so*, *when*, *then*, *but*, *which*) instead of relying on heavy punctuation.

Text that obeys every mechanical rule but sounds clipped or robotic misses the goal. Do not chop a natural sentence into fragments just to avoid a comma, and do not stack choppy sentences when a linking word makes their relationship clear.

The soft numbers below (such as ~15 words per sentence or one comma per sentence) are guidelines—use good judgment on edge cases. Only the mechanical rules enforced by `tests/docs/test_writing.py` are hard limits:

- Server player-facing strings must have **no semicolons**, **at most one colon**, **at most 160 characters per line**, and **none of the banned phrases**.
- Guides and builtin docstrings must have **no semicolons** in prose.
- Tone and natural flow are judged in code review, not by tests.

## Sentences

- **Keep sentences focused.** Aim for about 15 words and one main idea per sentence. When a second idea follows from the first, connect them with a linking word (*because*, *so*, *when*, *but*) rather than a colon or semicolon. Split them into two sentences when each stands on its own.
  - Good: `"Anyone in the boat can type row, because a room's commands belong to everyone in it."`
- **Use active voice, second person, and present tense.**
  - Good: `"You can't dig here."`
  - Avoid: `"Digging from here is not allowed."`
- **Use plain words.** Avoid filler phrases like `"say"`, `"whatever"`, `"of its own"`, `"as X does"`, and stacked possessives.
  - Good: `"Other words for it, such as lamp."`
  - Avoid: `"Its other names: lamp, say."`
- **Keep punctuation light.** Use at most one comma per sentence (excluding list commas) and no semicolons.
  - Good: `"You lock the box. Only you and wizards can open it."`
- **Reserve colons for introductions.** Use a colon only before a quoted command, a list, or an example in quotes or code.
  - Good: `"Try: @dig north to The Garden"`
- **Avoid parentheses in errors.** Name the object directly, and add its `#N` number without brackets when two objects could be confused.
  - Good: `"Which lamp do you mean: brass lamp #12 or old lamp #13?"`

## Errors and Refusals

- **State what happened, then what to do**, in two short sentences.
  - Good: `"That login is taken. Choose another."`
- **Name the thing, not the abstract rule.**
  - Good: `"The box is closed."`
  - Avoid: `"Things go in and out of a container only while it is open."`
- **Never blame and never joke.**
  - Good: `"That password is wrong."`
  - Avoid: `"Oops! You typed it wrong."`
- **Host-function errors** (caught by programmer verbs) follow Python convention: lowercase, naming objects by `#N` ID.
  - Good: `"#3 may not move #5"`

## Labels and Hints

- **Labels** are short noun phrases of one to three words.
  - Good: `"Passkey name"`
  - Avoid: `"Its name: the device's, say"`
- **Hints** are a single sentence stating one thing. If a control needs two sentences of explanation, put that detail in the guide.
  - Good: `"What someone sees when they look at it."`

## Help Text

A command verb's docstring is what `help` displays. Follow this layout:

- **First line:** an imperative summary of what the command does, **under 60 characters**.
- **Body:** rules formatted as a bullet list (`- ...`), never prose paragraphs.
- **No usage lines:** `help` renders the verb's command patterns automatically.

```python
"""Lock something of yours with a key.

- Then only you, wizards and whoever has the key can take it.
- @unlock takes the lock off.
"""
```

Running `help @lock` prints the first line, then the command patterns as a player types them, then the indented rules. In rendered patterns, `<this>` appears as the object's name (or `<thing>` for commands on every thing, and `here` for room commands). When a slot name does not explain its format (such as `@verb <what...>`), explain how to write it in a rule bullet. Put implementation notes for verb readers in code comments, not in the docstring.

## Comments in Verb Code

Builders inspect core and bundled package verbs in the verb editor to learn how Moot works and to build their own objects from them. Comments in verb code—and docstrings on hooks such as `look_self`, `before_move`, and `obey`—serve as builder documentation and follow these adapted rules:

- Write short, plain sentences with one idea each. Explain what the code does when it is not obvious, and explain *why*.
- Connect ideas with *because*, *so*, *when*, and *then* so comments read smoothly.
- Use a colon only before a list or an example. Never use semicolons.
- Refer to hooks, properties, and helpers by their exact code names (e.g., `before_move`, `shows_contents`, `_writable`).
- Point only to resources a builder can read, such as a guide section (`"See Orders in the programming guide."`). Never reference Python `moot.` modules, which builders cannot open, and remove unhelpful pointers.
- Delete comments that merely restate the next line. Keep comments that explain non-obvious behavior: permission checks (`caller_perms()`, `set_task_perms`), why a guard exists, and what a hook can override.
- Read the code carefully before describing what it does.
- Keep every line to **at most 100 characters** including indentation, because the verb editor does not wrap lines.

```python
# Before
# The generic thing's give. Whether it is taken is the recipient's to say, as the move asks it (its
# before_move): a player takes what they are given, an open container what is put in it, and a plain
# thing nothing, as the root's says.

# After
# The generic thing's give. The move asks the recipient's before_move, so the recipient decides
# whether to take it. A player takes anything. An open container takes what is put in it, and a
# plain thing takes nothing.
```

```python
# Before
# A line that names what this holds by where it is takes it with the player's take, while this shows
# what it holds; this takes what that does not, and says why not: from a closed box, or a locked one.

# After
# While the box shows what it holds, "take coin from box" goes to the player's own take instead.
# So this verb only runs when the box doesn't show what it holds. Then it says the box is locked
# or closed, or takes the thing when the box is open and not locked against the player.
```

`tests/docs/test_writing.py` checks every comment and docstring in core and bundled verbs for three mechanical rules: no semicolons, no references to `moot.` modules, and no lines longer than 100 characters.

## Game Messages

Use LambdaMOO's crisp defaults as the benchmark: `"You take the lamp."`, `"Alice arrives."`. Leave narrative flavor to builders' custom messages, not the core library.

- Good: `"{name} waves."`
- Avoid: `"{name} waves, {their} hand held high."`

## Terms

Use one word for each concept and use it consistently everywhere.

| Say | Meaning | Not |
| --- | --- | --- |
| log in, log out | start and end a session (verbs) | sign in, sign out |
| login | the name you type to log in | username, log-in |
| sign up, sign-up | create an account (verb, noun) | register, create an account |
| password | the secret you type with your login | |
| passkey | a device key that logs you in (you add and delete passkeys) | security key, register a passkey |
| provider | a third-party service you log in with ("Log in with Discord") | "Sign in with Discord" |
| account | the record you log in to with a login | user |
| player | the person in the world and their object | user, character |
| connect, disconnect | open and close a connection to the world | sign on |
| online, idle, away, offline | a player's presence status | |
| wizard | a player who can do anything | god, superuser |
| admin | a player who manages accounts, quotas, invites, and reports | moderator |
| programmer | a player who can write verbs | coder |
| grant | a privilege that makes a player an admin or programmer | role, permission |
| object | anything in the world, identified by a number | item |
| #12 | an object's number ("the lamp (#12)" in a list, "lamp #12" in an error) | object 12, id |
| thing | an object you can carry | item |
| room | a place where players are | location, place |
| exit | a way from one room to another | way out, door, passage |
| door | an exit with a lock ("a locked door") | |
| here, me | the room you are in, and yourself | |
| home | the room the `home` command takes you to | |
| container, note, sign, chatterbox | the object types `@create` makes (along with `thing`) | |
| feature | a thing whose commands are available to you anywhere | |
| command set | the building, programming, or admin commands provided by a grant ("building commands") | player class |
| prototype | an object that other objects are created from | class, template |
| fertile | allows anyone to create child objects from a prototype | |
| gallery | the prototypes the client offers to create objects from | |
| owner, yours | who an object belongs to | whose it is |
| key, lock, locked | what lets someone pass a lock | |
| message | text one player sends another (stored in their inbox), or a builder's custom event text such as `take_msg` | mail, letter |
| inbox | where a player's sent and received messages are stored | mailbox |
| conversation | your messages with one other player | thread |
| description | what someone sees when they look at an object | |
| alias | another name for an object | |
| direction | the word that takes you through an exit, such as `north` | |
| quota | how many objects or schedules a player can have | limit |
| invite | a link that lets someone sign up | invitation |
| report | a note to admins about a problem | |
| gag | stop hearing from a player | mute, block |
| toad | a deleted player's former object, kept so their creations still work | |
| recycle | permanently destroy an object | delete |
| verb, property, command | code on an object, a stored value on an object, and input a player types | method, attribute |
| can't, don't | contractions for refusals in messages | may not, cannot |
