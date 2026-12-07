# Running a world

This guide is for the wizards and admins of a world. It says who can do
what, and what each tool for looking after people does. It also says what
each tool does not do. `help admin` lists the admin commands you can use.
`help` and a command shows how to use it, such as `help @boot`.

Wizards and admins have an Admin pane in the window too. It is a tab of the
Build view, so press Build at the top of the window and then choose the Admin
tab. While you play, the Build button counts the reports that wait.

## Wizards, admins and programmers

A player can be a wizard, and can hold two grants:

- A *wizard* can do anything. A wizard has every grant, and no quota.
  `@wizard Bob` makes Bob a wizard, and `@dewizard Bob` makes him a player
  like any other. Only a wizard can do either. The last wizard stays a
  wizard, and so does the wizard who owns the core.
- An *admin* runs the world's players, quotas, invites and reports.
  `@grant Bob admin` makes Bob an admin, and `@revoke Bob admin` takes it
  away. Only a wizard gives or takes it.
- A *programmer* writes verbs. A wizard or an admin gives it with
  `@grant Bob programmer`, and takes it with `@revoke Bob programmer`. A new
  player is a programmer unless the world says otherwise.

`@grants Bob` shows what Bob holds, and anyone can ask. An admin can boot,
disable and toad only players who are neither wizards nor admins. A wizard
can do so to anyone but themself. Give admin only to people you trust with
other people's accounts.

## Admin commands come with the grant

Each grant gives a *command set*, whose commands are yours wherever you are:

- The admin grant gives the **admin commands**: `@grant`, `@revoke`,
  `@invite`, `@boot`, `@disable`, `@enable`, `@toad`, `@wizard`, `@dewizard`
  and `@chown`. Only a wizard can use the last three. It also lets you change
  a quota with the building command `@quota <person> is <n>`.
- The programmer grant gives the **programming commands**, `@verb`.
- Everyone has the **building commands**, such as `@dig` and `@create`.

A wizard has all three. `@features` lists the sets you have. Revoke Bob's
grant, and its commands go with it, from the next line he types. Someone
without the grant who types an admin command is told what it takes:

```
> @boot Carol
I don't understand that. @boot is an admin command. It takes the admin grant.
```

A player goes by their name in the world, which may not be their login.
Others page you by your name, so tell them the name you go by. The Admin
pane shows each player's name beside their login.

## Gag, and the tools of wizards and admins

A gag is each player's own. `@gag Bob` and you hear nothing more of what Bob
says, emotes, does and pages. Everyone else still hears him. Bob is not told,
and his pages seem to him to go through. So a gag keeps Bob from one player,
and from no one else. Wizards and admins can't be gagged.

[When someone is unkind](/guide/playing/unkind) tells players how to gag, how to
lock their rooms, how to eject someone from a room of theirs with `@eject`, and
how to report. A wizard can eject someone from any room, but nobody can eject a
wizard or an admin. `@eject` sends a thing back to its owner too, so a room's
owner can clear what a griefer left there. A wizard's thing can't be ejected.

There is no gag for the whole world. When someone troubles others, a wizard
or an admin has these tools. The lightest come first:

1. `page Bob`, and ask him to stop.
2. `@quota Bob is 0`, so that he makes nothing more.
3. `@boot Bob`, which disconnects him for a moment.
4. `@disable Bob`, which keeps his account out until you enable it.
5. Close sign-up, so that he can't come back with a new account.
6. `@toad Bob`, which deletes his account for good.

## Quota

`@quota Bob` shows how many objects and schedules Bob has, and how many he
can have. `@quota Bob is 5` lets him own five objects, and
`@quota Bob schedules is 0` lets him have no schedules. `default` gives back
the world's default: `@quota Bob is default`.

A quota holds wherever Bob makes something, whether with a command, in a
verb or through the editing API. It does not stop him talking, moving or using
what he has. Nothing he owns is taken away when his quota falls below it. He
makes nothing more until he owns less.

## Boot

`@boot Bob` closes Bob's connection. It tells him who did it, such as
*Wizard disconnected you.* He can connect again at once, and nothing
stops him. A boot is a nudge, such as for a client that sends too much. It
does not keep anyone out.

## Disable and enable

`@disable Bob for spamming the first room` disables Bob's account. His
connection closes and his sessions end. He can't log in again until you type
`@enable Bob`. The reason is kept for the admins, and the Admin pane shows
it. His player stays where it was, with everything he owns.

Disabling does not stop what his verbs do. His waiting tasks and his
schedules still run. The Tasks pane lists them for a wizard or an admin, and
kills them.

Disabling keeps out one account, not one person. While sign-up is open, Bob
can sign up again with another login. Nothing ties the new account to the
old one. To keep him out, close sign-up.

One address can make three accounts a day. The fourth is refused, and told
to come back tomorrow or ask a wizard for an invite. An invite gets past the
limit, so a class or a family that shares one address signs up with
invites.

## Sign-up and invites

The Admin pane's Settings say whether *Anyone can sign up*. Untick it and
choose Save world settings, and sign-up is closed. The login page then says so.
The accounts the world has still log in. This is the lever when someone
keeps coming back with new accounts.

While sign-up is closed, `@invite` makes a link for the people you choose.
Send it to them, and they sign up with it:

- `@invite` makes one for one person, which never expires.
- `@invite 3 7 for the book club` makes one for three people, for seven days.
- `*` for the number of people lets in anyone with the link.

Whoever starts the server can also open or close sign-up as it starts, with
`--signup` or `--no-signup`.

## Toad

`@toad Bob` deletes Bob's account for good. His player becomes a thing
called *Bob (former player)*, nowhere. It keeps everything he made, verbs
too. What he made goes on working. `@toad Bob with their things` recycles
his player and everything he owns instead. Either way, anything he carried
of someone else's goes to its owner's home. The Admin pane's Delete does
either, as you choose.

A toad can't be undone. Disable an account first if you may want it back.
A wizard can give a toad's things to someone else with `@chown`.

## Reports

A player tells the admins about something with `@report`: `@report Bob keeps
shouting in the first room`. Each wizard and admin who is connected is told
at once, with *New report from Alice* and what she wrote. She is told whether
an admin is connected to see it. A player can report once a minute.

Every report is kept, with who made it, where they were and when. The Admin
pane lists the reports waiting as they come, each with its number, and its tab
shows how many there are. Tap a name in a report for what you can do with that
player. Resolve marks a report done, and Delete removes it.

When you resolve a report, add a note of what you did, in one line. The
report then shows who resolved it, and the note, to every admin.

A report is always from the player who typed `@report`. No verb can file one
for someone else, not even a wizard's.

A player's name can't look like another's, and everyone in the room is told
when a player renames. The Admin pane shows the names each player had
before, the newest first.

## Watching the world

- `@who` lists who is connected, how long each has been idle, and where they
  are.
- The Admin pane lists every player. It shows their objects and schedules
  against their quotas, their grants, how they log in, how they are and when
  they were last seen. You change quotas, grants and accounts there too.
- The Tasks pane of a wizard lists every player's waiting tasks and
  schedules, each with its owner, and kills any of them. An admin's lists
  those of every player who is neither a wizard nor an admin. You can show
  one owner's alone.
- Above them, the Tasks pane shows how much of their quotas each player
  connected uses, the heaviest first. Whoever runs the most stands out.

The Admin pane's Settings hold the rest of the world's settings. These are
its name, the default quotas, the grants a new player starts with, what new
players are made from and the features they start with, the terms, how old
someone must be to sign up, the message of the day and the rules for
passwords.

## New players

A new player is made from the generic player, and starts with no features.
A wizard can change both in the Admin pane's Settings, under *New players*.
They apply to new players only. Players made before keep what they have.

- *Made from* takes a prototype of players. Every player made from it has
  its verbs and messages. In a world of fish, it might give each player
  `swim`.
- *Features they start with* takes features, such as the social poses.
  Their commands work for each new player anywhere, as if they had typed
  `@add-feature`. Each player can still `@remove-feature` one.

Only a wizard can change them, and only to what wizards own. A prototype's
verbs run for its players' lines before any other command. A feature's run
before the room's. So the prototype and each feature must be a wizard's,
with every verb and property on them and on what they are made from.
Otherwise a builder could change what every new player's commands do,
without a wizard knowing.

To make a prototype of players, a wizard makes a child of the generic
player, makes it fertile, and gives it verbs. Only a wizard can make a
child of the generic player. To use a builder's feature, a wizard
takes it over with `@chown`. A new player can use a feature only if it is
fertile or its owner has made it a feature.

If one of them stops being usable, new players are made without it. That
happens when it is recycled, or a builder comes to own part of it. The
Admin pane says why beside it, and so does the server's log.

## The core lock

The core is what every world starts with: `sys`, the generic object, thing,
room, exit and player, and the three command sets. It is locked. Nobody can
change its objects while it is locked, not even a wizard. A change to one is
refused, and says so: *#4 is part of the locked core. A wizard can unlock the
core in the Admin pane.* The objects pane and the editor say so too, and
change nothing.

The lock keeps the core as Moot ships it. A world changes what the core does
by making children of it, and changing those. Every room anyone digs is a
child of the generic room, so a builder changes their own room. [Changing
what a room does](/guide/programming/changing-rooms) shows how.

The first room and nowhere are not locked, because digging from the first
room changes its exits, and wizards describe both. The prototypes of the
gallery's packages, such as the container, are not locked either.

A wizard unlocks the core in the Admin pane's last section, Core. Its switch,
*Core locked*, is saved as you turn it. Lock it again once you are done.
Whoever runs the server can also do it while the world is not served:

```
python -m moot core --db world.sqlite --unlock
python -m moot core --db world.sqlite --lock
```

Without `--lock` or `--unlock`, it says whether the core is locked.

When someone locks or unlocks the core in the Admin pane, the world keeps who
did it and when, and the pane shows it. Every admin who is connected is told at
once, with a line such as *quill unlocked the core.* A wizard who unlocks the
core can change what every command does, so the others know. The command line
keeps no such record, since only whoever runs the server can use it.
