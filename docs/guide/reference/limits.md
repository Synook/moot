# Limits

What the world holds every task to, in time, memory and size.

The world holds every task to these limits. A task stopped for time or memory
ends there, and no `except` catches it. You are told which limit stopped it.
Each other limit raises an error that a verb can catch, but `tell` cuts what it
tells instead.

## Time between calls

Code runs for at most 2 seconds between calls into the world, such as
reading a property or telling someone. Past that, the task stops with *turn
time limit exceeded*.

## Time in all

A task computes for at most 5 seconds in all between waits, such as
`suspend` or `ask`. Past that, it stops with *task time budget of 5s
exceeded*.

## Memory

A verb uses at most 64 MiB of memory. Past that, the task stops with
*memory limit exceeded*. The verbs of a task that wait on the verbs they
called hold at most 64 MiB between them.

## Calls deep

Verbs call each other at most 50 deep. The call past that raises
`RecursionError`.

## A property and an event

A property holds at most 65,536 characters of JSON, and an event's data
16,384.

## What is told at once

`notify()` sends at most 4,096 characters at once. `tell` cuts a line longer
than 4,000 characters, and what it tells at once past 16,000. It marks each
cut *[cut]*.

## A line you type

A line you type is at most 1,000 characters, and so is a line of code at the console.

## A slot's regular expression

A slot's regular expression is at most 1,000 characters, and a line's
expressions match at most 16,384 characters in all ([Slot
types](/guide/reference/slot-types#regular-expressions-re)).

## Tasks and schedules

You can have 20 tasks waiting, and 10 schedules unless your quota says
otherwise. A wizard can have any number of schedules. Schedules run at least
10 seconds apart, unless a wizard sets them.
