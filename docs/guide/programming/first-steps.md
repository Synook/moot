# First steps

How to write a first verb, try code at the console, read others' verbs, and use Python's modules.

## A first verb

Adding and changing verbs takes the *programmer* grant. A new player has it
unless the world says otherwise. `@grants me` says whether you have it, and a
wizard or an admin gives it with `@grant <person> programmer`.

Make a lamp with `@create a brass lamp`. Then add a verb called `rub`, which
runs when someone types `rub lamp`:

```
> @verb lamp.rub rub <this>
You add the verb rub to a brass lamp (#24). Its command is rub <this>.
To write it, open #24 in the objects pane and choose rub.
```

Or open the lamp in the objects pane and choose Add verb. Open `rub` in the
editor, and write it:

```python
def rub():
    """Rub the lamp.

    - See what happens.
    """
    player.tell("The lamp glows warmly in your hands.")
    player.location.announce(player.name + " rubs " + this.name + ".", player)
```

Its command is `rub <this>`, which `@verb` gave it. The editor shows a verb's
commands in its Commands box, above its source. The box holds one pattern per
line, and you can add patterns and change them. Save with Ctrl+Enter. The editor
checks what you saved and marks mistakes, such as a misspelt name, but saves it
anyway. Format, beside Save, lays the code out as Python is usually written, and
so does Shift+Alt+F. One undo puts it back. Now type `rub lamp`.

A verb's name is the name of its function, so it can't be a word Python keeps
for itself, such as `break` or `class`. Its command needn't match its name,
though. So a verb that breaks the lamp can be
`@verb lamp.break_it break <this>`, and `break lamp` runs it.

The check reads a property's type from the value it has now. So a property you
added with `""` holds text, and `this.flag = True` is marked. The mark says so,
and tells you how to keep true or false in it instead, which is to set its value
to `false` in the objects pane. When a prototype declares the property, as with
`name`, the type is meant, so the mark leaves that advice out.

A verb's parameters are what its callers pass and its command fills. `rub`
takes none. Five names are always there, in every verb, without being
parameters:

- `this` is the object the verb is on, which here is the lamp.
- `player` is the player the verb runs for, which here is whoever typed
  `rub lamp`.
- `caller` is the object whose verb called this one. For a typed command, it
  is the player. In code you run at the console, it is you too. A verb that
  `inherited()` runs has the caller of the verb that called `inherited()`.
- `argstr` is the line after the command's first word.
- `verb` is the verb's own name.

They are globals. A helper function you write beside your verb can read them
too, once the verb has called it. Code at the top level of your source runs
before they are set, so it can't read them. A verb never assigns them, and the
editor marks `player = ...` or a parameter called `this` as an error.

The docstring, the string on the line after `def`, is what `help` shows. Write
one for every command you make, in two parts:

1. a first line that says what the command does, under 60 characters,
2. the rules, as a list.

Leave out the ways to type it, because `help` shows the command's patterns
itself. `help rub` prints the first line, then `rub a brass lamp`, then the
rules. A paragraph that is not a list is for whoever reads the verb, and `help`
leaves it out.

```
> help rub
Rub the lamp.
    rub a brass lamp
    - See what happens.
```

## Trying code at the console

A line that starts with `;` runs the rest as code and shows its value. The code
runs as a task of yours, with your permissions.

```
> ;here.name
=> 'The First Room'
> ;x = [t.name for t in here.contents]; len(x)
=> 3
> ;me.location == here
=> True
```

`player` and `me` are you, and `here` is where you are. Statements can come
first, then an expression last, and the console shows that expression's `repr`,
such as `#12` for an object. Without a last expression, or after `return`, the
console shows what the code returns. An error is reported the way a verb's is,
with its lines numbered from the first line of your code and each one quoted as
you typed it. The code has the same limits as a verb, and it takes the
*programmer* grant, just as verbs do. Without it, you are told "Only a
programmer can evaluate code."

The console shows an object as `#12`, but in code `#` starts a comment. So
`;look(#12)` leaves a bracket open, and its error says to write `Obj(12)`.
`Obj(12)` is `#12`, wherever it is. So to run a verb on a thing that is
somewhere else, write this:

```
> ;Obj(115).wander()
=> None
```

`;#115.wander()` is all comment, so it does nothing. The console says so, and
says to write `Obj(115)`.

When a missing property has the name of a builtin, the error says what to write
instead. So `t.owner` says to write `owner(t)`. The editor does the same as you
save a verb with `this.owner`, and says *There is no property or verb `owner` on
brass lamp #12. Write owner(this) instead.*

A line you type is at most 1,000 characters. For more, write a verb.

In the browser, a line that starts with `;` is edited as code, in the same
colours as the verb editor. The builtins, `player`, `me` and `here` complete as
you type, or with Ctrl+Space. The line and its value are shown as code.

## Reading a verb

Open an object in the objects pane, and choose a verb under Verbs. The editor
opens it. One that is not yours opens read-only, so you can read how it works.
The editing API gives you the same through `GET /api/objects/<id>/verbs/<name>`,
which returns a verb's source, commands and perms. Only its owner and wizards
can read a verb without `r`. Every verb of the world's core can be read, and so
can most others.

In a verb you can change, the editor completes names as you type. Ctrl+Space
asks for them. It completes the builtins, the verb's parameters and the names
it sets. After `this.`, it completes the properties and verbs of the object the
verb is on.

## Python's modules

A verb can import Python's standard modules, just like any Python program.
Chance, the time and regular expressions all come from them.

```python
import random


def shake():
    """Shake the die."""
    player.tell("You shake the die. It shows " + str(random.randint(1, 6)) + ".")
```

An import goes at the top of the verb's source, before its `def`, as in any
Python file. Then the verb's function and its helpers can all use the module.
The top runs before `this` and `player` are set, so code there can't use
them, but an import needs neither. An import inside the function works too,
for that function alone.

Nothing is imported for you. A verb that calls `random.randint` with no
`import random` fails with a NameError. The editor marks it as you save the
verb. It marks `random(6)` too, because `random` is not a builtin.

These modules work in a verb: `random`, `time`, `datetime`, `re`, `math`,
`json`, `itertools`, `functools`, `collections`, `copy`, `bisect`, `hashlib`,
`base64`, `binascii`, `csv`, `unicodedata`, `dataclasses`, `decimal`,
`statistics` and `typing`.

These common ones are missing: `string`, `textwrap`, `operator`, `heapq`,
`enum`, `fractions` and `uuid`. An import of one fails with a
ModuleNotFoundError.

- `random.randint(1, 6)` is a whole number from 1 to 6, both included.
  `random.random()` is a float from 0 up to 1. `random.choice(items)` picks
  one. `random.sample(items, len(items))` returns a new list in another order.
  `random.shuffle(items)` shuffles a list in place and returns `None`.
- Each time a verb runs, it starts from a fresh seed. So `random.seed(1)`
  changes what that verb draws as it runs, and nothing that another verb draws.
- `time.time()` is the time in seconds since 1970. A verb's clock is in UTC,
  so `time.ctime(t)` and `datetime.datetime.now()` return times in UTC.
  `time.ctime(0)` is `Thu Jan  1 00:00:00 1970`.
- `re.search(pattern, text)` finds a regular expression in text. Its match
  has `m.group(1)`, `m.start()` and `m.groupdict()`. See [Regular
  expressions](/guide/programming/commands#regular-expressions).

A verb can't read files or the environment. `open()`, `os.listdir()`,
`pathlib`'s reads and `os.environ` are refused, and raise an error. So is
`time.sleep()`, which would hold the world. Use `suspend(seconds)` instead,
which waits without holding it, even across a restart (see [Time](/guide/programming/time)).
