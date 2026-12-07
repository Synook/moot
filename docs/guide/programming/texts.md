# Texts

A `Text` is your words with the objects they name marked. The world names
each object for each player it tells, and says what kind of object it is. The
window marks each name, and a player can tap it. So a thing called *Juniper
pages you* can't pass for a page, and a thing called *wick* reads as a thing.
A name marked as a player's is always that player.

Make one with `make_text()`, which fills in a template the same way as `fill()`:

```python
def ring():
    """Ring the bell."""
    this.location.announce(make_text("{Name} rings {bell}.", bell=this))
```

Bob sees *Alice rings a silver bell.*, with *Alice* and *a silver bell* marked.
Carol sees the same, with each name as it shows to her.

- `{name}` is the player, and it is marked. The pronouns `{they}`, `{them}`,
  `{their}`, `{theirs}` and `{themself}` are plain words, with capitals such as
  `{They}`.
- A field that is an object, a `link()` or a `Text` goes in marked.
- A field that is a `str` goes in as words, on one line.
- `{Bell}` asks for a capital, as in *A silver bell*, and the world puts it in.
- The template is your own words. No field's value is read as a template, so
  a player who names a thing `{name}` gets those words.

`Text(parts)` makes one from its parts. A part is a `str` of your words, an
object, or an object with a flag, such as `{'obj': bug, 'capital': True}` for
its name with a capital. `link(obj, words)` shows an object in your own words,
as in `link(lever, 'the lever')`. The window marks a link as a link, and a tap
on it gives the object's real name.

A `Text` works nearly like a `str`:

- `str(t)` returns its words, each object named for the player of your verb,
  and each player by their name as written. An f-string does too.
- `t + 'x'`, `'x' + t` and `t + t2` return a `Text`, still marked. `t += 'x'`
  makes `t` a new `Text` with `'x'` on the end.
- `'bell' in t` looks in its words.
- `t == t2` compares the parts.
- `len(t)` does not work. Write `len(str(t))`.

`player.tell(t)`, `this.location.announce(t)`, `notify(who, t)` and `fail(t)`
all take one. `announce()` gives a player the `Text`, and gives anything else
its words as a `str`. So a thing of yours that hears with its own `tell` gets
words, as before. A thing whose `tell` is the generic one hears nothing, so
`announce()` tells it nothing. The player's `tell` cuts each line at 4,000
characters and the whole at 16,000, after the names are in.

`fill()`, `message()` and `english_list()` return a `Text` when you give them an
object or a `Text`, and a `str` otherwise, as before. `one_line()` takes one
too. `name_of()` still returns a `str`. A `Text` names a player by their name as
written, but `name_of()` of a player still runs their own `get_display_name`. A
`get_display_description` may return a `Text`, and a look shows it marked. A
`get_display_name` returns a `str`, because a name is words.

A `Text` can be kept in a property, and passed to another verb or back from one,
like any value. Its form there is `{'__text__': [parts]}`. A verb holds it as a
`Text` when its code names `Text`, `make_text` or `link`. Any other verb holds
it in that form, as a dict. That verb can pass the dict on, return it, tell it
and fail with it as it is. To read its words, name `Text` in your verb and write
`str(Text(value))`.

Since core 25, the world's own lines are `Text`s. That covers what is said,
done, taken and dropped, who arrives and leaves, what a look lists, and the
refusals. A `tell` of yours on a player, or on a prototype of players, gets a
`Text` for each of those lines where it used to get words. It gets the tagged
form, unless it names `Text`. The core's verbs make each line the way this guide
does, as in `make_text("You take {thing}.", thing=thing)`, so you can read them
to learn from. Words someone typed or wrote, such as what is said, are joined on
with `+`, because `make_text()` would make them one line, as it does any `str`
field.

Until core 25 `make_text()` was called `text()`. `text` is the commonest name
for a parameter that takes words, such as `say`'s, and a verb with such a
parameter could not reach the builtin. An upgrade to core 25 writes `make_text`
in each verb of yours that called `text()`, and lists each verb it changes. A
parameter or a variable of yours called `text` stays as it is.

## When get_display_name runs

- It runs only for an object with its own `get_display_name`. The host
  answers every other object from its `name`, without running anything.
- It never runs for a player named in a `Text`. A player is named there by
  their name as written, so a name marked as a player's is always theirs.
- It runs at most once a task for each object and each player it is named to.
  Later names of that object to that player in the same task reuse the first
  answer, whether they come from a `Text` or from `name_of()`.
- A write to any property of the object forgets its answers for the rest of
  the task. So a verb that lights a lamp, then says "You light the lamp", asks
  the lamp again and gets its new name.
- A text told to 10 players runs it up to 10 times, once for each, with
  `player` set to each in turn. A thing that hears gets the plain text, named
  for the task's player.
- A new task asks again, such as the next command, a fork, or a schedule's next
  run.
- When the hook raises an error, or returns something that can't be a name, the
  world uses the name as written. That is kept for the task too, so a failing
  hook isn't retried in it.

So a hook shouldn't count on how often it runs, and shouldn't change anything. A
hook that reads another object, such as whether its room is dark, isn't asked
again when that object changes. The world keeps using its first answer, so
within a task the name can be from before the room went dark.
