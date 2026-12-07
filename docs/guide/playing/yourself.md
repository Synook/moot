# Yourself

How to change your name, your description and your pronouns, and how to wave, bow and hug.

## Your name and description

`@name me as Alicia` renames you. Your login is your first name, and
`@name` changes the name others see. No two players have the same name, even
with different capitals. Nor may your name look like another player's. *Iark*
with a capital I looks like *lark*, so it is refused while someone is called
lark:

```
> @name me as Iark
Iark looks like lark, another player. Choose another name.
```

Spaces and the marks `- ' . _` don't count. Nor does the difference between
look-alikes: capital I, small l and 1, the letter O and 0, *rn* and *m*, and
*vv* and *w*. Capital L stays apart from capital I, so *Lan* and *Ian* may
both be names.

Everyone in the room is told when you rename, with a line such as *Alice is now
called Alicia.* So nobody can quietly take a name and pass for someone else. The
admins see the names you had before.

`@describe me as A tall figure in a green coat.` sets what others see when
they look at you.

## Your pronouns

What the world says about you uses your pronouns, such as *Alice sees herself
in her mirror*. They are *they* until you change them:

```
> @pronouns she
Your pronouns are now she, her, her, hers and herself. For example: Alice sees herself in her mirror.
```

`@pronouns` takes `she`, `he`, `they` or `it`. Or give five words with `/`
between them, such as `@pronouns ze/zir/zir/zirs/zirself`. The five words are,
in order:

1. the one who does something (*ze*),
2. the one it is done to (*zir*),
3. before what is yours (*zir* lamp),
4. for what is yours (it is *zirs*),
5. yourself (*zirself*).

In a builder's message they are `{they}`, `{them}`, `{their}`, `{theirs}` and
`{themself}`, in that order. [Message fields](/guide/reference/messages#they-them-their-theirs-themself)
shows the words each set gives.

`@pronouns` alone shows yours. Looking at someone, or `@examine`, shows
theirs.

## Waving, bowing and hugging

A *feature* is a thing whose commands work for you anywhere. The gallery has
one, the social poses. Add it with `@add-feature` and the number the gallery
shows. Then these work for you anywhere:

| Type | What happens |
|---|---|
| `wave` | Everyone here sees *Alice waves.* |
| `bow` | Everyone here sees *Alice bows.* |
| `hug Bob` | Bob is told *Alice hugs you.*, and everyone else sees *Alice hugs Bob.* |

`@features` lists your features, and `@remove-feature social poses` takes one
away. Builders make their own features, with their own commands and messages.
See [Features](/guide/building/sharing#features).
