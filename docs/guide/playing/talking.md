# Talking

How to look about, talk to the people here and elsewhere, give orders, and tell who said what.

## Looking and talking

| Type | What happens |
|---|---|
| `look`, or `l` | You see the room you are in. |
| `look at lamp`, `l lamp` | You see a thing or a person. For a person, you also see how they are, such as *She is idle.*, and what they carry. Someone who is not connected also shows when they were last on, such as *She was last on 3 days ago.* `look in box` and `look on table` work too. |
| `@examine lamp`, or `@exam lamp` | You see its number, its parent, its owner, where it is and its commands. For an exit, you also see where it leads from and to. |
| `say hello`, or `"hello` | Everyone here hears you say it. A phone's curly quote, `“hello`, works too. |
| `say to Bob hello` | Everyone here hears you say it to Bob. Bob hears *Alice says to you, "hello"*. |
| `emote waves`, or `:waves` | Everyone here sees *Alice waves*. |
| `@who` | You see who is connected, and who is here, such as *Bob: on 3h, idle 12m, in The Garden (#14).* Each line starts with how long they have been on. Each is *online*, *idle 12m* (nothing typed for ten minutes or more), *away* or *offline*. Each also shows where they are, so `@go #14` takes you there. |
| `@who Bob` | You see Bob's line, wherever he is. When he is not connected, you see when he was last on, such as *Bob is not connected. He was last on 3 days ago, Tue Nov 3 14:03 UTC.* |
| `@lastlog` | You see who was on in the last day, then who was on in the last week, the most recent first. Each list names 30 at most, then says how many more. Then it says how many were last on before that. `@lastlog Bob` shows when Bob last connected and disconnected, or that he is on now. |
| `@away back in a bit` | You say you are away. `@who` shows it, and someone who pages you is told *Alice is away: back in a bit.* Any line you type brings you back, and so does `@back`. |
| `page bob Are you about?` | Bob hears it wherever he is. If he isn't connected, it waits in his messages. A name can have spaces, such as `page Ann Lee hello`. |
| `whisper to bob see you at noon`, or `whisper see you at noon to bob` | Only Bob hears it. He must be here, and connected. |
| `inventory`, `inv` or `i` | You see what you are carrying. |

`say to` takes the name of someone here, then what you say. A name can have
spaces, such as `say to Ann Lee hello`. When the words after `to` name nobody
here, the whole line is said. So `say to be or not to be` says *to be or not to
be*. But when the words after `to` begin with the full name of a player who
isn't here, you're told so, and nothing is said:

```
> say to Carol hello
Carol isn't here.
```

`page` reaches a player wherever they are. `"` is always plain speech. To say
words that start with `to` and a name, such as *to Ann and Bob*, type
`"to Ann and Bob`.

`whisper` takes `to` and the name, before or after what you whisper. Only
the one you whisper to hears it, so they must be connected. What is told to
someone who is not connected is lost. So a whisper to them says *Bob is not
connected.*, the same as `page`. To someone who isn't here at all, a whisper,
a give or a hug says *Bob isn't here.*

Some rooms show more of what their description names, such as a window with
`look window`. Such a detail is not a thing, so only `look` shows it. You
can't take it or `@examine` it.

You can name a thing by the start of its words: `look at gr ro` finds *a grey
rock*. A thing can show you a name that is not its own, such as *a lit lamp*.
You can type the last name it showed you, as well as its own name. `me` is you
and `here` is the room. When two things here have the same name, such as two
notes, `@examine note` asks which you mean by number. Then `@examine #12`
shows the one numbered 12. A number names a thing wherever it is, so
`look #12` shows its name and description from anywhere. A command that needs
the thing near, such as `take #12`, says it is not here.

A player goes by their name in the world, which may not be their login.
`page`, and each command that names a player anywhere, takes that name in
full, and capitals don't matter. `me` and the player's number, such as `#12`,
work too. When no player has the name you give, the command names the players
who are connected, or points you to `@who`. So you can find the one you mean:

```
> page bo hi
There is no player called bo. Connected now: Bob and Carol.
```

Tab completes the name for you. `@join` also takes the start of the name of
someone connected, such as `@join bo` for Bob.

## Who said it

The window shows what the world tells you in blocks, each under a thin rule.
When a block comes from another player's command or code, it has a small tag
at its bottom right: *via Bob*. Bob's say has it, and so does Bob's page. So
does anything a thing of Bob's tells you, such as a lever you pull or a parrot
that answers you. When Bob's code runs on a thing of Ann's, the tag names
both: *via Bob, Ann*. That happens with a cat that Ann made from Bob's
prototype. The owner of the nearest code comes first. A long chain shows two
names and how many more, and your screen reader reads them all. The world adds
the tag, and no one can fake it, since it is not text. Your own commands, and
the world's replies to them, have no tag.

When Bob's code stops what you do, its words have the tag too. If a thing of
Bob's stops your say, the reason it gives shows *via Bob*, while the world's
own *You can't go that way.* shows none. When `take all` meets several things
that refuse, each refusal is a separate line with its own tag.

Anyone who programs can make a line say anything, such as *Ann says, "hi"* or
*Maple pages you: come alone*. Its tag still names whoever wrote the code. So
when the words name one player and the tag names another, trust the tag. The
world never asks for your password in the window, no matter what a line says.

Most of the world's lines mark the names in them: what people say and do, what
is taken and dropped, who arrives and leaves, and what a look lists. The world
puts each marked name in itself, and says whether it names a player or a thing.
So a marked name is a real name. A thing called *Ann* is marked as a thing,
never as a player. Tap a name to see what it is. A link shows the builder's own
words, and a tap says what it names. Words that only look like a name, and are
not marked, are someone's words.

When you look, the window shows the room as a card. Its name is at the top.
Then come its description, what is here and who. Only the world's own look
makes a card, so a block that reads like one is someone's words. Tap the
room's name or any name on the card to see what it is. A dot by a person
says how they were as you looked: online, idle, away or offline. A long list
shows 30 names, then *and 12 more*. Tap it to see the rest. The card of the
room you are in has a coloured rule down its left. A card of a room elsewhere
has a grey one, such as a look at `#12` or what a lever shows you. A lever's
card has the tag of whoever built it. The card says whose each thing on it is,
so a thing called *a notice from lark* can't pass for lark's own.

## Orders

A line that starts with the name of someone or something here, then a comma,
is an order to it:

```
> Bob, open the door
You say to Bob, "open the door"
> robot, sweep the floor
A brass robot doesn't take orders.
```

To a player, an order is something you say to them. `Bob, open the door` does
the same as `say to Bob open the door`. A thing does what its builder made it
do with an order, and most things take none. A line whose words before the
comma name nothing here goes on as before, so `well, maybe` still says *I
don't understand that.*

When a thing takes your order, the world tells you which thing, and whose it
is. Only you see this:

```
> Rex, sit
Rex (#24, Alice's) takes your order.
Rex sits.
```

So an order you meant for a player always says where it went. When Ann has
gone and a thing called Ann is here, `Ann, the code is 4815` goes to the
thing, and the line tells you so. An order to a player shows *You say to
Ann*. `help` and a thing's name says whether it takes orders, such as *Rex
takes orders.*
