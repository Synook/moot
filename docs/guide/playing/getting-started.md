# Getting started

How to sign up, find your way in your first minutes, read the window, and leave.

## Signing up

A world may be open to anyone, or only to people it invites. An invite is a
link, `/?invite=...`, that a wizard or an admin makes with `@invite` and sends
you. It lets you sign up while sign-up is closed. Each invite lasts for a set
time and for a set number of people.

A world may have terms, which you accept as you sign up. It may also ask that
you be at least a certain age. Anyone can read the terms at `/terms`. When the
terms change, the window says so until you accept them again. Until then, the
world answers each line you type with "The terms have changed. Read and
accept them to go on." Only `help`, `@abort` and `@quit` still work.

Once you are in, you can add a passkey from your account menu, which is your
name in the header. A passkey is a key that your phone, computer or security
key keeps for this world, behind your fingerprint, face or PIN. With one, you
log in without typing your password. The login form offers your passkeys, or
you can type your login first. You can add several passkeys, name each one,
and delete those you no longer use. With a passkey, you can remove your
password, but the world always keeps your last way to log in.

## Your first minutes

When you connect, the world welcomes you and shows you where you are:

```
Welcome, Alice. Type help to see what you can do here, and look to look around.
You have no home yet. To make one, @dig a room and type @sethome there.
The First Room
A bare room. Anyone can @dig an exit from it.
Bob is here.
```

Two commands are worth knowing from the start:

- `help` lists what you can type where you are, grouped by where it comes
  from (below). Your own commands come first, by name alone. It leaves out
  what you can't use, such as a wizard's commands.
- `look`, or `l`, shows the room again: its name, its description, what is
  here and who.

```
> help
What you can type here:
You:
    i, inventory, take, get, drop, give, home, page, whisper, help
    @go, @addroom, @rmroom, @rooms, @join, @sethome, @who
    @lastlog, @grants, @examine, @gag, @ungag, @gags, @report
    @pronouns, @add-feature, @remove-feature, @features, @send
    @reply, @inbox, @mail, @read, @delete, @away, @back, @quit
Here, in The First Room:
    l*ook, l*ook [at|in|on] <thing>
    say <text...>, say to <person> <text...>, "<text...>
    emote <text...>, :<text...>
    go <direction>
    @exits
More commands: help building, help programming.
...
```

`help` and a command says what it does, such as `help @dig` or `help dig`.
First comes what it does, then each way to type it, then its rules:

```
> help @dig
Dig a new room, with exits there and back.
    @dig <direction> to <name...>
    @dig <direction> through <door> to <name...>
    - You can dig from your own rooms and from the first room.
    - Some rooms let others dig too. A room's add_exit decides who.
    - With through, a door of yours that you carry or that is here becomes the way there, instead of a new exit.
```

A word in angle brackets is something you fill in. `<direction>` is a
direction such as `north`, and `<name...>` takes the rest of the line. `help`
and the name of a thing lists what you can do with it, such as `help box`.

A pattern can show you shorter ways to type it:

- A `*` marks where you can cut a command short. `l*ook` takes `l`, `lo`,
  `loo` or `look`.
- Words in square brackets are ones you can leave out. `look [at] <thing>`
  takes `look at box` and `look box`.
- Words with `|` between them each do the same. `look [at|in|on] <thing>`
  takes `look in box` and `look on table` too.

## Where commands come from

Each command belongs to something, and `help` lists them under it:

- **You** have `inventory`, `take`, `drop`, `give`, `home`, `@go`, `@who`,
  `@lastlog`, `page`, `whisper`, `@send`, `@inbox`, `@read`, `@examine`,
  `@gag`, `@report`, `help` and the rest of the commands about you.
- **Your command sets** give you the building commands, such as `@dig` and
  `@create`, which everyone has. A programmer also has the programming
  commands, `@verb`. An admin also has the admin commands, such as `@boot`.
  `@features` lists your sets. `help` names them last, and `help building`,
  `help programming` and `help admin` list each set's commands.
- **Your features** give you commands such as `wave`, once you add the social
  poses (Waving, bowing and hugging, in [Yourself](/guide/playing/yourself)).
- **The room you are in** has `look`, `say`, `emote`, `go` and its exits.
- **Things** have their own commands, such as `read` on a note or `open` on a
  box.

When two of them have a command that fits, they come in that order. So nothing
anyone drops can take over your commands or the room's. A room can change how
`look`, `say` and `go` work in it, as a library might keep you quiet. But no
room or thing can change `page`, `whisper`, `@send`, `@read`, `@who`,
`@examine`, `@gag` or `@report`.

## When the world does not understand

When no command fits what you type, the world says so. When the first word was
right but the rest was not, it says what to try:

```
> @dig north
I don't understand that. Try: @dig <direction> to <name...> or @dig <direction> through <door> to <name...>
```

A command of a set you don't have says what it takes:

```
> @boot Bob
I don't understand that. @boot is an admin command. It takes the admin grant.
```

When a word was wrong, `oops` and the right word fixes the line and runs it
again:

```
> take lmap
I see no "lmap" here.
> oops lamp
You take a brass lamp.
```

`oops` puts its words in place of the word the world could not read. That is
the first word of the line when no command has it, so after `lok lamp` you
type `oops look`. Otherwise it is the word that names nothing here. After
that, `again` repeats the fixed line. `oops` fixes only a line the world could
not read, not one that a command refused. Some rooms, such as a maze, answer a
line that no command takes, and `oops` still fixes the first word of that
line. When the first word is a command's but the rest fits none of its
patterns, `oops` can't tell which word is wrong. Then type the line again.

`@commands` and a line shows exactly what that line would run, and why. For
an exit's direction, it says where the exit leads. A room can make its own
sense of such a line. In an echoing hall, for example, what you say comes back
to you.

## When you are asked something

A thing can ask you a question, such as when `@recycle` asks whether you mean
it. Your next line is the answer, and runs no command. `@abort` cancels the
question instead. A question not answered in ten minutes gives up.

## The window

The browser shows three panes: the objects, the console and the editor. You
type in the console. The objects pane shows one object at a time, and Here
shows your room. The gallery there makes things without any code. The editor
is for verbs, which [Programming](/guide/programming/) explains.

Above the command line, the exits of the room you are in are a row of chips.
Each chip takes you through its exit. This row is the one place the window
shows exits. The Layout menu turns the row off, and then `@exits` lists them.
The chips keep one order, no matter what order the room gives. The compass
comes first, from north round to northwest. Then come up, down, in and out.
The rest follow by name. So a chip stays in its place as you move.

A line that starts with `@` opens a list of the commands you can type that
start with `@`, each with what it does:

- Up and Down choose a command.
- Tab completes it. What it takes shows just above the command line while
  you type the rest, such as `whisper <text> to <person>`. The part you are
  typing is marked. It is a reminder, and never part of your line.
- Enter sends the line.

For any other line, Tab opens the same list. On the first word, it also
offers the name of someone or something here that takes orders. So `Bo` and
Tab give `Bob, ` for an order to Bob.

After the first word, Tab completes the name of a thing here. Where a command
takes a person, such as `say to bo`, it completes only people. Where it takes
a player anywhere, such as `page bo`, it completes the names of the players
who are connected. After a possessive, such as `look Bob's h`, it completes
what Bob carries. A phone's curly apostrophe works too. So do `his`, `her`
and `their`, as in `look his h`. Each stands for the person that `him`, `her`
or `them` names for you now. When several things fit, Tab again goes round
them. Tab offers only what a look shows. So a thing the room's owner has
hidden is not offered, though its name still finds it.

Tab skips a first `a`, `an` or `the`, because the world skips them too. So
`an` and Tab offer ann, not an oak desk. It leaves the article out of the line
when the rest still names the thing, such as `l red rubber ball`. A thing
inside another comes with where it is, such as `note in drawer in oak desk`.
The list says where each thing is, such as *in an oak desk*. You come last in
it.

When a verb asks you a question, such as `@recycle` before it recycles
anything, the question waits above the command line and says who asks. The
next line you type is the answer, and `@abort` cancels it. Your name in the
header opens your account menu, where you can choose your pronouns.
`@pronouns` does the same at the command line.

## Leaving

`@quit` closes your connection, and the page says *You left the world.* You
are still logged in, so **Connect again** takes you back in with no password.
**Log out** beside it ends your session. Closing the window, or logging out,
also leaves the world at once.

As you leave, the connected players in the room are told *Alice has
disconnected.* They were told *Alice has connected.* when you came. A player
there who is not connected is told neither. `@connect_msg me is ...` and
`@disconnect_msg me is ...` change what is said.

Nothing said to you while you are not connected waits for you. What is said
in the room after you leave, and what a verb tells you then, is not kept. When
you connect again, you see the room as it is now.

A dropped connection is not leaving. When a phone switches to another app, or
the network goes for a moment, you stay in the world for a minute and a half,
or as long as the world says. Meanwhile `@who` shows you *away*, and what is
said to you is kept. When the window connects again, it says how long you were
away, such as *Away for 3 minutes.*, and shows what you missed. Nobody else is
told. If the window does not come back in time, the room is told you have
disconnected, and what was kept for you is dropped.

The world notes when you connect and when you leave, and anyone can see it
with `@who`, `@lastlog` or a look at you. A dropped connection that comes back
in time is not leaving, so it changes neither. One that does not come back
counts as leaving when the time runs out.

You have one connection to the world, in one window. Open the world in another
tab or on another device, and that window takes the connection. It shows you
the room, and nobody else is told. The window you left says *You are playing
in another window.* It stays that way until you press **Use here** in it,
which takes the connection back.

In your account's settings in the window, you can download a file of
everything your account holds, which is your account and every object you
own. You can also delete your account there. Deleting it is for good, and you
choose what happens to what you made:

- Your player and everything you made are recycled with your account.
- Or what you made stays where it is, and works as it did. Your player becomes
  a thing called *Alice (former player)*, which owns it all and which no one
  can log in as.

Either way, anything you carry that belongs to someone else goes back to them.
