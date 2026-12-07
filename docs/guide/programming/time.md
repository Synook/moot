# Time

How a verb waits, asks a question, runs later, and runs again and again on a schedule.

A verb can wait, and pick up where it left off, even across a restart:

```python
def brew():
    """Brew a pot of tea, which takes a minute."""
    player.tell("You put the kettle on.")
    suspend(60)
    player.tell("The tea is ready.")
```

Its two lines show as two blocks, because the task waits between them.

## Asking

A verb can ask whoever typed its command a question, and wait for the answer.
Their next line is the answer, and runs no command:

```python
def riddle():
    """Ask the sphinx's riddle."""
    answer = ask("What walks on four legs at dawn, two at noon, and three at dusk?")
    if answer is not None and "man" in answer.lower():
        player.tell("The sphinx steps aside.")
    else:
        player.tell("The sphinx yawns.")
```

`ask` returns `None` when they type `@abort`, or answer nothing in ten minutes,
so a verb should expect it. `confirm(prompt)` says whether they
answered `yes`, `y` or `true`.

- A verb asks only the player it runs for. A wizard's verb can ask anyone, with
  `who=`, as in `ask("Ready?", who=bob)`.
- A player who is already being asked something is not asked another, so the
  second `ask` fails.
- A question waits just like a suspended task, even across a restart, and counts
  toward your tasks.
- An event handler can't ask, just as it can't `suspend`.

## Forks and schedules

`fork(300, this, 'cool')` runs `this.cool()` in five minutes, as a separate
task. It returns the task's id, and `kill_task(id)` cancels it. `tasks()` lists
your waiting tasks, and so does the editor's Tasks pane, where you can kill
them.

A *schedule* runs a verb again and again, and keeps running it across
restarts. To make a clock chime the hour, write the verb and save it:

```python
def chime():
    """Chime the hour."""
    if this.location is not None:
        this.location.announce(this.name + " chimes.")
```

Then set its schedule in the verb editor. It runs every so many seconds, or at
times written the cron way, as five fields for the minute, hour, day, month and
weekday, in UTC. So `0 9 * * 1-5` is nine on weekdays. The editor shows when the
verb next runs, and keeps it up to date while it is open. Clearing the schedule
stops it. That is all a schedule needs, and no code of yours has to set it up.
Recycling the clock ends its schedules too.

A schedule runs as a task of its owner's, so `player` is you, wherever you are.
That is why `chime` speaks through the clock's room rather than to `player`.
These are the limits:

- Schedules run at least ten seconds apart, unless a wizard sets them.
- You can have ten schedules, or as many as the world or your own quota says.
  `@quota me` tells you. A wizard has no limit.
- You can have twenty tasks waiting.
- Three failures in a row pause a schedule, and you are told. The editor shows
  it paused. Its Resume, or scheduling it again, starts it again.

Sometimes code has to do the scheduling, such as a verb that makes a clock and
sets it going. `schedule(this, 'chime', every=3600)` and
`schedule(this, 'chime', cron='0 9 * * 1-5')` do what the editor does, and
`unschedule(this, 'chime')` stops it. `schedule` returns when the verb runs
next, in seconds since 1970, like `time.time()`. Most clocks never need them.

A verb of a prototype runs on each thing made from it, so each of those needs
its own schedule. Open the verb from the goblin's view in the Objects pane. The
editor's Schedule is then the goblin's, and says so with *Schedule on #116*.
When you open the verb from the prototype, the Schedule is the prototype's. Code
sets it too, such as `schedule(goblin, 'fight_back', every=10)` for a goblin
made from your monster. The Tasks pane lists all of your schedules, each with
its object. A goblin that is recycled takes its schedule with it, so there is no
need to `unschedule` it first.

You can schedule a verb of yours on anything that has it. You can also schedule
someone else's verb on a thing of yours, if the verb has `x`, because then you
could call it there. So Bob can schedule your `fight_back` on his goblin, made
from your monster, while the verb has `x`. It runs as you, because the verb is
yours. Its `player` is Bob, and the schedule counts toward his quota. If you
take `x` off the verb, his runs fail, and his schedule pauses after three of
them. Bob, you or a wizard can remove it.

## Limits

The world holds every task to limits of time, memory and size.
[Limits](/guide/reference/limits) gives each.
