# Commands

Every command a world starts with, by where it comes from, in the words `help` gives.

Your own commands come first, then the room's, those every thing has, and the building,
programming and admin commands. The commands of the gallery's things come last. When two
commands fit a line, [Which command wins](/guide/programming/commands#which-command-wins)
says which one runs. A pattern's `here` is the room, and a word in angle brackets is what you
fill in. In the world, typing `help` and a command's name shows the same first line, patterns
and rules. The line that says where each command comes from, and the line that says who can
use it, are this page's own.

## `i`, `inventory`

List what you are carrying.

One of your own commands, which you can type anywhere.

```
i
inv*entory
```

## `take`, `get`

Pick up something here, or several things.

One of your own commands, which you can type anywhere.

```
take <things>
get <things>
```

- Name several with and, such as take rock and lamp.
- take all takes everything here you can, and take all but rock leaves the rock.
- take all from box takes what is in a box that is open.
- If a thing is locked, you need its key.

## `drop`

Put down something you carry, or several things.

One of your own commands, which you can type anywhere.

```
drop <things>
```

- Name several with and, such as drop rock and lamp.
- drop all puts down everything you carry.

## `give`

Give someone here something you carry, or several things.

One of your own commands, which you can type anywhere.

```
give <things> to <person>
```

- Name several with and, such as give rock and lamp to Bob.
- give all to Bob gives everything you carry.
- A player takes what you give them.
- A player who isn't connected finds it when they come back.
- Most things refuse a gift, but a donation box takes it.

## `home`

Go home.

One of your own commands, which you can type anywhere.

```
home
```

- Your home is the room where you typed @sethome.
- Until you have one, home takes you to the first room.

## `@go`

Go to a room by its number or its name.

One of your own commands, which you can type anywhere.

```
@go <place>
```

- A number such as #14 goes to any room.
- A name goes to a room on your list, which @rooms shows.
- A locked room lets you in only with its key, or if its owner has let you in with @allow.

## `@addroom`

Add a room to your list, so @go can take you there by name.

One of your own commands, which you can type anywhere.

```
@addroom
@addroom <place>
```

- Without a place, or with here, it adds the room you are in.
- A place can also be a number, such as #14.
- @rooms lists them, and @rmroom takes one off.
- A list holds 100 rooms.

## `@rmroom`

Take a room off your list.

One of your own commands, which you can type anywhere.

```
@rmroom <place>
```

- Name it by number, such as #14, or by its name on the list.

## `@rooms`

List the rooms that @go can take you to by name.

One of your own commands, which you can type anywhere.

```
@rooms
```

- @addroom adds one, and @rmroom takes one off.

## `@join`

Go to the room someone is in.

One of your own commands, which you can type anywhere.

```
@join <person>
```

- Name them in full, or by the start of their name if they are connected.
- A locked room lets you in only with its key, or if its owner has let you in with @allow.

## `@sethome`

Make the room you are in your home.

One of your own commands, which you can type anywhere.

```
@sethome
```

- The room must be yours, or one whose owner has let you in with @allow.
- Then home takes you back here.

## `@who`

List who is connected, and who is here.

One of your own commands, which you can type anywhere.

```
@who
@who <person>
```

- on 3h means they connected 3 hours ago.
- Each player is online, idle, away or offline.
- Idle means they have typed nothing for ten minutes or more, such as idle 12m.
- Away shows what they said with @away.
- It shows the room each is in, by name and number, if you can read its name.
- With a name, it shows that player. If they aren't connected, it says when they were last on.

## `@lastlog`

List who was on in the last day, then in the last week.

One of your own commands, which you can type anywhere.

```
@lastlog
@lastlog <person>
```

- Each list starts with the most recent, and names 30 at most.
- A player who is connected now shows as on now.
- With a name, it shows when that player last connected and disconnected.

## `@grants`

Show the grants someone holds, such as admin or programmer.

One of your own commands, which you can type anywhere.

```
@grants
@grants <person>
```

- @grants alone shows yours.
- A wizard has every grant.
- An admin runs the world's players, quotas and invites.
- A programmer writes verbs.

## `@examine`

Show what something is, whose it is and where.

One of your own commands, which you can type anywhere.

```
@exam*ine <thing>
```

- Name it as in any command, or by its number, such as #12.
- Name a player in full to find them wherever they are.
- You also see its description, as look shows it, and its commands.
- For an exit, you see where it leads from and to.

## `@gag`

Hear nothing more from someone.

One of your own commands, which you can type anywhere.

```
@gag <person>
```

- What they say, emote, do and page no longer reaches you.
- @ungag lets you hear them again, and @gags lists whom you gag.
- Wizards and admins can't be gagged.

## `@ungag`

Hear someone you gag again.

One of your own commands, which you can type anywhere.

```
@ungag <person>
```

## `@gags`

List whom you gag.

One of your own commands, which you can type anywhere.

```
@gags
```

## `@report`

Tell the admins about something wrong.

One of your own commands, which you can type anywhere.

```
@report <text...>
```

- Describe who did what.
- You can report once a minute.
- The admins online hear it at once.
- The rest find it waiting when they connect.

## `@pronouns`

Set the pronouns that messages use for you.

One of your own commands, which you can type anywhere.

```
@pronouns
@pronouns <words...>
```

- @pronouns alone shows yours.
- Choose she, he, they or it.
- Or give five words with / between, such as ze/zir/zir/zirs/zirself.
- The five are subject, object, possessive, possessive noun and reflexive.

## `@add-feature`

Add a feature, whose commands work anywhere.

One of your own commands, which you can type anywhere.

```
@add-feature <thing...>
```

- The thing is something you carry or that is here, or #12.
- It must be yours, fertile, or a feature its owner shares.
- The social poses in the gallery are a feature anyone can add.
- @features lists yours, and @remove-feature takes one away.
- A command set can't be a feature, because your grants give you those.

## `@remove-feature`

Remove one of your features.

One of your own commands, which you can type anywhere.

```
@remove-feature <thing...>
```

- Its commands stop working for you.
- @features lists yours.

## `@features`

List your command sets and your features.

One of your own commands, which you can type anywhere.

```
@features
```

- Your grants give you command sets, such as the building commands.
- A feature's commands work for you anywhere, as a set's do.

## `page`

Send someone a line wherever they are.

One of your own commands, which you can type anywhere.

```
page <person> <text...>
```

- If they aren't connected, it waits in their messages.
- A name can have spaces, such as page Ann Lee hello.

## `whisper`

Whisper something to someone here.

One of your own commands, which you can type anywhere.

```
whisper to <person> <text...>
whisper <text> to <person>
```

- Only they hear it, and they must be connected.
- Their name comes after to, before or after what you whisper.

## `@send`

Send someone a message, to read when they like.

One of your own commands, which you can type anywhere.

```
@send <person> <text...>
@send <person>
```

- It waits in their inbox. If they are connected, they see it at once.
- @send and a name alone opens a box to write a longer one in.
- A message is 2,000 characters at most. You can send 30 an hour.
- @inbox lists your conversations, and @read shows one.

## `@reply`

Send a message to whoever sent you the latest one.

One of your own commands, which you can type anywhere.

```
@reply <text...>
@reply
```

- @reply alone says whom it goes to, and opens a box to write in.

## `@inbox`, `@mail`

List your conversations, and how many messages are new.

One of your own commands, which you can type anywhere.

```
@inbox
@mail
```

- Each shows who it is with and the latest message.
- @read and a name shows a conversation.

## `@read`

Read your messages with someone.

One of your own commands, which you can type anywhere.

```
@read
@read <person>
@read <person> before <number>
```

- It starts at the first new one, or shows the latest.
- Name a player in full, or a player who is gone by number, such as #23.
- @read alone shows your new messages, from anyone.
- @read bob before 12 shows the 20 messages with Bob before message 12.
- Each message has a number, for @delete and @report.

## `@delete`

Delete a message, or every message with someone.

One of your own commands, which you can type anywhere.

```
@delete message <number>
@delete <person>
```

- @delete message 12 deletes message 12, as @read numbers it.
- @delete and a name deletes your conversation with them.
- Only your inbox loses it. The other player keeps theirs.

## `@report`

Tell the admins about a message someone sent you.

One of your own commands, which you can type anywhere.

```
@report message <number>
@report message <number> <text...>
```

- Give its number, as @read shows it, and why if you like.
- The report holds a copy of the message, which only the admins see.
- You can report once a minute.

## `@away`

Say that you are away, until your next line.

One of your own commands, which you can type anywhere.

```
@away
@away <text...>
```

- Any line you type brings you back. So does @back.
- @who and page show what you said.
- It is 200 characters at most.

## `@back`

Say that you are back, after @away.

One of your own commands, which you can type anywhere.

```
@back
```

- Any line you type does this too.

## `@quit`

Leave the world for now.

One of your own commands, which you can type anywhere.

```
@quit
```

- This closes your connections. You stay logged in.
- Connect again takes you back in with no password. Log out ends your session.

## `help`

Show what you can type here, or what a command does.

One of your own commands, which you can type anywhere.

```
help
help <topic...>
```

- help alone lists the commands you can use, on you and on what is in reach.
- It names your command sets, such as help building for the building commands.
- help and a command shows how to use it, such as help give.
- help and a thing lists what you can do with it.

## `look`

Look around, or at something.

One of the room's commands, which a room of yours can change.

```
l*ook
l*ook [at|in|on] <thing>
```

- The thing can be here, in your hands, or anywhere by its number, such as #12.
- Out of reach, you see only its name and description.

## `say`, `"`

Say something to everyone here.

One of the room's commands, which a room of yours can change.

```
say <text...>
say to <person> <text...>
"<text...>
```

- say to Bob hello says it to Bob. Everyone here hears it.
- If the words after to name nobody here, the whole line is said.
- If they start with the name of a player who isn't here, nothing is said.

## `emote`, `:`

Show everyone here something you do.

One of the room's commands, which a room of yours can change.

```
emote <text...>
:<text...>
```

- Type :waves and everyone here sees your name, then waves.

## `go`

Go through an exit.

One of the room's commands, which a room of yours can change.

```
go <direction>
```

- Typing the direction alone works too, such as north.

## `@lock`

Lock this room of yours.

One of the room's commands, which a room of yours can change.

```
@lock here
@lock here with <key>
```

- Then only you, wizards and those you @allow can come in.
- With a key, whoever has it can come in too.
- The key is something you carry or that is here, me, or #12.
- Separate several keys with commas. Any one of them works.
- Only its owner or a wizard can use it.

## `@unlock`

Unlock this room of yours.

One of the room's commands, which a room of yours can change.

```
@unlock here
```

- Then anyone can come in.
- This takes away its key too.
- Only its owner or a wizard can use it.

## `@allow`

Let a player into this room while it is locked.

One of the room's commands, which a room of yours can change.

```
@allow <person> here
```

- @disallow undoes it.
- Only its owner or a wizard can use it.

## `@disallow`

Stop letting a player into this room while it is locked.

One of the room's commands, which a room of yours can change.

```
@disallow <person> here
```

- This undoes @allow.
- Only its owner or a wizard can use it.

## `@eject`

Make someone or something leave this room of yours.

One of the room's commands, which a room of yours can change.

```
@eject <person>
@eject <thing>
```

- People go home, or to the first room when their home is here.
- A thing goes back to its owner, into their hands.
- A thing whose owner is gone goes nowhere.
- You can't eject a wizard, an admin or a wizard's thing.
- Lock the room with @lock here to keep people out.
- Only its owner or a wizard can use it.

## `@exits`

List the exits from here and where they lead.

One of the room's commands, which a room of yours can change.

```
@exits
```

- An exit that is not obvious is left out. Its direction still works.

## `@lock`

Lock something of yours with a key.

One of the commands every thing has.

```
@lock <thing> with <key>
```

- Then only you, wizards and whoever has the key can take it.
- A locked container opens only for them too.
- The key is something you carry or that is here, me, or #12.
- Separate several keys with commas. Any one of them works.
- @unlock takes the lock off.
- Only its owner or a wizard can use it.

## `@unlock`

Take the lock off something of yours.

One of the commands every thing has.

```
@unlock <thing>
```

- Then anyone can take it and open it.
- Only its owner or a wizard can use it.

## `@dig`

Dig a new room, with exits there and back.

One of the building commands, which everyone has.

```
@dig <direction> to <name...>
@dig <direction> through <door> to <name...>
```

- You can dig from your own rooms and from the first room.
- Some rooms let others dig too. A room's add_exit decides who.
- With through, a door of yours that you carry or that is here becomes the way there, instead of a new exit.

## `@create`

Create a new thing in your hands.

One of the building commands, which everyone has.

```
@create <name...>
@create <kind> called <name...>
```

- The kinds are thing, container, note, sign and chatterbox.
- @create from makes one from another thing.

## `@create`

Create a thing from another, in your hands.

One of the building commands, which everyone has.

```
@create from <thing> called <name...>
```

- The thing is something you carry or that is here, or #12.
- It must be yours, or fertile like the gallery's prototypes.
- A room starts nowhere. Connect an exit to it, or go there with @go.

## `@move`

Move something of yours somewhere else.

One of the building commands, which everyone has.

```
@move <thing> to|into <place>
@move <thing> to|into nowhere
```

- The thing is something you carry or that is here, or #12.
- The place is me, here, nowhere, #12, or something you carry or that is here.
- A wizard can move anything.

## `@connect`

Connect an exit of yours from one room to another.

One of the building commands, which everyone has.

```
@connect <exit> from <source> to <destination>
@connect <exit> to <destination>
@connect <exit> from <source> to <destination> as <direction>
@connect <exit> to <destination> as <direction>
```

- The exit is one you hold or that is here, an exit from here, or #12.
- A room is here, a number such as #14, or the name of a room of yours.
- Without from, the exit keeps the room it leads from.
- You can connect from a room you can dig from, to any room.
- With as, the direction is the word that takes people through it, such as down.

## `@describe`

Describe something of yours.

One of the building commands, which everyone has.

```
@describe <thing> as <text...>
```

- here is the room you are in, and me is you.
- Name anything of yours by its number, such as #12.

## `@name`

Rename something of yours.

One of the building commands, which everyone has.

```
@name <thing> as <text...>
```

- @name me as <name> renames you.
- No two players have the same name.

## `@quota`

Show how many objects and schedules someone can have.

One of the building commands, which everyone has.

```
@quota <person>
@quota <person> is <n>
@quota <person> schedules is <n>
```

- <person> can be me.
- A wizard has no quota.
- Only a wizard or an admin can change a quota.
- A quota is a whole number, or default for the world's default.
- Only an admin or a wizard can use `@quota <person> is <n>` and `@quota <person> schedules is <n>`.

## `@fertile`

Let anyone make things from something of yours.

One of the building commands, which everyone has.

```
@fertile <thing>
```

- To list it in the gallery too, set its gallery to true.
- On each copy, a property without c keeps your value, which the copy's owner can't change.
- @infertile undoes it.

## `@infertile`

Stop others making things from something of yours.

One of the building commands, which everyone has.

```
@infertile <thing>
```

- You and wizards still can.

## `@messages`

List something's messages and what each says.

One of the building commands, which everyone has.

```
@messages <thing...>
```

- Each line is a command. Type it with new text to change the message.
- {name} is who does it, and {thing} is the thing.
- {this} is the container or room.
- {they}, {them}, {their}, {theirs} and {themself} are their pronouns.
- {They} and the other capitalised fields start with a capital.

## `@chparent`

Make something of yours from another parent.

One of the building commands, which everyone has.

```
@chparent <thing> to <parent>
```

- Name each as for @create from.
- The parent must be fertile or yours.
- It keeps the values its old parent gave it.

## `@recycle`

Recycle something of yours for good.

One of the building commands, which everyone has.

```
@recycle <thing...>
```

- You type yes first, to be sure.
- What it holds is left where it was.
- You can't recycle a player, or what others are made from.

## `@rmverb`

Remove a verb from something.

One of the building commands, which everyone has.

```
@rmverb <what...>
```

- Name the thing as for @create from, such as me, here or #12.
- Put a dot between the thing and the verb, such as @rmverb lamp.rub.
- The verb must be on the thing itself, not on what it is made from.
- You can remove a verb of yours, or any verb on something of yours.
- A wizard can remove any verb.

## `@property`

Add a property to something of yours.

One of the building commands, which everyone has.

```
@property <what...>
```

- Name the thing as for @create from, such as me, here or #12.
- Put a dot between the thing and the name, such as @property lamp.uses 0.
- The value is JSON, such as 12, "text", true or [1, 2]. Without one, it is null.
- Write an object as its number, such as #12.
- The perms are letters of rwc, after the value. Without them, they are rc.
- With c, the owner of each thing made from it can change its value there.

## `@verb`

Add a verb to something of yours, to write in the editor.

One of the programming commands, which the programmer grant gives.

```
@verb <what...>
```

- Name the thing as for @create from, such as me, here or #12.
- Put a dot between the thing and the verb's name, such as @verb lamp.rub.
- A command after the name is the pattern that runs the verb, such as rub <this>.
- A name can't be a word Python keeps for itself, such as break.
- Name such a verb break_it, and give it the command break <this>.
- A new verb does nothing until you write it. Open it from the objects pane.
- If the thing only inherits that verb, @verb overrides it there. For example, @verb here.say overrides the say your room gets from the generic room.
- An override passes everything on until you change it. It inherits the commands too.
- Adding verbs takes the programmer grant.

## `@grant`

Give someone the programmer grant or the admin grant.

One of the admin commands, which the admin grant gives.

```
@grant <person> <grant...>
```

- programmer lets them write verbs, and admin lets them run the world.
- A wizard can give either. An admin can give programmer.
- <person> can be me. To make someone a wizard, use @wizard.

## `@revoke`

Take the programmer grant or the admin grant from someone.

One of the admin commands, which the admin grant gives.

```
@revoke <person> <grant...>
```

- A wizard can take either. An admin can take programmer.
- <person> can be me. To unmake a wizard, use @dewizard.

## `@wizard`

Make a player a wizard.

One of the admin commands, which the admin grant gives.

```
@wizard <person>
```

- A wizard can do anything, and has every grant.
- Only a wizard can do this.
- Only a wizard can use it.

## `@dewizard`

Make a wizard a player like any other.

One of the admin commands, which the admin grant gives.

```
@dewizard <person>
```

- Only a wizard can do this.
- The last wizard stays a wizard, and so does the core's owner.
- Only a wizard can use it.

## `@invite`

Make an invite for someone to sign up.

One of the admin commands, which the admin grant gives.

```
@invite
@invite <terms...>
```

- The first number is how many people can use it, or * for any number. Without it, one can.
- The second is how many days it lasts. Without it, it never expires.
- Add for and a note to say who it is for, such as @invite 5 30 for the book club.
- Send the link to them. It works while sign-up is closed.
- Only a wizard or an admin can do this.

## `@boot`

Disconnect someone, who can connect again.

One of the admin commands, which the admin grant gives.

```
@boot <person>
```

- An admin can boot anyone but wizards and admins.
- A wizard can boot anyone else.

## `@disable`

Disable someone's account and disconnect them.

One of the admin commands, which the admin grant gives.

```
@disable <person>
@disable <person> for <reason...>
```

- They can't log in until you @enable them.
- The reason is kept for the admins.
- An admin can disable anyone but wizards and admins.
- A wizard can disable anyone else.

## `@enable`

Let someone with a disabled account log in again.

One of the admin commands, which the admin grant gives.

```
@enable <person>
```

- Only a wizard or an admin can do this.

## `@toad`

Delete someone's account and make them a toad.

One of the admin commands, which the admin grant gives.

```
@toad <person>
@toad <person> with their things
```

- A toad is a thing called <name> (former player), and it is left in no room.
- It keeps what they owned, verbs too, for a wizard to recycle.
- With their things, the player and what they own are recycled.
- An admin can toad anyone but wizards and admins.
- A wizard can toad anyone else but the last wizard and the core's owner.

## `@chown`

Make someone else the owner of something.

One of the admin commands, which the admin grant gives.

```
@chown <thing> to <person>
@chown <thing> to <person> with its things
```

- Its properties and verbs that were its owner's change owner too.
- With its things, what it holds that was its owner's changes owner too.
- A player owns themself, so you can't chown one.
- Only a wizard can do this.
- To give someone a thing of yours, make it fertile. They create their own from it.
- Only a wizard can use it.

## `put`

Put something in this container, or several things.

One of the commands of the gallery's generic container, and of everything made from it.

```
put <things> in|into|inside|on|onto <container>
```

- Name several with and, such as put rock and lamp in box.
- put all in box puts in everything you carry but the box's key.
- The container must be open.
- If it is locked, you need its key.

## `take`, `get`

Take something out of this container.

One of the commands of the gallery's generic container, and of everything made from it.

```
take <thing> from <container>
get <thing> from <container>
```

- The container must be open.
- If it is locked, you need its key.
- take all from box takes everything in it.

## `open`

Open this container.

One of the commands of the gallery's generic container, and of everything made from it.

```
open <container>
```

- If it is locked, you need its key.

## `close`

Close this container.

One of the commands of the gallery's generic container, and of everything made from it.

```
close <container>
```

- Nothing goes in or comes out until you open it again.
- If it is locked, you need its key.

## `unlock`

Unlock this container with its key.

One of the commands of the gallery's generic container, and of everything made from it.

```
unlock <container>
unlock <container> with <thing>
```

- It needs no unlocking. Whoever carries its key can open it.
- Its owner chooses its key with @lock.

## `lock`

Lock this container.

One of the commands of the gallery's generic container, and of everything made from it.

```
lock <container>
lock <container> with <thing>
```

- It is locked while it has a key. Whoever carries the key can open it.
- Its owner chooses its key with @lock.

## `read`

Read what is written on this.

One of the commands of the gallery's generic note, and of everything made from it.

```
read <note>
```

## `write`

Add a line to what is written on this note.

One of the commands of the gallery's generic note, and of everything made from it.

```
write <text> on <note>
```

- The text is everything before the last on.

## `read`

Read what is written on this.

One of the commands of the gallery's generic sign, and of everything made from it.

```
read <sign>
```

## `unlock`

Unlock this door with its key.

One of the commands of the gallery's generic locked door, and of everything made from it.

```
unlock <door> with <thing>
```

- You must hold the key.

## `lock`

Lock this door.

One of the commands of the gallery's generic locked door, and of everything made from it.

```
lock <door>
```

- Anyone can lock it, but only its key unlocks it.
- Its owner and whoever has the key can still go through.

## `wave`

Wave to everyone here.

One of the commands of the gallery's social poses, and of everything made from it.

```
wave
```

## `bow`

Bow to everyone here.

One of the commands of the gallery's social poses, and of everything made from it.

```
bow
```

## `hug`

Hug someone here.

One of the commands of the gallery's social poses, and of everything made from it.

```
hug <person>
```

- Everyone here sees it.

## `look`

Look around, or at something.

One of the commands of the gallery's generic detailed room, and of everything made from it.

```
l*ook
l*ook [at|in|on] <thing>
```

- The thing can be here, in your hands, or anywhere by its number, such as #12.
- Out of reach, you see only its name and description.
- This room shows more of what you name, such as a window.
