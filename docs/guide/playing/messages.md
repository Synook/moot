# Messages

A message waits for someone to read it, wherever they are, connected or not.
You read and write messages here, in the window, among everything else the
world tells you. The world keeps each player's messages in their inbox. Only
the one who sent a message and the one it was sent to can read it. No room,
thing or code can, and no wizard either, unless the one it was sent to
reports it.

| Type | What happens |
|---|---|
| `@send bob See you at the docks at eight.` | Bob finds it in his inbox. If he is connected, he sees it at once too: *Alice sends you a message: See you at the docks at eight.* |
| `@send bob` | A box opens below, to write a longer message to Bob in, with line breaks. |
| `@inbox`, or `@mail` | You see each conversation, the newest first, with how many messages are new and the latest one. |
| `@read` | You see your new messages, from anyone, and they are read. |
| `@read bob` | You see your messages with Bob, from the first new one on, and they are read. |
| `@read bob before 12` | You see the 20 messages with Bob before message 12. |
| `@reply On my way.` | You send a message to whoever sent you the latest one. `@reply` alone says who that is, and opens the box. |
| `@delete message 12` | Message 12 leaves your inbox. `@delete bob` deletes all your messages with Bob. Bob keeps his. |
| `@report message 12 he threatened me` | The admins get a copy of message 12, with what you say about it. |

The world tells you when a message waits. To someone who isn't connected,
`@send` and `page` both say so:

```
> @send Ann are you coming?
You send Ann a message: are you coming?
Ann is not connected. Your message waits in her inbox.
> page Ann are you coming?
Ann is not connected. Your page waits in her messages.
```

`@inbox` and `@read` show a card. A message keeps its line breaks there, and
each has a number, which `@delete` and `@report` take. `@read` shows 20
messages at most, and says how many more there are. Type it again to see
them. To see older ones, type `@read bob before` and the number of the first
one shown.

As you connect, the world says how many new messages you have, such as *You
have 3 new messages. Type @read to read them.* It says nothing when you have
none.

The world reads every line that starts with `@send` or `@reply` itself. So no
code sees the words you send, not even a wizard's. The box sends the same
way.

`@read` and `@delete` take a player's name in full. A player who is gone is
named by their number, such as `@read #23`. Their messages stay in your inbox,
but you can't reply to them.

A message is 2,000 characters at most, and a line you type holds 1,000. So
write a long one in the box. You can send 30 messages an hour. Your inbox
holds 500 messages, those you sent and those you were sent. When it is full,
the oldest you have read go first. When someone's inbox is full of new
messages, the world tells you so, and your message isn't sent.

Someone you gag can't send you a message. They are told it was sent, just
as they would be told of a page, but it never reaches you.

## In the window

The window shows `@inbox` and `@read` as cards, among what the world tells
you. On the inbox's card, tap a conversation to read it. Tap a name to see
what you can do with that player. On a card of messages, each message says
who wrote it, when and whether it is new. Point at when, or tap the message,
to see the date. A message over about 12 lines folds, and Show the rest
unfolds it. Earlier messages, at the top, shows the ones before.

The "…" on a message has Reply, Delete and Report. Delete asks first. Report
puts `@report message 12` in the command line, so that you can add why. Only
a message someone sent you has Reply and Report.

The Messages button at the top shows how many new messages you have. It reads
them for you, the same as `@read`. With none new, it lists your conversations,
the same as `@inbox`.

To write a longer message, tap someone's name and choose Send a message. Or
type `@send bob` with nothing after it, or `@reply` alone. A box takes the
command line's place, so you still see the world above it. As you near the
2,000 characters a message can have, it counts them for you. With a keyboard,
Enter sends and Shift+Enter starts a new line. On a touch screen, Enter starts
a new line and Send sends. Cancel closes the box, and asks first if you wrote
something. When a message you type is too long for the command line, the note
above it moves the message into the box for you.
